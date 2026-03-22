from __future__ import annotations

from pathlib import Path

from sla.infrastructure.prompts.prompt_loader import PromptLoader
from sla.infrastructure.prompts.prompts import JUDGE_SYSTEM_PROMPT, MAIN_AGENT_SYSTEM_PROMPT


def test_prompts_are_loaded_from_markdown_files() -> None:
    prompts_dir = Path(__file__).resolve().parents[1] / "src" / "sla" / "resources" / "prompts"
    judge_prompt = (prompts_dir / "judge_system_prompt.md").read_text(encoding="utf-8").strip()
    main_prompt = (prompts_dir / "main_agent_system_prompt.md").read_text(encoding="utf-8").strip()

    assert JUDGE_SYSTEM_PROMPT == judge_prompt
    assert MAIN_AGENT_SYSTEM_PROMPT == main_prompt


def test_subagent_execution_spec_prompt_template_is_loadable() -> None:
    loader = PromptLoader()

    rendered = loader.load_prompt("subagent_execution_spec", goal="g", task="t")

    assert rendered.startswith("Execution Spec\n")
    assert "Goal: g" in rendered
    assert "Task: t" in rendered
    assert "Task Source:" in rendered
