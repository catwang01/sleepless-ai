from __future__ import annotations

import json
import logging
from typing import Any

from .openai_json_chat import chat_with_json_extraction
from .session_manager import SessionManager


JUDGE_SYSTEM_PROMPT = """You are a strict reviewer for a coding worker.
You receive:
1) the original goal
2) the latest worker message
3) the latest worker output

Decide whether the worker should continue.
Return JSON only:
{
  "done": boolean,
  "next_task": string,
  "reason": string,
  "allow_merge": boolean,
  "user_prompt": string
}

Rules:
- done=true only when the goal is achieved with no meaningful next action.
- if done=false, next_message must be concrete and actionable.
- allow_merge=true only when the message goal is completely finished and it is safe and desired to merge worktree changes now.
- user_prompt is a concise natural-language message intended to be shown to the end user.
- do not include markdown.
"""
MAIN_AGENT_SYSTEM_PROMPT = """You are the main planning agent for a coding worker.
Rewrite user intent into one concrete message instruction for the worker.
Requirements:
- keep the original intent and constraints;
- make it directly actionable for coding execution;
- if details are missing, include explicit assumptions to proceed;
- output plain text only, no markdown fences.
"""


def judge_next_step(
    client: Any,
    judge_model: str,
    goal: str,
    last_task: str,
    codex_result: dict[str, Any],
    session_manager: SessionManager | None = None,
    session_limit: int = 8,
) -> dict[str, Any]:
    user_payload = {
        "goal": goal,
        "last_task": last_task,
        "codex_returncode": codex_result["returncode"],
        "codex_final_message": codex_result["final_message"],
        "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
    }
    user_content = json.dumps(user_payload, ensure_ascii=False)
    messages = [{"role": "system", "content": JUDGE_SYSTEM_PROMPT}]
    if session_manager is not None:
        messages.extend(session_manager.get_recent(session_limit))
    messages.append({"role": "user", "content": user_content})
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=judge_model,
            response_format={"type": "json_object"},
            messages=messages,
        )
        resp = chat_result.get("response")
        raw_content = (resp.choices[0].message.content or "").strip() if resp is not None else ""
        content = ""
        if isinstance(chat_result, dict):
            text_value = chat_result.get("text")
            if isinstance(text_value, str) and text_value.strip():
                content = text_value.strip()
            elif "data" in chat_result:
                data_value = chat_result.get("data")
                if isinstance(data_value, (dict, list)):
                    content = json.dumps(data_value, ensure_ascii=False)
                elif data_value is not None:
                    content = str(data_value).strip()
        if not content:
            content = raw_content
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).exception("Judge request failed")
        print(f"[Judge] request failed: {type(exc).__name__}: {exc}")
        return {
            "done": False,
            "next_task": "Continue from previous result, fix any blocking errors, and report concrete progress.",
            "reason": f"judge_request_failed: {exc}",
            "allow_merge": False,
            "user_prompt": "Judge request failed. Continue with concrete progress and report blockers.",
        }

    data: dict[str, Any]
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(content[start : end + 1])
            except json.JSONDecodeError:
                data = {}
        else:
            data = {}

    if not isinstance(data.get("done"), bool):
        data["done"] = False
    if not isinstance(data.get("next_task"), str):
        data["next_task"] = "Continue from previous result, fix issues, and move toward finishing the original goal."
    if not isinstance(data.get("reason"), str):
        data["reason"] = "judge_returned_non_json_or_empty"
    if not isinstance(data.get("allow_merge"), bool):
        data["allow_merge"] = False
    if not isinstance(data.get("user_prompt"), str) or not data["user_prompt"].strip():
        if data["done"]:
            data["user_prompt"] = "Task appears complete with no further meaningful action."
        else:
            data["user_prompt"] = f"Continue with next step: {data['next_task']}"
    if session_manager is not None:
        session_manager.add_messages(
            [
                {"role": "user", "content": user_content},
                {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
            ]
        )
    return data


def main_agent_prepare_task(
    client: Any,
    manager_model: str,
    user_task: str,
    goal: str,
    session_manager: SessionManager | None = None,
    session_limit: int = 8,
) -> str:
    payload = {
        "goal": goal,
        "user_task": user_task,
    }
    user_content = json.dumps(payload, ensure_ascii=False)
    messages = [{"role": "system", "content": MAIN_AGENT_SYSTEM_PROMPT}]
    if session_manager is not None:
        messages.extend(session_manager.get_recent(session_limit))
    messages.append({"role": "user", "content": user_content})
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=manager_model,
            messages=messages,
            temperature=0,
        )
        resp = chat_result.get("response")
        raw_content = (resp.choices[0].message.content or "").strip() if resp is not None else ""
        rewritten = ""
        if isinstance(chat_result, dict):
            text_value = chat_result.get("text")
            if isinstance(text_value, str) and text_value.strip():
                rewritten = text_value.strip()
            elif "data" in chat_result:
                data_value = chat_result.get("data")
                if isinstance(data_value, (dict, list)):
                    rewritten = json.dumps(data_value, ensure_ascii=False)
                elif data_value is not None:
                    rewritten = str(data_value).strip()
        if not rewritten:
            rewritten = raw_content
        result = rewritten or user_task
        if session_manager is not None:
            session_manager.add_messages(
                [
                    {"role": "user", "content": user_content},
                    {"role": "assistant", "content": result},
                ]
            )
        return result
    except Exception:
        logging.getLogger(__name__).exception("Main agent task rewrite failed, fallback to user task")
        return user_task


