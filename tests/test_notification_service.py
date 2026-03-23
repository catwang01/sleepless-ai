from __future__ import annotations

from types import SimpleNamespace

from sla.services import notification_service


def test_send_desktop_notification_prefers_terminal_notifier_on_macos(monkeypatch) -> None:
    seen_cmd: list[list[str]] = []

    monkeypatch.setattr(notification_service.sys, "platform", "darwin")
    monkeypatch.setattr(
        notification_service.shutil,
        "which",
        lambda name: "/opt/homebrew/bin/terminal-notifier" if name == "terminal-notifier" else None,
    )

    def _fake_run(cmd, capture_output, text, check):  # noqa: ANN001, ANN202
        seen_cmd.append(cmd)
        assert capture_output is True
        assert text is True
        assert check is False
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(notification_service.subprocess, "run", _fake_run)

    sent = notification_service.send_desktop_notification("title", "message")

    assert sent is True
    assert seen_cmd == [[
        "/opt/homebrew/bin/terminal-notifier",
        "-title",
        "title",
        "-message",
        "message",
        "-sound",
        "default",
    ]]


def test_validate_backend_requires_terminal_notifier_on_macos(monkeypatch) -> None:
    monkeypatch.setattr(notification_service.sys, "platform", "darwin")
    monkeypatch.setattr(notification_service.shutil, "which", lambda _name: None)

    reason = notification_service.validate_desktop_notification_backend()

    assert reason == "terminal-notifier not found; install with: brew install terminal-notifier"


def test_send_desktop_notification_on_macos_requires_terminal_notifier(monkeypatch) -> None:
    monkeypatch.setattr(notification_service.sys, "platform", "darwin")
    monkeypatch.setattr(notification_service.shutil, "which", lambda _name: None)

    sent, reason = notification_service.send_desktop_notification_with_reason("title", "message")

    assert sent is False
    assert reason == "terminal-notifier not found; install with: brew install terminal-notifier"


def test_send_desktop_notification_skips_without_supported_backend(monkeypatch) -> None:
    monkeypatch.setattr(notification_service.sys, "platform", "linux")
    monkeypatch.setattr(notification_service.shutil, "which", lambda _name: None)

    sent = notification_service.send_desktop_notification("title", "message")

    assert sent is False
