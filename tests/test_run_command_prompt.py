from __future__ import annotations

from pathlib import Path

from sla.command.run_command import build_main_agent_system_prompt


def test_build_main_agent_system_prompt_includes_agents_file_when_present(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    agents_path = repo_path / "AGENTS.md"
    agents_path.write_text("manager rules", encoding="utf-8")

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
        agents_file="AGENTS.md",
    )

    assert result == "manager rules\n\nbase prompt"


def test_build_main_agent_system_prompt_prefers_dot_sla_agents_file(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    (repo_path / "AGENTS.md").write_text("root rules", encoding="utf-8")
    (repo_path / ".sla").mkdir()
    (repo_path / ".sla" / "AGENTS.md").write_text("dot sla rules", encoding="utf-8")

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
        agents_file="AGENTS.md",
    )

    assert result == "dot sla rules\n\nbase prompt"


def test_build_main_agent_system_prompt_falls_back_to_root_agents_file(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    (repo_path / "AGENTS.md").write_text("root rules", encoding="utf-8")

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
        agents_file=".sla/AGENTS.md",
    )

    assert result == "root rules\n\nbase prompt"


def test_build_main_agent_system_prompt_uses_base_when_agents_file_missing(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
        agents_file="AGENTS.md",
    )

    assert result == "base prompt"


def test_build_main_agent_system_prompt_uses_base_for_empty_agents_file(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    agents_path = repo_path / "AGENTS.md"
    agents_path.write_text("   \n", encoding="utf-8")

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
        agents_file=str(Path("AGENTS.md")),
    )

    assert result == "base prompt"
