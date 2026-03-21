from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class CommandHandling:
    matched: bool
    action: str | None = None
    payload: Optional[str] = None
