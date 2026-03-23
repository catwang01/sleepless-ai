from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import sla.services.openai_json_chat as openai_json_chat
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


def test_chat_with_json_extraction_returns_text_json_when_no_think_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return _mock_response("plain response without tags")

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    parsed = chat_with_json_extraction(
        model="gpt-5.4-mini",
        messages=[{"role": "user", "content": "test"}],
        temperature=0.2,
        max_tokens=123,
    )

    response = parsed["response"]
    assert response.choices[0].message.content == "plain response without tags"
    assert parsed["thinking"] == ""
    assert parsed["text"] == "plain response without tags"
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

    parsed = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed["thinking"] == '{"ok": true, "count": 1}'
    assert "data" not in parsed
    assert parsed["text"] == ""


def test_chat_with_json_extraction_parses_all_think_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response("a<think>{\"a\":1}</think>b<think>{\"b\":2}</think>")

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    parsed = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed["thinking"] == '{"a":1}\n{"b":2}'
    assert "data" not in parsed
    assert parsed["text"] == "ab"


def test_chat_with_json_extraction_falls_back_to_text_when_segment_is_not_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response("<think>{not-valid-json}</think>")

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    parsed = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed["thinking"] == "{not-valid-json}"
    assert parsed["text"] == ""


def test_chat_with_json_extraction_parses_json_from_visible_text_after_think(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response('<think>internal chain-of-thought</think>\n{"to":"user","message":"hello"}')

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    parsed = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed["thinking"] == "internal chain-of-thought"
    assert parsed["data"] == {"to": "user", "message": "hello"}


def test_chat_with_json_extraction_parses_json_with_leading_and_trailing_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response(
            "I will delegate this now.\n"
            '{"to":"subagent","message":"Investigate Windows notifications"}\n'
            "Done."
        )

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    parsed = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed["data"] == {
        "to": "subagent",
        "message": "Investigate Windows notifications",
    }


def test_chat_with_json_extraction_parses_json_with_braces_inside_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response(
            "prefix text "
            '{"to":"subagent","message":"Payload includes {example} braces"}'
            " suffix text"
        )

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    parsed = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed["data"] == {
        "to": "subagent",
        "message": "Payload includes {example} braces",
    }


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

    parsed = chat_with_json_extraction(model="gpt-5.4-mini", messages=[])

    assert parsed["thinking"] == '{"via":"chat"}'
    assert "data" not in parsed
    assert parsed["text"] == ""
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


def test_chat_with_json_extraction_emits_json_request_and_response(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fake_create(**kwargs):
        del kwargs
        return _mock_response('{"ok": true}')

    fake_chat_module = SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(openai_json_chat, "openai_chat", fake_chat_module)

    chat_with_json_extraction(
        model="gpt-5.4-mini",
        messages=[{"role": "user", "content": "hello"}],
    )

    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) >= 2

    request_payload = json.loads(lines[0])
    response_payload = json.loads(lines[1])

    assert request_payload["event"] == "llm_request"
    assert request_payload["model"] == "gpt-5.4-mini"
    assert request_payload["messages"] == [{"role": "user", "content": "hello"}]
    assert response_payload["event"] == "llm_response"
    assert response_payload["model"] == "gpt-5.4-mini"
    assert response_payload["response"]["choices"][0]["message"]["content"] == '{"ok": true}'
