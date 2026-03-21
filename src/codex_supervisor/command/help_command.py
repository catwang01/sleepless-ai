from __future__ import annotations

from .types import CommandHandling


def handle_help_command(user_input: str) -> CommandHandling:
    if user_input not in {"/help", "help"}:
        return CommandHandling(matched=False)

    print("Commands:")
    print("  /help       Show help")
    print("  /exit       Quit")
    print("  /retry      Resend previous prompt")
    print("  /add TEXT   Append TEXT to previous prompt and submit")
    print("  /multiline  Enter multiline prompt editor")
    print("  TEXT\\       Continue prompt on next lines (end with a non-\\ line)")
    print("  /edit       Open local editor (vim/nano/vi) to edit prompt")
    return CommandHandling(matched=True)
