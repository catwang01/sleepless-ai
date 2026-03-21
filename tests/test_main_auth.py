from __future__ import annotations

import os

from codex_supervisor.config import SupervisorConfig
from codex_supervisor.main import _resolve_manager_auth


def test_resolve_manager_auth_sets_base_url_and_api_key(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    cfg = SupervisorConfig.from_dict(
        {
            "manager": {
                "base_url": " https://example.com/v1 ",
                "api_key": " sk-test ",
            }
        }
    )

    _resolve_manager_auth(cfg)

    assert os.getenv("OPENAI_BASE_URL") == "https://example.com/v1"
    assert os.getenv("OPENAI_API_KEY") == "sk-test"


def test_resolve_manager_auth_reads_api_key_env_when_api_key_missing(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("CUSTOM_OPENAI_KEY", "abc123")

    cfg = SupervisorConfig.from_dict(
        {
            "manager": {
                "api_key_env": "CUSTOM_OPENAI_KEY",
            }
        }
    )

    _resolve_manager_auth(cfg)

    assert os.getenv("OPENAI_API_KEY") == "abc123"


def test_resolve_manager_auth_does_not_override_existing_openai_key(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "existing")
    monkeypatch.setenv("CUSTOM_OPENAI_KEY", "newvalue")

    cfg = SupervisorConfig.from_dict(
        {
            "manager": {
                "api_key_env": "CUSTOM_OPENAI_KEY",
            }
        }
    )

    _resolve_manager_auth(cfg)

    assert os.getenv("OPENAI_API_KEY") == "existing"
