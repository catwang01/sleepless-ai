"""Backward-compatible shim for TUI helpers.

Use `sla.presentation.tui.input` directly for new imports.
"""

from sla.presentation.tui import input as _impl
from sla.presentation.tui.input import (
    BoundedInMemoryHistory,
    DEFAULT_MAX_HISTORY_ENTRIES,
    PromptProfile,
    append_prompt_history,
    clear_prompt_history,
    clear_prompt_statusline,
    configure_prompt_history,
    get_prompt_history,
    set_prompt_statusline,
)

AutoSuggestFromHistory = _impl.AutoSuggestFromHistory
_pt_prompt = _impl._pt_prompt

# Re-export private testing hooks for compatibility with existing tests.
_PROFILES = _impl._PROFILES
_TUI_STYLE = _impl._TUI_STYLE
_build_bottom_toolbar = _impl._build_bottom_toolbar


def prompt_input(prompt_text: str, profile: str = "default") -> str:
    """Backward-compatible wrapper to keep monkeypatch hooks in tests."""

    prompt_profile = _PROFILES.get(profile)
    if prompt_profile is None:
        prompt_profile = PromptProfile(name=profile, history=BoundedInMemoryHistory(max_entries=_impl._MAX_HISTORY_ENTRIES))
        _PROFILES[profile] = prompt_profile

    return _pt_prompt(
        [("class:prompt", prompt_text)],
        history=prompt_profile.history,
        auto_suggest=AutoSuggestFromHistory(),
        mouse_support=True,
        bottom_toolbar=_build_bottom_toolbar,
        style=_TUI_STYLE,
    )

__all__ = [
    "DEFAULT_MAX_HISTORY_ENTRIES",
    "BoundedInMemoryHistory",
    "PromptProfile",
    "configure_prompt_history",
    "get_prompt_history",
    "clear_prompt_history",
    "set_prompt_statusline",
    "clear_prompt_statusline",
    "append_prompt_history",
    "prompt_input",
]
