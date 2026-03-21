from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread
from typing import Optional, TextIO

from openai import OpenAI

from .services import CodexService, GitService


UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}\b"
)
TOKEN_USAGE_ALIASES = {
    "input_tokens": ("input_tokens", "prompt_tokens", "inputTokenCount"),
    "output_tokens": ("output_tokens", "completion_tokens", "outputTokenCount"),
    "total_tokens": ("total_tokens", "totalTokenCount"),
}


@dataclass
class WorkerRunResult:
    worker_id: int
    prompt: str
    returncode: int
    command: list[str]
    stdout: str
    stderr: str
    final_message: str
    session_id: Optional[str]
    session_id_missing: bool
    token_usage: Optional[dict[str, int]]


class CodexWorker:
    def __init__(
        self,
        worker_id: int,
        repo_path: Path,
        codex_bin: str = "codex",
        model: Optional[str] = None,
        full_auto: bool = True,
        skip_git_repo_check: bool = True,
        proxy_env: Optional[dict[str, str]] = None,
        clear_proxy_env: bool = False,
        use_git_worktree: bool = True,
        commit_message_api_key: Optional[str] = None,
        commit_message_base_url: Optional[str] = None,
        commit_message_model: Optional[str] = None,
    ) -> None:
        self.worker_id = worker_id
        self.base_repo_path = Path(repo_path).resolve()
        self.repo_path = self.base_repo_path
        self.codex_bin = codex_bin
        self.model = model
        self.full_auto = full_auto
        self.skip_git_repo_check = skip_git_repo_check
        self.proxy_env = proxy_env or {}
        self.clear_proxy_env = clear_proxy_env
        self.use_git_worktree = use_git_worktree
        self.commit_message_api_key = commit_message_api_key
        self.commit_message_base_url = commit_message_base_url
        self.commit_message_model = commit_message_model or "gpt-5.4-mini"
        self.session_id: Optional[str] = None
        self.spawned: bool = False
        self.worktree_path: Optional[Path] = None
        self.worktree_branch: Optional[str] = None
        self.source_branch: Optional[str] = None
        self._lock = Lock()
        self._git_service = GitService(subprocess_module=subprocess)
        self._codex_service = CodexService(subprocess_module=subprocess)

    def run(self, prompt: str, timeout_seconds: int = 300) -> WorkerRunResult:
        with self._lock:
            self._ensure_worktree_ready()
            with tempfile.NamedTemporaryFile(delete=False) as fh:
                output_file = Path(fh.name)

            cmd = self._codex_service.build_exec_command(
                codex_bin=self.codex_bin,
                output_file=output_file,
                prompt=prompt,
                model=self.model,
                full_auto=self.full_auto,
                skip_git_repo_check=self.skip_git_repo_check,
                resume_session_id=self.session_id,
            )
            self.spawned = True

            try:
                env = self._build_subprocess_env()
                returncode, stdout, stderr = self._run_codex_process(
                    cmd,
                    cwd=self.repo_path,
                    timeout=timeout_seconds,
                    env=env,
                )
            finally:
                final_message = ""
                if output_file.exists():
                    final_message = output_file.read_text(encoding="utf-8").strip()
                    output_file.unlink(missing_ok=True)

            combined = "\n".join([stdout, stderr, final_message])
            discovered = self._discover_session_id(combined)
            if discovered:
                self.session_id = discovered
            token_usage = self._discover_token_usage(combined)
            stderr = self._sanitize_codex_stderr(stderr=stderr, returncode=returncode, final_message=final_message)

            return WorkerRunResult(
                worker_id=self.worker_id,
                prompt=prompt,
                returncode=returncode,
                command=cmd,
                stdout=stdout,
                stderr=stderr,
                final_message=final_message,
                session_id=self.session_id,
                session_id_missing=self.session_id is None,
                token_usage=token_usage,
            )

    def _run_codex_process(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        timeout: int,
        env: dict[str, str],
    ) -> tuple[int, str, str]:
        return self._codex_service.run_exec_streaming(
            cmd=cmd,
            cwd=cwd,
            timeout=timeout,
            env=env,
            on_stdout_line=self._emit_stream_stdout,
            on_stderr_line=self._emit_stream_stderr,
        )

    def _emit_stream_stdout(self, line: str) -> None:
        self._emit_stream_line(line=line, stream=sys.stdout, stream_name="stdout")

    def _emit_stream_stderr(self, line: str) -> None:
        self._emit_stream_line(line=line, stream=sys.stderr, stream_name="stderr")

    def _emit_stream_line(self, *, line: str, stream: TextIO, stream_name: str) -> None:
        message = self._codex_service.format_stream_event_line(line, stream_name=stream_name)
        if not message:
            return
        prefix = f"[worker {self.worker_id}] "
        stream.write(prefix + message + "\n")
        stream.flush()

    def _build_subprocess_env(self) -> dict[str, str]:
        return self._codex_service.build_subprocess_env(
            proxy_env=self.proxy_env,
            clear_proxy_env=self.clear_proxy_env,
        )

    def finalize_changes(self, commit_message: Optional[str] = None) -> dict[str, object]:
        with self._lock:
            if not self.worktree_path or not self.worktree_branch:
                return {
                    "worker_id": self.worker_id,
                    "finalized": False,
                    "error": "worker has no managed worktree",
                }

            status = self._git_cmd(["status", "--porcelain"], cwd=self.worktree_path)
            if status.returncode != 0:
                return {
                    "worker_id": self.worker_id,
                    "finalized": False,
                    "error": "git status failed in worktree",
                    "returncode": status.returncode,
                    "stderr": status.stderr,
                }
            if not status.stdout.strip():
                return {
                    "worker_id": self.worker_id,
                    "finalized": False,
                    "error": "no changes to commit",
                    "worktree_path": str(self.worktree_path),
                    "branch": self.worktree_branch,
                }

            add_result = self._git_cmd(["add", "-A"], cwd=self.worktree_path)
            if add_result.returncode != 0:
                return {
                    "worker_id": self.worker_id,
                    "finalized": False,
                    "error": "git add failed",
                    "returncode": add_result.returncode,
                    "stderr": add_result.stderr,
                }

            msg, commit_message_source = self._resolve_commit_message(commit_message=commit_message)
            commit_result = self._git_cmd(["commit", "-m", msg], cwd=self.worktree_path)
            if commit_result.returncode != 0:
                return {
                    "worker_id": self.worker_id,
                    "finalized": False,
                    "error": "git commit failed",
                    "returncode": commit_result.returncode,
                    "stderr": commit_result.stderr,
                    "commit_message": msg,
                    "commit_message_source": commit_message_source,
                }

            merge_result = self._git_cmd(["merge", "--no-ff", "--no-edit", self.worktree_branch], cwd=self.base_repo_path)
            if merge_result.returncode != 0:
                return {
                    "worker_id": self.worker_id,
                    "finalized": False,
                    "error": "git merge failed",
                    "returncode": merge_result.returncode,
                    "stderr": merge_result.stderr,
                    "branch": self.worktree_branch,
                }

            remove_result = self._git_cmd(["worktree", "remove", str(self.worktree_path), "--force"], cwd=self.base_repo_path)
            if remove_result.returncode != 0:
                return {
                    "worker_id": self.worker_id,
                    "finalized": False,
                    "error": "git worktree remove failed",
                    "returncode": remove_result.returncode,
                    "stderr": remove_result.stderr,
                    "worktree_path": str(self.worktree_path),
                }

            merged_branch = self.worktree_branch
            merged_worktree = self.worktree_path
            self.worktree_path = None
            self.worktree_branch = None
            self.source_branch = None
            self.repo_path = self.base_repo_path
            self.session_id = None
            self.spawned = False

            return {
                "worker_id": self.worker_id,
                "finalized": True,
                "merged_branch": merged_branch,
                "removed_worktree_path": str(merged_worktree),
                "repo_path": str(self.base_repo_path),
                "commit_message": msg,
                "commit_message_source": commit_message_source,
            }

    def _resolve_commit_message(self, commit_message: Optional[str]) -> tuple[str, str]:
        if commit_message and commit_message.strip():
            return commit_message.strip(), "user"

        generated = self._generate_commit_message_from_staged_diff()
        if generated:
            return generated, "llm"

        return f"worker-{self.worker_id}: apply codex changes", "fallback"

    def _generate_commit_message_from_staged_diff(self) -> Optional[str]:
        if not self.worktree_path:
            return None
        if not self.commit_message_api_key:
            return None

        files_result = self._git_cmd(["diff", "--cached", "--name-status"], cwd=self.worktree_path)
        if files_result.returncode != 0:
            return None
        files = files_result.stdout.strip()
        if not files:
            return None

        diff_result = self._git_cmd(["diff", "--cached", "--unified=0", "--no-color"], cwd=self.worktree_path)
        if diff_result.returncode != 0:
            return None
        diff_text = diff_result.stdout.strip()
        if not diff_text:
            return None

        max_diff_chars = 12000
        truncated = diff_text[:max_diff_chars]
        if len(diff_text) > max_diff_chars:
            truncated += "\n...[truncated]"

        client = OpenAI(api_key=self.commit_message_api_key, base_url=self.commit_message_base_url)
        try:
            resp = client.chat.completions.create(
                model=self.commit_message_model,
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
        except Exception:  # noqa: BLE001 - best effort generation, fallback handled by caller
            return None

        content = (resp.choices[0].message.content or "").strip()
        return self._normalize_commit_message(content)

    @staticmethod
    def _normalize_commit_message(raw: str) -> Optional[str]:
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

    @staticmethod
    def _as_text(value: str | bytes | None) -> str:
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value or ""

    @staticmethod
    def _sanitize_codex_stderr(*, stderr: str, returncode: int, final_message: str) -> str:
        return CodexService.sanitize_stderr(stderr=stderr, returncode=returncode, final_message=final_message)

    def _discover_session_id(self, output: str) -> Optional[str]:
        return self._codex_service.discover_session_id(output, require_uuid=True)

    @staticmethod
    def _int_like(value: object) -> Optional[int]:
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned.isdigit():
                return int(cleaned)
        return None

    @classmethod
    def _usage_from_payload(cls, payload: dict[str, object]) -> Optional[dict[str, int]]:
        usage: dict[str, int] = {}
        for normalized_key, aliases in TOKEN_USAGE_ALIASES.items():
            for alias in aliases:
                parsed = cls._int_like(payload.get(alias))
                if parsed is not None:
                    usage[normalized_key] = parsed
                    break

        if "total_tokens" not in usage and ("input_tokens" in usage or "output_tokens" in usage):
            usage["total_tokens"] = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
        return usage or None

    @classmethod
    def _walk_json(cls, obj: object, max_depth: int = 5, depth: int = 0):
        if depth > max_depth:
            return
        if isinstance(obj, dict):
            yield obj
            for value in obj.values():
                yield from cls._walk_json(value, max_depth=max_depth, depth=depth + 1)
        elif isinstance(obj, list):
            for item in obj:
                yield from cls._walk_json(item, max_depth=max_depth, depth=depth + 1)

    @classmethod
    def _discover_token_usage(cls, output: str) -> Optional[dict[str, int]]:
        del cls
        return CodexService.discover_token_usage(output)

    def _ensure_worktree_ready(self) -> None:
        if self.worktree_path is not None:
            return
        if not self.use_git_worktree:
            return
        if not self._is_git_repo():
            return

        source_branch = self._current_branch()
        ts = int(time.time() * 1000)
        branch = f"codex-worker-{self.worker_id}-{ts}"
        worktree_root = self.base_repo_path / ".codex_supervisor_worktrees"
        worktree_root.mkdir(parents=True, exist_ok=True)
        worktree_path = worktree_root / f"worker-{self.worker_id}-{ts}"

        add_cmd = ["worktree", "add", "-b", branch, str(worktree_path)]
        if source_branch:
            add_cmd.append(source_branch)
        add_result = self._git_cmd(add_cmd, cwd=self.base_repo_path)
        if add_result.returncode != 0:
            raise RuntimeError(
                f"failed to create git worktree for worker {self.worker_id}: {add_result.stderr.strip()}"
            )

        self.worktree_path = worktree_path
        self.worktree_branch = branch
        self.source_branch = source_branch
        self.repo_path = worktree_path

    def _is_git_repo(self) -> bool:
        result = self._git_cmd(["rev-parse", "--is-inside-work-tree"], cwd=self.base_repo_path)
        return result.returncode == 0 and result.stdout.strip() == "true"

    def _current_branch(self) -> Optional[str]:
        result = self._git_cmd(["rev-parse", "--abbrev-ref", "HEAD"], cwd=self.base_repo_path)
        if result.returncode != 0:
            return None
        branch = result.stdout.strip()
        if not branch or branch == "HEAD":
            return None
        return branch

    def _git_cmd(self, args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        return self._git_service.run(args=args, cwd=cwd)


class CodexWorkerPool:
    def __init__(
        self,
        workers: int,
        repo_path: str | Path,
        codex_bin: str = "codex",
        model: Optional[str] = None,
        full_auto: bool = True,
        skip_git_repo_check: bool = True,
        proxy_env: Optional[dict[str, str]] = None,
        clear_proxy_env: bool = False,
        use_git_worktree: bool = True,
        commit_message_api_key: Optional[str] = None,
        commit_message_base_url: Optional[str] = None,
        commit_message_model: Optional[str] = None,
    ) -> None:
        if workers <= 0:
            raise ValueError("workers must be > 0")
        self.repo_path = Path(repo_path).resolve()
        self._workers = [
            CodexWorker(
                worker_id=i + 1,
                repo_path=self.repo_path,
                codex_bin=codex_bin,
                model=model,
                full_auto=full_auto,
                skip_git_repo_check=skip_git_repo_check,
                proxy_env=proxy_env,
                clear_proxy_env=clear_proxy_env,
                use_git_worktree=use_git_worktree,
                commit_message_api_key=commit_message_api_key,
                commit_message_base_url=commit_message_base_url,
                commit_message_model=commit_message_model,
            )
            for i in range(workers)
        ]
        self._cursor = 0
        self._pool_lock = Lock()

    def warmup(self, prompt_template: str, timeout_seconds: int = 300) -> list[WorkerRunResult]:
        results: list[WorkerRunResult] = []
        for worker in self._workers:
            prompt = prompt_template.format(worker_id=worker.worker_id)
            results.append(worker.run(prompt=prompt, timeout_seconds=timeout_seconds))
        return results

    def dispatch(
        self,
        task: str,
        worker_id: Optional[int] = None,
        timeout_seconds: int = 300,
    ) -> WorkerRunResult:
        if worker_id is not None:
            if worker_id < 1 or worker_id > len(self._workers):
                raise ValueError(f"worker_id must be in [1, {len(self._workers)}]")
            worker = self._workers[worker_id - 1]
            return worker.run(prompt=task, timeout_seconds=timeout_seconds)

        with self._pool_lock:
            worker = self._workers[self._cursor]
            self._cursor = (self._cursor + 1) % len(self._workers)
        return worker.run(prompt=task, timeout_seconds=timeout_seconds)

    def broadcast(self, task: str, timeout_seconds: int = 300) -> list[WorkerRunResult]:
        return [w.run(prompt=task, timeout_seconds=timeout_seconds) for w in self._workers]

    def status(self) -> list[dict]:
        return [
            {
                "worker_id": w.worker_id,
                "spawned": w.spawned,
                "session_id": w.session_id,
                "repo_path": str(w.repo_path),
                "base_repo_path": str(w.base_repo_path),
                "worktree_path": str(w.worktree_path) if w.worktree_path else None,
                "worktree_branch": w.worktree_branch,
            }
            for w in self._workers
        ]

    def finalize_worker(self, worker_id: int, commit_message: Optional[str] = None) -> dict[str, object]:
        if worker_id < 1 or worker_id > len(self._workers):
            raise ValueError(f"worker_id must be in [1, {len(self._workers)}]")
        worker = self._workers[worker_id - 1]
        return worker.finalize_changes(commit_message=commit_message)
