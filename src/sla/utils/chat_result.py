from __future__ import annotations

import json
from typing import Any


def extract_visible_text(chat_result: dict[str, Any]) -> str:
    response = chat_result.get("response")
    raw_content = (response.choices[0].message.content or "").strip() if response is not None else ""

    text_value = chat_result.get("text")
    if isinstance(text_value, str) and text_value.strip():
        return text_value.strip()

    if "data" in chat_result:
        data_value = chat_result.get("data")
        if isinstance(data_value, (dict, list)):
            return json.dumps(data_value, ensure_ascii=False)
        if data_value is not None:
            return str(data_value).strip()

    return raw_content


__all__ = ["extract_visible_text"]

