from __future__ import annotations

from typing import Sequence

from pydantic import BaseModel, ConfigDict
from prompt_toolkit import prompt as _pt_prompt
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.styles import Style


DEFAULT_MAX_HISTORY_ENTRIES = 200


class BoundedInMemoryHistory(InMemoryHistory):
    def __init__(self, max_entries: int = DEFAULT_MAX_HISTORY_ENTRIES) -> None:
        super().__init__()
        self.max_entries = max(1, int(max_entries))

    def append_string(self, string: str) -> None:
        super().append_string(string)
        self.trim(max_entries=self.max_entries)

    def trim(self, *, max_entries: int | None = None) -> None:
        limit = self.max_entries if max_entries is None else max(1, int(max_entries))
        self.max_entries = limit
        self._storage = self._storage[-limit:]
        self._loaded_strings = self._loaded_strings[:limit]

    def clear(self) -> None:
        self._storage = []
        self._loaded_strings = []
        self._loaded = True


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
_MAX_HISTORY_ENTRIES = DEFAULT_MAX_HISTORY_ENTRIES


def _new_history() -> BoundedInMemoryHistory:
    return BoundedInMemoryHistory(max_entries=_MAX_HISTORY_ENTRIES)


def configure_prompt_history(max_entries: int = DEFAULT_MAX_HISTORY_ENTRIES) -> None:
    global _MAX_HISTORY_ENTRIES
    _MAX_HISTORY_ENTRIES = max(1, int(max_entries))
    for prompt_profile in _PROFILES.values():
        history = prompt_profile.history
        trim = getattr(history, "trim", None)
        if callable(trim):
            trim(max_entries=_MAX_HISTORY_ENTRIES)


def get_prompt_history(profile: str) -> list[str]:
    prompt_profile = _PROFILES.get(profile)
    if prompt_profile is None:
        return []
    history = prompt_profile.history
    get_strings = getattr(history, "get_strings", None)
    if callable(get_strings):
        strings = get_strings()
        if isinstance(strings, list):
            return [str(item) for item in strings]
    return []


def clear_prompt_history(profile: str | None = None) -> None:
    if profile is None:
        _PROFILES.clear()
        return
    prompt_profile = _PROFILES.get(profile)
    if prompt_profile is None:
        return
    history = prompt_profile.history
    clear = getattr(history, "clear", None)
    if callable(clear):
        clear()
        return
    _PROFILES.pop(profile, None)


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
        prompt_profile = PromptProfile(name=profile, history=_new_history())
        _PROFILES[profile] = prompt_profile
    history = prompt_profile.history
    append_string = getattr(history, "append_string", None)
    if callable(append_string):
        append_string(entry)


def prompt_input(prompt_text: str, profile: str = "default") -> str:
    """Read one line from terminal with prompt-toolkit based TUI."""

    prompt_profile = _PROFILES.get(profile)
    if prompt_profile is None:
        prompt_profile = PromptProfile(name=profile, history=_new_history())
        _PROFILES[profile] = prompt_profile

    return _pt_prompt(
        [("class:prompt", prompt_text)],
        history=prompt_profile.history,
        auto_suggest=AutoSuggestFromHistory(),
        mouse_support=True,
        bottom_toolbar=_build_bottom_toolbar,
        style=_TUI_STYLE,
    )
