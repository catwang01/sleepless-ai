from __future__ import annotations

from .types import CommandHandling


def handle_retry_command(user_input: str, last_prompt: str | None) -> CommandHandling:
    if user_input != "/retry":
        return CommandHandling(matched=False)

    if not last_prompt:
        print("No previous prompt to retry.")
        return CommandHandling(matched=True)

    return CommandHandling(matched=True, action="submit", payload=last_prompt)
