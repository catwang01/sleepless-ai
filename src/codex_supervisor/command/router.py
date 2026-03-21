from __future__ import annotations

from collections.abc import Callable

from .add_command import handle_add_command
from .continuation_command import handle_continuation_command
from .edit_command import handle_edit_command
from .exit_command import handle_exit_command
from .help_command import handle_help_command
from .multiline_command import handle_multiline_command
from .retry_command import handle_retry_command
from .types import CommandHandling


def dispatch_prompt_command(
    user_input: str,
    *,
    last_prompt: str | None,
    read_multiline_prompt: Callable[[str | None], str | None],
    open_editor: Callable[[str], str | None],
    read_continuation_prompt: Callable[[str], str | None],
) -> CommandHandling:
    for handler in (
        lambda: handle_exit_command(user_input),
        lambda: handle_help_command(user_input),
        lambda: handle_retry_command(user_input, last_prompt),
        lambda: handle_multiline_command(user_input, last_prompt, read_multiline_prompt),
        lambda: handle_edit_command(user_input, last_prompt, open_editor),
        lambda: handle_add_command(user_input, last_prompt),
        lambda: handle_continuation_command(user_input, read_continuation_prompt),
    ):
        result = handler()
        if result.matched:
            return result
    return CommandHandling(matched=False)
