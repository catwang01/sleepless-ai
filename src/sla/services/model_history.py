from __future__ import annotations

from typing import Any


class ModelHistoryManager:
    def __init__(self, *, max_messages: int = 20) -> None:
        self._max_messages = max(1, int(max_messages))
        self._messages: list[dict[str, str]] = []

    @property
    def max_messages(self) -> int:
        return self._max_messages

    def configure(self, *, max_messages: int) -> None:
        self._max_messages = max(1, int(max_messages))
        self._trim()

    def add_message(self, *, role: str, content: str) -> None:
        normalized_role = (role or "").strip()
        normalized_content = (content or "").strip()
        if not normalized_role or not normalized_content:
            return
        self._messages.append({"role": normalized_role, "content": normalized_content})
        self._trim()

    def add_messages(self, messages: list[dict[str, Any]]) -> None:
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            content = message.get("content")
            if isinstance(role, str) and isinstance(content, str):
                self.add_message(role=role, content=content)

    def get_recent(self, count: int | None = None) -> list[dict[str, str]]:
        if count is None:
            subset = self._messages
        else:
            limit = max(0, int(count))
            subset = self._messages[-limit:] if limit else []
        return [dict(item) for item in subset]

    def clear(self) -> None:
        self._messages.clear()

    def _trim(self) -> None:
        if len(self._messages) > self._max_messages:
            self._messages = self._messages[-self._max_messages :]
