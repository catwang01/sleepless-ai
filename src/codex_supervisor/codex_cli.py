from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Optional

from openai import OpenAI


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

    def run(self, prompt: str, timeout_seconds: int = 1800) -> WorkerRunResult:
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
                proc = subprocess.run(
                    cmd,
                    cwd=self.repo_path,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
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
