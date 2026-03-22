from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from typing import Callable

from channels.base import Channel
from channels.feishu import FeishuChannel
from channels.feishu import FeishuChannelConfig
from channels.message import ChannelMessage


class MainAgent:
    def __init__(self, channels: dict[str, Channel] | None = None) -> None:
        self._channels: dict[str, Channel] = channels or {}
        self._message_handlers: list[Callable[[ChannelMessage], None]] = []

    @property
    def channels(self) -> dict[str, Channel]:
        return dict(self._channels)

    def add_channel(self, channel: Channel) -> None:
        self._channels[channel.name] = channel

    def remove_channel(self, channel_name: str) -> Channel | None:
        channel = self._channels.pop(channel_name, None)
        if channel:
            channel.disconnect()
        return channel

    def connect_channel(self, channel_name: str) -> None:
        self._get_channel(channel_name).connect()

    def disconnect_channel(self, channel_name: str) -> None:
        self._get_channel(channel_name).disconnect()

    def connect_all(self) -> None:
        for channel in self._channels.values():
            channel.connect()

    def disconnect_all(self) -> None:
        for channel in self._channels.values():
            channel.disconnect()

    def send_message(self, channel_name: str, message: ChannelMessage) -> dict[str, Any]:
        return self._get_channel(channel_name).send_message(message)

    def broadcast(self, message: ChannelMessage, channel_names: list[str] | None = None) -> dict[str, dict[str, Any]]:
        names = channel_names or list(self._channels.keys())
        results: dict[str, dict[str, Any]] = {}
        for name in names:
            results[name] = self.send_message(name, message)
        return results

    def receive_message(self, channel_name: str, raw_message: dict[str, Any]) -> ChannelMessage:
        msg = self._get_channel(channel_name).on_message(raw_message)
        for handler in self._message_handlers:
            handler(msg)
        return msg

    def register_message_handler(self, handler: Callable[[ChannelMessage], None]) -> None:
        self._message_handlers.append(handler)

    def _get_channel(self, channel_name: str) -> Channel:
        if channel_name not in self._channels:
            raise KeyError(f"channel not found: {channel_name}")
        return self._channels[channel_name]

    @classmethod
    def from_config_file(cls, config_path: str | Path) -> MainAgent:
        path = Path(config_path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        channels_payload = payload.get("channels", [])

        channels: dict[str, Channel] = {}
        for item in channels_payload:
            if not item.get("enabled", True):
                continue
            kind = item.get("type")
            if kind == "feishu":
                config = FeishuChannelConfig.model_validate(item)
                channel = FeishuChannel(config)
                channels[channel.name] = channel
                continue
            raise ValueError(f"unsupported channel type in config: {kind}")

        return cls(channels=channels)
