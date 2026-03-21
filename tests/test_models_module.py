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
        "turns": [
            {
                "user_message": "hello",
                "ai_reply": "hi there",
                "timestamp": "2026-03-21T00:00:00+00:00",
            },
            {
                "user_message": "how are you?",
                "ai_reply": "all good",
                "timestamp": "2026-03-21T00:01:00+00:00",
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
    assert len(dumped["turns"]) == 2
    assert dumped["turns"][0]["user_message"] == "hello"


def test_session_model_accepts_legacy_id_field() -> None:
    session = Session.model_validate({"id": "sess_legacy_001", "status": "running"})

    assert session.session_id == "sess_legacy_001"
