from __future__ import annotations

from sla.command.run_command import build_main_agent_system_prompt, load_agents_system_prompt


def test_build_main_agent_system_prompt_returns_base_prompt_when_dot_sla_agents_file_exists(tmp_path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    (repo_path / ".sla").mkdir()
    (repo_path / ".sla" / "AGENTS.md").write_text("dot sla rules", encoding="utf-8")

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
    )

    assert result == "base prompt"


def test_load_agents_system_prompt_reads_dot_sla_agents_file(tmp_path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    (repo_path / ".sla").mkdir()
    (repo_path / ".sla" / "AGENTS.md").write_text("dot sla rules", encoding="utf-8")

    result = load_agents_system_prompt(repo_path=repo_path)

    assert result == "dot sla rules"


def test_build_main_agent_system_prompt_does_not_fallback_to_root_agents_file(tmp_path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    (repo_path / "AGENTS.md").write_text("root rules", encoding="utf-8")

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
    )

    assert result == "base prompt"


def test_build_main_agent_system_prompt_uses_base_when_dot_sla_agents_file_missing(tmp_path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
    )

    assert result == "base prompt"


def test_build_main_agent_system_prompt_uses_base_for_empty_dot_sla_agents_file(tmp_path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    (repo_path / ".sla").mkdir()
    (repo_path / ".sla" / "AGENTS.md").write_text("  \n", encoding="utf-8")

    result = build_main_agent_system_prompt(
        base_prompt="base prompt",
        repo_path=repo_path,
    )

    assert result == "base prompt"


def test_load_agents_system_prompt_returns_none_for_empty_dot_sla_agents_file(tmp_path) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    (repo_path / ".sla").mkdir()
    (repo_path / ".sla" / "AGENTS.md").write_text("  \n", encoding="utf-8")

    result = load_agents_system_prompt(repo_path=repo_path)

    assert result is None
