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


def _resolve_chat_callable() -> Any:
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


def chat_with_json_extraction(model: str, messages: list, temperature: float = 0.7, **kwargs) -> tuple:
    request_kwargs = {"model": model, "messages": messages, "temperature": temperature, **kwargs}
    response = _resolve_chat_callable()(**request_kwargs)
    content = _extract_response_text(response)
    think_segments = [segment.strip() for segment in THINK_TAG_RE.findall(content)]

    if not think_segments:
        return response, None

    parsed_results: list[Any] = []
    for segment in think_segments:
        parsed = parse_response(segment)
        if "data" in parsed:
            parsed_results.append(parsed["data"])
        else:
            parsed_results.append(parsed)

    if len(parsed_results) == 1:
        return response, parsed_results[0]
    return response, parsed_results
