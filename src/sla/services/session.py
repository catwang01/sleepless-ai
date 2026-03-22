from __future__ import annotations

# Backward-compatible service import path for the domain session reference entity.
from sla.domain.session_ref import INIT_TIME_FORMAT, INIT_TIME_RE, SessionRef as Session

__all__ = [
    "Session",
    "INIT_TIME_RE",
    "INIT_TIME_FORMAT",
]

