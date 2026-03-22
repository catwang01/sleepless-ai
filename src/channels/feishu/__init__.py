from __future__ import annotations

import json
from typing import Any
from typing import Literal

from pydantic import BaseModel
from pydantic import Field

from channels.base import Channel
from channels.feishu.bot import FeishuBot
from channels.feishu.bot import FeishuBotError
from channels.feishu.client import FeishuClient
from channels.feishu.client import FeishuClientError
from channels.feishu.models import AppCardContent
from channels.feishu.models import AppMessage
from channels.feishu.models import AppPostContent
from channels.feishu.models import AppTextContent
from channels.feishu.models import TokenResponse
from channels.feishu.models import WebhookTextContent
from channels.feishu.models import WebhookTextMessage
from channels.message import ChannelMessage


class FeishuChannelConfig(BaseModel):
    name: str = "feishu"
    mode: Literal["webhook", "app"] = "webhook"
    webhook_url: str | None = None
    app_id: str | None = None
    app_secret: str | None = None
    default_receive_id: str | None = None
    receive_id_type: str = "open_id"
    timeout: float = 10.0
    max_retries: int = 3
    retry_backoff: float = 0.5
    enabled: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)


class FeishuChannel(Channel):
    def __init__(self, config: FeishuChannelConfig, bot: FeishuBot | None = None) -> None:
        self.config = config
        self._name = config.name
        self._connected = False
        self._bot = bot or FeishuBot(
            webhook_url=config.webhook_url,
            app_id=config.app_id,
            app_secret=config.app_secret,
            client=FeishuClient(
                timeout=config.timeout,
                max_retries=config.max_retries,
                retry_backoff=config.retry_backoff,
            ),
        )

    @property
    def name(self) -> str:
        return self._name

    def connect(self) -> None:
        if self.config.mode == "webhook" and not self.config.webhook_url:
            raise ValueError("webhook_url is required when Feishu channel mode is webhook")
        if self.config.mode == "app" and (not self.config.app_id or not self.config.app_secret):
            raise ValueError("app_id and app_secret are required when Feishu channel mode is app")
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def send_message(self, message: ChannelMessage) -> dict[str, Any]:
        if not self._connected:
            raise RuntimeError(f"channel '{self.name}' is not connected")

        if self.config.mode == "webhook":
            return self._bot.send_webhook_text(self._content_as_text(message.content))

        receive_id = message.recipient_id or self.config.default_receive_id
        if not receive_id:
            raise ValueError("recipient_id or default_receive_id is required for Feishu app messaging")

        if message.message_type == "text":
            return self._bot.send_app_text(
                receive_id,
                self._content_as_text(message.content),
                receive_id_type=self.config.receive_id_type,
            )
        if message.message_type == "post":
            return self._bot.send_app_post(
                receive_id,
                self._content_as_dict(message.content),
                receive_id_type=self.config.receive_id_type,
            )
        if message.message_type in {"interactive", "card"}:
            return self._bot.send_app_card(
                receive_id,
                self._content_as_dict(message.content),
                receive_id_type=self.config.receive_id_type,
            )
        raise ValueError(f"unsupported Feishu message_type: {message.message_type}")

    def on_message(self, raw_message: dict[str, Any]) -> ChannelMessage:
        event = raw_message.get("event", raw_message)
        message = event.get("message", {})
        sender = event.get("sender", {})
        sender_id = (
            sender.get("sender_id", {}).get("open_id")
            or sender.get("sender_id", {}).get("union_id")
            or sender.get("sender_id", {}).get("user_id")
        )

        message_type = message.get("message_type") or event.get("message_type") or "text"
        raw_content = message.get("content") or event.get("content") or ""
        normalized_content = self._parse_feishu_content(raw_content, message_type)
        internal_type = "card" if message_type == "interactive" else message_type

        return ChannelMessage(
            channel=self.name,
            message_type=internal_type,
            content=normalized_content,
            sender_id=sender_id,
            metadata={
                "chat_id": message.get("chat_id") or event.get("chat_id"),
                "message_id": message.get("message_id") or event.get("message_id"),
                "raw": raw_message,
            },
        )

    @staticmethod
    def _content_as_text(content: str | dict[str, Any]) -> str:
        if isinstance(content, str):
            return content
        if "text" in content and isinstance(content["text"], str):
            return content["text"]
        raise ValueError("text message content must be a string or {'text': str}")

    @staticmethod
    def _content_as_dict(content: str | dict[str, Any]) -> dict[str, Any]:
        if isinstance(content, dict):
            return content
        raise ValueError("post/card message content must be a dict")

    @staticmethod
    def _parse_feishu_content(content: str | dict[str, Any], message_type: str) -> str | dict[str, Any]:
        if isinstance(content, dict):
            return content
        if not isinstance(content, str):
            return str(content)

        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            return content

        if message_type == "text" and isinstance(parsed, dict) and "text" in parsed:
            return parsed["text"]
        return parsed


__all__ = [
    "AppCardContent",
    "AppMessage",
    "AppPostContent",
    "AppTextContent",
    "FeishuBot",
    "FeishuBotError",
    "FeishuChannel",
    "FeishuChannelConfig",
    "FeishuClient",
    "FeishuClientError",
    "TokenResponse",
    "WebhookTextContent",
    "WebhookTextMessage",
]

