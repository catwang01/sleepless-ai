from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SessionStatus(str, Enum):
    ACTIVE = "active"
    MERGED = "merged"
    CLOSED = "closed"


class WorktreeInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    branch: str
    base_branch: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Session(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    worktree: WorktreeInfo | None = None
    status: SessionStatus = SessionStatus.ACTIVE
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, Any] = Field(default_factory=dict)

