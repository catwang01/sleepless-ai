from __future__ import annotations

from pathlib import Path

from sla.infrastructure.codex_service import CodexService


def test_build_exec_command_always_sets_full_auto_flag(tmp_path: Path) -> None:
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

    assert "--full-auto" in cmd
    assert cmd[:4] == ["codex", "exec", "--json", "-o"]
