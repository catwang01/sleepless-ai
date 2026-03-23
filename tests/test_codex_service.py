from __future__ import annotations

from pathlib import Path

from sla.infrastructure.codex_service import CodexService


def test_build_exec_command_sets_expected_execution_flags(tmp_path: Path) -> None:
    output_file = tmp_path / "out.json"
    cmd = CodexService.build_exec_command(
        codex_bin="codex",
        output_file=output_file,
        prompt="task",
        model=None,
        full_auto=False,
        skip_git_repo_check=False,
        resume_session_id=None,
    )

    assert "--dangerously-bypass-approvals-and-sandbox" in cmd
    assert cmd[:4] == ["codex", "exec", "--json", "-o"]
    assert cmd[-1] == "-"


def test_build_exec_command_resume_uses_stdin_prompt_marker(tmp_path: Path) -> None:
    output_file = tmp_path / "out.json"
    cmd = CodexService.build_exec_command(
        codex_bin="codex",
        output_file=output_file,
        prompt="line1\nline2",
        model=None,
        full_auto=False,
        skip_git_repo_check=False,
        resume_session_id="sess_prev_001",
    )

    resume_idx = cmd.index("resume")
    assert cmd[resume_idx + 1] == "sess_prev_001"
    assert cmd[resume_idx + 2] == "-"
