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
