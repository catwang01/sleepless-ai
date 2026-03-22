from __future__ import annotations

import shutil
import subprocess
import sys


def send_desktop_notification(title: str, message: str) -> bool:
    safe_title = (title or "").strip() or "SLA"
    safe_message = (message or "").strip() or "Task completed."

    if sys.platform == "darwin":
        if shutil.which("osascript") is None:
            return False
        escaped_title = safe_title.replace('"', '\\"')
        escaped_message = safe_message.replace('"', '\\"')
        cmd = [
            "osascript",
            "-e",
            f'display notification "{escaped_message}" with title "{escaped_title}"',
        ]
    elif sys.platform.startswith("linux"):
        if shutil.which("notify-send") is None:
            return False
        cmd = ["notify-send", safe_title, safe_message]
    else:
        return False

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError:
        return False
    return result.returncode == 0

