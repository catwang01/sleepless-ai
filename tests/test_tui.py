from __future__ import annotations

from sla.presentation.tui import input as tui


def test_append_prompt_history_ignores_empty_entry() -> None:
    tui._PROFILES.clear()
    tui.configure_prompt_history(tui.DEFAULT_MAX_HISTORY_ENTRIES)

    tui.append_prompt_history("manager", "")

    assert "manager" not in tui._PROFILES


def test_append_prompt_history_creates_profile_and_appends() -> None:
    tui._PROFILES.clear()
    tui.configure_prompt_history(tui.DEFAULT_MAX_HISTORY_ENTRIES)

    tui.append_prompt_history("manager", "first")
    tui.append_prompt_history("manager", "second")

    history = tui._PROFILES["manager"].history
    assert list(history.get_strings()) == ["first", "second"]


def test_prompt_input_uses_profile_history_and_tui_prompt(monkeypatch) -> None:
    tui._PROFILES.clear()
    tui.configure_prompt_history(tui.DEFAULT_MAX_HISTORY_ENTRIES)
    tui.clear_prompt_statusline()
    captured: dict[str, object] = {}

    class _FakeSuggest:
        pass

    def _fake_prompt(prompt_tokens, **kwargs):
        captured["prompt_tokens"] = prompt_tokens
        captured.update(kwargs)
        return "typed text"

    monkeypatch.setattr(tui, "_pt_prompt", _fake_prompt)
    monkeypatch.setattr(tui, "AutoSuggestFromHistory", _FakeSuggest)

    value = tui.prompt_input("manager> ", profile="manager")

    assert value == "typed text"
    assert captured["prompt_tokens"] == [("class:prompt", "manager> ")]
    assert captured["history"] is tui._PROFILES["manager"].history
    assert isinstance(captured["auto_suggest"], _FakeSuggest)
    assert captured["mouse_support"] is True
    assert callable(captured["bottom_toolbar"])
    assert captured["style"] is tui._TUI_STYLE


def test_bottom_toolbar_renders_statusline() -> None:
    tui.set_prompt_statusline("[worktree: loop-1] [tokens: 42]")

    toolbar = tui._build_bottom_toolbar()

    assert toolbar == [("class:statusline", " [worktree: loop-1] [tokens: 42] ")]
    tui.clear_prompt_statusline()


def test_configured_prompt_history_applies_max_length_truncation() -> None:
    tui._PROFILES.clear()
    tui.configure_prompt_history(2)

    tui.append_prompt_history("manager", "first")
    tui.append_prompt_history("manager", "second")
    tui.append_prompt_history("manager", "third")

    assert tui.get_prompt_history("manager") == ["second", "third"]
    tui.configure_prompt_history(tui.DEFAULT_MAX_HISTORY_ENTRIES)


def test_clear_prompt_history_supports_profile_and_global_clear() -> None:
    tui._PROFILES.clear()
    tui.configure_prompt_history(tui.DEFAULT_MAX_HISTORY_ENTRIES)
    tui.append_prompt_history("manager", "m1")
    tui.append_prompt_history("task", "t1")

    tui.clear_prompt_history("manager")

    assert tui.get_prompt_history("manager") == []
    assert tui.get_prompt_history("task") == ["t1"]

    tui.clear_prompt_history()
    assert tui.get_prompt_history("task") == []
