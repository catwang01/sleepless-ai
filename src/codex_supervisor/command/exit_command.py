from __future__ import annotations

from .types import CommandHandling


def handle_exit_command(user_input: str) -> CommandHandling:
    if user_input.lower() in {"exit", "quit", "/exit"}:
        return CommandHandling(matched=True, action="exit")
    return CommandHandling(matched=False)
