from __future__ import annotations

import pytest

from pydantic import ValidationError

from sla.config import ManagerConfig as ConfigManagerConfig
from sla.config import ProxyConfig as ConfigProxyConfig
from sla.config import SupervisorConfig as ConfigSupervisorConfig
from sla.config import WorkersConfig as ConfigWorkersConfig
from sla.domain.conversation_session import Session
from sla.domain.supervisor_config import ManagerConfig, ProxyConfig, SupervisorConfig, WorkersConfig


def test_models_module_exposes_config_models() -> None:
    assert ProxyConfig is ConfigProxyConfig
    assert WorkersConfig is ConfigWorkersConfig
    assert ManagerConfig is ConfigManagerConfig
    assert SupervisorConfig is ConfigSupervisorConfig


def test_models_module_can_build_supervisor_config() -> None:
    cfg = SupervisorConfig.from_dict(
        {
            "task": "create models module",
            "workers": {"count": 3},
            "manager": {"models": "gpt-5.4-mini"},
        }
    )

    assert cfg.task == "create models module"
    assert cfg.workers.count == 3
    assert cfg.manager.models == ["gpt-5.4-mini"]


def test_session_model_represents_complete_conversation() -> None:
    payload = {
        "session_id": "sess_001",
        "user_id": "user_001",
        "entries": [
            {
                "role": "user",
                "content": "hello",
                "timestamp": "2026-03-21T00:00:00+00:00",
                "system_state": {"phase": "user_input"},
            },
            {
                "role": "main_agent",
                "content": "task for subagent",
                "timestamp": "2026-03-21T00:00:00+00:00",
                "system_state": {"phase": "main_agent_output"},
            },
            {
                "role": "subagent",
                "content": "subagent output",
                "timestamp": "2026-03-21T00:00:30+00:00",
                "system_state": {"phase": "subagent_message"},
                "nested_dialogues": [
                    {
                        "role": "main_agent",
                        "content": "step1",
                        "system_state": {"source": "test"},
                    },
                    {
                        "role": "subagent",
                        "content": "step1-done",
                        "system_state": {"source": "test"},
                    },
                ],
            },
            {
                "role": "main_agent",
                "content": "final response",
                "timestamp": "2026-03-21T00:01:00+00:00",
                "system_state": {"phase": "main_agent_final_response"},
            },
        ],
        "created_at": "2026-03-21T00:00:00+00:00",
        "updated_at": "2026-03-21T00:01:00+00:00",
        "status": "done",
        "metadata": {"source": "unit-test"},
    }

    session = Session.model_validate(payload)
    dumped = session.model_dump(mode="json", exclude_none=True)

    assert dumped["session_id"] == "sess_001"
    assert dumped["user_id"] == "user_001"
    assert dumped["status"] == "done"
    assert dumped["metadata"]["source"] == "unit-test"
    assert len(dumped["entries"]) == 4
    assert dumped["entries"][0]["content"] == "hello"
    assert session.entries[2].nested_dialogues[1].content == "step1-done"
    assert "nested_dialogues" not in dumped["entries"][2]


def test_session_model_rejects_legacy_id_field() -> None:
    session = Session.model_validate({"id": "sess_legacy_001", "status": "running"})

    assert session.session_id is None


def test_session_model_dumps_metadata_without_nested_dialogues() -> None:
    payload = {
        "session_id": "sess_002",
        "entries": [
            {
                "role": "user",
                "content": "ping",
                "timestamp": "2026-03-21T00:02:00+00:00",
            },
        ],
        "metadata": {
            "session_key": "alpha",
            "session_type": "main",
            "linked_session_keys": ["beta"],
        },
    }

    session = Session.model_validate(payload)
    dumped = session.model_dump(mode="json", exclude_none=True)

    assert dumped["metadata"]["session_key"] == "alpha"
    assert dumped["metadata"]["session_type"] == "main"
    assert dumped["metadata"]["linked_session_keys"] == ["beta"]
    assert session.session_metadata.session_key == "alpha"
    assert all("nested_dialogues" not in entry for entry in dumped["entries"])


def test_session_metadata_ignores_unknown_keys() -> None:
    payload = {
        "session_id": "sess_003",
        "metadata": {
            "session_key": "alpha",
            "session_type": "main",
            "linked_session_keys": ["beta"],
            "extra": "ignored",
        },
    }

    session = Session.model_validate(payload)
    metadata = session.session_metadata

    assert metadata.session_key == "alpha"
    assert metadata.session_type == "main"
    assert metadata.linked_session_keys == ["beta"]
    assert not hasattr(metadata, "extra")


def test_session_metadata_validates_linked_session_keys_type() -> None:
    payload = {
        "session_id": "sess_004",
        "metadata": {
            "session_key": "gamma",
            "linked_session_keys": "not-a-list",
        },
    }

    session = Session.model_validate(payload)

    with pytest.raises(ValidationError):
        _ = session.session_metadata
