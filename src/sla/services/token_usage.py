from __future__ import annotations

from typing import Any


def format_token_usage(usage: dict[str, int] | None) -> str:
    if not usage:
        return "unavailable"
    parts: list[str] = []
    if "input_tokens" in usage:
        parts.append(f"in={usage['input_tokens']}")
    if "output_tokens" in usage:
        parts.append(f"out={usage['output_tokens']}")
    if "total_tokens" in usage:
        parts.append(f"total={usage['total_tokens']}")
    return ", ".join(parts) if parts else "unavailable"


def summarize_token_usage(rounds: list[dict[str, Any]]) -> dict[str, int]:
    total: dict[str, int] = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
    }
    seen = False
    for round_record in rounds:
        usage = round_record.get("codex_token_usage")
        if not isinstance(usage, dict):
            continue
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int):
                total[key] += value
                seen = True
    return total if seen else {}


__all__ = [
    "format_token_usage",
    "summarize_token_usage",
]

