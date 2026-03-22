from __future__ import annotations

from abc import ABC
from abc import abstractmethod
from typing import Any

from channels.message import ChannelMessage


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
