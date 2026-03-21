from __future__ import annotations

import io
import subprocess
from pathlib import Path

from codex_supervisor import codex_cli
from codex_supervisor.codex_cli import CodexWorker

SESSION_ID = "123e4567-e89b-42d3-a456-426614174000"


class _FakeCodexPopen:
    def __init__(
        self,
        cmd: list[str],
        *,
        stdout_text: str,
        stderr_text: str = "",
        returncode: int = 0,
        calls: list[tuple[list[str], Path]] | None = None,
        cwd: Path | None = None,
    ) -> None:
        self._returncode = returncode
        self.stdout = io.StringIO(stdout_text)
        self.stderr = io.StringIO(stderr_text)
        if calls is not None and cwd is not None:
            calls.append((list(cmd), cwd))

    def wait(self, timeout=None):  # noqa: ANN001
        return self._returncode

    def kill(self) -> None:
        self._returncode = 124

    @property
    def returncode(self) -> int:
        return self._returncode


def test_worker_creates_worktree_before_first_spawn(monkeypatch, tmp_path: Path) -> None:
    calls: list[tuple[list[str], Path]] = []
    state: dict[str, Path] = {}

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        cwd_path = Path(cwd) if cwd is not None else tmp_path
        calls.append((list(cmd), cwd_path))
        if cmd[:2] == ["git", "rev-parse"] and "--is-inside-work-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="true\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:3] == ["git", "worktree", "add"]:
            worktree_path = Path(cmd[5])
            worktree_path.mkdir(parents=True, exist_ok=True)
            state["worktree"] = worktree_path
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(codex_cli.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text=f"{SESSION_ID}\n", calls=calls, cwd=Path(cwd))
    monkeypatch.setattr(codex_cli.subprocess, "Popen", fake_popen)

    worker = CodexWorker(
        worker_id=1,
        repo_path=tmp_path,
        codex_bin="fake-codex",
        full_auto=False,
        skip_git_repo_check=False,
        use_git_worktree=True,
    )

    result = worker.run("task one", timeout_seconds=10)

    assert result.returncode == 0
    assert worker.worktree_path is not None
    assert worker.worktree_path == state["worktree"]
    assert worker.repo_path == state["worktree"]
    assert worker.base_repo_path == tmp_path.resolve()
    codex_call = next(cmd for cmd, _ in calls if cmd[0] == "fake-codex")
    codex_cwd = next(cwd for cmd, cwd in calls if cmd[0] == "fake-codex")
    assert codex_cwd == state["worktree"]
    assert codex_call[-1] == "task one"


def test_finalize_worker_commits_merges_and_cleans_up(monkeypatch, tmp_path: Path) -> None:
    state: dict[str, Path] = {}

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        cwd_path = Path(cwd) if cwd is not None else tmp_path
        if cmd[:2] == ["git", "rev-parse"] and "--is-inside-work-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="true\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:3] == ["git", "worktree", "add"]:
            worktree_path = Path(cmd[5])
            worktree_path.mkdir(parents=True, exist_ok=True)
            state["worktree"] = worktree_path
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=" M src/app.py\n", stderr="")
        if cmd[:3] == ["git", "add", "-A"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "commit"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="[branch] commit", stderr="")
        if cmd[:2] == ["git", "merge"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="merged", stderr="")
        if cmd[:3] == ["git", "worktree", "remove"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd} (cwd={cwd_path})")

    monkeypatch.setattr(codex_cli.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text=f"{SESSION_ID}\n")
    monkeypatch.setattr(codex_cli.subprocess, "Popen", fake_popen)

    worker = CodexWorker(
        worker_id=2,
        repo_path=tmp_path,
        codex_bin="fake-codex",
        full_auto=False,
        skip_git_repo_check=False,
        use_git_worktree=True,
    )

    worker.run("task one", timeout_seconds=10)
    result = worker.finalize_changes(commit_message="feat: worker done")

    assert result["finalized"] is True
    assert result["commit_message"] == "feat: worker done"
    assert result["commit_message_source"] == "user"
    assert worker.worktree_path is None
    assert worker.worktree_branch is None
    assert worker.repo_path == tmp_path.resolve()
    assert worker.session_id is None
    assert worker.spawned is False


def test_finalize_worker_uses_llm_message_when_commit_message_missing(monkeypatch, tmp_path: Path) -> None:
    state: dict[str, Path] = {}
    commit_messages: list[str] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        cwd_path = Path(cwd) if cwd is not None else tmp_path
        if cmd[:2] == ["git", "rev-parse"] and "--is-inside-work-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="true\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:3] == ["git", "worktree", "add"]:
            worktree_path = Path(cmd[5])
            worktree_path.mkdir(parents=True, exist_ok=True)
            state["worktree"] = worktree_path
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=" M src/app.py\n", stderr="")
        if cmd[:3] == ["git", "add", "-A"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "commit"]:
            commit_messages.append(cmd[-1])
            return subprocess.CompletedProcess(cmd, 0, stdout="[branch] commit", stderr="")
        if cmd[:2] == ["git", "merge"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="merged", stderr="")
        if cmd[:3] == ["git", "worktree", "remove"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd} (cwd={cwd_path})")

    monkeypatch.setattr(codex_cli.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text=f"{SESSION_ID}\n")
    monkeypatch.setattr(codex_cli.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        CodexWorker,
        "_generate_commit_message_from_staged_diff",
        lambda self: "feat: generate commit message from staged diff",  # noqa: ARG005
    )

    worker = CodexWorker(
        worker_id=2,
        repo_path=tmp_path,
        codex_bin="fake-codex",
        full_auto=False,
        skip_git_repo_check=False,
        use_git_worktree=True,
    )

    worker.run("task one", timeout_seconds=10)
    result = worker.finalize_changes()

    assert result["finalized"] is True
    assert result["commit_message_source"] == "llm"
    assert result["commit_message"] == "feat: generate commit message from staged diff"
    assert commit_messages == ["feat: generate commit message from staged diff"]


def test_normalize_commit_message_rejects_placeholder_tokens() -> None:
    assert CodexWorker._normalize_commit_message("<think>\nfeat: add command router") == "feat: add command router"
    assert CodexWorker._normalize_commit_message("analysis") is None
    assert (
        CodexWorker._normalize_commit_message(
            "<think>\nNeed review\n</think>\ncommit message: feat(router): split prompt command handlers"
        )
        == "feat(router): split prompt command handlers"
    )


def test_worker_run_applies_proxy_env_when_spawning_codex(monkeypatch, tmp_path: Path) -> None:
    seen_env: dict[str, str] = {}

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(codex_cli.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize
        assert env is not None
        seen_env.update(env)
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text=f"{SESSION_ID}\n")
    monkeypatch.setattr(codex_cli.subprocess, "Popen", fake_popen)
    monkeypatch.setenv("HTTP_PROXY", "http://from-parent:8000")
    monkeypatch.setenv("http_proxy", "http://from-parent:8000")

    worker = CodexWorker(
        worker_id=3,
        repo_path=tmp_path,
        codex_bin="fake-codex",
        full_auto=False,
        skip_git_repo_check=False,
        use_git_worktree=False,
        proxy_env={"HTTP_PROXY": "http://from-config:7890", "http_proxy": "http://from-config:7890"},
        clear_proxy_env=True,
    )

    result = worker.run("task proxy", timeout_seconds=10)

    assert result.returncode == 0
    assert seen_env["HTTP_PROXY"] == "http://from-config:7890"
    assert seen_env["http_proxy"] == "http://from-config:7890"
