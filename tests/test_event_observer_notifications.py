from __future__ import annotations

from types import SimpleNamespace

from sla.presentation.tui import event_observer


def _build_observer(runtime: object | None) -> event_observer.TuiEventObserver:
    return event_observer.TuiEventObserver(
        runtime_provider=lambda: runtime,
        active_session_id_provider=lambda: None,
        set_prompt_statusline=lambda _value: None,
        clear_prompt_statusline=lambda: None,
        output=lambda _text: None,
    )


def test_round_judge_logs_notification_success(monkeypatch) -> None:
    observer = _build_observer(SimpleNamespace(notifications_enabled=True))
    monkeypatch.setattr(event_observer, "send_desktop_notification_with_reason", lambda **_kwargs: (True, None))

    rendered = observer._render_event("round_judge", {"round": 1, "decision": '{"done": true}'})

    assert rendered is not None
    assert "[Round 1] judge:" in rendered
    assert "[Notification] sent: SLA - Task is done." in rendered


def test_round_judge_emits_notification_trigger_log(monkeypatch, caplog) -> None:
    observer = _build_observer(SimpleNamespace(notifications_enabled=True))
    monkeypatch.setattr(event_observer, "send_desktop_notification_with_reason", lambda **_kwargs: (True, None))

    with caplog.at_level("INFO"):
        observer._render_event("round_judge", {"round": 3, "decision": '{"done": true}'})

    assert "Triggering desktop notification for completed round 3" in caplog.text
    assert "Desktop notification sent successfully for round 3" in caplog.text


def test_round_judge_logs_notification_failure_reason(monkeypatch) -> None:
    observer = _build_observer(SimpleNamespace(notifications_enabled=True))
    monkeypatch.setattr(
        event_observer,
        "send_desktop_notification_with_reason",
        lambda **_kwargs: (False, "powershell parse error"),
    )

    rendered = observer._render_event("round_judge", {"round": 2, "decision": '{"done": true}'})

    assert rendered is not None
    assert "[Round 2] judge:" in rendered
    assert "[Notification] failed: powershell parse error" in rendered


def test_round_judge_emits_notification_failure_log(monkeypatch, caplog) -> None:
    observer = _build_observer(SimpleNamespace(notifications_enabled=True))
    monkeypatch.setattr(
        event_observer,
        "send_desktop_notification_with_reason",
        lambda **_kwargs: (False, "powershell parse error"),
    )

    with caplog.at_level("INFO"):
        observer._render_event("round_judge", {"round": 4, "decision": '{"done": true}'})

    assert "Triggering desktop notification for completed round 4" in caplog.text
    assert "Desktop notification failed for round 4: powershell parse error" in caplog.text
