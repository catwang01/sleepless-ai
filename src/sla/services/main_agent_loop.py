from __future__ import annotations

import json
import logging
from typing import Any

from .openai_json_chat import chat_with_json_extraction
from .session_manager import SessionManager


class MainAgentLoop:
    def __init__(
        self,
        *,
        client: Any,
        manager_model: str,
        system_prompt: str,
        session_manager: SessionManager | None = None,
        codex_session_manager: SessionManager | None = None,
        session_limit: int = 8,
        codex_session_limit: int = 8,
        logger: logging.Logger | None = None,
    ) -> None:
        self.client = client
        self.manager_model = manager_model
        self.system_prompt = system_prompt
        self.user_session_manager = session_manager or SessionManager(max_messages=30)
        # Backward-compatible alias for existing call sites/tests.
        self.session_manager = self.user_session_manager
        self.codex_session_manager = codex_session_manager or SessionManager(max_messages=30)
        self.session_limit = session_limit
        self.codex_session_limit = codex_session_limit
        self.logger = logger or logging.getLogger(__name__)
        self.goal: str = ""
        self.current_message: str = ""

    @staticmethod
    def _extract_visible_text(chat_result: dict[str, Any]) -> str:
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

    def explain_user_message(self, *, user_message: str, goal: str | None = None) -> str:
        resolved_goal = goal if isinstance(goal, str) and goal.strip() else user_message
        self.goal = resolved_goal
        payload = {
            "goal": resolved_goal,
            "user_message": user_message,
        }
        user_content = json.dumps(payload, ensure_ascii=False)
        messages = [{"role": "system", "content": self.system_prompt}]
        messages.extend(self.user_session_manager.get_recent(self.session_limit))
        messages.append({"role": "user", "content": user_content})
        try:
            chat_result = chat_with_json_extraction(
                client=self.client,
                model=self.manager_model,
                messages=messages,
                temperature=0,
            )
            rewritten = self._extract_visible_text(chat_result).strip()
            result = rewritten or user_message
            self.user_session_manager.add_messages(
                [
                    {"role": "user", "content": user_content},
                    {"role": "assistant", "content": result},
                ]
            )
            self.current_message = result
            return result
        except Exception:
            self.logger.exception("Main agent message rewrite failed, fallback to user message")
            self.current_message = user_message
            return user_message

    def set_current_message(self, message: str) -> None:
        self.current_message = message

    def record_codex_exchange(self, *, codex_task: str, codex_result: dict[str, Any]) -> None:
        output = ""
        final_message = codex_result.get("final_message")
        if isinstance(final_message, str) and final_message.strip():
            output = final_message.strip()
        else:
            stderr = codex_result.get("stderr")
            if isinstance(stderr, str) and stderr.strip():
                output = "\n".join(stderr.splitlines()[-20:]).strip()
        if not output:
            output = "[no-codex-output]"
        self.codex_session_manager.add_messages(
            [
                {"role": "user", "content": (codex_task or "").strip()},
                {"role": "assistant", "content": output},
            ]
        )

    def reset_round_state(self) -> None:
        self.goal = ""
        self.current_message = ""
        self.user_session_manager.clear()
        self.codex_session_manager.clear()

    def get_user_history(self, count: int | None = None) -> list[dict[str, str]]:
        return self.user_session_manager.get_recent(count if count is not None else self.session_limit)

    def get_codex_history(self, count: int | None = None) -> list[dict[str, str]]:
        return self.codex_session_manager.get_recent(count if count is not None else self.codex_session_limit)
