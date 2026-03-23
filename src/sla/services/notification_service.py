from __future__ import annotations

import shutil
import subprocess
import sys


def validate_desktop_notification_backend() -> str | None:
    if sys.platform == "darwin":
        if shutil.which("terminal-notifier") is None:
            return "terminal-notifier not found; install with: brew install terminal-notifier"
        return None
    if sys.platform.startswith("linux"):
        if shutil.which("notify-send") is None:
            return "notify-send not found"
        return None
    return f"unsupported platform: {sys.platform}"


def send_desktop_notification_with_reason(title: str, message: str) -> tuple[bool, str | None]:
    safe_title = (title or "").strip() or "SLA"
    safe_message = (message or "").strip() or "Task completed."

    backend_error = validate_desktop_notification_backend()
    if backend_error is not None:
        return False, backend_error

    if sys.platform == "darwin":
        terminal_notifier = shutil.which("terminal-notifier")
        if terminal_notifier is None:
            return False, "terminal-notifier not found; install with: brew install terminal-notifier"
        cmd = [
            terminal_notifier,
            "-title",
            safe_title,
            "-message",
            safe_message,
            "-sound",
            "default",
        ]
    elif sys.platform.startswith("linux"):
        if shutil.which("notify-send") is None:
            return False, "notify-send not found"
        cmd = ["notify-send", safe_title, safe_message]
    else:
        return False, f"unsupported platform: {sys.platform}"

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError as exc:
        return False, str(exc)

    if result.returncode == 0:
        return True, None

    detail = (result.stderr or "").strip() or (result.stdout or "").strip() or f"exit code {result.returncode}"
    return False, detail


def send_desktop_notification(title: str, message: str) -> bool:
    sent, _reason = send_desktop_notification_with_reason(title, message)
    return sent
