from __future__ import annotations

from .input import append_prompt_history, prompt_input


TASK_CANCELLED_HISTORY_ENTRY = "[system] 用户取消了输入"


def prompt_task() -> str | None:
    while True:
        try:
            raw = prompt_input("user> ", profile="task")
        except KeyboardInterrupt:
            append_prompt_history("task", TASK_CANCELLED_HISTORY_ENTRY)
            print("\nInput cancelled. Enter a new task, or Ctrl+D to exit.")
            continue
        except EOFError:
            return None
        task = raw.strip()
        if task:
            return task
        print("Empty task.")


def prompt_next_task_after_done() -> str | None:
    print("\nDone: judge says no further meaningful action.")
    print("Enter a new task to continue, or type 'exit' to stop.")
    while True:
        try:
            raw = prompt_input("manager> ", profile="manager")
        except (EOFError, KeyboardInterrupt):
            return None
        user_input = raw.strip()
        if not user_input:
            print("Empty task. Enter a new task, or type 'exit' to stop.")
            continue
        if user_input.lower() in {"exit", "quit"}:
            return None
        return user_input
