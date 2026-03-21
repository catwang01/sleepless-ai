from __future__ import annotations

from .types import CommandHandling


def handle_add_command(user_input: str, last_prompt: str | None) -> CommandHandling:
    lowered = user_input.lower()
    if lowered in {"/add", "add"}:
        print("Usage: /add TEXT")
        return CommandHandling(matched=True)

    if not (lowered.startswith("/add ") or lowered.startswith("add ")):
        return CommandHandling(matched=False)

    parts = user_input.split(maxsplit=1)
    addition = parts[1].strip() if len(parts) > 1 else ""
    if not addition:
        print("Usage: /add TEXT")
        return CommandHandling(matched=True)

    if last_prompt:
        return CommandHandling(matched=True, action="submit", payload=f"{last_prompt}\n{addition}")
    return CommandHandling(matched=True, action="submit", payload=addition)
