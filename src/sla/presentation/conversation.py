from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MessageView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str
    content: str
    timestamp: str | None = Field(default=None)


class RoundView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    round: int
    codex_returncode: int | None
    messages: list[MessageView]


class ConversationView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    created_at: str
    repo_path: str
    goal: str
    status: str
    codex_session_id: str | None = None
    sla_session_id: str | None = None
    max_rounds: int
    codex_token_usage_total: dict[str, int]
    rounds: list[RoundView]


def _fallback_messages(round_record: dict[str, Any]) -> list[dict[str, Any]]:
    codex_content = round_record.get("codex_final_message") or round_record.get("codex_stderr_tail") or "[empty]"
    task = round_record.get("task") or ""
    decision = round_record.get("judge_decision") or {}
    return [
        {"role": "user", "content": task},
        {"role": "main agent", "content": codex_content},
        {"role": "main agent", "content": json.dumps(decision, ensure_ascii=False)},
    ]


def _normalize_messages(round_record: dict[str, Any]) -> list[MessageView]:
    messages = round_record.get("messages")
    if not isinstance(messages, list) or not messages:
        messages = _fallback_messages(round_record)

    normalized: list[MessageView] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        content = message.get("content")
        text = str(content) if content is not None else "[empty]"
        timestamp = message.get("timestamp")
        normalized.append(MessageView(role=role, content=text, timestamp=str(timestamp) if timestamp else None))

    return normalized or [MessageView(role="system", content="[empty]", timestamp=None)]


def build_conversation_view(
    *,
    created_at: str,
    repo_path: str,
    goal: str,
    status: str,
    codex_session_id: str | None = None,
    sla_session_id: str | None = None,
    max_rounds: int,
    codex_token_usage_total: dict[str, int],
    rounds: list[dict[str, Any]],
) -> ConversationView:
    round_views: list[RoundView] = []
    for round_record in rounds:
        round_number = int(round_record.get("round") or (len(round_views) + 1))
        returncode_value = round_record.get("codex_returncode")
        returncode = returncode_value if isinstance(returncode_value, int) else None
        round_views.append(
            RoundView(
                round=round_number,
                codex_returncode=returncode,
                messages=_normalize_messages(round_record),
            )
        )

    return ConversationView(
        created_at=created_at,
        repo_path=repo_path,
        goal=goal,
        status=status,
        codex_session_id=codex_session_id,
        sla_session_id=sla_session_id,
        max_rounds=max_rounds,
        codex_token_usage_total=codex_token_usage_total,
        rounds=round_views,
    )
