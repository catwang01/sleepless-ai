from __future__ import annotations

from collections.abc import Callable

from .types import CommandHandling


def handle_multiline_command(
    user_input: str,
    last_prompt: str | None,
    read_multiline_prompt: Callable[[str | None], str | None],
) -> CommandHandling:
    if user_input != "/multiline":
        return CommandHandling(matched=False)

    edited = read_multiline_prompt(last_prompt)
    if edited:
        return CommandHandling(matched=True, action="submit", payload=edited)
    return CommandHandling(matched=True)
