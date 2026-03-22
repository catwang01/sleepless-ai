from __future__ import annotations

from sla.infrastructure.session_manager import SessionManager


def test_model_history_add_get_and_trim() -> None:
    history = SessionManager(max_messages=2)

    history.add_message(role="user", content="u1")
    history.add_message(role="assistant", content="a1")
    history.add_message(role="user", content="u2")

    assert history.get_recent() == [
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
    ]


def test_model_history_supports_recent_window_and_clear() -> None:
    history = SessionManager(max_messages=5)
    history.add_messages(
        [
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
        ]
    )

    assert history.get_recent(2) == [
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
    ]

    history.clear()
    assert history.get_recent() == []
