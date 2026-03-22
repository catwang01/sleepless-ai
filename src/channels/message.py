from __future__ import annotations

from datetime import UTC
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from pydantic import Field


class ChannelMessage(BaseModel):
    channel: str
    message_type: str = "text"
    content: str | dict[str, Any]
    sender_id: str | None = None
    recipient_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))

