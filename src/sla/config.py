from __future__ import annotations

from pathlib import Path

import json5
from pydantic import ValidationError

from sla.domain.supervisor_config import NotificationConfig, ManagerConfig, ProxyConfig, SupervisorConfig, WorkersConfig


def resolve_commit_message_model(
    manager_model: str | None,
    manager_models: list[str] | None,
    *,
    default: str = "gpt-5.4-mini",
) -> str:
    if isinstance(manager_model, str) and manager_model.strip():
        return manager_model.strip()
    for model in manager_models or []:
        if isinstance(model, str) and model.strip():
            return model.strip()
    return default


def load_supervisor_config(path: Path | None) -> SupervisorConfig:
    if path is None:
        return SupervisorConfig()

    text = path.read_text(encoding="utf-8")
    data = json5.loads(text)
    if not isinstance(data, dict):
        raise ValueError("config must be a JSON object")

    try:
        return SupervisorConfig.from_dict(data)
    except ValidationError as exc:
        raise ValueError(f"invalid config: {exc}") from exc


__all__ = [
    "ProxyConfig",
    "WorkersConfig",
    "ManagerConfig",
    "NotificationConfig",
    "SupervisorConfig",
    "load_supervisor_config",
    "resolve_commit_message_model",
]
