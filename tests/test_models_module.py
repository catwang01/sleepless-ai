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
        "messages": [
            {
                "role": "user",
                "content": "hello",
                "timestamp": "2026-03-21T00:00:00+00:00",
            },
            {
                "role": "assistant",
                "content": "hi there",
                "timestamp": "2026-03-21T00:01:00+00:00",
            },
        ],
        "created_at": "2026-03-21T00:00:00+00:00",
        "updated_at": "2026-03-21T00:01:00+00:00",
        "status": "done",
    }

    session = Session.model_validate(payload)
    dumped = session.model_dump(mode="json", exclude_none=True)

    assert dumped["session_id"] == "sess_001"
    assert dumped["user_id"] == "user_001"
    assert dumped["status"] == "done"
    assert len(dumped["messages"]) == 2
    assert dumped["messages"][0]["role"] == "user"


def test_session_model_accepts_legacy_id_field() -> None:
    session = Session.model_validate({"id": "sess_legacy_001", "status": "running"})

    assert session.session_id == "sess_legacy_001"
