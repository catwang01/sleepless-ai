from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from typing import Mapping
from typing import Sequence

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError, field_validator


INIT_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{2}-\d{2}$")
INIT_TIME_FORMAT = "%Y-%m-%d-%H-%M"


class SessionRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", populate_by_name=True)

    session_id: str = Field(validation_alias=AliasChoices("session_id", "id"))
    init_time: str

    @staticmethod
    def _normalize_session_id(value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Session id is required")
        return value.strip()

    @staticmethod
    def _normalize_init_time(value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Session init_time is required")
        normalized = value.strip()
        if not INIT_TIME_RE.fullmatch(normalized):
            raise ValueError("Invalid session init_time format, expected YYYY-MM-DD-HH-MM")
        return normalized

    @field_validator("session_id", mode="before")
    @classmethod
    def _validate_session_id(cls, value: Any) -> str:
        return cls._normalize_session_id(value)

    @field_validator("init_time", mode="before")
    @classmethod
    def _validate_init_time(cls, value: Any) -> str:
        return cls._normalize_init_time(value)

    @staticmethod
    def _init_time_from_created_at(created_at: Any) -> str | None:
        if not isinstance(created_at, str) or not created_at.strip():
            return None
        try:
            parsed = datetime.fromisoformat(created_at.strip())
        except ValueError:
            return None
        return parsed.astimezone(timezone.utc).strftime(INIT_TIME_FORMAT)

    @classmethod
    def create(
        cls,
        *,
        session_id: Any,
        init_time: Any | None = None,
        created_at: Any | None = None,
        now: datetime | None = None,
    ) -> SessionRef:
        normalized_session_id = cls._normalize_session_id(session_id)
        if init_time is not None:
            normalized_init_time = cls._normalize_init_time(init_time)
        else:
            normalized_init_time = cls._init_time_from_created_at(created_at)
            if not normalized_init_time:
                current = now.astimezone(timezone.utc) if isinstance(now, datetime) else datetime.now(timezone.utc)
                normalized_init_time = current.strftime(INIT_TIME_FORMAT)
        return cls.model_validate({"session_id": normalized_session_id, "init_time": normalized_init_time})

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> SessionRef:
        raw_session_id = payload.get("session_id")
        if not isinstance(raw_session_id, str) or not raw_session_id.strip():
            raw_session_id = payload.get("id")
        return cls.create(
            session_id=raw_session_id,
            init_time=payload.get("init_time"),
            created_at=payload.get("created_at"),
        )

    @classmethod
    def try_from_dict(cls, payload: Mapping[str, Any] | None) -> SessionRef | None:
        if not isinstance(payload, Mapping):
            return None
        try:
            return cls.from_dict(payload)
        except (ValueError, ValidationError):
            return None

    @classmethod
    def session_id_from_rounds(cls, rounds: Sequence[Any] | None) -> str | None:
        if not isinstance(rounds, Sequence):
            return None
        for round_record in rounds:
            if not isinstance(round_record, Mapping):
                continue
            raw = round_record.get("session_id")
            if isinstance(raw, str) and raw.strip():
                return raw.strip()
        return None

    @classmethod
    def from_rounds(
        cls,
        rounds: Sequence[Any] | None,
        *,
        init_time: str | None = None,
        now: datetime | None = None,
    ) -> SessionRef | None:
        session_id = cls.session_id_from_rounds(rounds)
        if not session_id:
            return None
        return cls.create(session_id=session_id, init_time=init_time, now=now)

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.session_id,
            "session_id": self.session_id,
            "init_time": self.init_time,
        }

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> SessionRef:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Invalid session payload")
        return cls.model_validate(payload)

    def resolve_path(self, *, storage_dir: Path, suffix: str = ".dat") -> Path:
        normalized_suffix = suffix if suffix.startswith(".") else f".{suffix}"
        return (storage_dir / f"{self.session_id}_{self.init_time}{normalized_suffix}").resolve()

    def resolve_log_filename(self, *, suffix: str = ".json") -> str:
        normalized_suffix = suffix if suffix.startswith(".") else f".{suffix}"
        return f"{self.init_time}-{self.session_id}{normalized_suffix}"

    @classmethod
    def from_conversation_payload(cls, payload: Mapping[str, Any]) -> SessionRef | None:
        if not isinstance(payload, Mapping):
            return None

        session_payload = payload.get("session") if isinstance(payload.get("session"), Mapping) else None
        metadata = (
            session_payload.get("metadata")
            if isinstance(session_payload, Mapping) and isinstance(session_payload.get("metadata"), Mapping)
            else None
        )

        for candidate in (payload.get("session_ref"), metadata.get("session_ref") if isinstance(metadata, Mapping) else None):
            session = cls.try_from_dict(candidate)
            if session is not None:
                return session

        session_id: str | None = None
        for candidate in (session_payload,):
            if not isinstance(candidate, Mapping):
                continue
            raw_id = candidate.get("session_id")
            if not isinstance(raw_id, str) or not raw_id.strip():
                raw_id = candidate.get("id")
            if isinstance(raw_id, str) and raw_id.strip():
                session_id = raw_id.strip()
                break

        if not session_id:
            rounds = payload.get("rounds")
            if isinstance(rounds, list):
                for round_record in reversed(rounds):
                    if not isinstance(round_record, Mapping):
                        continue
                    raw_id = round_record.get("session_id")
                    if isinstance(raw_id, str) and raw_id.strip():
                        session_id = raw_id.strip()
                        break

        if not session_id:
            return None

        for raw_created_at in (payload.get("created_at"), session_payload.get("created_at") if isinstance(session_payload, Mapping) else None):
            init_time = cls._init_time_from_created_at(raw_created_at)
            if init_time:
                return cls.create(session_id=session_id, init_time=init_time)

        return None

    @classmethod
    def load_from_conversation_log(cls, path: Path) -> SessionRef | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(payload, Mapping):
            return None
        return cls.from_conversation_payload(payload)

    @classmethod
    def load_session_id_from_conversation_log(cls, path: Path) -> str | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(payload, Mapping):
            return None

        session_payload = payload.get("session")
        if isinstance(session_payload, Mapping):
            raw = session_payload.get("session_id")
            if not isinstance(raw, str) or not raw.strip():
                raw = session_payload.get("id")
            if isinstance(raw, str) and raw.strip():
                return raw.strip()

        rounds = payload.get("rounds")
        if isinstance(rounds, list):
            for round_record in reversed(rounds):
                if not isinstance(round_record, Mapping):
                    continue
                raw = round_record.get("session_id")
                if isinstance(raw, str) and raw.strip():
                    return raw.strip()
        return None


__all__ = [
    "SessionRef",
    "INIT_TIME_RE",
    "INIT_TIME_FORMAT",
]

