from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Session(BaseModel):
    """Top-level session payload used in conversation logs/API response."""

    model_config = ConfigDict(extra="ignore")

    id: str | None = Field(default=None)
    user_id: str | None = Field(default=None)
    token: str | None = Field(default=None)
    expires_at: datetime | None = Field(default=None)
    missing: bool = Field(default=False)
