from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class SessionNestedDialogue(BaseModel):
    """Nested dialogue item between main agent and subagent."""

    model_config = ConfigDict(extra="ignore")

    role: str
    content: str
    timestamp: datetime | None = Field(default=None)
    system_state: dict[str, Any] = Field(default_factory=dict)


class SessionEntry(BaseModel):
    """One entry in the session dictionary."""

    model_config = ConfigDict(extra="ignore")

    role: str
    content: str
    timestamp: datetime | None = Field(default=None)
    system_state: dict[str, Any] = Field(default_factory=dict)
    nested_dialogues: dict[str, SessionNestedDialogue] = Field(default_factory=dict)


class Session(BaseModel):
    """Complete payload for a single conversation session."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    session_id: str | None = Field(default=None, validation_alias=AliasChoices("session_id", "id"))
    user_id: str | None = Field(default=None)
    entries: dict[str, SessionEntry] = Field(default_factory=dict)
    created_at: datetime | None = Field(default=None)
    updated_at: datetime | None = Field(default=None)
    status: str | None = Field(default=None)
    metadata: dict[str, Any] = Field(default_factory=dict)
