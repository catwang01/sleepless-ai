from __future__ import annotations

import json
import logging
from typing import Any, Callable

from sla.domain.agent_render_queue import AgentRenderObserver, AgentToRenderMessage
from sla.presentation.tui.statusline import _render_statusline, _resolve_statusline_worktree_name
from sla.services.notification_service import send_desktop_notification_with_reason


LOGGER = logging.getLogger(__name__)


class TuiEventObserver(AgentRenderObserver):
    """Presentation observer that renders queue events to terminal/TUI state."""

    def __init__(
        self,
        *,
        runtime_provider: Callable[[], Any],
        active_session_id_provider: Callable[[], str | None],
        set_prompt_statusline: Callable[[str], None],
        clear_prompt_statusline: Callable[[], None],
        output: Callable[[str], None] = print,
    ) -> None:
        self._runtime_provider = runtime_provider
        self._active_session_id_provider = active_session_id_provider
        self._set_prompt_statusline = set_prompt_statusline
        self._clear_prompt_statusline = clear_prompt_statusline
        self._output = output

    def _render_event(self, event: str, payload: dict[str, Any]) -> str | None:
        if event == "plain_text":
            return str(payload.get("text") or "")
        if event == "statusline_update":
            runtime = self._runtime_provider()
            if runtime is None:
                return None
            worktree_name = _resolve_statusline_worktree_name(runtime.repo_path, payload.get("worktree_session"))
            self._set_prompt_statusline(
                _render_statusline(
                    worktree_name,
                    int(payload.get("total_tokens") or 0),
                    self._active_session_id_provider(),
                    "",
                )
            )
            return None
        if event == "statusline_clear":
            self._clear_prompt_statusline()
            return None
        if event == "request_input":
            return None
        if event == "worktree_merged":
            return f"[Worktree] merged by {payload.get('trigger')}: {payload.get('merged_branch')}"
        if event == "worktree_merge_skipped":
            return f"[Worktree] merge skipped by {payload.get('trigger')}: {payload.get('reason')}"
        if event == "worktree_merge_failed":
            return f"[Worktree] merge failed by {payload.get('trigger')}: {payload.get('detail')}"
        if event == "main_agent_message":
            return f"[Main Agent] message for codex:\n{payload.get('message') or ''}"
        if event == "round_message":
            return f"\n[Round {payload.get('round')}] message: {payload.get('message') or ''}"
        if event == "round_codex_returncode":
            return f"[Round {payload.get('round')}] codex returncode: {payload.get('returncode')}"
        if event == "round_codex_final":
            return f"[Round {payload.get('round')}] codex final:\n{payload.get('final') or ''}"
        if event == "round_codex_stderr_tail":
            return f"[Round {payload.get('round')}] codex stderr tail:\n{payload.get('stderr_tail') or ''}"
        if event == "round_codex_actions":
            return f"[Round {payload.get('round')}] codex actions: {payload.get('summary') or ''}"
        if event == "round_codex_tokens":
            return f"[Round {payload.get('round')}] codex tokens: {payload.get('summary') or ''}"
        if event == "round_judge":
            rendered = f"[Round {payload.get('round')}] judge: {payload.get('decision') or ''}"
            runtime = self._runtime_provider()
            if runtime is None or not bool(getattr(runtime, "notifications_enabled", False)):
                return rendered

            decision_payload = payload.get("decision")
            decision: dict[str, Any] = {}
            if isinstance(decision_payload, str) and decision_payload.strip():
                try:
                    parsed = json.loads(decision_payload)
                    if isinstance(parsed, dict):
                        decision = parsed
                except json.JSONDecodeError:
                    decision = {}

            if not bool(decision.get("done")):
                return rendered

            title = "SLA"
            message = "Task is done."
            LOGGER.info("Triggering desktop notification for completed round %s", payload.get("round"))
            sent, reason = send_desktop_notification_with_reason(title=title, message=message)
            if sent:
                LOGGER.info("Desktop notification sent successfully for round %s", payload.get("round"))
                return f"{rendered}\n[Notification] sent: {title} - {message}"
            detail = reason or "unknown error"
            LOGGER.warning("Desktop notification failed for round %s: %s", payload.get("round"), detail)
            return f"{rendered}\n[Notification] failed: {detail}"
        if event == "judge_user_prompt":
            return f"\n[Judge -> User] {payload.get('prompt') or ''}"
        if event == "conversation_log_written":
            return f"Conversation log written to: {payload.get('path')}"
        if event == "conversation_json_endpoint":
            return "Conversation JSON endpoint (when UI is running): /api/conversation"
        return str(payload.get("text") or "")

    def on_event(self, message: AgentToRenderMessage) -> None:
        rendered = self._render_event(message.event, message.payload)
        if rendered is not None:
            self._output(rendered)
