from __future__ import annotations

import re


def normalize_commit_message(raw: str) -> str | None:
    cleaned = re.sub(r"(?is)<think>.*?</think>", "\n", raw)
    blocked_exact = {"<think>", "think", "<analysis>", "analysis"}
    conventional_re = re.compile(
        r"(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([^)]+\))?!?:\s+\S.+",
        flags=re.IGNORECASE,
    )
    for line in cleaned.splitlines():
        msg = line.strip().strip("`").strip('"').strip("'")
        if not msg:
            continue
        msg = re.sub(r"^[-*]\s+", "", msg)
        lowered = msg.lower()
        for prefix in ("commit message:", "commit:", "subject:"):
            if lowered.startswith(prefix):
                msg = msg[len(prefix) :].strip()
                lowered = msg.lower()
                break
        if not msg:
            continue
        if lowered in blocked_exact:
            continue
        if lowered.startswith(("thinking", "analysis", "reasoning", "<think", "</think>")):
            continue
        conventional_match = conventional_re.search(msg)
        if conventional_match:
            msg = conventional_match.group(0).strip()
        if len(msg) > 120:
            msg = msg[:120].rstrip()
        return msg
    return None


def resolve_commit_message_model(manager_model: str | None, manager_models: list[str] | None) -> str:
    if isinstance(manager_model, str) and manager_model.strip():
        return manager_model.strip()
    for model in manager_models or []:
        if isinstance(model, str) and model.strip():
            return model.strip()
    return "gpt-5.4-mini"

