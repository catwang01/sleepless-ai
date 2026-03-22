from __future__ import annotations

from pathlib import Path

import pytest

from sla.infrastructure.prompts.prompt_loader import PromptLoader


def test_prompt_loader_reads_markdown_prompt(tmp_path: Path) -> None:
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    (prompts_dir / "judge_system_prompt.md").write_text("judge prompt", encoding="utf-8")

    loader = PromptLoader(prompts_dir=prompts_dir)

    assert loader.load("judge_system_prompt") == "judge prompt"


def test_prompt_loader_raises_for_missing_prompt_file(tmp_path: Path) -> None:
    loader = PromptLoader(prompts_dir=tmp_path / "prompts")

    with pytest.raises(FileNotFoundError):
        loader.load("missing_prompt")


def test_prompt_loader_raises_for_empty_prompt_file(tmp_path: Path) -> None:
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    (prompts_dir / "empty.md").write_text("\n\n", encoding="utf-8")
    loader = PromptLoader(prompts_dir=prompts_dir)

    with pytest.raises(ValueError):
        loader.load("empty")


def test_prompt_loader_uses_cached_result(tmp_path: Path) -> None:
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    prompt_file = prompts_dir / "main_agent_system_prompt.md"
    prompt_file.write_text("v1", encoding="utf-8")
    loader = PromptLoader(prompts_dir=prompts_dir)

    first = loader.load("main_agent_system_prompt")
    prompt_file.write_text("v2", encoding="utf-8")
    second = loader.load("main_agent_system_prompt")

    assert first == "v1"
    assert second == "v1"


def test_prompt_loader_formats_template_variables(tmp_path: Path) -> None:
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    (prompts_dir / "worker_warmup_prompt.md").write_text(
        "Worker {worker_id} says READY-{worker_id}",
        encoding="utf-8",
    )
    loader = PromptLoader(prompts_dir=prompts_dir)

    assert loader.load_prompt("worker_warmup_prompt", worker_id="7") == "Worker 7 says READY-7"


def test_prompt_loader_raises_for_missing_format_variable(tmp_path: Path) -> None:
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    (prompts_dir / "worker_warmup_prompt.md").write_text("Worker {worker_id}", encoding="utf-8")
    loader = PromptLoader(prompts_dir=prompts_dir)

    with pytest.raises(ValueError, match="Missing prompt format key"):
        loader.load_prompt("worker_warmup_prompt", unknown="1")


def test_prompt_loader_formats_with_cache_hit(tmp_path: Path) -> None:
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    (prompts_dir / "templated.md").write_text("Goal: {goal}", encoding="utf-8")
    loader = PromptLoader(prompts_dir=prompts_dir)

    first = loader.load_prompt("templated", goal="A")
    second = loader.load_prompt("templated", goal="B")

    assert first == "Goal: A"
    assert second == "Goal: B"
