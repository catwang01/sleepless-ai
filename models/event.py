from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class EventType(str, Enum):
    MERGE = "merge"
    EXIT = "exit"
    TASK = "task"
    BUILD = "build"
    DEPLOY = "deploy"


class Event(BaseModel):
    """Generic domain event envelope used by the queue."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid4()))
    type: EventType
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    priority: int = 0


class MergeEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    branch: str
    target_branch: str = "main"
    message: str | None = None


class ExitEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: int = 0
    reason: str | None = None


class TaskEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    task_name: str
    params: dict[str, Any] = Field(default_factory=dict)
