from __future__ import annotations

from typing import Any, Protocol

from .conversation import ConversationView


class ConversationRenderer(Protocol):
    def render(self, data: ConversationView) -> Any:
        ...


class WebConversationRenderer:
    """JSON-friendly renderer for browser clients."""

    def render(self, data: ConversationView) -> dict[str, Any]:
        return data.model_dump(mode="python")


class TuiConversationRenderer:
    """Terminal renderer for the shared conversation view."""

    def render(self, data: ConversationView) -> str:
        lines: list[str] = []
        lines.append(f"Goal: {data.goal}")
        lines.append(f"Repo: {data.repo_path}")
        lines.append(f"Status: {data.status}")
        if data.codex_session_id:
            lines.append(f"Codex Session: {data.codex_session_id}")
        if data.sla_session_id:
            lines.append(f"SLA Session: {data.sla_session_id}")
        lines.append(f"Created: {data.created_at}")
        lines.append(f"Total rounds: {len(data.rounds)}")
        lines.append("")
        for round_item in data.rounds:
            lines.append(f"[Round {round_item.round}] codex rc={round_item.codex_returncode}")
            for message in round_item.messages:
                role = message.role or "unknown"
                timestamp = f" ({message.timestamp})" if message.timestamp else ""
                lines.append(f"  - {role}{timestamp}:")
                for content_line in message.content.splitlines() or [""]:
                    lines.append(f"    {content_line}")
            lines.append("")
        return "\n".join(lines).rstrip()
