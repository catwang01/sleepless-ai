from __future__ import annotations

import io
import importlib.util
import subprocess
from pathlib import Path

from sla.domain.commit_message_policy import normalize_commit_message


def _load_module():
    module_path = Path(__file__).resolve().parents[1] / "src" / "sla" / "simple_codex_loop.py"
    spec = importlib.util.spec_from_file_location("simple_codex_loop_module", module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def test_run_codex_exec_uses_worktree_without_auto_merge(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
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
            assert worktree_path.parent.parent == tmp_path / ".sla"
            assert worktree_path.parent.name == "worktrees"
            worktree_path.mkdir(parents=True, exist_ok=True)
            state["worktree"] = worktree_path
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=" M src/app.py\n", stderr="")
        if cmd[:3] == ["git", "add", "-A"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "commit"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="[branch] commit", stderr="")
        if cmd[:2] == ["git", "merge"] or cmd[:3] == ["git", "worktree", "remove"]:
            raise AssertionError(f"should not auto merge/remove {cmd}")
        raise AssertionError(f"unexpected command: {cmd} (cwd={cwd_path})")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text="sess_123\n", calls=calls, cwd=Path(cwd))
    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)

    result = module.run_codex_exec(
        task="ship feature",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={},
        clear_proxy_env=False,
        use_git_worktree=True,
    )

    codex_cwd = next(cwd for cmd, cwd in calls if cmd[0] == "fake-codex")
    assert codex_cwd == state["worktree"]
    assert result["worktree"]["prepared"] is True
    assert result["worktree"]["committed"] is True
    assert result["worktree"]["initialized"] is True
    assert result["worktree_session"]["path"] == str(state["worktree"])


def test_run_codex_exec_worktree_no_changes_skips_commit_and_merge(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    calls: list[tuple[list[str], Path]] = []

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
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "worktree", "remove"] or cmd[:2] == ["git", "merge"]:
            raise AssertionError(f"should not call {cmd}")
        if cmd[:3] == ["git", "add", "-A"] or cmd[:2] == ["git", "commit"]:
            raise AssertionError(f"should not call {cmd}")
        raise AssertionError(f"unexpected command: {cmd} (cwd={cwd_path})")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text="sess_123\n")
    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)

    result = module.run_codex_exec(
        task="ship feature",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={},
        clear_proxy_env=False,
        use_git_worktree=True,
    )

    assert result["worktree"]["prepared"] is True
    assert result["worktree"]["committed"] is False


def test_run_codex_exec_worktree_uses_generated_commit_message(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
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
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=" M src/app.py\n", stderr="")
        if cmd[:3] == ["git", "add", "-A"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "commit"]:
            commit_messages.append(cmd[-1])
            return subprocess.CompletedProcess(cmd, 0, stdout="[branch] commit", stderr="")
        if cmd[:2] == ["git", "merge"] or cmd[:3] == ["git", "worktree", "remove"]:
            raise AssertionError(f"should not auto merge/remove {cmd}")
        raise AssertionError(f"unexpected command: {cmd} (cwd={cwd_path})")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text="sess_123\n")
    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        module,
        "_generate_commit_message_from_staged_diff",
        lambda worktree_path, api_key=None, base_url=None, model=None: "feat: summarize staged worktree changes",  # noqa: ARG005
    )

    result = module.run_codex_exec(
        task="ship feature",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={},
        clear_proxy_env=False,
        use_git_worktree=True,
    )

    assert result["worktree"]["prepared"] is True
    assert result["worktree"]["commit_message_source"] == "llm"
    assert result["worktree"]["commit_message"] == "feat: summarize staged worktree changes"
    assert commit_messages == ["feat: summarize staged worktree changes"]


