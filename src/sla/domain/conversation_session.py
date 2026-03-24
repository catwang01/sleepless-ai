from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SessionNestedDialogue(BaseModel):
    """Nested dialogue item between main agent and subagent."""

    model_config = ConfigDict(extra="ignore")

    role: str
    content: str
    timestamp: datetime | None = Field(default=None)
    system_state: dict[str, Any] = Field(default_factory=dict)


class SessionEntry(BaseModel):
    """One entry in the session timeline."""

    model_config = ConfigDict(extra="ignore")

    role: str
    content: str
    timestamp: datetime | None = Field(default=None)
    system_state: dict[str, Any] = Field(default_factory=dict)
    nested_dialogues: list[SessionNestedDialogue] = Field(default_factory=list, exclude=True)


class SessionMetadata(BaseModel):
    """Structured metadata for new session writes."""

    model_config = ConfigDict(extra="ignore")

    session_key: str | None = Field(default=None)
    session_type: str | None = Field(default=None)
    linked_session_keys: list[str] = Field(default_factory=list)


class Session(BaseModel):
    """Complete payload for a single conversation session."""

    model_config = ConfigDict(extra="ignore")

    session_id: str | None = Field(default=None)
    user_id: str | None = Field(default=None)
    entries: list[SessionEntry] = Field(default_factory=list)
    created_at: datetime | None = Field(default=None)
    updated_at: datetime | None = Field(default=None)
    status: str | None = Field(default=None)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def session_metadata(self) -> SessionMetadata:
        return SessionMetadata.model_validate(self.metadata)


__all__ = [
    "Session",
    "SessionEntry",
    "SessionNestedDialogue",
    "SessionMetadata",
]
