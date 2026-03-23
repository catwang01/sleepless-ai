from __future__ import annotations

import json
import re
from typing import Any

try:
    from openai import chat as openai_chat
except ImportError:  # pragma: no cover - exercised via runtime environments without openai
    openai_chat = None


THINK_TAG_RE = re.compile(r"<think>(.*?)</think>", flags=re.IGNORECASE | re.DOTALL)
THINKING_LINE_RE = re.compile(r"(?im)^\s*thinking\s*:\s*(.+)$")


def _extract_response_text(response: Any) -> str:
    choices = getattr(response, "choices", None)
    if not choices:
        return ""

    first_choice = choices[0]
    message = getattr(first_choice, "message", None)
    if message is None and isinstance(first_choice, dict):
        message = first_choice.get("message")

    content = getattr(message, "content", None)
    if content is None and isinstance(message, dict):
        content = message.get("content")

    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for item in content:
            if isinstance(item, str):
                chunks.append(item)
                continue
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    chunks.append(text)
        return "".join(chunks)
    return ""


def _resolve_chat_callable(client: Any | None = None) -> Any:
    if client is not None:
        completions = getattr(getattr(client, "chat", None), "completions", None)
        if completions is None:
            raise AttributeError("Provided client does not expose chat.completions")
    else:
        if openai_chat is None:
            raise RuntimeError("openai package is required to call chat completions")
        completions = openai_chat.completions

    chat_method = getattr(completions, "chat", None)
    if callable(chat_method):
        return chat_method

    create_method = getattr(completions, "create", None)
    if callable(create_method):
        return create_method

    raise AttributeError("Neither chat.completions.chat nor chat.completions.create is available")


def _to_jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_jsonable(item) for item in value]

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _to_jsonable(model_dump())
        except TypeError:
            pass

    value_dict = getattr(value, "__dict__", None)
    if isinstance(value_dict, dict):
        return _to_jsonable(value_dict)

    return str(value)


def _emit_llm_json(event: str, payload: dict[str, Any]) -> None:
    body = {"event": event, **payload}
    print(json.dumps(body, ensure_ascii=False, default=str))


def call_chat_completions(
    *,
    model: str,
    messages: list,
    client: Any | None = None,
    temperature: float | None = None,
    **kwargs: Any,
) -> Any:
    request_kwargs: dict[str, Any] = {"model": model, "messages": messages, **kwargs}
    if temperature is not None:
        request_kwargs["temperature"] = temperature
    _emit_llm_json("llm_request", {"model": model, "messages": _to_jsonable(messages)})
    response = _resolve_chat_callable(client=client)(**request_kwargs)
    _emit_llm_json("llm_response", {"model": model, "response": _to_jsonable(response)})
    return response


def extract_response_text(response: Any) -> str:
    return _extract_response_text(response)


def parse_response(response: str) -> dict[str, Any]:
    if not isinstance(response, str):
        response = str(response)

    try:
        payload = json.loads(response)
    except (json.JSONDecodeError, TypeError, ValueError):
        payload = None

    if isinstance(payload, dict):
        thinking = payload.get("thinking")
        return {
            "thinking": thinking if isinstance(thinking, str) else "",
            "data": payload.get("data", payload),
        }

    think_segments = [segment.strip() for segment in THINK_TAG_RE.findall(response) if segment.strip()]
    text_without_think_tags = THINK_TAG_RE.sub("", response)

    thinking_line_matches = [line.strip() for line in THINKING_LINE_RE.findall(text_without_think_tags) if line.strip()]
    text_without_thinking_lines = THINKING_LINE_RE.sub("", text_without_think_tags)

    thinking_parts = [*think_segments, *thinking_line_matches]
    thinking = "\n".join(part for part in thinking_parts if part).strip()
    text = text_without_thinking_lines.strip()

    return {"thinking": thinking, "text": text}


def _parse_json_object_from_text(text: str) -> dict[str, Any] | None:
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped:
        return None
    try:
        payload = json.loads(stripped)
    except (json.JSONDecodeError, TypeError, ValueError):
        payload = None
    if isinstance(payload, dict):
        return payload

    in_string = False
    escape_next = False
    depth = 0
    start_index: int | None = None

    for index, char in enumerate(stripped):
        if in_string:
            if escape_next:
                escape_next = False
                continue
            if char == "\\":
                escape_next = True
                continue
            if char == '"':
                in_string = False
            continue

        if char == '"' and depth > 0:
            in_string = True
            continue

        if char == "{":
            if depth == 0:
                start_index = index
            depth += 1
            continue

        if char == "}" and depth > 0:
            depth -= 1
            if depth == 0 and start_index is not None:
                candidate = stripped[start_index : index + 1]
                try:
                    nested_payload = json.loads(candidate)
                except (json.JSONDecodeError, TypeError, ValueError):
                    start_index = None
                    continue
                if isinstance(nested_payload, dict):
                    return nested_payload
                start_index = None

    return None


def chat_with_json_extraction(
    model: str,
    messages: list,
    temperature: float = 0.7,
    client: Any | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    response = call_chat_completions(
        model=model,
        messages=messages,
        temperature=temperature,
        client=client,
        **kwargs,
    )
    content = _extract_response_text(response)
    parsed_payload = parse_response(content)
    if not isinstance(parsed_payload, dict):
        return {"response": response, "thinking": "", "text": content}

    thinking = parsed_payload.get("thinking")
    result: dict[str, Any] = {"response": response, "thinking": thinking if isinstance(thinking, str) else ""}
    if "data" in parsed_payload:
        result["data"] = parsed_payload["data"]
        return result

    text = parsed_payload.get("text")
    parsed_text_data = _parse_json_object_from_text(text)
    if parsed_text_data is not None:
        result["data"] = parsed_text_data
        return result

    result["text"] = text.strip() if isinstance(text, str) else ""
    return result
