from __future__ import annotations

from pathlib import Path

from sla.infrastructure.prompts.prompts import JUDGE_SYSTEM_PROMPT, MAIN_AGENT_SYSTEM_PROMPT


def test_prompts_are_loaded_from_markdown_files() -> None:
    prompts_dir = Path(__file__).resolve().parents[1] / "src" / "sla" / "resources" / "prompts"
    judge_prompt = (prompts_dir / "judge_system_prompt.md").read_text(encoding="utf-8").strip()
    main_prompt = (prompts_dir / "main_agent_system_prompt.md").read_text(encoding="utf-8").strip()

    assert JUDGE_SYSTEM_PROMPT == judge_prompt
    assert MAIN_AGENT_SYSTEM_PROMPT == main_prompt