def test_run_codex_exec_reuses_existing_worktree_session_when_valid(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    existing_worktree = tmp_path / ".sla/worktrees" / "loop-existing"
    existing_worktree.mkdir(parents=True, exist_ok=True)
    calls: list[tuple[list[str], Path]] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        cwd_path = Path(cwd) if cwd is not None else tmp_path
        calls.append((list(cmd), cwd_path))
        if cmd[:2] == ["git", "rev-parse"] and "--is-inside-work-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="true\n", stderr="")
        if cmd[:3] == ["git", "worktree", "add"]:
            raise AssertionError("should not re-create worktree when existing session is valid")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd} (cwd={cwd_path})")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    codex_cwds: list[Path] = []

    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        codex_cwds.append(Path(cwd))
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text="sess_keep\n")

    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)

    result = module.run_codex_exec(
        task="continue task",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={},
        clear_proxy_env=False,
        use_git_worktree=True,
        resume_session_id="sess_keep",
        worktree_session={"path": str(existing_worktree), "branch": "codex-loop-existing", "session_id": "sess_keep"},
    )

    assert codex_cwds == [existing_worktree]
    assert result["worktree"]["initialized"] is False
    assert result["worktree_session"]["path"] == str(existing_worktree)


def test_run_codex_exec_reinitializes_worktree_when_session_changed(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    existing_worktree = tmp_path / ".sla/worktrees" / "loop-existing"
    existing_worktree.mkdir(parents=True, exist_ok=True)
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
            state["new_worktree"] = worktree_path
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd} (cwd={cwd_path})")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    codex_cwds: list[Path] = []

    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        codex_cwds.append(Path(cwd))
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text="sess_new\n")

    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)

    result = module.run_codex_exec(
        task="continue task",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={},
        clear_proxy_env=False,
        use_git_worktree=True,
        resume_session_id="sess_new",
        worktree_session={"path": str(existing_worktree), "branch": "codex-loop-existing", "session_id": "sess_old"},
    )

    assert result["worktree"]["initialized"] is True
    assert state["new_worktree"] != existing_worktree
    assert codex_cwds == [state["new_worktree"]]
    assert result["worktree_session"]["session_id"] == "sess_new"


