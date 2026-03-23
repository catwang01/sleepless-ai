from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import requests

from channels.feishu import AppMessage
from channels.feishu import FeishuBot
from channels.feishu import FeishuClient
from channels.feishu import FeishuClientError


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


def test_feishu_client_retry_on_server_error_then_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    class DummySession:
        def request(self, **kwargs):
            del kwargs
            calls.append(1)
            if len(calls) == 1:
                return _resp(status_code=500, payload={"code": 0}, text="internal")
            return _resp(payload={"code": 0, "msg": "ok"})

    client = FeishuClient(session=DummySession(), max_retries=2)
    monkeypatch.setattr(client, "_sleep_before_retry", lambda attempt: None)

    result = client.request_json("POST", "https://example.com/hook", json_body={"hello": "world"})
    assert result["code"] == 0
    assert len(calls) == 2


def test_feishu_client_raise_when_retries_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    class DummySession:
        def request(self, **kwargs):
            del kwargs
            return _resp(status_code=503, payload={"code": 0}, text="service unavailable")

    client = FeishuClient(session=DummySession(), max_retries=2)
    monkeypatch.setattr(client, "_sleep_before_retry", lambda attempt: None)

    with pytest.raises(FeishuClientError):
        client.request_json("POST", "https://example.com/hook", json_body={"foo": "bar"})


def test_feishu_client_rejects_unsupported_http_method() -> None:
    class DummySession:
        def request(self, **kwargs):  # noqa: ANN003
            raise AssertionError("request should not be called for invalid method")

    client = FeishuClient(session=DummySession())

    with pytest.raises(FeishuClientError, match="unsupported HTTP method"):
        client.request_json("TRACE", "https://example.com/hook")


def test_feishu_client_rejects_non_absolute_url() -> None:
    class DummySession:
        def request(self, **kwargs):  # noqa: ANN003
            raise AssertionError("request should not be called for invalid URL")

    client = FeishuClient(session=DummySession())

    with pytest.raises(FeishuClientError, match=r"absolute http\(s\) URL"):
        client.request_json("POST", "/open-apis/im/v1/messages")


def test_feishu_client_normalizes_http_method_before_request() -> None:
    seen_methods: list[str] = []

    class DummySession:
        def request(self, **kwargs):  # noqa: ANN003
            seen_methods.append(kwargs["method"])
            return _resp(payload={"code": 0, "msg": "ok"})

    client = FeishuClient(session=DummySession())
    result = client.request_json("post", "https://example.com/hook")

    assert result["code"] == 0
    assert seen_methods == ["POST"]


def test_feishu_bot_webhook_send_success() -> None:
    calls: list[dict] = []

    class DummySession:
        def request(self, **kwargs):
            calls.append(kwargs)
            return _resp(payload={"code": 0, "msg": "ok"})

    bot = FeishuBot(webhook_url="https://example.com/hook", client=FeishuClient(session=DummySession()))
    result = bot.send_webhook_text("hello")

    assert result["code"] == 0
    assert calls[0]["method"] == "POST"
    assert calls[0]["url"] == "https://example.com/hook"
    assert calls[0]["json"] == {"msg_type": "text", "content": {"text": "hello"}}


def test_feishu_bot_app_message_refreshes_token_once() -> None:
    calls: list[dict] = []

    class DummySession:
        def request(self, **kwargs):
            calls.append(kwargs)
            if kwargs["url"].endswith("/tenant_access_token/internal"):
                return _resp(payload={"code": 0, "tenant_access_token": "token_1", "expire": 7200})
            return _resp(payload={"code": 0, "data": {"message_id": "om_1"}})

    client = FeishuClient(session=DummySession())
    bot = FeishuBot(app_id="app", app_secret="secret", client=client)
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


@pytest.mark.asyncio
async def test_feishu_bot_async_send_webhook_text() -> None:
    class DummySession:
        def request(self, **kwargs):
            del kwargs
            return _resp(payload={"code": 0, "msg": "ok"})

    bot = FeishuBot(webhook_url="https://example.com/hook", client=FeishuClient(session=DummySession()))
    result = await bot.asend_webhook_text("hello async")
    assert result["code"] == 0
