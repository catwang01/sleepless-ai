from __future__ import annotations

from sla.services.prompt_loader import PromptLoader

_PROMPT_LOADER = PromptLoader()

JUDGE_SYSTEM_PROMPT = _PROMPT_LOADER.load("judge_system_prompt")
MAIN_AGENT_SYSTEM_PROMPT = _PROMPT_LOADER.load("main_agent_system_prompt")


__all__ = [
    "JUDGE_SYSTEM_PROMPT",
    "MAIN_AGENT_SYSTEM_PROMPT",
]
