from __future__ import annotations

import asyncio
from typing import Any

from channels.feishu.client import FeishuClient
from channels.feishu.client import FeishuClientError
from channels.feishu.models import AppCardContent
from channels.feishu.models import AppMessage
from channels.feishu.models import AppPostContent
from channels.feishu.models import AppTextContent
from channels.feishu.models import WebhookTextContent
from channels.feishu.models import WebhookTextMessage


class FeishuBotError(FeishuClientError):
    pass


class FeishuBot:
    def __init__(
        self,
        *,
        webhook_url: str | None = None,
        app_id: str | None = None,
        app_secret: str | None = None,
        client: FeishuClient | None = None,
    ) -> None:
        self.webhook_url = webhook_url
        self.app_id = app_id
        self.app_secret = app_secret
        self.client = client or FeishuClient()

    def send_webhook_text(self, text: str) -> dict[str, Any]:
        if not self.webhook_url:
            raise FeishuBotError("webhook_url is required for webhook messaging")
        payload = WebhookTextMessage(content=WebhookTextContent(text=text)).model_dump(mode="json")
        return self.client.request_json("POST", self.webhook_url, json_body=payload)

    async def asend_webhook_text(self, text: str) -> dict[str, Any]:
        return await asyncio.to_thread(self.send_webhook_text, text)

    def send_app_text(self, receive_id: str, text: str, *, receive_id_type: str = "open_id") -> dict[str, Any]:
        content = AppTextContent(text=text).model_dump(mode="json")
        message = AppMessage(receive_id=receive_id, msg_type="text", content=content)
        return self.send_app_message(message, receive_id_type=receive_id_type)

    def send_app_post(
        self,
        receive_id: str,
        post_content: AppPostContent | dict[str, Any],
        *,
        receive_id_type: str = "open_id",
    ) -> dict[str, Any]:
        parsed = (
            post_content.model_dump(mode="json")
            if isinstance(post_content, AppPostContent)
            else AppPostContent.model_validate(post_content).model_dump(mode="json")
        )
        message = AppMessage(receive_id=receive_id, msg_type="post", content=parsed)
        return self.send_app_message(message, receive_id_type=receive_id_type)

    def send_app_card(
        self,
        receive_id: str,
        card_content: AppCardContent | dict[str, Any],
        *,
        receive_id_type: str = "open_id",
    ) -> dict[str, Any]:
        parsed = (
            card_content.model_dump(mode="json")
            if isinstance(card_content, AppCardContent)
            else AppCardContent.model_validate(card_content).model_dump(mode="json")
        )
        message = AppMessage(receive_id=receive_id, msg_type="interactive", content=parsed)
        return self.send_app_message(message, receive_id_type=receive_id_type)

    def send_app_message(self, message: AppMessage, *, receive_id_type: str = "open_id") -> dict[str, Any]:
        if not self.app_id or not self.app_secret:
            raise FeishuBotError("app_id and app_secret are required for app messaging")

        token = self.client.get_tenant_access_token(self.app_id, self.app_secret)
        url = f"{self.client.base_url}/open-apis/im/v1/messages"
        headers = {"Authorization": f"Bearer {token}"}
        return self.client.request_json(
            "POST",
            url,
            headers=headers,
            json_body=message.to_payload(),
            params={"receive_id_type": receive_id_type},
        )

    async def asend_app_message(self, message: AppMessage, *, receive_id_type: str = "open_id") -> dict[str, Any]:
        return await asyncio.to_thread(self.send_app_message, message, receive_id_type=receive_id_type)

