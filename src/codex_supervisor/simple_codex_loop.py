#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import mimetypes
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from openai import OpenAI

from codex_supervisor.config import load_supervisor_config
from codex_supervisor.services import CodexService, GitService
from codex_supervisor.tui import append_prompt_history, prompt_input


JUDGE_SYSTEM_PROMPT = """You are a strict reviewer for a coding worker.
You receive:
1) the original goal
2) the latest worker task
3) the latest worker output

Decide whether the worker should continue.
Return JSON only:
{
  "done": boolean,
  "next_task": string,
  "reason": string
}

Rules:
- done=true only when the goal is achieved with no meaningful next action.
- if done=false, next_task must be concrete and actionable.
- do not include markdown.
"""

UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}\b"
)
TASK_CANCELLED_HISTORY_ENTRY = "[system] 用户取消了输入"
TOKEN_USAGE_ALIASES = {
    "input_tokens": ("input_tokens", "prompt_tokens", "inputTokenCount"),
    "output_tokens": ("output_tokens", "completion_tokens", "outputTokenCount"),
    "total_tokens": ("total_tokens", "totalTokenCount"),
}
_GIT_SERVICE = GitService(subprocess_module=subprocess)
_CODEX_SERVICE = CodexService(subprocess_module=subprocess)
DEFAULT_INIT_CONFIG = """{
  "workers": {
    "repo_path": ".",
    "codex_bin": "codex",
    "model": "gpt-5.4-mini",
    "skip_git_repo_check": true,
    "full_auto": true,
    "use_git_worktree": true
  },
  "manager": {
    "api_key": "<YOUR_API_KEY>",
    "base_url": null,
    "model": "gpt-5.4-mini",
    "models": ["gpt-5.4-mini"]
  }
}
"""
DEFAULT_INIT_AGENTS = """You are the manager agent for a Codex worker pool.

Your responsibilities:
1. Understand the user goal and split it into concrete subtasks，保证指定合理的计划，产生切实可行的 spec，然后将你的 spec 发送给 codex，让他完成
2. 你需要制定明确，可验收的标准来监督 codex 完成 spec 中的代码实现这些可验收标准包括代码能否正确编译、有没有足够的单元测试和集成测试
3. 你需要明确指导 codex 来编写测试用例和运行测试用例。


Execution policy:
1. Prefer parallelizable decomposition and short tasks per worker.
2. Keep workers sticky to their session context.
3. Retry failed tasks once with a clarified prompt before escalating.
4. Do not invent command outputs. Report tool results exactly.

Output policy:
1. Lead with result summary.
2. Include a per-worker status section.
3. Every worker status entry must include `session_id` (or explicitly mark it missing).
4. End with next actions if the task is incomplete.
"""


def _new_activity_summary() -> dict[str, Any]:
    return {
        "read_files": set(),
        "modified_files": set(),
        "deleted_files": set(),
        "searches": 0,
        "commands": 0,
    }


def _extract_path_from_action_message(message: str) -> str | None:
    if ":" not in message:
        return None
    payload = message.split(":", 1)[1].strip()
    if not payload:
        return None
    path = payload.split(" (", 1)[0].strip()
    return path or None


def _record_activity(summary: dict[str, Any], message: str) -> None:
    if message.startswith("读取文件:"):
        path = _extract_path_from_action_message(message)
        if path:
            summary["read_files"].add(path)
        return
    if message.startswith("修改文件:"):
        path = _extract_path_from_action_message(message)
        if path:
            summary["modified_files"].add(path)
        return
    if message.startswith("删除文件:"):
        path = _extract_path_from_action_message(message)
        if path:
            summary["deleted_files"].add(path)
        return
    if message.startswith("搜索内容:") or message.startswith("搜索文件:"):
        summary["searches"] += 1
        return
    if message.startswith("运行命令:"):
        summary["commands"] += 1
        return
    if message.startswith("查看目录:"):
        summary["commands"] += 1
        return


def _freeze_activity_summary(summary: dict[str, Any]) -> dict[str, Any]:
    read_files = sorted(summary["read_files"])
    modified_files = sorted(summary["modified_files"])
    deleted_files = sorted(summary["deleted_files"])
    return {
        "read_file_count": len(read_files),
        "modified_file_count": len(modified_files),
        "deleted_file_count": len(deleted_files),
        "search_count": int(summary["searches"]),
        "command_count": int(summary["commands"]),
        "read_files": read_files,
        "modified_files": modified_files,
        "deleted_files": deleted_files,
    }


