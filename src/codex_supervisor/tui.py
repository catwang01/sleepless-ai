from __future__ import annotations

from dataclasses import dataclass

from prompt_toolkit import prompt as _pt_prompt
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.styles import Style


@dataclass
class PromptProfile:
    name: str
    history: object


_PROFILES: dict[str, PromptProfile] = {}
_TUI_STYLE = Style.from_dict({"prompt": "ansicyan bold"})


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
        style=_TUI_STYLE,
    )
