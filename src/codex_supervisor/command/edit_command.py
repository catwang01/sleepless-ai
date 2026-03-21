from __future__ import annotations

from collections.abc import Callable

from .types import CommandHandling


def handle_edit_command(
    user_input: str,
    last_prompt: str | None,
    open_editor: Callable[[str], str | None],
) -> CommandHandling:
    if user_input != "/edit":
        return CommandHandling(matched=False)

    edited = open_editor(last_prompt or "")
    if edited:
        return CommandHandling(matched=True, action="submit", payload=edited)

    print("No prompt submitted from editor.")
    return CommandHandling(matched=True)
