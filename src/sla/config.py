from __future__ import annotations

from pathlib import Path

import json5
from pydantic import ValidationError

from sla.domain.supervisor_config import ManagerConfig, ProxyConfig, SupervisorConfig, WorkersConfig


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
    "SupervisorConfig",
    "load_supervisor_config",
]
