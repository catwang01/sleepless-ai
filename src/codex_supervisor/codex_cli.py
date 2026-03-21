from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Optional


UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}\b"
)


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
    ) -> None:
        self.worker_id = worker_id
        self.repo_path = repo_path
        self.codex_bin = codex_bin
        self.model = model
        self.full_auto = full_auto
        self.skip_git_repo_check = skip_git_repo_check
        self.proxy_env = proxy_env or {}
        self.clear_proxy_env = clear_proxy_env
        self.session_id: Optional[str] = None
        self.spawned: bool = False
        self._lock = Lock()

    def run(self, prompt: str, timeout_seconds: int = 1800) -> WorkerRunResult:
        with self._lock:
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
                env = os.environ.copy()
                if self.clear_proxy_env:
                    for k in (
                        "http_proxy",
                        "https_proxy",
                        "all_proxy",
                        "no_proxy",
                        "HTTP_PROXY",
                        "HTTPS_PROXY",
                        "ALL_PROXY",
                        "NO_PROXY",
                    ):
                        env.pop(k, None)
                env.update(self.proxy_env)

                proc = subprocess.run(
                    cmd,
                    cwd=self.repo_path,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    env=env,
                )
                returncode = proc.returncode
                stdout = proc.stdout
                stderr = proc.stderr
            except subprocess.TimeoutExpired as exc:
                returncode = 124
                stdout = self._as_text(exc.stdout)
                stderr = self._as_text(exc.stderr) + f"\nTimed out after {timeout_seconds}s"
            finally:
                final_message = ""
                if output_file.exists():
                    final_message = output_file.read_text(encoding="utf-8").strip()
                    output_file.unlink(missing_ok=True)

            combined = "\n".join([stdout, stderr, final_message])
            discovered = self._discover_session_id(combined)
            if discovered:
                self.session_id = discovered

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
            )

    @staticmethod
    def _as_text(value: str | bytes | None) -> str:
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value or ""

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
            )
            for i in range(workers)
        ]
        self._cursor = 0
        self._pool_lock = Lock()

    def warmup(self, prompt_template: str, timeout_seconds: int = 600) -> list[WorkerRunResult]:
        results: list[WorkerRunResult] = []
        for worker in self._workers:
            prompt = prompt_template.format(worker_id=worker.worker_id)
            results.append(worker.run(prompt=prompt, timeout_seconds=timeout_seconds))
        return results

    def dispatch(
        self,
        task: str,
        worker_id: Optional[int] = None,
        timeout_seconds: int = 1800,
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

    def broadcast(self, task: str, timeout_seconds: int = 1800) -> list[WorkerRunResult]:
        return [w.run(prompt=task, timeout_seconds=timeout_seconds) for w in self._workers]

    def status(self) -> list[dict]:
        return [
            {
                "worker_id": w.worker_id,
                "spawned": w.spawned,
                "session_id": w.session_id,
                "repo_path": str(w.repo_path),
            }
            for w in self._workers
        ]
