from __future__ import annotations

import inspect
import logging
import os
import shutil
import subprocess
import sys


LOGGER = logging.getLogger(__name__)
WINDOWS_NOTIFICATION_TIMEOUT_SECONDS = 10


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


def _windows_toast_command(*, powershell: str) -> list[str]:
    return [
        powershell,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        "$ErrorActionPreference='Stop';"
        "try {"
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
        "$notifier.Show($toast);"
        "} catch {"
        "Write-Error ('Windows toast notification failed: ' + $_.Exception.Message);"
        "exit 1;"
        "}",
    ]


def _is_windows_execution_policy_error(detail: str) -> bool:
    lower = detail.lower()
    return "executionpolicy" in lower or "running scripts is disabled" in lower


def _run_notification_command(cmd: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    run_kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "check": False,
        "timeout": WINDOWS_NOTIFICATION_TIMEOUT_SECONDS,
    }
    if env is not None:
        run_kwargs["env"] = env

    run_callable = subprocess.run
    try:
        signature = inspect.signature(run_callable)
    except (TypeError, ValueError):
        return run_callable(cmd, **run_kwargs)

    accepts_kwargs = any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in signature.parameters.values()
    )
    if accepts_kwargs:
        return run_callable(cmd, **run_kwargs)

    filtered_kwargs = {
        key: value
        for key, value in run_kwargs.items()
        if key in signature.parameters
    }
    return run_callable(cmd, **filtered_kwargs)


def send_desktop_notification_with_reason(title: str, message: str) -> tuple[bool, str | None]:
    safe_title = (title or "").strip() or "SLA"
    safe_message = (message or "").strip() or "Task completed."

    backend_error = validate_desktop_notification_backend()
    if backend_error is not None:
        LOGGER.warning("Desktop notification backend unavailable on %s: %s", sys.platform, backend_error)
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
        cmd = _windows_toast_command(powershell=powershell)
    else:
        return False, f"unsupported platform: {sys.platform}"

    try:
        env: dict[str, str] | None = None
        if sys.platform.startswith("win"):
            env = {**os.environ, "SLA_NOTIFY_TITLE": safe_title, "SLA_NOTIFY_MESSAGE": safe_message}
        LOGGER.info("Sending desktop notification on %s using backend command: %s", sys.platform, cmd[0])
        result = _run_notification_command(cmd, env=env)
    except OSError as exc:
        LOGGER.exception("Desktop notification failed due to OS error")
        return False, str(exc)
    except subprocess.TimeoutExpired:
        detail = f"notification command timed out after {WINDOWS_NOTIFICATION_TIMEOUT_SECONDS}s"
        LOGGER.error("%s (platform=%s)", detail, sys.platform)
        return False, detail

    if result.returncode == 0:
        LOGGER.info("Desktop notification command completed successfully on %s", sys.platform)
        return True, None

    detail = (result.stderr or "").strip() or (result.stdout or "").strip() or f"exit code {result.returncode}"

    if sys.platform.startswith("win") and _is_windows_execution_policy_error(detail):
        LOGGER.warning("Windows notification hit execution policy issue; retrying with powershell.exe and -ExecutionPolicy Bypass")
        fallback_powershell = shutil.which("powershell.exe")
        if fallback_powershell and fallback_powershell != cmd[0]:
            retry_cmd = _windows_toast_command(powershell=fallback_powershell)
            retry_env = {**os.environ, "SLA_NOTIFY_TITLE": safe_title, "SLA_NOTIFY_MESSAGE": safe_message}
            retry_result = _run_notification_command(retry_cmd, env=retry_env)
            if retry_result.returncode == 0:
                LOGGER.info("Desktop notification succeeded on retry with powershell.exe")
                return True, None
            detail = (
                (retry_result.stderr or "").strip()
                or (retry_result.stdout or "").strip()
                or f"retry exit code {retry_result.returncode}"
            )

    LOGGER.warning("Desktop notification command failed on %s: %s", sys.platform, detail)
    return False, detail


def send_desktop_notification(title: str, message: str) -> bool:
    sent, _reason = send_desktop_notification_with_reason(title, message)
    return sent
