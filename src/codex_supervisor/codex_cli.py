from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread
from typing import Optional, TextIO

from openai import OpenAI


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

    def run(self, prompt: str, timeout_seconds: int = 300) -> WorkerRunResult:
        with self._lock:
            self._ensure_worktree_ready()
            with tempfile.NamedTemporaryFile(delete=False) as fh:
                output_file = Path(fh.name)

            cmd: list[str] = [self.codex_bin, "exec", "--json", "-o", str(output_file)]
            if self.model:
                cmd += ["-m", self.model]
            if self.full_auto:
                cmd.append("--full-auto")
            if self.skip_git_repo_check:
                cmd.append("--skip-git-repo-check")

            if self.session_id:
                cmd += ["resume", self.session_id, prompt]
            else:
                cmd.append(prompt)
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

    @staticmethod
    def _run_codex_process(
        cmd: list[str],
        *,
        cwd: Path,
        timeout: int,
        env: dict[str, str],
    ) -> tuple[int, str, str]:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        stdout_chunks: list[str] = []
        stderr_chunks: list[str] = []

        def _drain(stream: Optional[TextIO], chunks: list[str]) -> None:
            if stream is None:
                return
            while True:
                line = stream.readline()
                if line == "":
                    break
                chunks.append(line)

        out_thread = Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
        err_thread = Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
        out_thread.start()
        err_thread.start()

        returncode: int
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            returncode = 124
            stderr_chunks.append(f"\nTimed out after {timeout}s")
        finally:
            out_thread.join(timeout=1)
            err_thread.join(timeout=1)
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()
        return returncode, "".join(stdout_chunks), "".join(stderr_chunks)

    def _build_subprocess_env(self) -> dict[str, str]:
        env = dict(os.environ)
        if self.clear_proxy_env:
            for key in (
                "http_proxy",
                "https_proxy",
                "all_proxy",
                "no_proxy",
                "HTTP_PROXY",
                "HTTPS_PROXY",
                "ALL_PROXY",
                "NO_PROXY",
            ):
                env.pop(key, None)
        env.update(self.proxy_env)
        return env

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
        for line in raw.splitlines():
            msg = line.strip().strip("`").strip('"').strip("'")
            if not msg:
                continue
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
        if not stderr:
            return ""
        lowered = stderr.lower()
        has_transport_marker = "unexpectedcontenttype" in lowered or "channel closed" in lowered
        if has_transport_marker and returncode == 0 and final_message.strip():
            return ""
        return stderr

    def _discover_session_id(self, output: str) -> Optional[str]:
        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("{"):
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    pass
                else:
                    # Best-effort extraction across known JSONL shapes.
                    for key in ("session_id", "conversation_id", "thread_id", "id"):
                        value = payload.get(key)
                        if isinstance(value, str) and UUID_RE.fullmatch(value):
                            return value
                    session = payload.get("session")
                    if isinstance(session, dict):
                        sid = session.get("id")
                        if isinstance(sid, str) and UUID_RE.fullmatch(sid):
                            return sid

            uuid_match = UUID_RE.search(line)
            if uuid_match:
                return uuid_match.group(0)

        return None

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
        best: Optional[dict[str, int]] = None
        best_score: tuple[int, int, int] = (0, 0, -1)
        for raw_line in output.splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue

            for candidate in cls._walk_json(payload):
                if not isinstance(candidate, dict):
                    continue
                usage = cls._usage_from_payload(candidate)
                if usage is None:
                    continue
                score = (
                    1 if "total_tokens" in usage else 0,
                    len(usage),
                    usage.get("total_tokens", usage.get("input_tokens", 0) + usage.get("output_tokens", 0)),
                )
                if score >= best_score:
                    best = usage
                    best_score = score
        return best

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

    @staticmethod
    def _git_cmd(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
        )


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
