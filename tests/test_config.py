from __future__ import annotations

from pathlib import Path

import pytest

from sla.config import SupervisorConfig, load_supervisor_config


def test_defaults_from_empty_dict() -> None:
    cfg = SupervisorConfig.from_dict({})
    warmup_prompt_file = (
        Path(__file__).resolve().parents[1] / "src" / "sla" / "resources" / "prompts" / "worker_warmup_prompt.md"
    )

    assert cfg.task is None
    assert cfg.workers.count == 2
    assert cfg.workers.repo_path == "."
    assert cfg.workers.codex_bin == "codex"
    assert cfg.workers.skip_git_repo_check is True
    assert cfg.workers.full_auto is True
    assert cfg.workers.use_git_worktree is True
    assert cfg.workers.warmup_prompt == warmup_prompt_file.read_text(encoding="utf-8").strip()
    assert cfg.workers.proxy.clear_existing is False
    assert cfg.manager.model_strategy == "round_robin"
    assert cfg.manager.api_style is None
    assert cfg.notification.enabled is True
    assert cfg.notification.toast is True
    assert cfg.notification.desktop is False


def test_manager_models_string_is_normalized() -> None:
    cfg = SupervisorConfig.from_dict({"manager": {"models": "gpt-5.4-mini"}})

    assert cfg.manager.models == ["gpt-5.4-mini"]


def test_manager_auth_values_are_normalized_from_config() -> None:
    cfg = SupervisorConfig.from_dict(
        {
            "manager": {
                "base_url": " https://example.com/v1 ",
                "api_key": " sk-config ",
                "api_key_env": "CUSTOM_OPENAI_KEY",
            }
        }
    )
    assert cfg.manager.api_key == "sk-config"
    assert cfg.manager.base_url == "https://example.com/v1"
    assert cfg.manager.api_key_env == "CUSTOM_OPENAI_KEY"


def test_proxy_env_building_strips_and_sets_uppercase() -> None:
    cfg = SupervisorConfig.from_dict(
        {
            "workers": {
                "proxy": {
                    "clear_existing": True,
                    "http": " http://127.0.0.1:7890 ",
                    "https": "https://127.0.0.1:7890",
                    "no_proxy": " localhost,127.0.0.1 ",
                }
            }
        }
    )

    env, clear_existing = cfg.workers.proxy.to_env()

    assert clear_existing is True
    assert env["http_proxy"] == "http://127.0.0.1:7890"
    assert env["HTTP_PROXY"] == "http://127.0.0.1:7890"
    assert env["https_proxy"] == "https://127.0.0.1:7890"
    assert env["HTTPS_PROXY"] == "https://127.0.0.1:7890"
    assert env["no_proxy"] == "localhost,127.0.0.1"
    assert env["NO_PROXY"] == "localhost,127.0.0.1"


def test_load_supervisor_config_rejects_non_object(tmp_path: Path) -> None:
    config_file = tmp_path / "bad.json5"
    config_file.write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="config must be a JSON object"):
        load_supervisor_config(config_file)


def test_load_supervisor_config_rejects_invalid_field_type(tmp_path: Path) -> None:
    config_file = tmp_path / "bad_type.json5"
    config_file.write_text('{"workers": {"count": "many"}}', encoding="utf-8")

    with pytest.raises(ValueError, match="invalid config"):
        load_supervisor_config(config_file)


def test_load_supervisor_config_parses_json5_comments(tmp_path: Path) -> None:
    config_file = tmp_path / "ok.json5"
    config_file.write_text(
        """
        {
          // worker count with comments
          workers: { count: 3 },
          manager: { models: ['gpt-5.4-mini'] },
          task: 'ship it'
        }
        """,
        encoding="utf-8",
    )

    cfg = load_supervisor_config(config_file)

    assert cfg.workers.count == 3
    assert cfg.manager.models == ["gpt-5.4-mini"]
    assert cfg.task == "ship it"


def test_notification_config_is_loaded(tmp_path: Path) -> None:
    config_file = tmp_path / "notify.json5"
    config_file.write_text(
        """
        {
          notification: {
            enabled: true,
            toast: false,
            desktop: true,
          }
        }
        """,
        encoding="utf-8",
    )

    cfg = load_supervisor_config(config_file)

    assert cfg.notification.enabled is True
    assert cfg.notification.toast is False
    assert cfg.notification.desktop is True
