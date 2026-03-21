from __future__ import annotations

from typing import Sequence

from pydantic import BaseModel, ConfigDict
from prompt_toolkit import prompt as _pt_prompt
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.styles import Style


class PromptProfile(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    name: str
    history: object


_PROFILES: dict[str, PromptProfile] = {}
_TUI_STYLE = Style.from_dict(
    {
        "prompt": "ansicyan bold",
        "statusline": "ansiblack bg:ansigreen bold",
    }
)
_STATUSLINE_TEXT: str | None = None


def set_prompt_statusline(text: str | None) -> None:
    global _STATUSLINE_TEXT
    if text is None:
        _STATUSLINE_TEXT = None
        return
    normalized = text.strip()
    _STATUSLINE_TEXT = normalized or None


def clear_prompt_statusline() -> None:
    set_prompt_statusline(None)


def _build_bottom_toolbar() -> Sequence[tuple[str, str]] | None:
    if not _STATUSLINE_TEXT:
        return None
    return [("class:statusline", f" {_STATUSLINE_TEXT} ")]


def append_prompt_history(profile: str, entry: str) -> None:
    """Append one entry to a prompt profile history."""
    if not entry:
        return
    prompt_profile = _PROFILES.get(profile)
    if prompt_profile is None:
        prompt_profile = PromptProfile(name=profile, history=InMemoryHistory())
        _PROFILES[profile] = prompt_profile
    history = prompt_profile.history
    append_string = getattr(history, "append_string", None)
    if callable(append_string):
        append_string(entry)


def prompt_input(prompt_text: str, profile: str = "default") -> str:
    """Read one line from terminal with prompt-toolkit based TUI."""

    prompt_profile = _PROFILES.get(profile)
    if prompt_profile is None:
        prompt_profile = PromptProfile(name=profile, history=InMemoryHistory())
        _PROFILES[profile] = prompt_profile

    return _pt_prompt(
        [("class:prompt", prompt_text)],
        history=prompt_profile.history,
        auto_suggest=AutoSuggestFromHistory(),
        mouse_support=True,
        bottom_toolbar=_build_bottom_toolbar,
        style=_TUI_STYLE,
    )