def test_merge_codex_worktree_merges_and_removes(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    worktree_path = tmp_path / ".sla/worktrees" / "loop-1"
    worktree_path.mkdir(parents=True, exist_ok=True)

    calls: list[tuple[list[str], Path]] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        cwd_path = Path(cwd) if cwd is not None else tmp_path
        calls.append((list(cmd), cwd_path))
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "main":
            return subprocess.CompletedProcess(cmd, 0, stdout="main_sha\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "codex-loop-1":
            return subprocess.CompletedProcess(cmd, 0, stdout="worktree_sha\n", stderr="")
        if cmd[:2] == ["git", "rebase"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="rebased", stderr="")
        if cmd[:2] == ["git", "merge"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="merged", stderr="")
        if cmd[:2] == ["git", "commit"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="squash commit", stderr="")
        if cmd[:3] == ["git", "worktree", "remove"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd} (cwd={cwd_path})")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.merge_codex_worktree(
        base_repo_path=tmp_path,
        worktree_session={"path": str(worktree_path), "branch": "codex-loop-1"},
    )

    assert result["merged"] is True
    assert result["main_branch"] == "main"
    assert result["rebase_conflicts"] == []
    assert result["merge_conflicts"] == []
    assert [cmd for cmd, _cwd in calls] == [
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        ["git", "rev-parse", "main"],
        ["git", "rev-parse", "codex-loop-1"],
        ["git", "rebase", "-X", "theirs", "codex-loop-1"],
        ["git", "merge", "--squash", "codex-loop-1"],
        ["git", "commit", "--no-edit"],
        ["git", "rev-parse", "main"],
        ["git", "worktree", "remove", str(worktree_path), "--force"],
    ]


def test_merge_codex_worktree_resolves_rebase_conflicts_preferring_main(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    worktree_path = tmp_path / ".sla/worktrees" / "loop-1"
    worktree_path.mkdir(parents=True, exist_ok=True)
    calls: list[list[str]] = []
    state = {"rebase_attempt": 0, "diff_calls": 0}

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "main":
            return subprocess.CompletedProcess(cmd, 0, stdout="main_sha\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "codex-loop-1":
            return subprocess.CompletedProcess(cmd, 0, stdout="worktree_sha\n", stderr="")
        if cmd[:2] == ["git", "rebase"] and cmd[2:4] == ["-X", "theirs"]:
            state["rebase_attempt"] += 1
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="conflict")
        if cmd[:2] == ["git", "diff"]:
            state["diff_calls"] += 1
            if state["diff_calls"] <= 2:
                return subprocess.CompletedProcess(cmd, 0, stdout="src/a.py\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "show"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="missing stage")
        if cmd[:3] == ["git", "checkout", "--theirs"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:4] == ["git", "-c", "core.editor=true", "rebase"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="continued", stderr="")
        if cmd[:2] == ["git", "merge"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="merged", stderr="")
        if cmd[:2] == ["git", "commit"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="squash commit", stderr="")
        if cmd[:3] == ["git", "worktree", "remove"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.merge_codex_worktree(
        base_repo_path=tmp_path,
        worktree_session={"path": str(worktree_path), "branch": "codex-loop-1"},
    )

    assert result["merged"] is True
    assert result["rebase_conflicts"] == ["src/a.py"]
    assert result["merge_conflicts"] == []
    assert ["git", "checkout", "--theirs", "--", "src/a.py"] in calls


def test_merge_codex_worktree_resolves_merge_conflicts_preferring_main(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    worktree_path = tmp_path / ".sla/worktrees" / "loop-1"
    worktree_path.mkdir(parents=True, exist_ok=True)
    calls: list[list[str]] = []
    state = {"diff_calls": 0}

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "main":
            return subprocess.CompletedProcess(cmd, 0, stdout="main_sha\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "codex-loop-1":
            return subprocess.CompletedProcess(cmd, 0, stdout="worktree_sha\n", stderr="")
        if cmd[:2] == ["git", "rebase"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="rebased", stderr="")
        if cmd[:2] == ["git", "merge"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="merge conflict")
        if cmd[:2] == ["git", "diff"]:
            state["diff_calls"] += 1
            if state["diff_calls"] == 1:
                return subprocess.CompletedProcess(cmd, 0, stdout="src/b.py\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "show"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="missing stage")
        if cmd[:3] == ["git", "checkout", "--ours"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "commit"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="merge commit", stderr="")
        if cmd[:3] == ["git", "worktree", "remove"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.merge_codex_worktree(
        base_repo_path=tmp_path,
        worktree_session={"path": str(worktree_path), "branch": "codex-loop-1"},
    )

    assert result["merged"] is True
    assert result["rebase_conflicts"] == []
    assert result["merge_conflicts"] == ["src/b.py"]
    assert ["git", "checkout", "--ours", "--", "src/b.py"] in calls
    assert ["git", "commit", "--no-edit"] in calls


def test_merge_codex_worktree_rebase_failure_includes_stdout(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    worktree_path = tmp_path / ".sla/worktrees" / "loop-1"
    worktree_path.mkdir(parents=True, exist_ok=True)

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "main":
            return subprocess.CompletedProcess(cmd, 0, stdout="main_sha\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "codex-loop-1":
            return subprocess.CompletedProcess(cmd, 0, stdout="worktree_sha\n", stderr="")
        if cmd[:2] == ["git", "rebase"] and cmd[2:4] == ["-X", "theirs"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="rebase stdout", stderr="rebase stderr")
        if cmd[:2] == ["git", "diff"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "rebase"] and cmd[2:] == ["--abort"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.merge_codex_worktree(
        base_repo_path=tmp_path,
        worktree_session={"path": str(worktree_path), "branch": "codex-loop-1"},
    )

    assert result["merged"] is False
    assert result["error"] == "git rebase failed"
    assert result["stdout"] == "rebase stdout"


def test_merge_codex_worktree_merge_failure_includes_stdout(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    worktree_path = tmp_path / ".sla/worktrees" / "loop-1"
    worktree_path.mkdir(parents=True, exist_ok=True)

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "main":
            return subprocess.CompletedProcess(cmd, 0, stdout="main_sha\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "codex-loop-1":
            return subprocess.CompletedProcess(cmd, 0, stdout="worktree_sha\n", stderr="")
        if cmd[:2] == ["git", "rebase"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="rebased", stderr="")
        if cmd[:2] == ["git", "merge"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="merge stdout", stderr="merge stderr")
        if cmd[:2] == ["git", "diff"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.merge_codex_worktree(
        base_repo_path=tmp_path,
        worktree_session={"path": str(worktree_path), "branch": "codex-loop-1"},
    )

    assert result["merged"] is False
    assert result["error"] == "git merge failed"
    assert result["stdout"] == "merge stdout"


def test_merge_codex_worktree_commit_failure_includes_stdout(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    worktree_path = tmp_path / ".sla/worktrees" / "loop-1"
    worktree_path.mkdir(parents=True, exist_ok=True)

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "main":
            return subprocess.CompletedProcess(cmd, 0, stdout="main_sha\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "codex-loop-1":
            return subprocess.CompletedProcess(cmd, 0, stdout="worktree_sha\n", stderr="")
        if cmd[:2] == ["git", "rebase"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="rebased", stderr="")
        if cmd[:2] == ["git", "merge"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="merged", stderr="")
        if cmd[:2] == ["git", "commit"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="commit stdout", stderr="commit stderr")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.merge_codex_worktree(
        base_repo_path=tmp_path,
        worktree_session={"path": str(worktree_path), "branch": "codex-loop-1"},
    )

    assert result["merged"] is False
    assert result["error"] == "git merge commit failed"
    assert result["stdout"] == "commit stdout"


def test_merge_codex_worktree_remove_failure_includes_stdout(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    worktree_path = tmp_path / ".sla/worktrees" / "loop-1"
    worktree_path.mkdir(parents=True, exist_ok=True)

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "main":
            return subprocess.CompletedProcess(cmd, 0, stdout="main_sha\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "codex-loop-1":
            return subprocess.CompletedProcess(cmd, 0, stdout="worktree_sha\n", stderr="")
        if cmd[:2] == ["git", "rebase"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="rebased", stderr="")
        if cmd[:2] == ["git", "merge"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="merged", stderr="")
        if cmd[:2] == ["git", "commit"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="commit ok", stderr="")
        if cmd[:3] == ["git", "worktree", "remove"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="remove stdout", stderr="remove stderr")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.merge_codex_worktree(
        base_repo_path=tmp_path,
        worktree_session={"path": str(worktree_path), "branch": "codex-loop-1"},
    )

    assert result["merged"] is False
    assert result["error"] == "git worktree remove failed"
    assert result["stdout"] == "remove stdout"


def test_list_conflicted_files_parses_git_output(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        assert cmd == ["git", "diff", "--name-only", "--diff-filter=U"]
        return subprocess.CompletedProcess(cmd, 0, stdout="a.py\n\nb.py\n", stderr="")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    files = module._list_conflicted_files(tmp_path)

    assert files == ["a.py", "b.py"]


def test_auto_resolve_prefers_theirs_when_ours_matches_base(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "show"] and cmd[2] == ":1:src/c.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="print('base')\n", stderr="")
        if cmd[:2] == ["git", "show"] and cmd[2] == ":2:src/c.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="print('base')\n", stderr="")
        if cmd[:2] == ["git", "show"] and cmd[2] == ":3:src/c.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="print('theirs')\n", stderr="")
        if cmd[:3] == ["git", "checkout", "--theirs"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    ok, err, log = module._auto_resolve_conflicted_files(
        tmp_path,
        ["src/c.py"],
        default_side="ours",
        phase="merge",
    )

    assert ok is True
    assert err == ""
    assert ["git", "checkout", "--theirs", "--", "src/c.py"] in calls
    assert log[0]["reason"] == "ours_matches_base"


def test_auto_resolve_prefers_ours_when_theirs_matches_base(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "show"] and cmd[2] == ":1:src/d.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="print('base')\n", stderr="")
        if cmd[:2] == ["git", "show"] and cmd[2] == ":2:src/d.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="print('ours')\n", stderr="")
        if cmd[:2] == ["git", "show"] and cmd[2] == ":3:src/d.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="print('base')\n", stderr="")
        if cmd[:3] == ["git", "checkout", "--ours"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    ok, err, log = module._auto_resolve_conflicted_files(
        tmp_path,
        ["src/d.py"],
        default_side="theirs",
        phase="rebase",
    )

    assert ok is True
    assert err == ""
    assert ["git", "checkout", "--ours", "--", "src/d.py"] in calls
    assert log[0]["reason"] == "theirs_matches_base"


def test_auto_resolve_prefers_higher_quality_python_side(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "show"] and cmd[2] == ":1:src/e.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="x = 1\n", stderr="")
        if cmd[:2] == ["git", "show"] and cmd[2] == ":2:src/e.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="def broken(:\n", stderr="")
        if cmd[:2] == ["git", "show"] and cmd[2] == ":3:src/e.py":
            return subprocess.CompletedProcess(cmd, 0, stdout="def ok():\n    return 1\n", stderr="")
        if cmd[:3] == ["git", "checkout", "--theirs"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    ok, err, log = module._auto_resolve_conflicted_files(
        tmp_path,
        ["src/e.py"],
        default_side="ours",
        phase="merge",
    )

    assert ok is True
    assert err == ""
    assert ["git", "checkout", "--theirs", "--", "src/e.py"] in calls
    assert log[0]["reason"] == "higher_quality_theirs"


def test_auto_resolve_deep_merges_json(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    calls: list[list[str]] = []
    target_file = tmp_path / "config" / "feature.json"
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.write_text("{}\n", encoding="utf-8")

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "show"] and cmd[2] == ":1:config/feature.json":
            return subprocess.CompletedProcess(cmd, 0, stdout='{"name":"svc","limits":{"qps":10}}\n', stderr="")
        if cmd[:2] == ["git", "show"] and cmd[2] == ":2:config/feature.json":
            return subprocess.CompletedProcess(cmd, 0, stdout='{"name":"svc","limits":{"qps":20},"owner":"team-a"}\n', stderr="")
        if cmd[:2] == ["git", "show"] and cmd[2] == ":3:config/feature.json":
            return subprocess.CompletedProcess(cmd, 0, stdout='{"name":"svc-v2","limits":{"qps":10},"region":"cn"}\n', stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "checkout"]:
            raise AssertionError("json deep merge should not fallback to checkout")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    ok, err, log = module._auto_resolve_conflicted_files(
        tmp_path,
        ["config/feature.json"],
        default_side="ours",
        phase="merge",
    )

    assert ok is True
    assert err == ""
    assert log[0]["strategy"] == "write_merged_content"
    merged = target_file.read_text(encoding="utf-8")
    assert '"name": "svc-v2"' in merged
    assert '"owner": "team-a"' in merged
    assert '"region": "cn"' in merged
    assert '"qps": 20' in merged


def test_auto_resolve_falls_back_to_default_side_when_stage_content_missing(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "show"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="missing stage")
        if cmd[:3] == ["git", "checkout", "--ours"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    ok, err, log = module._auto_resolve_conflicted_files(
        tmp_path,
        ["src/f.py"],
        default_side="ours",
        phase="merge",
    )

    assert ok is True
    assert err == ""
    assert ["git", "checkout", "--ours", "--", "src/f.py"] in calls
    assert log[0]["reason"] == "phase_default"


def test_ai_choose_conflict_resolution_returns_none_without_api_key(monkeypatch) -> None:
    module = _load_module()
    monkeypatch.delenv("SLA_CONFLICT_RESOLVER_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    decision = module._ai_choose_conflict_resolution(
        "src/g.py",
        phase="merge",
        default_side="ours",
        base="x=1\n",
        ours="x=2\n",
        theirs="x=3\n",
    )

    assert decision is None


def test_ai_choose_conflict_resolution_parses_checkout_response(monkeypatch) -> None:
    module = _load_module()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(module, "OpenAI", lambda api_key, base_url=None: object())  # noqa: ARG005
    monkeypatch.setattr(
        module,
        "chat_with_json_extraction",
        lambda **kwargs: {"data": {"strategy": "checkout", "side": "theirs", "reason": "ai"}},  # noqa: ARG005
    )

    decision = module._ai_choose_conflict_resolution(
        "src/h.py",
        phase="merge",
        default_side="ours",
        base="x=1\n",
        ours="x=2\n",
        theirs="x=3\n",
    )

    assert decision == {
        "strategy": "checkout",
        "side": "theirs",
        "reason": "ai_checkout_theirs",
        "phase": "merge",
    }


def test_choose_conflict_resolution_prefers_ai_decision(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        if cmd[:2] == ["git", "show"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="same\n", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(
        module,
        "_ai_choose_conflict_resolution",
        lambda path, phase, default_side, base, ours, theirs: {  # noqa: ARG005
            "strategy": "checkout",
            "side": "theirs",
            "reason": "ai_checkout_theirs",
            "phase": "merge",
        },
    )

    decision = module._choose_conflict_resolution(
        tmp_path,
        "src/i.py",
        default_side="ours",
        phase="merge",
    )

    assert decision["side"] == "theirs"
    assert decision["reason"] == "ai_checkout_theirs"


def test_continue_rebase_with_conflict_resolution_handles_multiple_rounds(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    state = {"diff_calls": 0, "continue_calls": 0}
    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "diff"]:
            state["diff_calls"] += 1
            if state["diff_calls"] == 1:
                return subprocess.CompletedProcess(cmd, 0, stdout="a.py\nb.py\n", stderr="")
            if state["diff_calls"] in (2, 3):
                return subprocess.CompletedProcess(cmd, 0, stdout="c.py\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "show"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="missing stage")
        if cmd[:3] == ["git", "checkout", "--theirs"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:4] == ["git", "-c", "core.editor=true", "rebase"]:
            state["continue_calls"] += 1
            return subprocess.CompletedProcess(cmd, 0, stdout="continued", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    ok, conflicts, err = module._continue_rebase_with_conflict_resolution(tmp_path)

    assert ok is True
    assert err == ""
    assert conflicts == ["a.py", "b.py", "c.py"]
    assert state["continue_calls"] == 2


def test_merge_codex_worktree_full_flow_with_multiple_conflicts(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    worktree_path = tmp_path / ".sla/worktrees" / "loop-2"
    worktree_path.mkdir(parents=True, exist_ok=True)
    calls: list[list[str]] = []
    state = {
        "rebase_diff_calls": 0,
        "merge_diff_calls": 0,
        "phase": "rebase",
    }

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        _ = cwd, check, capture_output, text, timeout, env
        calls.append(list(cmd))
        if cmd[:2] == ["git", "rev-parse"] and "--abbrev-ref" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="main\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "main":
            return subprocess.CompletedProcess(cmd, 0, stdout="main_sha\n", stderr="")
        if cmd[:2] == ["git", "rev-parse"] and cmd[-1] == "codex-loop-2":
            return subprocess.CompletedProcess(cmd, 0, stdout="worktree_sha\n", stderr="")
        if cmd[:2] == ["git", "rebase"] and cmd[2:4] == ["-X", "theirs"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="rebase conflict")
        if cmd[:2] == ["git", "merge"]:
            state["phase"] = "merge"
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="merge conflict")
        if cmd[:2] == ["git", "diff"]:
            if state["phase"] == "rebase":
                state["rebase_diff_calls"] += 1
                if state["rebase_diff_calls"] == 1:
                    return subprocess.CompletedProcess(cmd, 0, stdout="r1.py\nr2.py\n", stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            state["merge_diff_calls"] += 1
            if state["merge_diff_calls"] == 1:
                return subprocess.CompletedProcess(cmd, 0, stdout="m1.py\nm2.py\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "show"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="missing stage")
        if cmd[:3] == ["git", "checkout", "--theirs"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "checkout", "--ours"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:2] == ["git", "add"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:4] == ["git", "-c", "core.editor=true", "rebase"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="continued", stderr="")
        if cmd[:2] == ["git", "commit"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="merge commit", stderr="")
        if cmd[:3] == ["git", "worktree", "remove"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.merge_codex_worktree(
        base_repo_path=tmp_path,
        worktree_session={"path": str(worktree_path), "branch": "codex-loop-2"},
    )

    assert result["merged"] is True
    assert result["rebase_conflicts"] == ["r1.py", "r2.py"]
    assert result["merge_conflicts"] == ["m1.py", "m2.py"]
    assert ["git", "checkout", "--theirs", "--", "r1.py"] in calls
    assert ["git", "checkout", "--theirs", "--", "r2.py"] in calls
    assert ["git", "checkout", "--ours", "--", "m1.py"] in calls
    assert ["git", "checkout", "--ours", "--", "m2.py"] in calls


def test_normalize_commit_message_rejects_placeholder_tokens() -> None:
    assert normalize_commit_message("<think>\nfeat: summarize staged worktree changes") == (
        "feat: summarize staged worktree changes"
    )
    assert normalize_commit_message("analysis") is None
    assert (
        normalize_commit_message(
            "<think>\nNeed review\n</think>\ncommit: fix(worktree): sanitize llm-generated commit subject"
        )
        == "fix(worktree): sanitize llm-generated commit subject"
    )


def test_run_codex_exec_applies_proxy_env(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    seen_env: dict[str, str] = {}

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        if cmd[:2] == ["git", "rev-parse"] and "--is-inside-work-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="false\n", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize
        assert env is not None
        seen_env.update(env)
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text="sess_123\n")
    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)
    monkeypatch.setenv("HTTPS_PROXY", "http://from-parent:8001")
    monkeypatch.setenv("https_proxy", "http://from-parent:8001")

    result = module.run_codex_exec(
        task="ship feature",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={"HTTPS_PROXY": "http://from-config:7891", "https_proxy": "http://from-config:7891"},
        clear_proxy_env=True,
        use_git_worktree=False,
    )

    assert result["returncode"] == 0
    assert seen_env["HTTPS_PROXY"] == "http://from-config:7891"
    assert seen_env["https_proxy"] == "http://from-config:7891"


def test_run_codex_exec_uses_resume_session_id(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    seen_cmd: list[str] = []

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        nonlocal seen_cmd
        if cmd[:2] == ["git", "rev-parse"] and "--is-inside-work-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="false\n", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        nonlocal seen_cmd
        del stdout, stderr, text, bufsize, env
        seen_cmd = list(cmd)
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text="sess_new\n")
    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)

    result = module.run_codex_exec(
        task="continue task",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={},
        clear_proxy_env=False,
        use_git_worktree=False,
        resume_session_id="sess_prev_001",
    )

    assert result["returncode"] == 0
    resume_idx = seen_cmd.index("resume")
    assert seen_cmd[resume_idx + 1] == "sess_prev_001"
    assert seen_cmd[resume_idx + 2] == "continue task"


def test_run_codex_exec_falls_back_to_resume_session_id_when_output_missing(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        if cmd[:2] == ["git", "rev-parse"] and "--is-inside-work-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="false\n", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del cwd, stdout, stderr, text, bufsize, env
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text="")

    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)

    result = module.run_codex_exec(
        task="continue task",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={},
        clear_proxy_env=False,
        use_git_worktree=False,
        resume_session_id="sess_prev_001",
    )

    assert result["session_id"] == "sess_prev_001"
    assert result["session_id_missing"] is False


def test_run_codex_exec_returns_activity_summary(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()

    def fake_run(cmd, cwd=None, check=False, capture_output=False, text=False, timeout=None, env=None):  # noqa: ANN001
        if cmd[:2] == ["git", "rev-parse"] and "--is-inside-work-tree" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="false\n", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    stdout_text = "\n".join(
        [
            '{"type":"tool_call","name":"read_file","path":"src/a.py","start_line":1,"end_line":10}',
            '{"type":"tool_call","name":"apply_patch","path":"src/a.py"}',
            '{"type":"tool_call","name":"search_query","query":"TODO"}',
            '{"type":"tool_call","tool_name":"exec_command","arguments":{"cmd":"ls -la"}}',
            "sess_activity",
            "",
        ]
    )

    def fake_popen(cmd, cwd=None, stdout=None, stderr=None, text=None, bufsize=None, env=None):  # noqa: ANN001
        del stdout, stderr, text, bufsize, env
        out_idx = cmd.index("-o")
        output_file = Path(cmd[out_idx + 1])
        output_file.write_text("done", encoding="utf-8")
        return _FakeCodexPopen(cmd, stdout_text=stdout_text)

    monkeypatch.setattr(module.subprocess, "Popen", fake_popen)

    result = module.run_codex_exec(
        task="activity summary",
        repo_path=tmp_path,
        codex_bin="fake-codex",
        codex_model=None,
        skip_git_repo_check=False,
        full_auto=False,
        proxy_env={},
        clear_proxy_env=False,
        use_git_worktree=False,
    )

    summary = result["activity_summary"]
    assert summary["read_file_count"] == 1
    assert summary["modified_file_count"] == 1
    assert summary["search_count"] == 1
    assert summary["command_count"] == 1
    assert summary["read_files"] == ["src/a.py"]
    assert summary["modified_files"] == ["src/a.py"]
