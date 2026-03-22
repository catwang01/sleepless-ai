#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import logging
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

from sla.command import RunLoopDeps, run_init_command, run_loop_command, run_resume_command
from sla.config import load_supervisor_config
from sla.presentation import TuiConversationRenderer, WebConversationRenderer, build_conversation_view
from sla.services import CodexService, GitService, Session, SessionManager, chat_with_json_extraction
from sla.tui import append_prompt_history, clear_prompt_statusline, prompt_input, set_prompt_statusline


JUDGE_SYSTEM_PROMPT = """You are a strict reviewer for a coding worker.
You receive:
1) the original goal
2) the latest worker message
3) the latest worker output

Decide whether the worker should continue.
Return JSON only:
{
  "done": boolean,
  "next_task": string,
  "reason": string,
  "allow_merge": boolean,
  "user_prompt": string
}

Rules:
- done=true only when the goal is achieved with no meaningful next action.
- if done=false, next_message must be concrete and actionable.
- allow_merge=true only when the message goal is completely finished and it is safe and desired to merge worktree changes now.
- user_prompt is a concise natural-language message intended to be shown to the end user.
- do not include markdown.
"""
MAIN_AGENT_SYSTEM_PROMPT = """You are the main planning agent for a coding worker.
Rewrite user intent into one concrete message instruction for the worker.
Requirements:
- keep the original intent and constraints;
- make it directly actionable for coding execution;
- if details are missing, include explicit assumptions to proceed;
- output plain text only, no markdown fences.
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
LOGGER = logging.getLogger(__name__)


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        force=True,
    )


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
    worktree_session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    LOGGER.debug("Starting codex exec for task length=%s", len(task))
    normalized_resume_session_id = None
    if isinstance(resume_session_id, str) and resume_session_id.strip():
        normalized_resume_session_id = resume_session_id.strip()

    worktree_info = _resolve_active_worktree_session(worktree_session)
    run_repo_path = repo_path
    worktree_initialized = False
    if use_git_worktree and _is_git_repo(repo_path):
        session_changed = _worktree_session_changed(worktree_info, resume_session_id=normalized_resume_session_id)
        if worktree_info is None or session_changed:
            worktree_info = _prepare_codex_worktree(repo_path)
            if normalized_resume_session_id:
                worktree_info["session_id"] = normalized_resume_session_id
            worktree_initialized = True
        run_repo_path = Path(worktree_info["path"])
        LOGGER.debug("Using codex worktree path=%s branch=%s", worktree_info.get("path"), worktree_info.get("branch"))

    with tempfile.NamedTemporaryFile(delete=False) as fh:
        output_file = Path(fh.name)

    cmd = _CODEX_SERVICE.build_exec_command(
        codex_bin=codex_bin,
        output_file=output_file,
        prompt=task,
        model=codex_model,
        full_auto=full_auto,
        skip_git_repo_check=skip_git_repo_check,
        resume_session_id=normalized_resume_session_id,
    )
    LOGGER.debug("Built codex command: %s", cmd)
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
    discovered_session_id = discover_session_id(combined_output)
    session_id = discovered_session_id or normalized_resume_session_id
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
        if session_id:
            worktree_info["session_id"] = session_id
        commit_result = _commit_codex_worktree_changes(
            worktree_path=Path(worktree_info["path"]),
            branch=worktree_info["branch"],
            commit_message=None,
            commit_message_api_key=commit_message_api_key,
            commit_message_base_url=commit_message_base_url,
            commit_message_model=commit_message_model,
        )
        commit_result["initialized"] = worktree_initialized
        result["worktree"] = commit_result
        result["worktree_session"] = worktree_info
    LOGGER.info("Codex exec finished with returncode=%s session_id=%s", returncode, session_id or "missing")
    return result


def _resolve_active_worktree_session(worktree_session: dict[str, Any] | None) -> dict[str, Any] | None:
    if worktree_session is None:
        return None
    path_value = worktree_session.get("path")
    branch = worktree_session.get("branch")
    if not isinstance(path_value, str) or not path_value.strip():
        return None
    if not isinstance(branch, str) or not branch.strip():
        return None
    worktree_path = Path(path_value)
    if not worktree_path.exists() or not worktree_path.is_dir():
        return None
    return worktree_session


def _worktree_session_changed(worktree_session: dict[str, Any] | None, *, resume_session_id: str | None) -> bool:
    if not resume_session_id:
        return False
    if worktree_session is None:
        return False
    existing_session_id = worktree_session.get("session_id")
    if not isinstance(existing_session_id, str) or not existing_session_id.strip():
        return False
    return existing_session_id.strip() != resume_session_id.strip()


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


def _resolve_ref(repo_path: Path, ref: str) -> str | None:
    result = _git_cmd(["rev-parse", ref], cwd=repo_path)
    if result.returncode != 0:
        return None
    resolved = result.stdout.strip()
    return resolved or None


def _list_conflicted_files(repo_path: Path) -> list[str]:
    result = _git_cmd(["diff", "--name-only", "--diff-filter=U"], cwd=repo_path)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _resolve_conflicted_files(repo_path: Path, files: list[str], *, side: str) -> tuple[bool, str]:
    for path in files:
        checkout = _git_cmd(["checkout", f"--{side}", "--", path], cwd=repo_path)
        if checkout.returncode != 0:
            return False, f"git checkout --{side} failed for {path}: {checkout.stderr.strip()}"
        add = _git_cmd(["add", "--", path], cwd=repo_path)
        if add.returncode != 0:
            return False, f"git add failed for {path}: {add.stderr.strip()}"
    return True, ""


def _continue_rebase_with_conflict_resolution(repo_path: Path) -> tuple[bool, list[str], str]:
    resolved_conflicts: list[str] = []
    while True:
        conflict_files = _list_conflicted_files(repo_path)
        if conflict_files:
            ok, err = _resolve_conflicted_files(repo_path, conflict_files, side="theirs")
            if not ok:
                return False, resolved_conflicts, err
            resolved_conflicts.extend(conflict_files)

        continue_result = _git_cmd(["-c", "core.editor=true", "rebase", "--continue"], cwd=repo_path)
        if continue_result.returncode == 0:
            next_conflicts = _list_conflicted_files(repo_path)
            if not next_conflicts:
                return True, resolved_conflicts, ""
            continue
        retry_conflicts = _list_conflicted_files(repo_path)
        if not retry_conflicts:
            return False, resolved_conflicts, continue_result.stderr.strip()


def _prepare_codex_worktree(repo_path: Path) -> dict[str, str]:
    ts = int(time.time() * 1000)
    source_branch = _current_branch(repo_path)
    branch = f"codex-loop-{ts}"
    worktree_root = repo_path / ".sla" / "worktrees"
    worktree_root.mkdir(parents=True, exist_ok=True)
    worktree_path = worktree_root / f"loop-{ts}"

    add_cmd = ["worktree", "add", "-b", branch, str(worktree_path)]
    if source_branch:
        add_cmd.append(source_branch)
    add_result = _git_cmd(add_cmd, cwd=repo_path)
    if add_result.returncode != 0:
        LOGGER.error("Failed to create codex worktree: %s", add_result.stderr.strip())
        raise RuntimeError(f"failed to create codex worktree: {add_result.stderr.strip()}")

    LOGGER.debug("Created codex worktree path=%s branch=%s", worktree_path, branch)
    return {"path": str(worktree_path), "branch": branch}


def _commit_codex_worktree_changes(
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
            "prepared": False,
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
                "prepared": False,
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
                "prepared": False,
                "error": "git commit failed",
                "returncode": commit_result.returncode,
                "stderr": commit_result.stderr,
                "branch": branch,
                "worktree_path": str(worktree_path),
                "commit_message": resolved_message,
                "commit_message_source": source,
            }

    return {
        "prepared": True,
        "committed": bool(status.stdout.strip()),
        "branch": branch,
        "worktree_path": str(worktree_path),
        "commit_message": resolved_message if status.stdout.strip() else None,
        "commit_message_source": source if status.stdout.strip() else None,
    }


def merge_codex_worktree(
    base_repo_path: Path,
    worktree_session: dict[str, Any] | None,
) -> dict[str, Any]:
    if worktree_session is None:
        return {"merged": False, "skipped": True, "reason": "no_active_worktree"}

    worktree_path_value = worktree_session.get("path")
    branch = worktree_session.get("branch")
    if not isinstance(worktree_path_value, str) or not worktree_path_value.strip():
        return {"merged": False, "skipped": True, "reason": "missing_worktree_path"}
    if not isinstance(branch, str) or not branch.strip():
        return {"merged": False, "skipped": True, "reason": "missing_worktree_branch"}

    worktree_path = Path(worktree_path_value)
    main_branch = _current_branch(base_repo_path)
    if not isinstance(main_branch, str) or not main_branch.strip():
        return {
            "merged": False,
            "error": "unable to resolve current main branch",
        }

    main_ref_before = _resolve_ref(base_repo_path, main_branch)
    worktree_ref = _resolve_ref(base_repo_path, branch)
    if not worktree_ref:
        return {
            "merged": False,
            "error": "unable to resolve worktree branch ref",
            "branch": branch,
        }

    rebase_result = _git_cmd(["rebase", "-X", "theirs", branch], cwd=base_repo_path)
    rebase_conflicts: list[str] = []
    if rebase_result.returncode != 0:
        rebase_conflicts = _list_conflicted_files(base_repo_path)
        if not rebase_conflicts:
            _git_cmd(["rebase", "--abort"], cwd=base_repo_path)
            return {
                "merged": False,
                "error": "git rebase failed",
                "returncode": rebase_result.returncode,
                "stderr": rebase_result.stderr,
                "branch": branch,
                "main_branch": main_branch,
            }
        initial_ok, initial_err = _resolve_conflicted_files(base_repo_path, rebase_conflicts, side="theirs")
        if not initial_ok:
            _git_cmd(["rebase", "--abort"], cwd=base_repo_path)
            return {
                "merged": False,
                "error": "git rebase conflict resolution failed",
                "stderr": initial_err,
                "branch": branch,
                "main_branch": main_branch,
                "rebase_conflicts": sorted(set(rebase_conflicts)),
            }
        rebase_ok, resolved_rebase_conflicts, rebase_err = _continue_rebase_with_conflict_resolution(base_repo_path)
        rebase_conflicts = sorted(set(rebase_conflicts + resolved_rebase_conflicts))
        if not rebase_ok:
            _git_cmd(["rebase", "--abort"], cwd=base_repo_path)
            return {
                "merged": False,
                "error": "git rebase conflict resolution failed",
                "stderr": rebase_err,
                "branch": branch,
                "main_branch": main_branch,
                "rebase_conflicts": rebase_conflicts,
            }

    merge_result = _git_cmd(["merge", "--no-ff", "--no-edit", "-X", "ours", branch], cwd=base_repo_path)
    merge_conflicts: list[str] = []
    if merge_result.returncode != 0:
        merge_conflicts = _list_conflicted_files(base_repo_path)
        if not merge_conflicts:
            return {
                "merged": False,
                "error": "git merge failed",
                "returncode": merge_result.returncode,
                "stderr": merge_result.stderr,
                "branch": branch,
                "main_branch": main_branch,
                "main_ref_before": main_ref_before,
                "worktree_ref": worktree_ref,
                "rebase_conflicts": rebase_conflicts,
            }

        ok, err = _resolve_conflicted_files(base_repo_path, merge_conflicts, side="ours")
        if not ok:
            return {
                "merged": False,
                "error": "git merge conflict resolution failed",
                "stderr": err,
                "branch": branch,
                "main_branch": main_branch,
                "rebase_conflicts": rebase_conflicts,
                "merge_conflicts": merge_conflicts,
            }

        merge_commit = _git_cmd(["commit", "--no-edit"], cwd=base_repo_path)
        if merge_commit.returncode != 0:
            return {
                "merged": False,
                "error": "git merge commit failed",
                "returncode": merge_commit.returncode,
                "stderr": merge_commit.stderr,
                "branch": branch,
                "main_branch": main_branch,
                "rebase_conflicts": rebase_conflicts,
                "merge_conflicts": merge_conflicts,
            }

    main_ref_after = _resolve_ref(base_repo_path, main_branch)

    remove_result = _git_cmd(["worktree", "remove", str(worktree_path), "--force"], cwd=base_repo_path)
    if remove_result.returncode != 0:
        return {
            "merged": False,
            "error": "git worktree remove failed",
            "returncode": remove_result.returncode,
            "stderr": remove_result.stderr,
            "worktree_path": str(worktree_path),
            "branch": branch,
            "main_branch": main_branch,
            "main_ref_before": main_ref_before,
            "main_ref_after": main_ref_after,
            "worktree_ref": worktree_ref,
            "rebase_conflicts": rebase_conflicts,
            "merge_conflicts": merge_conflicts,
        }

    return {
        "merged": True,
        "merged_branch": branch,
        "main_branch": main_branch,
        "main_ref_before": main_ref_before,
        "main_ref_after": main_ref_after,
        "worktree_ref": worktree_ref,
        "rebase_conflicts": rebase_conflicts,
        "merge_conflicts": merge_conflicts,
        "removed_worktree_path": str(worktree_path),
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
        chat_result = chat_with_json_extraction(
            client=client,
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
        LOGGER.exception("Commit message generation failed")
        return None

    resp = chat_result.get("response")
    raw_content = (resp.choices[0].message.content or "").strip() if resp is not None else ""
    content = ""
    if isinstance(chat_result, dict):
        text_value = chat_result.get("text")
        if isinstance(text_value, str) and text_value.strip():
            content = text_value.strip()
        elif "data" in chat_result:
            data_value = chat_result.get("data")
            if isinstance(data_value, (dict, list)):
                content = json.dumps(data_value, ensure_ascii=False)
            elif data_value is not None:
                content = str(data_value).strip()
    if not content:
        content = raw_content
    return _normalize_commit_message(content)


def _normalize_commit_message(raw: str) -> str | None:
    cleaned = re.sub(r"(?is)<think>.*?</think>", "\n", raw)
    blocked_exact = {"<think>", "think", "<analysis>", "analysis"}
    conventional_re = re.compile(
        r"(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([^)]+\))?!?:\s+\S.+",
        flags=re.IGNORECASE,
    )
    for line in cleaned.splitlines():
        msg = line.strip().strip("`").strip('"').strip("'")
        if not msg:
            continue
        msg = re.sub(r"^[-*]\s+", "", msg)
        lowered = msg.lower()
        for prefix in ("commit message:", "commit:", "subject:"):
            if lowered.startswith(prefix):
                msg = msg[len(prefix) :].strip()
                lowered = msg.lower()
                break
        if not msg:
            continue
        if lowered in blocked_exact:
            continue
        if lowered.startswith(("thinking", "analysis", "reasoning", "<think", "</think>")):
            continue
        conventional_match = conventional_re.search(msg)
        if conventional_match:
            msg = conventional_match.group(0).strip()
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


def _resolve_session_id_from_rounds(rounds: list[dict[str, Any]]) -> str | None:
    return Session.session_id_from_rounds(rounds)


def resolve_conversation_log_path(
    path_text: str,
    rounds: list[dict[str, Any]],
    session: dict[str, Any] | None = None,
) -> Path:
    resolved_session = Session.try_from_dict(session) if isinstance(session, dict) else None
    if resolved_session is None:
        fallback_session = Session.from_rounds(rounds)
        if fallback_session is not None:
            resolved_session = fallback_session

    session_id = resolved_session.session_id if resolved_session else None
    timestamp = resolved_session.init_time if resolved_session else datetime.now(timezone.utc).strftime("%Y-%m-%d-%H-%M")
    path = Path(path_text)
    requires_session_id = "{session_id}" in path_text or not path.suffix or path.name == "conversation.json"

    if requires_session_id and not session_id:
        raise ValueError("Session id is required to resolve conversation log path")

    filename = resolved_session.resolve_log_filename(suffix=".json") if resolved_session else f"{timestamp}-{session_id}.json"

    if "{session_id}" in path_text or "{timestamp}" in path_text or "{init_time}" in path_text:
        return Path(
            path_text.replace("{session_id}", session_id or "")
            .replace("{timestamp}", timestamp)
            .replace("{init_time}", timestamp)
        ).resolve()

    if not path.suffix:
        return (path / filename).resolve()

    if path.name == "conversation.json":
        return path.with_name(filename).resolve()

    return path.resolve()


def read_latest_session_ref_from_conversation_log(path: Path) -> dict[str, str] | None:
    resolved = Session.load_from_conversation_log(path)
    if resolved is None:
        return None
    return resolved.to_dict()


def read_latest_session_id_from_conversation_log(path: Path) -> str | None:
    return Session.load_session_id_from_conversation_log(path)


def resolve_session_data_path(*, storage_dir: Path, session_id: str, init_time: str, suffix: str = ".dat") -> Path:
    return Session.create(session_id=session_id, init_time=init_time).resolve_path(storage_dir=storage_dir, suffix=suffix)


def resolve_resume_session_data_path(
    resume_value: str | None,
    *,
    storage_dir: Path,
    suffix: str = ".dat",
) -> Path | None:
    if resume_value is None:
        return None

    value = resume_value.strip()
    if not value:
        return None

    candidate = Path(value).expanduser()
    if not candidate.exists() or not candidate.is_file():
        return None

    resolved_session = Session.load_from_conversation_log(candidate)
    if resolved_session is None:
        return None

    resolved = resolved_session.resolve_path(storage_dir=storage_dir, suffix=suffix)
    if not resolved.exists() or not resolved.is_file():
        return None
    return resolved


def resolve_resume_session_id(resume_value: str | None) -> str | None:
    if resume_value is None:
        return None
    value = resume_value.strip()
    if not value:
        return None

    candidate = Path(value).expanduser()
    if candidate.exists() and candidate.is_file():
        resolved = read_latest_session_id_from_conversation_log(candidate)
        LOGGER.debug("Resolved resume session id from %s: %s", candidate, resolved or "missing")
        if resolved:
            return resolved
        return None

    return value


def judge_next_step(
    client: OpenAI,
    judge_model: str,
    goal: str,
    last_task: str,
    codex_result: dict[str, Any],
    session_manager: SessionManager | None = None,
    session_limit: int = 8,
) -> dict[str, Any]:
    user_payload = {
        "goal": goal,
        "last_task": last_task,
        "codex_returncode": codex_result["returncode"],
        "codex_final_message": codex_result["final_message"],
        "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
    }
    user_content = json.dumps(user_payload, ensure_ascii=False)
    messages = [{"role": "system", "content": JUDGE_SYSTEM_PROMPT}]
    if session_manager is not None:
        messages.extend(session_manager.get_recent(session_limit))
    messages.append({"role": "user", "content": user_content})
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=judge_model,
            response_format={"type": "json_object"},
            messages=messages,
        )
        resp = chat_result.get("response")
        raw_content = (resp.choices[0].message.content or "").strip() if resp is not None else ""
        content = ""
        if isinstance(chat_result, dict):
            text_value = chat_result.get("text")
            if isinstance(text_value, str) and text_value.strip():
                content = text_value.strip()
            elif "data" in chat_result:
                data_value = chat_result.get("data")
                if isinstance(data_value, (dict, list)):
                    content = json.dumps(data_value, ensure_ascii=False)
                elif data_value is not None:
                    content = str(data_value).strip()
        if not content:
            content = raw_content
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("Judge request failed")
        print(f"[Judge] request failed: {type(exc).__name__}: {exc}")
        return {
            "done": False,
            "next_task": "Continue from previous result, fix any blocking errors, and report concrete progress.",
            "reason": f"judge_request_failed: {exc}",
            "allow_merge": False,
            "user_prompt": "Judge request failed. Continue with concrete progress and report blockers.",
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
    if not isinstance(data.get("allow_merge"), bool):
        data["allow_merge"] = False
    if not isinstance(data.get("user_prompt"), str) or not data["user_prompt"].strip():
        if data["done"]:
            data["user_prompt"] = "Task appears complete with no further meaningful action."
        else:
            data["user_prompt"] = f"Continue with next step: {data['next_task']}"
    if session_manager is not None:
        session_manager.add_messages(
            [
                {"role": "user", "content": user_content},
                {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
            ]
        )
    return data


def main_agent_prepare_task(
    client: OpenAI,
    manager_model: str,
    user_task: str,
    goal: str,
    session_manager: SessionManager | None = None,
    session_limit: int = 8,
) -> str:
    payload = {
        "goal": goal,
        "user_task": user_task,
    }
    user_content = json.dumps(payload, ensure_ascii=False)
    messages = [{"role": "system", "content": MAIN_AGENT_SYSTEM_PROMPT}]
    if session_manager is not None:
        messages.extend(session_manager.get_recent(session_limit))
    messages.append({"role": "user", "content": user_content})
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=manager_model,
            messages=messages,
            temperature=0,
        )
        resp = chat_result.get("response")
        raw_content = (resp.choices[0].message.content or "").strip() if resp is not None else ""
        rewritten = ""
        if isinstance(chat_result, dict):
            text_value = chat_result.get("text")
            if isinstance(text_value, str) and text_value.strip():
                rewritten = text_value.strip()
            elif "data" in chat_result:
                data_value = chat_result.get("data")
                if isinstance(data_value, (dict, list)):
                    rewritten = json.dumps(data_value, ensure_ascii=False)
                elif data_value is not None:
                    rewritten = str(data_value).strip()
        if not rewritten:
            rewritten = raw_content
        result = rewritten or user_task
        if session_manager is not None:
            session_manager.add_messages(
                [
                    {"role": "user", "content": user_content},
                    {"role": "assistant", "content": result},
                ]
            )
        return result
    except Exception:
        LOGGER.exception("Main agent task rewrite failed, fallback to user task")
        return user_task


def write_conversation_log(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def serve_conversation_ui(path: Path, host: str, port: int, ui_dist_dir: Path | None = None) -> None:
    dist_dir = resolve_ui_dist_dir(ui_dist_dir)
    handler_cls = create_conversation_handler(path=path, ui_dist_dir=dist_dir)
    tui_renderer = TuiConversationRenderer()
    with ThreadingHTTPServer((host, port), handler_cls) as server:
        print(f"\nConversation UI: http://{host}:{port}")
        print(f"Frontend dist dir: {dist_dir}")
        print("Type 'q' to stop viewer.")
        print("Viewer commands: q, quit, exit, tui")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            while True:
                raw = prompt_input("viewer> ", profile="viewer").strip().lower()
                if raw in {"q", "quit", "exit"}:
                    break
                if raw == "tui":
                    try:
                        payload = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        print("Failed to load conversation log.")
                        continue
                    presentation_data = payload.get("presentation")
                    session_payload = payload.get("session") if isinstance(payload.get("session"), dict) else {}
                    if isinstance(presentation_data, dict):
                        view = build_conversation_view(
                            created_at=str(presentation_data.get("created_at") or payload.get("created_at") or ""),
                            repo_path=str(presentation_data.get("repo_path") or payload.get("repo_path") or ""),
                            goal=str(presentation_data.get("goal") or payload.get("goal") or ""),
                            status=str(presentation_data.get("status") or payload.get("status") or ""),
                            codex_session_id=str(
                                presentation_data.get("codex_session_id")
                                or payload.get("codex_session_id")
                                or session_payload.get("session_id")
                                or session_payload.get("id")
                                or ""
                            )
                            or None,
                            sla_session_id=str(
                                presentation_data.get("sla_session_id")
                                or payload.get("sla_session_id")
                                or ""
                            )
                            or None,
                            max_rounds=int(presentation_data.get("max_rounds") or payload.get("max_rounds") or 0),
                            codex_token_usage_total=payload.get("codex_token_usage_total") or {},
                            rounds=payload.get("rounds") or [],
                        )
                    else:
                        view = build_conversation_view(
                            created_at=str(payload.get("created_at") or ""),
                            repo_path=str(payload.get("repo_path") or ""),
                            goal=str(payload.get("goal") or ""),
                            status=str(payload.get("status") or ""),
                            codex_session_id=str(
                                payload.get("codex_session_id")
                                or session_payload.get("session_id")
                                or session_payload.get("id")
                                or ""
                            )
                            or None,
                            sla_session_id=str(payload.get("sla_session_id") or "") or None,
                            max_rounds=int(payload.get("max_rounds") or 0),
                            codex_token_usage_total=payload.get("codex_token_usage_total") or {},
                            rounds=payload.get("rounds") or [],
                        )
                    print(tui_renderer.render(view))
                    continue
                if raw in {"", "help"}:
                    print("Viewer commands: q, quit, exit, tui")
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
            raw = prompt_input("manager> ", profile="manager")
        except (EOFError, KeyboardInterrupt):
            return None
        user_input = raw.strip()
        if not user_input:
            print("Empty task. Enter a new task, or type 'exit' to stop.")
            continue
        if user_input.lower() in {"exit", "quit"}:
            return None
        return user_input


def build_round_messages(message: str, codex_result: dict[str, Any], decision: dict[str, Any]) -> list[dict[str, Any]]:
    codex_content = codex_result.get("final_message") or "\n".join(str(codex_result.get("stderr", "")).splitlines()[-20:])
    messages = [
        {"role": "user", "content": message},
        {"role": "main agent", "content": codex_content or "[empty]"},
        {"role": "main agent", "content": json.dumps(decision, ensure_ascii=False)},
    ]
    judge_user_prompt = ""
    for field in ("user_prompt", "prompt"):
        value = decision.get(field)
        if isinstance(value, str) and value.strip():
            judge_user_prompt = value.strip()
            break
    if judge_user_prompt:
        messages.append({"role": "judge", "content": judge_user_prompt})
    return messages


def _resolve_commit_message_model(manager_model: str | None, manager_models: list[str] | None) -> str:
    if isinstance(manager_model, str) and manager_model.strip():
        return manager_model.strip()
    for model in manager_models or []:
        if isinstance(model, str) and model.strip():
            return model.strip()
    return "gpt-5.4-mini"


def _build_run_parser(name: str, *, with_resume_option: bool) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logs (DEBUG). Default only shows WARNING/ERROR logs.",
    )
    parser.add_argument("--config", default=".sla/config.json", help="JSON/JSON5 config path.")
    parser.add_argument("--task", default=None, help="Initial task. If omitted, read from stdin prompt.")
    parser.add_argument("--repo-path", default=None, help="Path where codex exec runs.")
    parser.add_argument("--codex-bin", default=None, help="Codex binary.")
    parser.add_argument("--codex-model", default=None, help="Optional codex model.")
    parser.add_argument("--judge-model", default=None, help="Judge model.")
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=20,
        help="Max Codex conversation rounds per run session (count resets when a session stops).",
    )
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
            help="Resume codex session from session id, or from the latest session id in a conversation JSON log path.",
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
    init_parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logs (DEBUG). Default only shows WARNING/ERROR logs.",
    )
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
        help="Session id, or path to a conversation JSON log that includes session.id (or legacy rounds[].session_id).",
    )
    subparsers.add_parser("help", help="Show CLI help information.")
    return parser


def _parse_args_with_parser(parser: argparse.ArgumentParser, argv: list[str] | None = None) -> argparse.Namespace:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    known = {"init", "run", "resume", "help", "-h", "--help"}
    if raw_args and raw_args[0] not in known:
        raw_args = ["run", *raw_args]
    if not raw_args:
        raw_args = ["help"]
    return parser.parse_args(raw_args)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = _build_parser()
    return _parse_args_with_parser(parser, argv)


def _run_init(args: argparse.Namespace) -> int:
    return run_init_command(
        output=args.output,
        agents_output=args.agents_output,
        force=args.force,
    )


def _run_loop(args: argparse.Namespace) -> int:
    web_renderer = WebConversationRenderer()
    deps = RunLoopDeps(
        load_supervisor_config=load_supervisor_config,
        openai_client_factory=OpenAI,
        resolve_commit_message_model=_resolve_commit_message_model,
        resolve_resume_session_id=resolve_resume_session_id,
        prompt_task=prompt_task,
        run_codex_exec=run_codex_exec,
        merge_codex_worktree=merge_codex_worktree,
        freeze_activity_summary=_freeze_activity_summary,
        new_activity_summary=_new_activity_summary,
        format_activity_summary=_format_activity_summary,
        format_token_usage=format_token_usage,
        main_agent_system_prompt=MAIN_AGENT_SYSTEM_PROMPT,
        judge_next_step=judge_next_step,
        build_round_messages=build_round_messages,
        prompt_next_task_after_done=prompt_next_task_after_done,
        summarize_token_usage=summarize_token_usage,
        build_conversation_view=build_conversation_view,
        render_web_conversation=web_renderer.render,
        resolve_conversation_log_path=resolve_conversation_log_path,
        write_conversation_log=write_conversation_log,
        serve_conversation_ui=serve_conversation_ui,
        append_prompt_history=append_prompt_history,
        set_prompt_statusline=set_prompt_statusline,
        clear_prompt_statusline=clear_prompt_statusline,
        task_cancelled_history_entry=TASK_CANCELLED_HISTORY_ENTRY,
    )
    return run_loop_command(args, deps)


def main() -> int:
    parser = _build_parser()
    args = _parse_args_with_parser(parser)
    _configure_logging(bool(getattr(args, "verbose", False)))
    LOGGER.debug("CLI command selected: %s", getattr(args, "command", None))
    if args.command == "help":
        parser.print_help()
        return 0
    if args.command == "init":
        return _run_init(args)
    if args.command == "resume":
        return run_resume_command(args, _run_loop)
    return _run_loop(args)


def sla() -> int:
    return main()


if __name__ == "__main__":
    raise SystemExit(main())
