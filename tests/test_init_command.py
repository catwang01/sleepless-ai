from __future__ import annotations

from pathlib import Path

from sla.command import init_command


def test_run_init_command_reads_templates_from_default_dir(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)

    config_template = tmp_path / "default_config.json"
    agents_template = tmp_path / "default_agents.md"
    config_template.write_text('{"workers": {"repo_path": "."}}\n', encoding="utf-8")
    agents_template.write_text("default agents template\n", encoding="utf-8")

    monkeypatch.setattr(init_command, "DEFAULT_INIT_CONFIG_PATH", config_template)
    monkeypatch.setattr(init_command, "DEFAULT_INIT_AGENTS_PATH", agents_template)

    output_path = tmp_path / ".sla" / "config.json"
    agents_output_path = tmp_path / ".sla" / "AGENTS.md"

    exit_code = init_command.run_init_command(str(output_path), str(agents_output_path), force=False)

    assert exit_code == 0
    assert output_path.read_text(encoding="utf-8") == '{"workers": {"repo_path": "."}}\n'
    assert agents_output_path.read_text(encoding="utf-8") == "default agents template\n"


def test_run_init_command_prefers_root_agents_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)

    (tmp_path / "AGENTS.md").write_text("root agents content\n", encoding="utf-8")

    config_template = tmp_path / "default_config.json"
    agents_template = tmp_path / "default_agents.md"
    config_template.write_text('{"manager": {"model": "gpt-5.4-mini"}}\n', encoding="utf-8")
    agents_template.write_text("default agents template\n", encoding="utf-8")

    monkeypatch.setattr(init_command, "DEFAULT_INIT_CONFIG_PATH", config_template)
    monkeypatch.setattr(init_command, "DEFAULT_INIT_AGENTS_PATH", agents_template)

    output_path = tmp_path / ".sla" / "config.json"
    agents_output_path = tmp_path / ".sla" / "AGENTS.md"

    exit_code = init_command.run_init_command(str(output_path), str(agents_output_path), force=False)

    assert exit_code == 0
    assert output_path.read_text(encoding="utf-8") == '{"manager": {"model": "gpt-5.4-mini"}}\n'
    assert agents_output_path.read_text(encoding="utf-8") == "root agents content\n"


def test_run_init_command_uses_target_project_agents_scope(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)

    (tmp_path / "AGENTS.md").write_text("cwd agents content\n", encoding="utf-8")

    config_template = tmp_path / "default_config.json"
    agents_template = tmp_path / "default_agents.md"
    config_template.write_text('{"workers": {"repo_path": "."}}\n', encoding="utf-8")
    agents_template.write_text("default agents template\n", encoding="utf-8")

    monkeypatch.setattr(init_command, "DEFAULT_INIT_CONFIG_PATH", config_template)
    monkeypatch.setattr(init_command, "DEFAULT_INIT_AGENTS_PATH", agents_template)

    target_root = tmp_path / "target-project"
    output_path = target_root / "config.local.json"
    agents_output_path = target_root / "AGENTS.local.md"

    exit_code = init_command.run_init_command(str(output_path), str(agents_output_path), force=False)

    assert exit_code == 0
    assert output_path.read_text(encoding="utf-8") == '{"workers": {"repo_path": "."}}\n'
    assert agents_output_path.read_text(encoding="utf-8") == "default agents template\n"
