from __future__ import annotations

import builtins
from dataclasses import dataclass

try:
    from prompt_toolkit import prompt as _pt_prompt
    from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
    from prompt_toolkit.history import InMemoryHistory
    from prompt_toolkit.styles import Style
except ImportError:  # pragma: no cover - exercised when optional dep is unavailable
    _pt_prompt = None
    AutoSuggestFromHistory = None
    InMemoryHistory = None
    Style = None


@dataclass
class PromptProfile:
    name: str
    history: object


_PROFILES: dict[str, PromptProfile] = {}
_TUI_STYLE = (
    Style.from_dict({"prompt": "ansicyan bold"}) if Style is not None else None
)


def append_prompt_history(profile: str, entry: str) -> None:
    """Append one entry to a prompt profile history when prompt_toolkit is available."""
    if not entry:
        return
    if InMemoryHistory is None:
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
    """Read one line from terminal with a prompt-toolkit based TUI when available."""
    if _pt_prompt is None or InMemoryHistory is None or AutoSuggestFromHistory is None:
        return builtins.input(prompt_text)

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
