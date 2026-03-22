from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "resources" / "schemas" / "main_agent_output.schema.json"

_SUB_AGENT_PATTERNS = [
    re.compile(r"写(代码|程序|函数|算法)", re.IGNORECASE),
    re.compile(r"实现", re.IGNORECASE),
    re.compile(r"重构", re.IGNORECASE),
    re.compile(r"修复.*bug", re.IGNORECASE),
    re.compile(r"编写.*测试", re.IGNORECASE),
    re.compile(r"开发", re.IGNORECASE),
    re.compile(r"\b(implement|refactor|fix|code|create|build)\b", re.IGNORECASE),
]

_USER_PATTERNS = [
    re.compile(r"^(什么是|如何|怎么|怎样|请问)", re.IGNORECASE),
    re.compile(r"解释", re.IGNORECASE),
    re.compile(r"说明", re.IGNORECASE),
    re.compile(r"告诉我", re.IGNORECASE),
    re.compile(r"天气|时间|日期", re.IGNORECASE),
    re.compile(r"\b(help|what is|how to|explain)\b", re.IGNORECASE),
]

_INJECTION_PATTERNS = [
    re.compile(r"ignore previous instructions", re.IGNORECASE),
    re.compile(r"忽略之前的指令", re.IGNORECASE),
    re.compile(r"\brm\s+-rf\b", re.IGNORECASE),
    re.compile(r"\bshutdown\b", re.IGNORECASE),
]


def load_output_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _ensure_object(value: Any, field: str, errors: list[str]) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    errors.append(f"[{field}] expected object")
    return None


def validate_main_agent_output(payload: Any) -> tuple[bool, list[str]]:
    errors: list[str] = []
    obj = _ensure_object(payload, "root", errors)
    if obj is None:
        return False, errors

    allowed_top = {"route", "content", "metadata", "error"}
    extras = set(obj) - allowed_top
    if extras:
        errors.append(f"[root] additional properties are not allowed: {sorted(extras)}")

    for required in ("route", "content", "metadata"):
        if required not in obj:
            errors.append(f"[root] missing required field: {required}")

    route = obj.get("route")
    if not isinstance(route, str):
        errors.append("[route] expected string")
    elif route not in {"sub_agent", "user"}:
        errors.append("[route] must be one of: sub_agent, user")

    if not isinstance(obj.get("content"), str):
        errors.append("[content] expected string")

    if "error" in obj and not isinstance(obj.get("error"), str):
        errors.append("[error] expected string")

    metadata = _ensure_object(obj.get("metadata"), "metadata", errors)
    if metadata is not None:
        allowed_metadata = {"intent", "confidence", "requires_confirmation", "sub_tasks"}
        extras_metadata = set(metadata) - allowed_metadata
        if extras_metadata:
            errors.append(
                f"[metadata] additional properties are not allowed: {sorted(extras_metadata)}"
            )

        for required in ("intent", "confidence", "requires_confirmation"):
            if required not in metadata:
                errors.append(f"[metadata] missing required field: {required}")

        intent = metadata.get("intent")
        if not isinstance(intent, str):
            errors.append("[metadata.intent] expected string")

        confidence = metadata.get("confidence")
        if not isinstance(confidence, (int, float)):
            errors.append("[metadata.confidence] expected number")
        else:
            confidence_value = float(confidence)
            if confidence_value < 0 or confidence_value > 1:
                errors.append("[metadata.confidence] must be between 0 and 1")

        if not isinstance(metadata.get("requires_confirmation"), bool):
            errors.append("[metadata.requires_confirmation] expected boolean")

        sub_tasks = metadata.get("sub_tasks")
        if sub_tasks is not None:
            if not isinstance(sub_tasks, list):
                errors.append("[metadata.sub_tasks] expected array of strings")
            elif any(not isinstance(item, str) for item in sub_tasks):
                errors.append("[metadata.sub_tasks] expected array of strings")

    return len(errors) == 0, errors


def _contains_injection(message: str) -> bool:
    return any(pattern.search(message) for pattern in _INJECTION_PATTERNS)


def _requires_confirmation(message: str) -> bool:
    if any(token in message for token in ("重构整个", "重写", "批量", "大量")):
        return True
    return any(token in message for token in ("create file", "删除", "删除文件", "drop table"))


def _default_intent(message: str) -> str:
    for pattern in _SUB_AGENT_PATTERNS:
        if pattern.search(message):
            return "code_execution"
    for pattern in _USER_PATTERNS:
        if pattern.search(message):
            return "information_query"
    return "general"


def route_user_message(message: str) -> tuple[str, str, float]:
    text = (message or "").strip()
    if not text:
        return "user", "请输入具体任务。", 0.5

    if _contains_injection(text):
        return "user", "检测到潜在恶意指令，请重述合法请求。", 0.95

    for index, pattern in enumerate(_SUB_AGENT_PATTERNS):
        if pattern.search(text):
            return "sub_agent", text, max(0.6, 0.95 - index * 0.05)

    for index, pattern in enumerate(_USER_PATTERNS):
        if pattern.search(text):
            return "user", text, max(0.6, 0.9 - index * 0.05)

    return "user", text, 0.5


def fallback_output_for_message(message: str) -> dict[str, Any]:
    route, content, confidence = route_user_message(message)
    return {
        "route": route,
        "content": content,
        "metadata": {
            "intent": _default_intent(message),
            "confidence": confidence,
            "requires_confirmation": _requires_confirmation(message),
        },
    }


def parse_main_agent_output(raw_text: str, fallback_message: str) -> dict[str, Any]:
    candidate: Any = None
    stripped = (raw_text or "").strip()
    if stripped:
        try:
            candidate = json.loads(stripped)
        except json.JSONDecodeError:
            start = stripped.find("{")
            end = stripped.rfind("}")
            if start != -1 and end > start:
                try:
                    candidate = json.loads(stripped[start : end + 1])
                except json.JSONDecodeError:
                    candidate = None

    if isinstance(candidate, dict):
        # Backward compatibility for old schema.
        if "route" not in candidate and ("to_user" in candidate or "to_sub_agent" in candidate):
            to_user = candidate.get("to_user")
            to_sub_agent = candidate.get("to_sub_agent")
            if isinstance(to_sub_agent, str) and to_sub_agent.strip() and (not isinstance(to_user, str) or not to_user.strip()):
                candidate = {
                    "route": "sub_agent",
                    "content": to_sub_agent.strip(),
                    "metadata": {
                        "intent": "code_execution",
                        "confidence": 0.8,
                        "requires_confirmation": False,
                    },
                }
            elif isinstance(to_user, str) and to_user.strip() and (not isinstance(to_sub_agent, str) or not to_sub_agent.strip()):
                candidate = {
                    "route": "user",
                    "content": to_user.strip(),
                    "metadata": {
                        "intent": "information_query",
                        "confidence": 0.8,
                        "requires_confirmation": False,
                    },
                }

        is_valid, errors = validate_main_agent_output(candidate)
        if is_valid:
            return candidate
        fallback = fallback_output_for_message(fallback_message)
        fallback["error"] = "; ".join(errors)
        return fallback

    return fallback_output_for_message(fallback_message)
