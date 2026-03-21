from __future__ import annotations

from codex_supervisor import tui


def test_append_prompt_history_ignores_empty_entry() -> None:
    tui._PROFILES.clear()

    tui.append_prompt_history("manager", "")

    assert "manager" not in tui._PROFILES


def test_append_prompt_history_creates_profile_and_appends() -> None:
    tui._PROFILES.clear()

    tui.append_prompt_history("manager", "first")
    tui.append_prompt_history("manager", "second")

    history = tui._PROFILES["manager"].history
    assert list(history.get_strings()) == ["first", "second"]


def test_prompt_input_uses_profile_history_and_tui_prompt(monkeypatch) -> None:
    tui._PROFILES.clear()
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
    assert captured["style"] is tui._TUI_STYLE
