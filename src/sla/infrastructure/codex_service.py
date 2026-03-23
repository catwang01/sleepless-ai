from __future__ import annotations

import json
import inspect
import logging
import os
import re
import shlex
import subprocess
import time
from pathlib import Path
from threading import Lock, Thread
from typing import Any, Callable, Optional, TextIO


UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}\b"
)
TOKEN_USAGE_ALIASES = {
    "input_tokens": ("input_tokens", "prompt_tokens", "inputTokenCount"),
    "output_tokens": ("output_tokens", "completion_tokens", "outputTokenCount"),
    "total_tokens": ("total_tokens", "totalTokenCount"),
}
PROXY_ENV_KEYS = (
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
)
STREAM_POLL_INTERVAL_SECONDS = 0.05
STREAM_DRAIN_JOIN_TIMEOUT_SECONDS = 1.0


LOGGER = logging.getLogger(__name__)


class CodexService:
    def __init__(self, *, subprocess_module: Any = subprocess) -> None:
        self._subprocess = subprocess_module

    def build_subprocess_env(self, *, proxy_env: dict[str, str], clear_proxy_env: bool) -> dict[str, str]:
        env = dict(os.environ)
        if clear_proxy_env:
            for key in PROXY_ENV_KEYS:
                env.pop(key, None)
        env.update(proxy_env)
        return env

    @staticmethod
    def _normalize_session_id(value: object, *, require_uuid: bool) -> Optional[str]:
        if not isinstance(value, str):
            return None
        session_id = value.strip()
        if not session_id:
            return None
        if require_uuid and not UUID_RE.fullmatch(session_id):
            return None
        return session_id

    @staticmethod
    def build_exec_command(
        *,
        codex_bin: str,
        output_file: Path,
        prompt: str,
        model: str | None,
        full_auto: bool,
        skip_git_repo_check: bool,
        resume_session_id: str | None,
    ) -> list[str]:
        cmd: list[str] = [codex_bin, "exec", "--json", "-o", str(output_file)]
        if skip_git_repo_check:
            cmd.append("--skip-git-repo-check")
        # Always enable Codex full-auto mode to let the worker operate autonomously.
        cmd.append("--dangerously-bypass-approvals-and-sandbox")
        if model:
            cmd += ["-m", model]
        normalized_resume_session_id = CodexService._normalize_session_id(resume_session_id, require_uuid=False)
        if normalized_resume_session_id:
            cmd += ["resume", normalized_resume_session_id, "-"]
        else:
            cmd.append("-")
        LOGGER.debug(cmd)
        return cmd

    def run_exec_once(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        timeout: int,
        env: dict[str, str],
        stdin_text: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        try:
            return self._subprocess.run(
                cmd,
                cwd=cwd,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                input=stdin_text,
                timeout=timeout,
                env=env,
            )
        except self._subprocess.TimeoutExpired as exc:
            return self._subprocess.CompletedProcess(
                args=cmd,
                returncode=124,
                stdout=(exc.stdout if isinstance(exc.stdout, str) else ""),
                stderr=((exc.stderr if isinstance(exc.stderr, str) else "") + f"\nTimed out after {timeout}s"),
            )

    def run_exec_streaming(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        timeout: int,
        env: dict[str, str],
        stdin_text: str | None = None,
        on_stdout_line: Optional[Callable[[str], None]] = None,
        on_stderr_line: Optional[Callable[[str], None]] = None,
    ) -> tuple[int, str, str]:
        popen_kwargs_candidates: dict[str, Any] = {
            "cwd": cwd,
            "stdout": self._subprocess.PIPE,
            "stderr": self._subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "env": env,
        }
        popen_signature = inspect.signature(self._subprocess.Popen)
        accepts_var_kwargs = any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in popen_signature.parameters.values()
        )
        popen_kwargs: dict[str, Any] = {}
        for key, value in popen_kwargs_candidates.items():
            if accepts_var_kwargs or key in popen_signature.parameters:
                popen_kwargs[key] = value
        if stdin_text is not None and (accepts_var_kwargs or "stdin" in popen_signature.parameters):
            popen_kwargs["stdin"] = self._subprocess.PIPE
        proc = self._subprocess.Popen(
            cmd,
            **popen_kwargs,
        )
        stdout_chunks: list[str] = []
        stderr_chunks: list[str] = []
        last_output_at = time.monotonic()
        last_output_lock = Lock()

        def _touch_output_time() -> None:
            nonlocal last_output_at
            with last_output_lock:
                last_output_at = time.monotonic()

        def _read_last_output_time() -> float:
            with last_output_lock:
                return last_output_at

        def _drain(
            stream: Optional[TextIO],
            chunks: list[str],
            on_line: Optional[Callable[[str], None]],
        ) -> None:
            if stream is None:
                return
            while True:
                line = stream.readline()
                if line == "":
                    break
                chunks.append(line)
                _touch_output_time()
                if on_line is not None:
                    on_line(line)

        out_thread = Thread(target=_drain, args=(proc.stdout, stdout_chunks, on_stdout_line), daemon=True)
        err_thread = Thread(target=_drain, args=(proc.stderr, stderr_chunks, on_stderr_line), daemon=True)
        out_thread.start()
        err_thread.start()

        stdin_stream = getattr(proc, "stdin", None)
        if stdin_text is not None and stdin_stream is not None:
            writer = getattr(stdin_stream, "write", None)
            if callable(writer):
                writer(stdin_text)
                if not stdin_text.endswith("\n"):
                    writer("\n")
                flusher = getattr(stdin_stream, "flush", None)
                if callable(flusher):
                    flusher()
            closer = getattr(stdin_stream, "close", None)
            if callable(closer):
                closer()

        returncode: int
        timed_out = False
        timeout_expired_error = getattr(self._subprocess, "TimeoutExpired", None)
        timeout_error_types = (
            (timeout_expired_error,) if isinstance(timeout_expired_error, type) else tuple()
        )

        def _as_returncode(value: object, *, default: int = 0) -> int:
            if isinstance(value, int):
                return value
            return default

        poll_process = getattr(proc, "poll", None)
        wait_process = getattr(proc, "wait", None)
        try:
            if callable(poll_process):
                while True:
                    polled = poll_process()
                    if polled is not None:
                        returncode = _as_returncode(polled)
                        break
                    if timeout >= 0 and time.monotonic() - _read_last_output_time() > timeout:
                        proc.kill()
                        returncode = 124
                        timed_out = True
                        break
                    time.sleep(STREAM_POLL_INTERVAL_SECONDS)
            elif callable(wait_process):
                try:
                    waited = wait_process(timeout=timeout if timeout >= 0 else None)
                    returncode = _as_returncode(waited, default=_as_returncode(getattr(proc, "returncode", None)))
                except Exception as exc:  # noqa: BLE001 - compatibility with subprocess-like interfaces
                    if timeout_error_types and isinstance(exc, timeout_error_types):
                        proc.kill()
                        returncode = 124
                        timed_out = True
                    else:
                        raise
            else:
                returncode = _as_returncode(getattr(proc, "returncode", None))
            if timed_out:
                stderr_chunks.append(f"\nIdle timed out after {timeout}s without output")
        finally:
            out_thread.join(timeout=STREAM_DRAIN_JOIN_TIMEOUT_SECONDS)
            err_thread.join(timeout=STREAM_DRAIN_JOIN_TIMEOUT_SECONDS)
            if proc.stdout is not None:
                closer = getattr(proc.stdout, "close", None)
                if callable(closer):
                    closer()
            if proc.stderr is not None:
                closer = getattr(proc.stderr, "close", None)
                if callable(closer):
                    closer()
            if stdin_stream is not None:
                closer = getattr(stdin_stream, "close", None)
                if callable(closer):
                    closer()
        return returncode, "".join(stdout_chunks), "".join(stderr_chunks)

    @staticmethod
    def _compact_text(value: str, limit: int = 180) -> str:
        text = " ".join(value.strip().split())
        if len(text) <= limit:
            return text
        return text[: limit - 1] + "…"

    @classmethod
    def _find_first_string(
        cls,
        obj: object,
        *,
        keys: tuple[str, ...],
        max_depth: int = 5,
        depth: int = 0,
    ) -> Optional[str]:
        if depth > max_depth:
            return None
        if isinstance(obj, dict):
            lowered = {str(k).lower(): v for k, v in obj.items()}
            for key in keys:
                if key in lowered and isinstance(lowered[key], str) and lowered[key].strip():
                    return lowered[key].strip()
            for value in obj.values():
                found = cls._find_first_string(value, keys=keys, max_depth=max_depth, depth=depth + 1)
                if found:
                    return found
        elif isinstance(obj, list):
            for item in obj:
                found = cls._find_first_string(item, keys=keys, max_depth=max_depth, depth=depth + 1)
                if found:
                    return found
        return None

    @classmethod
    def _find_first_path(
        cls,
        obj: object,
        *,
        max_depth: int = 5,
        depth: int = 0,
    ) -> Optional[str]:
        return cls._find_first_string(
            obj,
            keys=("path", "file", "filepath", "filename", "target", "uri", "cwd", "workdir"),
            max_depth=max_depth,
            depth=depth,
        )

    @classmethod
    def _find_first_int(
        cls,
        obj: object,
        *,
        keys: tuple[str, ...],
        max_depth: int = 5,
        depth: int = 0,
    ) -> Optional[int]:
        if depth > max_depth:
            return None
        if isinstance(obj, dict):
            lowered = {str(k).lower(): v for k, v in obj.items()}
            for key in keys:
                if key in lowered:
                    parsed = cls._int_like(lowered[key])
                    if parsed is not None:
                        return parsed
            for value in obj.values():
                found = cls._find_first_int(value, keys=keys, max_depth=max_depth, depth=depth + 1)
                if found is not None:
                    return found
        elif isinstance(obj, list):
            for item in obj:
                found = cls._find_first_int(item, keys=keys, max_depth=max_depth, depth=depth + 1)
                if found is not None:
                    return found
        return None

    @classmethod
    def _describe_shell_command(cls, command: str) -> str:
        compact = cls._compact_text(command)
        raw = command.strip()

        range_match = re.search(r"sed\s+-n\s+['\"]?(\d+),(\d+)p['\"]?", raw)
        if range_match:
            start = int(range_match.group(1))
            end = int(range_match.group(2))
            line_count = end - start + 1 if end >= start else 0
            path_match = re.search(r"sed\s+-n\s+['\"]?\d+,\d+p['\"]?\s+([^\s|]+)", raw)
            if not path_match:
                path_match = re.search(r"nl\s+-ba\s+([^\s|]+)\s*(?:\||$)", raw)
            if path_match:
                path = path_match.group(1)
                if path not in {"sed", "nl"}:
                    return f"读取文件: {path} (第{start}-{end}行, 共{line_count}行)"

        head_tail_match = re.search(r"\b(head|tail)\s+-n\s+(\d+)\s+([^\s|]+)", raw)
        if head_tail_match:
            n = int(head_tail_match.group(2))
            path = head_tail_match.group(3)
            action = "读取文件头部" if head_tail_match.group(1) == "head" else "读取文件尾部"
            return f"{action}: {path} ({n}行)"

        cat_match = re.search(r"\bcat\s+([^\s|]+)", raw)
        if cat_match:
            return f"读取文件: {cat_match.group(1)}"

        try:
            parts = shlex.split(raw)
        except ValueError:
            parts = []
        if parts and parts[0] in {"ls", "find"}:
            target = next((p for p in parts[1:] if not p.startswith("-")), ".")
            return f"查看目录: {target}"
        if parts and parts[0] == "rg":
            target = next((p for p in reversed(parts[1:]) if not p.startswith("-")), None)
            if target and target not in {"."}:
                return f"搜索内容: {target}"
            return "搜索内容"

        return f"运行命令: {compact}"

    @classmethod
    def _describe_patch_stats(cls, patch_text: str) -> Optional[str]:
        if "*** Begin Patch" not in patch_text:
            return None
        files: list[str] = []
        added = 0
        removed = 0
        for raw in patch_text.splitlines():
            line = raw.strip("\n")
            if line.startswith("*** Update File: "):
                files.append(line.replace("*** Update File: ", "", 1).strip())
                continue
            if line.startswith("*** Add File: "):
                files.append(line.replace("*** Add File: ", "", 1).strip())
                continue
            if line.startswith("*** Delete File: "):
                files.append(line.replace("*** Delete File: ", "", 1).strip())
                continue
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
        if not files:
            return None
        unique_files = list(dict.fromkeys(files))
        shown = ", ".join(unique_files[:3])
        if len(unique_files) > 3:
            shown += f" 等{len(unique_files)}个文件"
        return f"修改文件: {shown} (+{added}/-{removed}行)"

    @classmethod
    def format_stream_event_line(cls, line: str, *, stream_name: str) -> Optional[str]:
        stripped = line.strip()
        if not stripped:
            return None

        if not stripped.startswith("{"):
            return cls._compact_text(stripped)

        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            return cls._compact_text(stripped)
        if not isinstance(payload, dict):
            return None

        kind = " ".join(
            [
                str(payload.get("type", "")),
                str(payload.get("event", "")),
                str(payload.get("name", "")),
                str(payload.get("tool", "")),
                str(payload.get("tool_name", "")),
            ]
        ).lower()

        command = cls._find_first_string(payload, keys=("cmd", "command", "shell_command"))
        path = cls._find_first_path(payload)
        pattern = cls._find_first_string(payload, keys=("pattern", "query", "glob", "q"))
        patch_text = cls._find_first_string(payload, keys=("patch", "diff", "chars", "text", "input"))
        start_line = cls._find_first_int(payload, keys=("start_line", "from_line", "lineno", "line_start"))
        end_line = cls._find_first_int(payload, keys=("end_line", "to_line", "line_end"))

        if command:
            return cls._describe_shell_command(command)

        if patch_text:
            patch_desc = cls._describe_patch_stats(patch_text)
            if patch_desc:
                return patch_desc

        if any(token in kind for token in ("apply_patch", "edit", "write", "update", "create", "mkdir", "touch")):
            if path:
                return f"修改文件: {cls._compact_text(path)}"
            return "修改文件"

        if any(token in kind for token in ("delete", "remove", "unlink")):
            if path:
                return f"删除文件: {cls._compact_text(path)}"
            return "删除文件"

        if any(token in kind for token in ("read", "open", "view", "cat")):
            if path:
                if start_line is not None and end_line is not None and end_line >= start_line:
                    return f"读取文件: {cls._compact_text(path)} (第{start_line}-{end_line}行, 共{end_line - start_line + 1}行)"
                return f"读取文件: {cls._compact_text(path)}"
            return "读取文件"

        if any(token in kind for token in ("search", "find", "grep", "rg", "glob")):
            if pattern:
                return f"搜索内容: {cls._compact_text(pattern)}"
            if path:
                return f"搜索文件: {cls._compact_text(path)}"
            return "搜索内容"

        if stream_name == "stderr":
            return cls._compact_text(stripped)

        return None

    @classmethod
    def should_emit_stderr_line(cls, line: str) -> bool:
        stripped = line.strip()
        if not stripped:
            return False
        if not stripped.startswith("{"):
            return True
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            return True
        if not isinstance(payload, dict):
            return False
        return cls._payload_indicates_error(payload)

    @classmethod
    def _payload_indicates_error(cls, payload: dict[str, Any]) -> bool:
        for candidate in cls._walk_json(payload):
            if not isinstance(candidate, dict):
                continue
            error_value = candidate.get("error")
            if isinstance(error_value, str) and error_value.strip():
                return True
            if isinstance(error_value, dict) and error_value:
                return True

            text_parts: list[str] = []
            for key in ("type", "event", "name", "level", "severity", "status", "message"):
                value = candidate.get(key)
                if isinstance(value, str) and value.strip():
                    text_parts.append(value.strip().lower())
            if not text_parts:
                continue
            merged = " ".join(text_parts)
            if any(token in merged for token in ("error", "failed", "exception", "fatal", "timeout")):
                return True
        return False

    @staticmethod
    def sanitize_stderr(*, stderr: str, returncode: int, final_message: str) -> str:
        if not stderr:
            return ""
        lowered = stderr.lower()
        has_transport_marker = "unexpectedcontenttype" in lowered or "channel closed" in lowered
        if has_transport_marker and returncode == 0 and final_message.strip():
            return ""
        return stderr

    @staticmethod
    def _int_like(value: object) -> Optional[int]:
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned.isdigit():
                return int(cleaned)
        return None

    @classmethod
    def _usage_from_payload(cls, payload: dict[str, object]) -> Optional[dict[str, int]]:
        usage: dict[str, int] = {}
        for normalized_key, aliases in TOKEN_USAGE_ALIASES.items():
            for alias in aliases:
                parsed = cls._int_like(payload.get(alias))
                if parsed is not None:
                    usage[normalized_key] = parsed
                    break

        if "total_tokens" not in usage and ("input_tokens" in usage or "output_tokens" in usage):
            usage["total_tokens"] = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
        return usage or None

    @classmethod
    def _walk_json(cls, obj: object, max_depth: int = 5, depth: int = 0):
        if depth > max_depth:
            return
        if isinstance(obj, dict):
            yield obj
            for value in obj.values():
                yield from cls._walk_json(value, max_depth=max_depth, depth=depth + 1)
        elif isinstance(obj, list):
            for item in obj:
                yield from cls._walk_json(item, max_depth=max_depth, depth=depth + 1)

    @classmethod
    def discover_token_usage(cls, output: str) -> Optional[dict[str, int]]:
        best: Optional[dict[str, int]] = None
        best_score: tuple[int, int, int] = (0, 0, -1)
        for raw_line in output.splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue

            for candidate in cls._walk_json(payload):
                if not isinstance(candidate, dict):
                    continue
                usage = cls._usage_from_payload(candidate)
                if usage is None:
                    continue
                score = (
                    1 if "total_tokens" in usage else 0,
                    len(usage),
                    usage.get("total_tokens", usage.get("input_tokens", 0) + usage.get("output_tokens", 0)),
                )
                if score >= best_score:
                    best = usage
                    best_score = score
        return best

    @staticmethod
    def _extract_line_session_id(line: str, *, require_uuid: bool) -> Optional[str]:
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict):
                for key in ("session_id", "conversation_id", "thread_id", "id"):
                    normalized = CodexService._normalize_session_id(payload.get(key), require_uuid=require_uuid)
                    if normalized:
                        return normalized
                session = payload.get("session")
                if isinstance(session, dict):
                    normalized = CodexService._normalize_session_id(session.get("id"), require_uuid=require_uuid)
                    if normalized:
                        return normalized

        uuid_match = UUID_RE.search(line)
        if uuid_match:
            return uuid_match.group(0)

        return None

    @classmethod
    def discover_session_id(cls, output: str, *, require_uuid: bool = True) -> Optional[str]:
        for raw_line in output.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            extracted = cls._extract_line_session_id(line, require_uuid=require_uuid)
            if extracted:
                return extracted
        return None