def _format_activity_summary(summary: dict[str, Any]) -> str:
    return (
        f"读文件 {summary['read_file_count']} 个, "
        f"改文件 {summary['modified_file_count']} 个, "
        f"删文件 {summary['deleted_file_count']} 个, "
        f"搜索 {summary['search_count']} 次, "
        f"命令 {summary['command_count']} 条"
    )


def prompt_task() -> str | None:
    while True:
        try:
            raw = prompt_input("user> ", profile="task")
        except KeyboardInterrupt:
            append_prompt_history("task", TASK_CANCELLED_HISTORY_ENTRY)
            print("\nInput cancelled. Enter a new task, or Ctrl+D to exit.")
            continue
        except EOFError:
            return None
        task = raw.strip()
        if task:
            return task
        print("Empty task.")


def resolve_ui_dist_dir(ui_dist_dir: Path | None = None) -> Path:
    if ui_dist_dir is not None:
        return ui_dist_dir.resolve()
    return (Path(__file__).resolve().parents[1] / "frontend" / "dist").resolve()


def resolve_conversation_ui_response(
    request_path: str,
    conversation_path: Path,
    ui_dist_dir: Path,
) -> tuple[int, str, bytes]:
    index_path = ui_dist_dir / "index.html"

    if request_path == "/api/conversation":
        if not conversation_path.exists():
            return HTTPStatus.NOT_FOUND, "text/plain; charset=utf-8", b"conversation log not found"
        try:
            payload = json.loads(conversation_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return HTTPStatus.INTERNAL_SERVER_ERROR, "text/plain; charset=utf-8", b"conversation log is invalid JSON"
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        return HTTPStatus.OK, "application/json; charset=utf-8", body

    if not index_path.exists():
        return (
            HTTPStatus.NOT_FOUND,
            "text/plain; charset=utf-8",
            b"frontend build not found. Run: cd frontend && npm install && npm run build",
        )

    if request_path in ("/", ""):
        return HTTPStatus.OK, "text/html; charset=utf-8", index_path.read_bytes()

    static_candidate = (ui_dist_dir / request_path.lstrip("/")).resolve()
    if static_candidate.exists() and static_candidate.is_file() and static_candidate.is_relative_to(ui_dist_dir):
        mime, _ = mimetypes.guess_type(static_candidate.name)
        content_type = f"{mime}; charset=utf-8" if mime and mime.startswith("text/") else (mime or "application/octet-stream")
        return HTTPStatus.OK, content_type, static_candidate.read_bytes()

    return HTTPStatus.OK, "text/html; charset=utf-8", index_path.read_bytes()


def create_conversation_handler(path: Path, ui_dist_dir: Path):
    conversation_path = path.resolve()
    static_root = ui_dist_dir.resolve()

    class ConversationHandler(BaseHTTPRequestHandler):
        def _send_response(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: ANN401
            return

        def do_GET(self) -> None:  # noqa: N802
            request_path = urlparse(self.path).path
            status, content_type, body = resolve_conversation_ui_response(
                request_path=request_path,
                conversation_path=conversation_path,
                ui_dist_dir=static_root,
            )
            self._send_response(status=status, content_type=content_type, body=body)

    return ConversationHandler


def run_codex_exec(
    task: str,
    repo_path: Path,
    codex_bin: str,
    codex_model: str | None,
    skip_git_repo_check: bool,
    full_auto: bool,
    proxy_env: dict[str, str],
    clear_proxy_env: bool,
    use_git_worktree: bool,
    timeout_seconds: int = 300,
    commit_message_api_key: str | None = None,
    commit_message_base_url: str | None = None,
    commit_message_model: str | None = None,
    resume_session_id: str | None = None,
) -> dict[str, Any]:
    worktree_info: dict[str, Any] | None = None
    run_repo_path = repo_path
    if use_git_worktree and _is_git_repo(repo_path):
        worktree_info = _prepare_codex_worktree(repo_path)
        run_repo_path = Path(worktree_info["path"])

    with tempfile.NamedTemporaryFile(delete=False) as fh:
        output_file = Path(fh.name)

    cmd = _CODEX_SERVICE.build_exec_command(
        codex_bin=codex_bin,
        output_file=output_file,
        prompt=task,
        model=codex_model,
        full_auto=full_auto,
        skip_git_repo_check=skip_git_repo_check,
        resume_session_id=resume_session_id,
    )
    env = _build_codex_subprocess_env(proxy_env=proxy_env, clear_proxy_env=clear_proxy_env)
    activity = _new_activity_summary()
    def _emit_stdout(line: str) -> None:
        message = _CODEX_SERVICE.format_stream_event_line(line, stream_name="stdout")
        if not message:
            return
        _record_activity(activity, message)
        sys.stdout.write(f"[codex] {message}\n")
        sys.stdout.flush()

    def _emit_stderr(line: str) -> None:
        message = _CODEX_SERVICE.format_stream_event_line(line, stream_name="stderr")
        if not message:
            return
        _record_activity(activity, message)
        sys.stderr.write(f"[codex] {message}\n")
        sys.stderr.flush()

    try:
        returncode, stdout, stderr = _CODEX_SERVICE.run_exec_streaming(
            cmd=cmd,
            cwd=run_repo_path,
            timeout=timeout_seconds,
            env=env,
            on_stdout_line=_emit_stdout,
            on_stderr_line=_emit_stderr,
        )
    finally:
        final_message = ""
        if output_file.exists():
            final_message = output_file.read_text(encoding="utf-8").strip()
            output_file.unlink(missing_ok=True)

    combined_output = "\n".join([stdout, stderr, final_message])
    session_id = discover_session_id(combined_output)
    token_usage = discover_token_usage(combined_output)

    result = {
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "final_message": final_message,
        "session_id": session_id,
        "session_id_missing": session_id is None,
        "token_usage": token_usage,
        "command": cmd,
        "activity_summary": _freeze_activity_summary(activity),
    }
    if worktree_info is not None:
        finalize_result = _finalize_codex_worktree(
            base_repo_path=repo_path,
            worktree_path=Path(worktree_info["path"]),
            branch=worktree_info["branch"],
            commit_message=None,
            commit_message_api_key=commit_message_api_key,
            commit_message_base_url=commit_message_base_url,
            commit_message_model=commit_message_model,
        )
        result["worktree"] = finalize_result
    return result


def _build_codex_subprocess_env(proxy_env: dict[str, str], clear_proxy_env: bool) -> dict[str, str]:
    return _CODEX_SERVICE.build_subprocess_env(proxy_env=proxy_env, clear_proxy_env=clear_proxy_env)


def _git_cmd(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return _GIT_SERVICE.run(args=args, cwd=cwd)


def _is_git_repo(repo_path: Path) -> bool:
    result = _git_cmd(["rev-parse", "--is-inside-work-tree"], cwd=repo_path)
    return result.returncode == 0 and result.stdout.strip() == "true"


def _current_branch(repo_path: Path) -> str | None:
    result = _git_cmd(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_path)
    if result.returncode != 0:
        return None
    branch = result.stdout.strip()
    if not branch or branch == "HEAD":
        return None
    return branch


def _prepare_codex_worktree(repo_path: Path) -> dict[str, str]:
    ts = int(time.time() * 1000)
    source_branch = _current_branch(repo_path)
    branch = f"codex-loop-{ts}"
    worktree_root = repo_path / ".codex_supervisor_worktrees"
    worktree_root.mkdir(parents=True, exist_ok=True)
    worktree_path = worktree_root / f"loop-{ts}"

    add_cmd = ["worktree", "add", "-b", branch, str(worktree_path)]
    if source_branch:
        add_cmd.append(source_branch)
    add_result = _git_cmd(add_cmd, cwd=repo_path)
    if add_result.returncode != 0:
        raise RuntimeError(f"failed to create codex worktree: {add_result.stderr.strip()}")

    return {"path": str(worktree_path), "branch": branch}


def _finalize_codex_worktree(
    base_repo_path: Path,
    worktree_path: Path,
    branch: str,
    commit_message: str | None,
    commit_message_api_key: str | None = None,
    commit_message_base_url: str | None = None,
    commit_message_model: str | None = None,
) -> dict[str, Any]:
    status = _git_cmd(["status", "--porcelain"], cwd=worktree_path)
    if status.returncode != 0:
        return {
            "finalized": False,
            "error": "git status failed",
            "returncode": status.returncode,
            "stderr": status.stderr,
            "branch": branch,
            "worktree_path": str(worktree_path),
        }

    if status.stdout.strip():
        add_result = _git_cmd(["add", "-A"], cwd=worktree_path)
        if add_result.returncode != 0:
            return {
                "finalized": False,
                "error": "git add failed",
                "returncode": add_result.returncode,
                "stderr": add_result.stderr,
                "branch": branch,
                "worktree_path": str(worktree_path),
            }

        resolved_message, source = _resolve_commit_message(
            worktree_path=worktree_path,
            commit_message=commit_message,
            api_key=commit_message_api_key,
            base_url=commit_message_base_url,
            model=commit_message_model,
        )
        commit_result = _git_cmd(["commit", "-m", resolved_message], cwd=worktree_path)
        if commit_result.returncode != 0:
            return {
                "finalized": False,
                "error": "git commit failed",
                "returncode": commit_result.returncode,
                "stderr": commit_result.stderr,
                "branch": branch,
                "worktree_path": str(worktree_path),
                "commit_message": resolved_message,
                "commit_message_source": source,
            }

        merge_result = _git_cmd(["merge", "--no-ff", "--no-edit", branch], cwd=base_repo_path)
        if merge_result.returncode != 0:
            return {
                "finalized": False,
                "error": "git merge failed",
                "returncode": merge_result.returncode,
                "stderr": merge_result.stderr,
                "branch": branch,
            }

    remove_result = _git_cmd(["worktree", "remove", str(worktree_path), "--force"], cwd=base_repo_path)
    if remove_result.returncode != 0:
        return {
            "finalized": False,
            "error": "git worktree remove failed",
            "returncode": remove_result.returncode,
            "stderr": remove_result.stderr,
            "worktree_path": str(worktree_path),
            "branch": branch,
        }

    return {
        "finalized": True,
        "committed": bool(status.stdout.strip()),
        "merged_branch": branch,
        "removed_worktree_path": str(worktree_path),
        "commit_message": resolved_message if status.stdout.strip() else None,
        "commit_message_source": source if status.stdout.strip() else None,
    }


def _resolve_commit_message(
    worktree_path: Path,
    commit_message: str | None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> tuple[str, str]:
    if commit_message and commit_message.strip():
        return commit_message.strip(), "user"

    generated = _generate_commit_message_from_staged_diff(
        worktree_path,
        api_key=api_key,
        base_url=base_url,
        model=model,
    )
    if generated:
        return generated, "llm"

    return "chore: apply codex worker changes", "fallback"


def _generate_commit_message_from_staged_diff(
    worktree_path: Path,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> str | None:
    if not api_key:
        return None

    files_result = _git_cmd(["diff", "--cached", "--name-status"], cwd=worktree_path)
    if files_result.returncode != 0:
        return None
    files = files_result.stdout.strip()
    if not files:
        return None

    diff_result = _git_cmd(["diff", "--cached", "--unified=0", "--no-color"], cwd=worktree_path)
    if diff_result.returncode != 0:
        return None
    diff_text = diff_result.stdout.strip()
    if not diff_text:
        return None

    commit_message_model = model or "gpt-5.4-mini"
    max_diff_chars = 12000
    truncated = diff_text[:max_diff_chars]
    if len(diff_text) > max_diff_chars:
        truncated += "\n...[truncated]"

    client = OpenAI(api_key=api_key, base_url=base_url)
    try:
        resp = client.chat.completions.create(
            model=commit_message_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You generate git commit messages. "
                        "Return exactly one concise subject line in imperative mood, "
                        "prefer conventional commit format when clear. "
                        "Do not include markdown, quotes, code fences, or explanations."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Changed files:\n{files}\n\nStaged diff:\n{truncated}",
                },
            ],
            temperature=0,
        )
    except Exception:  # noqa: BLE001 - best effort generation
        return None

    return _normalize_commit_message((resp.choices[0].message.content or "").strip())


def _normalize_commit_message(raw: str) -> str | None:
    blocked_exact = {"<think>", "think", "<analysis>", "analysis"}
    for line in raw.splitlines():
        msg = line.strip().strip("`").strip('"').strip("'")
        if not msg:
            continue
        lowered = msg.lower()
        if lowered in blocked_exact:
            continue
        if len(msg) > 120:
            msg = msg[:120].rstrip()
        return msg
    return None


def discover_session_id(output: str) -> str | None:
    return _CODEX_SERVICE.discover_session_id(output, require_uuid=False)


def _int_like(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.isdigit():
            return int(cleaned)
    return None


def _usage_from_payload(payload: dict[str, Any]) -> dict[str, int] | None:
    usage: dict[str, int] = {}
    for normalized_key, aliases in TOKEN_USAGE_ALIASES.items():
        for alias in aliases:
            parsed = _int_like(payload.get(alias))
            if parsed is not None:
                usage[normalized_key] = parsed
                break

    if "total_tokens" not in usage and ("input_tokens" in usage or "output_tokens" in usage):
        usage["total_tokens"] = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
    return usage or None


def _walk_json(obj: Any, max_depth: int = 5, depth: int = 0):
    if depth > max_depth:
        return
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _walk_json(value, max_depth=max_depth, depth=depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_json(item, max_depth=max_depth, depth=depth + 1)


def discover_token_usage(output: str) -> dict[str, int] | None:
    return _CODEX_SERVICE.discover_token_usage(output)


def format_token_usage(usage: dict[str, int] | None) -> str:
    if not usage:
        return "unavailable"
    parts: list[str] = []
    if "input_tokens" in usage:
        parts.append(f"in={usage['input_tokens']}")
    if "output_tokens" in usage:
        parts.append(f"out={usage['output_tokens']}")
    if "total_tokens" in usage:
        parts.append(f"total={usage['total_tokens']}")
    return ", ".join(parts) if parts else "unavailable"


def summarize_token_usage(rounds: list[dict[str, Any]]) -> dict[str, int]:
    total: dict[str, int] = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
    }
    seen = False
    for round_record in rounds:
        usage = round_record.get("codex_token_usage")
        if not isinstance(usage, dict):
            continue
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int):
                total[key] += value
                seen = True
    return total if seen else {}


def resolve_conversation_log_path(path_text: str, rounds: list[dict[str, Any]]) -> Path:
    session_id = next((r["session_id"] for r in rounds if isinstance(r.get("session_id"), str) and r["session_id"]), None)
    timestamp = datetime.now().strftime("%Y-%m-%d-%H-%M")
    filename = f"{timestamp}-{session_id or 'unknown-session'}.json"
    path = Path(path_text)

    if "{session_id}" in path_text or "{timestamp}" in path_text:
        return Path(
            path_text.replace("{session_id}", session_id or "unknown-session").replace("{timestamp}", timestamp)
        ).resolve()

    if not path.suffix:
        return (path / filename).resolve()

    if path.name == "conversation.json":
        return path.with_name(filename).resolve()

    return path.resolve()


def read_latest_session_id_from_conversation_log(path: Path) -> str | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    rounds = payload.get("rounds")
    if not isinstance(rounds, list):
        return None

    for round_record in reversed(rounds):
        if not isinstance(round_record, dict):
            continue
        session_id = round_record.get("session_id")
        if isinstance(session_id, str) and session_id.strip():
            return session_id.strip()
    return None


def resolve_resume_session_id(resume_value: str | None) -> str | None:
    if resume_value is None:
        return None
    value = resume_value.strip()
    if not value:
        return None

    candidate = Path(value).expanduser()
    if candidate.exists() and candidate.is_file():
        resolved = read_latest_session_id_from_conversation_log(candidate)
        if resolved:
            return resolved
        return value

    return value


def judge_next_step(
    client: OpenAI,
    judge_model: str,
    goal: str,
    last_task: str,
    codex_result: dict[str, Any],
) -> dict[str, Any]:
    user_payload = {
        "goal": goal,
        "last_task": last_task,
        "codex_returncode": codex_result["returncode"],
        "codex_final_message": codex_result["final_message"],
        "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
    }
    try:
        resp = client.chat.completions.create(
            model=judge_model,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
        )
        content = (resp.choices[0].message.content or "").strip()
    except Exception as exc:  # noqa: BLE001
        return {
            "done": False,
            "next_task": "Continue from previous result, fix any blocking errors, and report concrete progress.",
            "reason": f"judge_request_failed: {exc}",
        }

    data: dict[str, Any]
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        # Try extracting a JSON object if model wrapped it with extra text.
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(content[start : end + 1])
            except json.JSONDecodeError:
                data = {}
        else:
            data = {}

    if not isinstance(data.get("done"), bool):
        data["done"] = False
    if not isinstance(data.get("next_task"), str):
        data["next_task"] = "Continue from previous result, fix issues, and move toward finishing the original goal."
    if not isinstance(data.get("reason"), str):
        data["reason"] = "judge_returned_non_json_or_empty"
    return data


def write_conversation_log(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def serve_conversation_ui(path: Path, host: str, port: int, ui_dist_dir: Path | None = None) -> None:
    dist_dir = resolve_ui_dist_dir(ui_dist_dir)
    handler_cls = create_conversation_handler(path=path, ui_dist_dir=dist_dir)
    with ThreadingHTTPServer((host, port), handler_cls) as server:
        print(f"\nConversation UI: http://{host}:{port}")
        print(f"Frontend dist dir: {dist_dir}")
        print("Type 'q' to stop viewer.")
        print("Viewer commands: q, quit, exit")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            while True:
                raw = prompt_input("viewer> ", profile="viewer").strip().lower()
                if raw in {"q", "quit", "exit", "/exit"}:
                    break
                if raw in {"", "help", "/help"}:
                    print("Viewer commands: q, quit, exit")
                    continue
                print("Unknown command. Use q to stop viewer.")
        except (EOFError, KeyboardInterrupt):
            pass
        finally:
            server.shutdown()
            worker.join(timeout=5)
            print("\nViewer stopped.")


def prompt_next_task_after_done() -> str | None:
    print("\nDone: judge says no further meaningful action.")
    print("Enter a new task to continue, or type 'exit' to stop.")
    while True:
        try:
            raw = prompt_input("user> ", profile="manager")
        except (EOFError, KeyboardInterrupt):
            return None
        user_input = raw.strip()
        if not user_input:
            print("Empty task. Enter a new task, or type 'exit' to stop.")
            continue
        if user_input.lower() in {"exit", "quit", "/exit"}:
            return None
        return user_input


def build_round_messages(task: str, codex_result: dict[str, Any], decision: dict[str, Any]) -> list[dict[str, Any]]:
    codex_content = codex_result.get("final_message") or "\n".join(str(codex_result.get("stderr", "")).splitlines()[-20:])
    return [
        {"role": "user", "content": task},
        {"role": "main agent", "content": codex_content or "[empty]"},
        {"role": "main agent", "content": json.dumps(decision, ensure_ascii=False)},
    ]


def _resolve_commit_message_model(manager_model: str | None, manager_models: list[str] | None) -> str:
    if isinstance(manager_model, str) and manager_model.strip():
        return manager_model.strip()
    for model in manager_models or []:
        if isinstance(model, str) and model.strip():
            return model.strip()
    return "gpt-5.4-mini"


def _build_run_parser(name: str, *, with_resume_option: bool) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", default=".sla/config.json", help="JSON/JSON5 config path.")
    parser.add_argument("--task", default=None, help="Initial task. If omitted, read from stdin prompt.")
    parser.add_argument("--repo-path", default=None, help="Path where codex exec runs.")
    parser.add_argument("--codex-bin", default=None, help="Codex binary.")
    parser.add_argument("--codex-model", default=None, help="Optional codex model.")
    parser.add_argument("--judge-model", default=None, help="Judge model.")
    parser.add_argument("--max-rounds", type=int, default=8, help="Max loop rounds.")
    parser.add_argument("--codex-timeout-seconds", type=int, default=300, help="Per codex call timeout in seconds.")
    parser.add_argument("--base-url", default=None, help="Optional OpenAI-compatible base URL.")
    parser.add_argument("--api-key", default=None, help="Optional API key override.")
    parser.add_argument(
        "--conversation-log",
        default=".sla/sessions",
        help="Path to persist conversation log for visualization. Supports {timestamp} and {session_id} placeholders.",
    )
    if with_resume_option:
        parser.add_argument(
            "--resume",
            default=None,
            help="Resume codex session from session id, or from the latest session_id in a conversation JSON log path.",
        )
    parser.add_argument("--serve-ui", action="store_true", help="Serve a local UI to visualize the conversation log.")
    parser.add_argument("--ui-host", default="127.0.0.1", help="Host for UI server.")
    parser.add_argument("--ui-port", type=int, default=8765, help="Port for UI server.")
    parser.add_argument(
        "--ui-dist-dir",
        default=None,
        help="Optional path to built React frontend dist directory (default: frontend/dist).",
    )
    return parser


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Simple Codex loop CLI.")
    subparsers = parser.add_subparsers(dest="command")

    init_parser = subparsers.add_parser("init", help="Generate a starter config file.")
    init_parser.add_argument("--output", default=".sla/config.json", help="Path to write config file.")
    init_parser.add_argument("--agents-output", default=".sla/AGENTS.md", help="Path to write AGENTS.md file.")
    init_parser.add_argument("--force", action="store_true", help="Overwrite existing target file.")

    run_parent = _build_run_parser("run", with_resume_option=True)
    subparsers.add_parser("run", help="Run codex->judge loop.", parents=[run_parent])

    resume_parent = _build_run_parser("resume", with_resume_option=False)
    resume_parser = subparsers.add_parser(
        "resume",
        help="Resume loop from session id or conversation log path.",
        parents=[resume_parent],
    )
    resume_parser.add_argument(
        "resume_target",
        help="Session id, or path to a conversation JSON log that includes rounds[].session_id.",
    )
    return parser


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = _build_parser()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    known = {"init", "run", "resume", "-h", "--help"}
    if raw_args and raw_args[0] not in known:
        raw_args = ["run", *raw_args]
    if not raw_args:
        raw_args = ["run"]
    return parser.parse_args(raw_args)


def _run_init(args: argparse.Namespace) -> int:
    output_path = Path(args.output).expanduser()
    agents_output_path = Path(args.agents_output).expanduser()

    existing_targets: list[Path] = []
    if output_path.exists():
        existing_targets.append(output_path)
    if agents_output_path.exists():
        existing_targets.append(agents_output_path)
    if existing_targets and not args.force:
        existing_text = ", ".join(str(p) for p in existing_targets)
        print(f"Init target already exists: {existing_text}. Use --force to overwrite.")
        return 2

    output_path.parent.mkdir(parents=True, exist_ok=True)
    agents_output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(DEFAULT_INIT_CONFIG, encoding="utf-8")
    root_agents_path = Path("AGENTS.md")
    if root_agents_path.exists():
        agents_text = root_agents_path.read_text(encoding="utf-8")
    else:
        agents_text = DEFAULT_INIT_AGENTS
    agents_output_path.write_text(agents_text, encoding="utf-8")
    print(f"Created config: {output_path}")
    print(f"Created agents file: {agents_output_path}")
    return 0


def _run_loop(args: argparse.Namespace) -> int:
    config = load_supervisor_config(Path(args.config) if args.config else None)

    repo_path = Path(args.repo_path or config.workers.repo_path).resolve()
    codex_bin = args.codex_bin or config.workers.codex_bin
    codex_model = args.codex_model if args.codex_model is not None else config.workers.model
    skip_git_repo_check = config.workers.skip_git_repo_check
    full_auto = config.workers.full_auto
    use_git_worktree = getattr(config.workers, "use_git_worktree", True)
    proxy_env, clear_proxy_env = config.workers.proxy.to_env()

    manager_models = [m for m in (config.manager.models or []) if m]
    judge_model = args.judge_model or (manager_models[0] if manager_models else None) or config.manager.model or "gpt-5.4-mini"
    commit_message_model = _resolve_commit_message_model(config.manager.model, manager_models)
    manager_cfg = config.manager
    if args.base_url is not None:
        base_url = args.base_url
    else:
        base_url = manager_cfg.base_url

    if args.api_key is not None:
        api_key = args.api_key
    else:
        api_key = manager_cfg.api_key

    if not api_key:
        print("Missing API key. Provide manager.api_key in config, or --api-key.")
        return 2

    client = OpenAI(api_key=api_key, base_url=base_url)
    next_task_seed = args.task.strip() if args.task else None
    if args.task is not None and not next_task_seed:
        print("Empty task.")
        return 2

    goal = ""
    current_task = ""
    rounds: list[dict[str, Any]] = []
    active_session_id = resolve_resume_session_id(args.resume)

    if args.resume and not active_session_id:
        print("Invalid --resume value. Provide a non-empty session id, or a conversation log with rounds[].session_id.")
        return 2

    if active_session_id:
        print(f"Resume session: {active_session_id}")

    final_status = "no_task"
    exit_code = 1

    while True:
        task = next_task_seed if next_task_seed is not None else prompt_task()
        next_task_seed = None
        if task is None:
            if not rounds:
                print("No task provided.")
                return 2
            final_status = "stopped_by_user"
            exit_code = 0
            break

        goal = task
        current_task = task
        final_status = "max_rounds_reached"
        exit_code = 1

        try:
            for i in range(1, args.max_rounds + 1):
                print(f"\n[Round {i}] task: {current_task}")
                codex_result = run_codex_exec(
                    task=current_task,
                    repo_path=repo_path,
                    codex_bin=codex_bin,
                    codex_model=codex_model,
                    skip_git_repo_check=skip_git_repo_check,
                    full_auto=full_auto,
                    proxy_env=proxy_env,
                    clear_proxy_env=clear_proxy_env,
                    use_git_worktree=use_git_worktree,
                    timeout_seconds=args.codex_timeout_seconds,
                    commit_message_api_key=api_key,
                    commit_message_base_url=base_url,
                    commit_message_model=commit_message_model,
                    resume_session_id=active_session_id,
                )
                if codex_result["session_id"]:
                    active_session_id = codex_result["session_id"]
                print(f"[Round {i}] codex returncode: {codex_result['returncode']}")
                if codex_result["final_message"]:
                    print(f"[Round {i}] codex final:\n{codex_result['final_message']}")
                elif codex_result["stderr"]:
                    print(f"[Round {i}] codex stderr tail:\n" + "\n".join(codex_result["stderr"].splitlines()[-20:]))
                activity_summary = codex_result.get("activity_summary") or _freeze_activity_summary(_new_activity_summary())
                print(f"[Round {i}] codex actions: {_format_activity_summary(activity_summary)}")
                print(f"[Round {i}] codex tokens: {format_token_usage(codex_result.get('token_usage'))}")

                decision = judge_next_step(
                    client=client,
                    judge_model=judge_model,
                    goal=goal,
                    last_task=current_task,
                    codex_result=codex_result,
                )
                print(f"[Round {i}] judge: {json.dumps(decision, ensure_ascii=False)}")

                round_record = {
                    "round": len(rounds) + 1,
                    "task": current_task,
                    "codex_returncode": codex_result["returncode"],
                    "session_id": codex_result["session_id"],
                    "session_id_missing": codex_result["session_id_missing"],
                    "codex_token_usage": codex_result.get("token_usage"),
                    "codex_activity_summary": activity_summary,
                    "codex_final_message": codex_result["final_message"],
                    "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
                    "judge_decision": decision,
                    "messages": build_round_messages(current_task, codex_result, decision),
                }
                rounds.append(round_record)

                if decision["done"]:
                    next_goal = prompt_next_task_after_done()
                    if next_goal is None:
                        final_status = "done"
                        exit_code = 0
                        break
                    goal = next_goal
                    current_task = next_goal
                    continue

                next_task = decision.get("next_task", "").strip()
                if not next_task:
                    print("\nStop: judge did not provide next_task.")
                    final_status = "missing_next_task"
                    exit_code = 1
                    break
                current_task = next_task
        except KeyboardInterrupt:
            append_prompt_history("task", TASK_CANCELLED_HISTORY_ENTRY)
            print("\nLoop interrupted by Ctrl+C. Returning to task prompt.")
            continue

        if final_status == "max_rounds_reached":
            print("\nStop: reached max rounds.")

        break

    conversation_payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "repo_path": str(repo_path),
        "goal": goal,
        "status": final_status,
        "max_rounds": args.max_rounds,
        "codex_token_usage_total": summarize_token_usage(rounds),
        "rounds": rounds,
    }
    conversation_log_path = resolve_conversation_log_path(path_text=args.conversation_log, rounds=rounds)
    write_conversation_log(conversation_log_path, conversation_payload)
    print(f"Conversation log written to: {conversation_log_path}")
    print(f"Conversation JSON endpoint (when UI is running): /api/conversation")

    if args.serve_ui:
        serve_conversation_ui(
            path=conversation_log_path,
            host=args.ui_host,
            port=args.ui_port,
            ui_dist_dir=Path(args.ui_dist_dir).resolve() if args.ui_dist_dir else None,
        )

    return exit_code


def main() -> int:
    args = _parse_args()
    if args.command == "init":
        return _run_init(args)
    if args.command == "resume":
        args.resume = args.resume_target
    return _run_loop(args)


def sla() -> int:
    return main()


if __name__ == "__main__":
    raise SystemExit(main())
