from __future__ import annotations

from sla.config import ManagerConfig as ConfigManagerConfig
from sla.config import ProxyConfig as ConfigProxyConfig
from sla.config import SupervisorConfig as ConfigSupervisorConfig
from sla.config import WorkersConfig as ConfigWorkersConfig
from sla.models import ManagerConfig, ProxyConfig, Session, SupervisorConfig, WorkersConfig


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
        "entries": {
            "entry_1": {
                "role": "user",
                "content": "hello",
                "timestamp": "2026-03-21T00:00:00+00:00",
                "system_state": {"phase": "user_input"},
            },
            "entry_2": {
                "role": "main_agent",
                "content": "task for subagent",
                "timestamp": "2026-03-21T00:00:00+00:00",
                "system_state": {"phase": "main_agent_output"},
            },
            "entry_3": {
                "role": "subagent",
                "content": "subagent output",
                "timestamp": "2026-03-21T00:00:30+00:00",
                "system_state": {"phase": "subagent_message"},
                "nested_dialogues": {
                    "dialogue_1": {
                        "role": "main_agent",
                        "content": "step1",
                        "system_state": {"source": "test"},
                    },
                    "dialogue_2": {
                        "role": "subagent",
                        "content": "step1-done",
                        "system_state": {"source": "test"},
                    },
                },
            },
            "entry_4": {
                "role": "main_agent",
                "content": "final response",
                "timestamp": "2026-03-21T00:01:00+00:00",
                "system_state": {"phase": "main_agent_final_response"},
            },
        },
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
    assert dumped["entries"]["entry_1"]["content"] == "hello"
    assert dumped["entries"]["entry_3"]["nested_dialogues"]["dialogue_2"]["content"] == "step1-done"


def test_session_model_accepts_legacy_id_field() -> None:
    session = Session.model_validate({"id": "sess_legacy_001", "status": "running"})

    assert session.session_id == "sess_legacy_001"
