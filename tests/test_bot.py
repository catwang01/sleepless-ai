from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import requests

from feishu_bot import AppMessage
from feishu_bot import FeishuBot
from feishu_bot import FeishuBotError


def _resp(status_code: int = 200, payload: dict | None = None, text: str = "") -> SimpleNamespace:
    body = payload or {"code": 0, "msg": "ok"}

    def raise_for_status() -> None:
        if status_code >= 400:
            raise requests.HTTPError(f"status={status_code}")

    return SimpleNamespace(
        status_code=status_code,
        text=text or json.dumps(body),
        json=lambda: body,
        raise_for_status=raise_for_status,
    )


def test_send_webhook_text_success() -> None:
    calls: list[dict] = []

    class DummySession:
        def request(self, **kwargs):
            calls.append(kwargs)
            return _resp(payload={"code": 0, "msg": "ok"})

    bot = FeishuBot(webhook_url="https://example.com/hook", session=DummySession())
    result = bot.send_webhook_text("hello")

    assert result["code"] == 0
    assert calls[0]["method"] == "POST"
    assert calls[0]["url"] == "https://example.com/hook"
    assert calls[0]["json"] == {"msg_type": "text", "content": {"text": "hello"}}


def test_send_app_message_refreshes_token_once() -> None:
    calls: list[dict] = []

    class DummySession:
        def request(self, **kwargs):
            calls.append(kwargs)
            if kwargs["url"].endswith("/tenant_access_token/internal"):
                return _resp(payload={"code": 0, "tenant_access_token": "token_1", "expire": 7200})
            return _resp(payload={"code": 0, "data": {"message_id": "om_1"}})

    bot = FeishuBot(app_id="app", app_secret="secret", session=DummySession())
    msg = AppMessage(receive_id="ou_xxx", msg_type="text", content={"text": "hello"})
    first = bot.send_app_message(msg)
    second = bot.send_app_message(msg)

    assert first["code"] == 0
    assert second["code"] == 0
    token_calls = [c for c in calls if c["url"].endswith("/tenant_access_token/internal")]
    message_calls = [c for c in calls if c["url"].endswith("/im/v1/messages")]
    assert len(token_calls) == 1
    assert len(message_calls) == 2
    assert message_calls[0]["headers"]["Authorization"] == "Bearer token_1"
    assert message_calls[0]["params"] == {"receive_id_type": "open_id"}


def test_send_app_card_and_post_content_encoded_as_json_string() -> None:
    calls: list[dict] = []

    class DummySession:
        def request(self, **kwargs):
            calls.append(kwargs)
            if kwargs["url"].endswith("/tenant_access_token/internal"):
                return _resp(payload={"code": 0, "tenant_access_token": "token_1", "expire": 7200})
            return _resp(payload={"code": 0, "data": {"message_id": "om_2"}})

    bot = FeishuBot(app_id="app", app_secret="secret", session=DummySession())
    bot.send_app_post(
        "ou_xxx",
        {
            "zh_cn": {
                "title": "标题",
                "content": [[{"tag": "text", "text": "正文"}]],
            }
        },
    )
    bot.send_app_card("ou_xxx", {"config": {"wide_screen_mode": True}, "elements": []})

    message_calls = [c for c in calls if c["url"].endswith("/im/v1/messages")]
    assert len(message_calls) == 2
    assert isinstance(message_calls[0]["json"]["content"], str)
    assert isinstance(message_calls[1]["json"]["content"], str)


def test_retry_on_server_error_then_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    class DummySession:
        def request(self, **kwargs):
            del kwargs
            calls.append(1)
            if len(calls) == 1:
                return _resp(status_code=500, payload={"code": 0}, text="internal")
            return _resp(payload={"code": 0, "msg": "ok"})

    bot = FeishuBot(webhook_url="https://example.com/hook", session=DummySession(), max_retries=2)
    monkeypatch.setattr(bot, "_sleep_before_retry", lambda attempt: None)

    result = bot.send_webhook_text("retry")
    assert result["code"] == 0
    assert len(calls) == 2


def test_raise_when_retries_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    class DummySession:
        def request(self, **kwargs):
            del kwargs
            return _resp(status_code=503, payload={"code": 0}, text="service unavailable")

    bot = FeishuBot(webhook_url="https://example.com/hook", session=DummySession(), max_retries=2)
    monkeypatch.setattr(bot, "_sleep_before_retry", lambda attempt: None)

    with pytest.raises(FeishuBotError):
        bot.send_webhook_text("will fail")


@pytest.mark.asyncio
async def test_asend_webhook_text() -> None:
    class DummySession:
        def request(self, **kwargs):
            del kwargs
            return _resp(payload={"code": 0, "msg": "ok"})

    bot = FeishuBot(webhook_url="https://example.com/hook", session=DummySession())
    result = await bot.asend_webhook_text("hello async")
    assert result["code"] == 0
