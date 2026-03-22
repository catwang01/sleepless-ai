from __future__ import annotations

from abc import ABC
from abc import abstractmethod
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


class Channel(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        pass

    @abstractmethod
    def connect(self) -> None:
        pass

    @abstractmethod
    def disconnect(self) -> None:
        pass

    @abstractmethod
    def send_message(self, message: ChannelMessage) -> dict[str, Any]:
        pass

    @abstractmethod
    def on_message(self, raw_message: dict[str, Any]) -> ChannelMessage:
        pass
