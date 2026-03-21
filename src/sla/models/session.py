from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class SessionTurn(BaseModel):
    """One user/assistant exchange in a session."""

    model_config = ConfigDict(extra="ignore")

    user_message: str
    ai_reply: str
    timestamp: datetime | None = Field(default=None)
    metadata: dict[str, Any] = Field(default_factory=dict)


class Session(BaseModel):
    """Complete payload for a single conversation session."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    session_id: str | None = Field(default=None, validation_alias=AliasChoices("session_id", "id"))
    user_id: str | None = Field(default=None)
    turns: list[SessionTurn] = Field(default_factory=list)
    created_at: datetime | None = Field(default=None)
    updated_at: datetime | None = Field(default=None)
    status: str | None = Field(default=None)
    metadata: dict[str, Any] = Field(default_factory=dict)
    missing: bool = Field(default=False)
