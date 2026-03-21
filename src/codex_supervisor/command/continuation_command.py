from __future__ import annotations

from collections.abc import Callable

from .types import CommandHandling


def handle_continuation_command(
    user_input: str,
    read_continuation_prompt: Callable[[str], str | None],
) -> CommandHandling:
    if not user_input.endswith("\\"):
        return CommandHandling(matched=False)

    continued = read_continuation_prompt(user_input)
    if continued:
        return CommandHandling(matched=True, action="submit", payload=continued)
    return CommandHandling(matched=True)
