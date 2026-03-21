from __future__ import annotations

from codex_supervisor.config import ManagerConfig as ConfigManagerConfig
from codex_supervisor.config import ProxyConfig as ConfigProxyConfig
from codex_supervisor.config import SupervisorConfig as ConfigSupervisorConfig
from codex_supervisor.config import WorkersConfig as ConfigWorkersConfig
from codex_supervisor.models import ManagerConfig, ProxyConfig, SupervisorConfig, WorkersConfig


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