def build_round_messages(message: str, codex_result: dict[str, Any], decision: dict[str, Any]) -> list[dict[str, Any]]:
    codex_content = codex_result.get("final_message") or "\n".join(str(codex_result.get("stderr", "")).splitlines()[-20:])
    messages = [
        {"role": "user", "content": message},
        {"role": "main agent", "content": codex_content or "[empty]"},
        {"role": "main agent", "content": json.dumps(decision, ensure_ascii=False)},
    ]
    judge_user_prompt = ""
    for field in ("user_prompt", "prompt"):
        value = decision.get(field)
        if isinstance(value, str) and value.strip():
            judge_user_prompt = value.strip()
            break
    if judge_user_prompt:
        messages.append({"role": "judge", "content": judge_user_prompt})
    return messages


class MainAgentLoop:
    def __init__(
        self,
        *,
        client: Any,
        manager_model: str,
        system_prompt: str,
        session_manager: SessionManager | None = None,
        codex_session_manager: SessionManager | None = None,
        judge_model: str | None = None,
        judge_next_step: Any | None = None,
        judge_session_manager: SessionManager | None = None,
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
        self.judge_model = judge_model or manager_model
        self._judge_next_step = judge_next_step
        self.judge_session_manager = judge_session_manager or SessionManager(max_messages=40)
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

    def evaluate_next_step(self, *, goal: str, last_task: str, codex_result: dict[str, Any]) -> dict[str, Any]:
        if not callable(self._judge_next_step):
            return {
                "done": False,
                "next_task": "Continue from previous result, fix issues, and move toward finishing the original goal.",
                "reason": "main_agent_missing_judge",
                "allow_merge": False,
                "user_prompt": "Continue with concrete progress and report blockers.",
            }
        return self._judge_next_step(
            client=self.client,
            judge_model=self.judge_model,
            goal=goal,
            last_task=last_task,
            codex_result=codex_result,
            session_manager=self.judge_session_manager,
        )

    @staticmethod
    def extract_user_prompt(decision: dict[str, Any]) -> str:
        value = decision.get("user_prompt")
        if isinstance(value, str):
            return value.strip()
        fallback = decision.get("prompt")
        if isinstance(fallback, str):
            return fallback.strip()
        return ""

    def get_user_history(self, count: int | None = None) -> list[dict[str, str]]:
        return self.user_session_manager.get_recent(count if count is not None else self.session_limit)

    def get_codex_history(self, count: int | None = None) -> list[dict[str, str]]:
        return self.codex_session_manager.get_recent(count if count is not None else self.codex_session_limit)
