from __future__ import annotations

import os
import shutil
import subprocess
import sys


def _resolve_windows_powershell() -> str | None:
    for candidate in ("powershell.exe", "pwsh"):
        resolved = shutil.which(candidate)
        if resolved is not None:
            return resolved
    return None


def validate_desktop_notification_backend() -> str | None:
    if sys.platform == "darwin":
        if shutil.which("terminal-notifier") is None:
            return "terminal-notifier not found; install with: brew install terminal-notifier"
        return None
    if sys.platform.startswith("linux"):
        if shutil.which("notify-send") is None:
            return "notify-send not found"
        return None
    if sys.platform.startswith("win"):
        if _resolve_windows_powershell() is None:
            return "powershell not found"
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
    elif sys.platform.startswith("win"):
        powershell = _resolve_windows_powershell()
        if powershell is None:
            return False, "powershell not found"
        cmd = [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "$ErrorActionPreference='Stop';"
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
            "$title=[System.Security.SecurityElement]::Escape($env:SLA_NOTIFY_TITLE);"
            "$message=[System.Security.SecurityElement]::Escape($env:SLA_NOTIFY_MESSAGE);"
            "$xml=@\"\n"
            "<toast><visual><binding template='ToastGeneric'><text>$title</text><text>$message</text></binding></visual></toast>\n"
            "\"@;"
            "$doc=New-Object Windows.Data.Xml.Dom.XmlDocument;"
            "$doc.LoadXml($xml);"
            "$toast=[Windows.UI.Notifications.ToastNotification]::new($doc);"
            "$notifier=[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('SLA');"
            "$notifier.Show($toast);",
        ]
    else:
        return False, f"unsupported platform: {sys.platform}"

    try:
        run_kwargs: dict[str, object] = {"capture_output": True, "text": True, "check": False}
        if sys.platform.startswith("win"):
            run_kwargs["env"] = {**os.environ, "SLA_NOTIFY_TITLE": safe_title, "SLA_NOTIFY_MESSAGE": safe_message}
        result = subprocess.run(cmd, **run_kwargs)
    except OSError as exc:
        return False, str(exc)

    if result.returncode == 0:
        return True, None

    detail = (result.stderr or "").strip() or (result.stdout or "").strip() or f"exit code {result.returncode}"
    return False, detail


def send_desktop_notification(title: str, message: str) -> bool:
    sent, _reason = send_desktop_notification_with_reason(title, message)
    return sent
