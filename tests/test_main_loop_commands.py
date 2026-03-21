from __future__ import annotations

import asyncio

import pytest

from codex_supervisor import main as main_module


def test_read_user_prompt_add_appends_last_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "prompt_input", lambda _prompt, profile="default": "/add continue with tests")

    action, payload = main_module._read_user_prompt(last_prompt="Investigate failure")

    assert action == "submit"
    assert payload == "Investigate failure\ncontinue with tests"


def test_read_user_prompt_add_without_history(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "prompt_input", lambda _prompt, profile="default": "add write docs")

    action, payload = main_module._read_user_prompt(last_prompt=None)

    assert action == "submit"
    assert payload == "write docs"


def test_read_user_prompt_supports_backslash_continuation(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = iter(["first line\\", "second line\\", "final line"])
    monkeypatch.setattr(main_module, "prompt_input", lambda _prompt, profile="default": next(entries))

    action, payload = main_module._read_user_prompt(last_prompt=None)

    assert action == "submit"
    assert payload == "first line\nsecond line\nfinal line"


def test_read_user_prompt_backslash_continuation_can_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = iter(["draft line\\", "/cancel", "/exit"])
    monkeypatch.setattr(main_module, "prompt_input", lambda _prompt, profile="default": next(entries))

    action, payload = main_module._read_user_prompt(last_prompt=None)

    assert action == "exit"
    assert payload is None


def test_print_message_block_shows_role_and_dividers(capsys: pytest.CaptureFixture[str]) -> None:
    main_module._print_message_block("user", "hello\nworld")

    out = capsys.readouterr().out
    assert "[user]" in out
    assert "hello\nworld" in out
    assert out.count("=") >= 20


@pytest.mark.asyncio
async def test_run_manager_turn_interruptible_supports_q(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_run_manager_turn(_runtime, _user_input: str) -> str:
        await asyncio.sleep(5)
        return "should_not_finish"

    monkeypatch.setattr(main_module, "run_manager_turn", fake_run_manager_turn)
    monkeypatch.setattr(main_module, "prompt_input", lambda _prompt, profile="default": "/q")

    interrupted, response = await main_module._run_manager_turn_interruptible(runtime=object(), user_input="task")

    assert interrupted is True
    assert response is None


def test_resolve_commit_message_model_prefers_models_when_model_missing() -> None:
    selected = main_module._resolve_commit_message_model(
        manager_model=None,
        manager_models=["custom-model-a", "custom-model-b"],
    )

    assert selected == "custom-model-a"
