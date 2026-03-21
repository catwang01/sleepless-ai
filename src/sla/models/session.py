from __future__ import annotations

from datetime import datetime

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class SessionMessage(BaseModel):
    """Message entry stored inside a conversation session payload."""

    model_config = ConfigDict(extra="ignore")

    role: str
    content: str
    timestamp: datetime | None = Field(default=None)


class Session(BaseModel):
    """Top-level session payload that represents one complete conversation."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    session_id: str | None = Field(default=None, validation_alias=AliasChoices("session_id", "id"))
    user_id: str | None = Field(default=None)
    messages: list[SessionMessage] = Field(default_factory=list)
    created_at: datetime | None = Field(default=None)
    updated_at: datetime | None = Field(default=None)
    status: str | None = Field(default=None)
    missing: bool = Field(default=False)
