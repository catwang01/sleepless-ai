from __future__ import annotations

from types import SimpleNamespace

import pytest

from sla.services import openai_json_chat
from sla.services.openai_json_chat import chat_with_json_extraction
from sla.services.openai_json_chat import parse_response


def _mock_response(content: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
            )
        ]
    )


def test_chat_with_json_extraction_returns_none_when_no_think_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return _mock_response("plain response without tags")

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    response, parsed_json = chat_with_json_extraction(
        model="gpt-5.4-mini",
        messages=[{"role": "user", "content": "test"}],
        temperature=0.2,
        max_tokens=123,
    )

    assert response.choices[0].message.content == "plain response without tags"
    assert parsed_json is None
    assert captured == {
        "model": "gpt-5.4-mini",
        "messages": [{"role": "user", "content": "test"}],
        "temperature": 0.2,
        "max_tokens": 123,
    }


def test_chat_with_json_extraction_parses_single_think_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response('<think>{"ok": true, "count": 1}</think>')

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    _, parsed_json = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed_json == {"ok": True, "count": 1}


def test_chat_with_json_extraction_parses_all_think_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response("a<think>{\"a\":1}</think>b<think>{\"b\":2}</think>")

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    _, parsed_json = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed_json == [{"a": 1}, {"b": 2}]


def test_chat_with_json_extraction_falls_back_to_text_when_segment_is_not_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response("<think>{not-valid-json}</think>")

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    _, parsed_json = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed_json == {"thinking": "", "text": "{not-valid-json}"}


def test_chat_with_json_extraction_prefers_chat_method_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_chat(**kwargs):
        del kwargs
        calls.append("chat")
        return _mock_response("<think>{\"via\":\"chat\"}</think>")

    def fake_create(**kwargs):
        del kwargs
        calls.append("create")
        return _mock_response("<think>{\"via\":\"create\"}</think>")

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(chat=fake_chat, create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    _, parsed_json = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed_json == {"via": "chat"}
    assert calls == ["chat"]


def test_parse_response_returns_thinking_and_data_when_valid_json() -> None:
    parsed = parse_response('{"thinking":"analyze this","data":{"ok":true}}')

    assert parsed == {"thinking": "analyze this", "data": {"ok": True}}


def test_parse_response_returns_whole_payload_as_data_when_data_field_is_missing() -> None:
    parsed = parse_response('{"ok": true}')

    assert parsed == {"thinking": "", "data": {"ok": True}}


def test_parse_response_returns_text_when_not_json() -> None:
    parsed = parse_response("<think>private notes</think>\nFinal answer")

    assert parsed == {"thinking": "private notes", "text": "Final answer"}


def test_parse_response_extracts_thinking_line_when_not_json() -> None:
    parsed = parse_response("thinking: plan next step\nvisible text")

    assert parsed == {"thinking": "plan next step", "text": "visible text"}


def test_parse_response_handles_invalid_json_without_raising() -> None:
    parsed = parse_response('{"thinking": "x", }')

    assert parsed == {"thinking": "", "text": '{"thinking": "x", }'}
