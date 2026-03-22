from __future__ import annotations

import asyncio
import time
from typing import Any

import requests

from feishu_bot.models import AppCardContent
from feishu_bot.models import AppMessage
from feishu_bot.models import AppPostContent
from feishu_bot.models import AppTextContent
from feishu_bot.models import TokenResponse
from feishu_bot.models import WebhookTextContent
from feishu_bot.models import WebhookTextMessage


class FeishuBotError(RuntimeError):
    pass


class FeishuBot:
    def __init__(
        self,
        *,
        webhook_url: str | None = None,
        app_id: str | None = None,
        app_secret: str | None = None,
        base_url: str = "https://open.feishu.cn",
        timeout: float = 10.0,
        max_retries: int = 3,
        retry_backoff: float = 0.5,
        session: requests.Session | None = None,
    ) -> None:
        self.webhook_url = webhook_url
        self.app_id = app_id
        self.app_secret = app_secret
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self.session = session or requests.Session()

        self._tenant_access_token: str | None = None
        self._token_expires_at: float = 0.0

    def send_webhook_text(self, text: str) -> dict[str, Any]:
        if not self.webhook_url:
            raise FeishuBotError("webhook_url is required for webhook messaging")

        payload = WebhookTextMessage(content=WebhookTextContent(text=text)).model_dump(mode="json")
        return self._request_json("POST", self.webhook_url, json_body=payload)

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
        token = self._get_tenant_access_token()
        url = f"{self.base_url}/open-apis/im/v1/messages"
        headers = {"Authorization": f"Bearer {token}"}
        return self._request_json(
            "POST",
            url,
            headers=headers,
            json_body=message.to_payload(),
            params={"receive_id_type": receive_id_type},
        )

    async def asend_app_message(self, message: AppMessage, *, receive_id_type: str = "open_id") -> dict[str, Any]:
        return await asyncio.to_thread(self.send_app_message, message, receive_id_type=receive_id_type)

    def _get_tenant_access_token(self) -> str:
        if not self.app_id or not self.app_secret:
            raise FeishuBotError("app_id and app_secret are required for app messaging")

        now = time.time()
        if self._tenant_access_token and now < self._token_expires_at:
            return self._tenant_access_token

        token_url = f"{self.base_url}/open-apis/auth/v3/tenant_access_token/internal"
        payload = {"app_id": self.app_id, "app_secret": self.app_secret}
        data = self._request_json("POST", token_url, json_body=payload)

        response = TokenResponse.model_validate(data)
        if response.code != 0:
            raise FeishuBotError(f"failed to get tenant_access_token: {response.code} {response.msg}")

        self._tenant_access_token = response.tenant_access_token
        # Keep a short safety window so we refresh before hard expiration.
        self._token_expires_at = now + max(response.expire - 30, 1)
        return response.tenant_access_token

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        attempt = 0
        last_error: Exception | None = None

        while attempt < self.max_retries:
            attempt += 1
            try:
                response = self.session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    json=json_body,
                    params=params,
                    timeout=self.timeout,
                )

                if response.status_code in {429, 500, 502, 503, 504}:
                    if attempt >= self.max_retries:
                        raise FeishuBotError(
                            f"request failed after retries: HTTP {response.status_code}, body={response.text}"
                        )
                    self._sleep_before_retry(attempt)
                    continue

                response.raise_for_status()
                data = response.json()

                if isinstance(data, dict) and data.get("code", 0) not in {0, None}:
                    raise FeishuBotError(f"feishu api error: code={data.get('code')} msg={data.get('msg', '')}")
                return data
            except requests.RequestException as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    raise FeishuBotError(f"request failed after retries: {exc}") from exc
                self._sleep_before_retry(attempt)

        raise FeishuBotError(f"request failed after retries: {last_error}")

    def _sleep_before_retry(self, attempt: int) -> None:
        time.sleep(self.retry_backoff * attempt)

