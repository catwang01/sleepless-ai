from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from typing import Any
from uuid import uuid4

from sla.domain.conversation_session import Session as ConversationSession
from sla.domain.state.system_state import SystemState, WorktreeRuntimeState
from sla.domain.session_ref import SessionRef
from sla.infrastructure.session_store import build_session_key, resolve_session_split_paths


def _default_write_conversation_log(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class SessionManager:
    def __init__(
        self,
        *,
        max_messages: int = 20,
        session_id: str | None = None,
        conversation_log_path: Path | None = None,
        auto_flush: bool = False,
        write_conversation_log: Callable[[Path, dict[str, Any]], None] | None = None,
    ) -> None:
        self._max_messages = max(1, int(max_messages))
        self._messages: list[dict[str, str]] = []
        self._session_id = session_id.strip() if isinstance(session_id, str) and session_id.strip() else str(uuid4())
        self._conversation_log_path = conversation_log_path.resolve() if conversation_log_path is not None else None
        self._auto_flush = bool(auto_flush)
        self._write_conversation_log = write_conversation_log or _default_write_conversation_log
        self._conversation_payload: dict[str, Any] | None = None
        self._main_user_entries: list[dict[str, Any]] = []
        self._main_subagent_entries: list[dict[str, Any]] = []
        self._rounds: list[dict[str, Any]] = []
        self._path_session = SessionRef.create(session_id=self._session_id)
        self._worktree_session: dict[str, Any] | None = None

    @property
    def conversation_log_path(self) -> Path | None:
        return self._conversation_log_path

    def set_conversation_log_path(self, path: Path | None) -> None:
        self._conversation_log_path = path.resolve() if path is not None else None

    @staticmethod
    def normalize_session_id(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = value.strip()
        return normalized or None

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _build_session_ref(self) -> dict[str, str]:
        return self._path_session.to_dict()

    @staticmethod
    def _dedupe_strings(values: list[str]) -> list[str]:
        deduped: list[str] = []
        seen: set[str] = set()
        for value in values:
            normalized = value.strip() if isinstance(value, str) else ""
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            deduped.append(normalized)
        return deduped

    def _build_session_keys(self) -> dict[str, str]:
        session_id = self._path_session.session_id
        return {
            "main_user": build_session_key(session_id, "main_user"),
            "main_subagent": build_session_key(session_id, "main_subagent"),
        }

    def _build_linked_session_keys(self, *, session_type: str) -> list[str]:
        session_keys = self._build_session_keys()
        if session_type == "main_user":
            return self._dedupe_strings([session_keys["main_subagent"]])
        if session_type == "main_subagent":
            return self._dedupe_strings([session_keys["main_user"]])
        return []

    def _build_session_payload(
        self,
        *,
        session_type: str,
        entries: list[dict[str, Any]],
        created_at: str,
        status: str,
        codex_session_id: str | None,
        codex_token_usage_total: dict[str, Any],
    ) -> dict[str, Any]:
        session_payload = ConversationSession(
            session_id=codex_session_id,
            user_id=None,
            entries=entries,
            created_at=created_at,
            updated_at=self._now_iso(),
            status=status,
            metadata={
                "session_key": self._build_session_keys()[session_type],
                "session_type": session_type,
                "linked_session_keys": self._build_linked_session_keys(session_type=session_type),
                "round_count": self._round_count_from_entries(),
                "codex_token_usage_total": codex_token_usage_total,
                "session_ref": self._build_session_ref(),
                "active_worktree_session": self._worktree_session,
            },
        )
        return session_payload.model_dump(mode="json", exclude_none=True)

    def _build_system_state(self, *, codex_session_id: str | None) -> dict[str, Any]:
        current_session_id = self.normalize_session_id(codex_session_id)
        current_worktree_path: str | None = None
        worktrees: dict[str, WorktreeRuntimeState] = {}
        if self._worktree_session is not None:
            current_worktree_path = self._worktree_session["path"]
            worktrees[current_worktree_path] = WorktreeRuntimeState(
                path=self._worktree_session["path"],
                branch=self._worktree_session["branch"],
                session_id=self.normalize_session_id(self._worktree_session.get("session_id")),
            )
        return SystemState(
            current_session_id=current_session_id,
            current_worktree_path=current_worktree_path,
            worktrees=worktrees,
        ).model_dump(mode="json")

    @staticmethod
    def _normalize_worktree_session(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            return None
        path_value = value.get("path")
        branch_value = value.get("branch")
        if not isinstance(path_value, str) or not path_value.strip():
            return None
        if not isinstance(branch_value, str) or not branch_value.strip():
            return None
        normalized: dict[str, Any] = {
            "path": path_value.strip(),
            "branch": branch_value.strip(),
        }
        session_id = SessionManager.normalize_session_id(value.get("session_id"))
        if session_id:
            normalized["session_id"] = session_id
        return normalized

    def start_conversation(
        self,
        *,
        repo_path: str,
        goal: str,
        status: str,
        codex_session_id: str | None,
        sla_session_id: str,
        max_rounds: int,
        created_at: str | None = None,
        worktree_session: dict[str, Any] | None = None,
    ) -> None:
        created_value = created_at or self._now_iso()
        normalized_sla_session_id = self.normalize_session_id(sla_session_id)
        if normalized_sla_session_id:
            self._path_session = SessionRef.create(
                session_id=normalized_sla_session_id,
                created_at=created_value,
            )

        self._worktree_session = self._normalize_worktree_session(worktree_session)
        session_ref = self._build_session_ref()
        self._conversation_payload = {
            "created_at": created_value,
            "repo_path": repo_path,
            "goal": goal,
            "status": status,
            "codex_session_id": codex_session_id,
            "sla_session_id": sla_session_id,
            "max_rounds": max_rounds,
            "session_ref": session_ref,
            "worktree_session": self._worktree_session,
            "system_state": self._build_system_state(codex_session_id=codex_session_id),
            "session": self._build_session_payload(
                session_type="main_user",
                entries=self._main_user_entries,
                created_at=created_value,
                status=status,
                codex_session_id=codex_session_id,
                codex_token_usage_total={},
            ),
            "codex_token_usage_total": {},
            "rounds": self._rounds,
        }
        self._flush_if_needed()

    @staticmethod
    def _normalize_round_messages(messages: Any) -> list[dict[str, Any]]:
        if not isinstance(messages, list):
            return []
        normalized: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            content = message.get("content")
            if not isinstance(role, str) or not role.strip():
                continue
            payload: dict[str, Any] = {
                "role": role.strip(),
                "content": str(content) if content is not None else "[empty]",
            }
            timestamp = message.get("timestamp")
            if isinstance(timestamp, str) and timestamp.strip():
                payload["timestamp"] = timestamp.strip()
            normalized.append(payload)
        return normalized

    def _normalize_round_record(self, round_record: dict[str, Any]) -> dict[str, Any]:
        round_value = round_record.get("round")
        round_number = int(round_value) if isinstance(round_value, int) else (len(self._rounds) + 1)
        returncode_value = round_record.get("codex_returncode")
        returncode = returncode_value if isinstance(returncode_value, int) else None
        return {
            "round": round_number,
            "message": str(round_record.get("message") or round_record.get("task") or ""),
            "codex_returncode": returncode,
            "messages": self._normalize_round_messages(round_record.get("messages")),
        }

    def set_worktree_session(self, worktree_session: dict[str, Any] | None) -> None:
        self._worktree_session = self._normalize_worktree_session(worktree_session)
        if not isinstance(self._conversation_payload, dict):
            return
        self._conversation_payload["worktree_session"] = self._worktree_session
        status = self._conversation_payload.get("status")
        codex_session_id = self._conversation_payload.get("codex_session_id")
        normalized_status = status if isinstance(status, str) and status.strip() else "running"
        normalized_codex = self.normalize_session_id(codex_session_id)
        self._conversation_payload["system_state"] = self._build_system_state(codex_session_id=normalized_codex)
        codex_token_usage_total = self.get_codex_token_usage_total()
        self._conversation_payload["codex_token_usage_total"] = codex_token_usage_total
        self._refresh_session_payload(
            status=normalized_status,
            codex_session_id=normalized_codex,
            codex_token_usage_total=codex_token_usage_total,
        )
        self._flush_if_needed()

    def _append_round_entries(self, round_record: dict[str, Any]) -> None:
        user_input = round_record.get("message") or round_record.get("task")
        if not isinstance(user_input, str) or not user_input.strip():
            return

        subagent_output = round_record.get("codex_final_message")
        if not isinstance(subagent_output, str) or not subagent_output.strip():
            subagent_output = ""

        judge_decision = round_record.get("judge_decision")
        judge_user_prompt = round_record.get("judge_user_prompt")
        final_response = ""
        if isinstance(judge_user_prompt, str) and judge_user_prompt.strip():
            final_response = judge_user_prompt.strip()
        elif isinstance(judge_decision, dict):
            final_response = json.dumps(judge_decision, ensure_ascii=False)

        turn_timestamp: Any = None
        messages = round_record.get("messages")
        if isinstance(messages, list):
            for message in messages:
                if not isinstance(message, dict):
                    continue
                for time_key in ("timestamp", "created_at", "time"):
                    value = message.get(time_key)
                    if isinstance(value, str) and value.strip():
                        turn_timestamp = value.strip()
                        break
                if turn_timestamp:
                    break

        common_state = {
            "round": round_record.get("round"),
            "session_id": round_record.get("session_id"),
            "codex_returncode": round_record.get("codex_returncode"),
            "session_id_missing": round_record.get("session_id_missing"),
            "codex_token_usage": round_record.get("codex_token_usage"),
            "worktree_session": self._normalize_worktree_session(round_record.get("worktree_session")),
        }

        self._main_user_entries.append({
            "role": "user",
            "content": user_input.strip(),
            "timestamp": turn_timestamp,
            "system_state": {
                **common_state,
                "phase": "user_input",
            },
        })
        self._main_subagent_entries.append({
            "role": "main_agent",
            "content": user_input.strip(),
            "timestamp": turn_timestamp,
            "system_state": {
                **common_state,
                "phase": "main_agent_output",
            },
        })

        self._main_subagent_entries.append({
            "role": "subagent",
            "content": subagent_output,
            "timestamp": turn_timestamp,
            "system_state": {
                **common_state,
                "phase": "subagent_message",
                "stderr_tail": round_record.get("codex_stderr_tail"),
            },
        })
        self._main_user_entries.append({
            "role": "main_agent",
            "content": final_response,
            "timestamp": turn_timestamp,
            "system_state": {
                **common_state,
                "phase": "main_agent_final_response",
                "done": judge_decision.get("done") if isinstance(judge_decision, dict) else None,
                "next_task": judge_decision.get("next_task") if isinstance(judge_decision, dict) else None,
            },
        })

    def _round_count_from_entries(self) -> int:
        return len(self._rounds)

    def get_codex_token_usage_total(self) -> dict[str, int]:
        total: dict[str, int] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
        seen = False
        for entry in self._main_subagent_entries:
            if not isinstance(entry, dict) or entry.get("role") != "subagent":
                continue
            system_state = entry.get("system_state")
            if not isinstance(system_state, dict):
                continue
            usage = system_state.get("codex_token_usage")
            if not isinstance(usage, dict):
                continue
            for key in ("input_tokens", "output_tokens", "total_tokens"):
                value = usage.get(key)
                if isinstance(value, int):
                    total[key] += value
                    seen = True
        return total if seen else {}

    def _refresh_session_payload(self, *, status: str, codex_session_id: str | None, codex_token_usage_total: dict[str, Any]) -> None:
        if not isinstance(self._conversation_payload, dict):
            return
        created_at = self._conversation_payload.get("created_at")
        if not isinstance(created_at, str) or not created_at.strip():
            created_at = self._now_iso()
            self._conversation_payload["created_at"] = created_at
        self._conversation_payload["session_ref"] = self._build_session_ref()
        self._conversation_payload["worktree_session"] = self._worktree_session
        self._conversation_payload["system_state"] = self._build_system_state(codex_session_id=codex_session_id)
        self._conversation_payload["session"] = self._build_session_payload(
            session_type="main_user",
            entries=self._main_user_entries,
            created_at=created_at,
            status=status,
            codex_session_id=codex_session_id,
            codex_token_usage_total=codex_token_usage_total,
        )

    def record_round(
        self,
        round_record: dict[str, Any],
        *,
        goal: str,
        status: str,
        codex_session_id: str | None,
    ) -> None:
        if not isinstance(self._conversation_payload, dict):
            return
        self._conversation_payload["goal"] = goal
        self._conversation_payload["status"] = status
        self._conversation_payload["codex_session_id"] = codex_session_id
        if "worktree_session" in round_record:
            self._worktree_session = self._normalize_worktree_session(round_record.get("worktree_session"))
        self._rounds.append(self._normalize_round_record(round_record))
        self._conversation_payload["rounds"] = self._rounds
        self._append_round_entries(round_record)
        codex_token_usage_total = self.get_codex_token_usage_total()
        self._conversation_payload["codex_token_usage_total"] = codex_token_usage_total
        self._refresh_session_payload(
            status=status,
            codex_session_id=codex_session_id,
            codex_token_usage_total=codex_token_usage_total,
        )
        self._flush_if_needed()

    def get_round_count(self) -> int:
        return self._round_count_from_entries()

    def has_rounds(self) -> bool:
        return self.get_round_count() > 0

    def resolve_latest_session_id(self, active_session_id: str | None = None) -> str | None:
        normalized_active = self.normalize_session_id(active_session_id)
        if normalized_active:
            return normalized_active
        for entries in (reversed(self._main_subagent_entries), reversed(self._main_user_entries)):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                system_state = entry.get("system_state")
                if not isinstance(system_state, dict):
                    continue
                session_id = self.normalize_session_id(system_state.get("session_id"))
                if session_id:
                    return session_id
        return None

    def sync_conversation_log_path(
        self,
        *,
        path_text: str,
        resolve_conversation_log_path: Callable[[str, list[dict[str, Any]], dict[str, Any] | None], Path],
        session_id: str | None,
        session_init_time: str | None = None,
    ) -> Path:
        resolved_session_id = self.normalize_session_id(session_id)
        if resolved_session_id:
            self._path_session = SessionRef.create(
                session_id=resolved_session_id,
                init_time=session_init_time or self._path_session.init_time,
            )

        session_payload = self._build_session_ref() if resolved_session_id else None
        resolved_path = resolve_conversation_log_path(
            path_text=path_text,
            rounds=[],
            session=session_payload,
        )
        self.set_conversation_log_path(resolved_path)
        return resolved_path

    def update_conversation(
        self,
        *,
        goal: str,
        status: str,
        codex_session_id: str | None,
    ) -> None:
        if not isinstance(self._conversation_payload, dict):
            return
        self._conversation_payload["goal"] = goal
        self._conversation_payload["status"] = status
        self._conversation_payload["codex_session_id"] = codex_session_id
        codex_token_usage_total = self.get_codex_token_usage_total()
        self._conversation_payload["codex_token_usage_total"] = codex_token_usage_total
        self._refresh_session_payload(
            status=status,
            codex_session_id=codex_session_id,
            codex_token_usage_total=codex_token_usage_total,
        )
        self._flush_if_needed()

    def get_conversation_payload(self) -> dict[str, Any]:
        if not isinstance(self._conversation_payload, dict):
            return {}
        return copy.deepcopy(self._conversation_payload)

    def _flush_if_needed(self) -> None:
        if not self._auto_flush:
            return
        self.flush()

    def flush(self) -> None:
        if self._conversation_log_path is None or not isinstance(self._conversation_payload, dict):
            return
        payload = self.get_conversation_payload()
        self._write_conversation_log(self._conversation_log_path, payload)

        created_at = payload.get("created_at")
        status = payload.get("status")
        codex_session_id = self.normalize_session_id(payload.get("codex_session_id"))
        if not isinstance(created_at, str) or not isinstance(status, str):
            return

        codex_token_usage_total = payload.get("codex_token_usage_total")
        if not isinstance(codex_token_usage_total, dict):
            codex_token_usage_total = {}

        user_path, subagent_path = resolve_session_split_paths(self._conversation_log_path)
        subagent_payload = self._build_session_payload(
            session_type="main_subagent",
            entries=self._main_subagent_entries,
            created_at=created_at,
            status=status,
            codex_session_id=codex_session_id,
            codex_token_usage_total=codex_token_usage_total,
        )
        user_payload = self._build_session_payload(
            session_type="main_user",
            entries=self._main_user_entries,
            created_at=created_at,
            status=status,
            codex_session_id=codex_session_id,
            codex_token_usage_total=codex_token_usage_total,
        )
        self._write_conversation_log(subagent_path, subagent_payload)
        self._write_conversation_log(user_path, user_payload)

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def session_init_time(self) -> str:
        return self._path_session.init_time

    @property
    def max_messages(self) -> int:
        return self._max_messages

    def configure(self, *, max_messages: int) -> None:
        self._max_messages = max(1, int(max_messages))
        self._trim()

    def add_message(self, *, role: str, content: str) -> None:
        normalized_role = (role or "").strip()
        normalized_content = (content or "").strip()
        if not normalized_role or not normalized_content:
            return
        self._messages.append({"role": normalized_role, "content": normalized_content})
        self._trim()

    def add_messages(self, messages: list[dict[str, Any]]) -> None:
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            content = message.get("content")
            if isinstance(role, str) and isinstance(content, str):
                self.add_message(role=role, content=content)

    def get_recent(self, count: int | None = None) -> list[dict[str, str]]:
        if count is None:
            subset = self._messages
        else:
            limit = max(0, int(count))
            subset = self._messages[-limit:] if limit else []
        return [dict(item) for item in subset]

    def clear(self) -> None:
        self._messages.clear()

    def _trim(self) -> None:
        if len(self._messages) > self._max_messages:
            self._messages = self._messages[-self._max_messages :]
