from __future__ import annotations

from .session_manager import SessionManager


class ModelHistoryManager(SessionManager):
    """Backward-compatible alias. Prefer SessionManager for new code."""
