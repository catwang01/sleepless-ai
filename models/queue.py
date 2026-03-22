from collections import deque
from threading import Lock
from typing import Callable

from models.event import Event, EventType

EventHandler = Callable[[Event], None]


class EventQueue:
    """In-memory event queue with one enqueue entrypoint: push(event)."""

    def __init__(self) -> None:
        self._queue: deque[Event] = deque()
        self._handlers: dict[EventType, EventHandler] = {}
        self._lock = Lock()

    def push(self, event: Event) -> None:
        with self._lock:
            self._queue.append(event)
        self._dispatch(event)

    def register_handler(self, event_type: EventType, handler: EventHandler) -> None:
        with self._lock:
            self._handlers[event_type] = handler

    def size(self) -> int:
        with self._lock:
            return len(self._queue)

    def _dispatch(self, event: Event) -> None:
        handler = self._handlers.get(event.type)
        if handler is not None:
            handler(event)
