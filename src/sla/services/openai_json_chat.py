from __future__ import annotations

import json
import re
from typing import Any

try:
    from openai import chat as openai_chat
except ImportError:  # pragma: no cover - exercised via runtime environments without openai
    openai_chat = None


THINK_TAG_RE = re.compile(r"<think>(.*?)</think>", flags=re.IGNORECASE | re.DOTALL)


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


def chat_with_json_extraction(model: str, messages: list, temperature: float = 0.7, **kwargs) -> tuple:
    request_kwargs = {"model": model, "messages": messages, "temperature": temperature, **kwargs}
    response = _resolve_chat_callable()(**request_kwargs)
    content = _extract_response_text(response)
    think_segments = [segment.strip() for segment in THINK_TAG_RE.findall(content)]

    if not think_segments:
        return response, None

    if len(think_segments) == 1:
        return response, json.loads(think_segments[0])

    return response, [json.loads(segment) for segment in think_segments]
