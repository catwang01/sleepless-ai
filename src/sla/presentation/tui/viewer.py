from __future__ import annotations

import json
import mimetypes
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..conversation import build_conversation_view
from ..renderers import TuiConversationRenderer
from .input import prompt_input


_CONVERSATION_API_CACHE_LOCK = threading.Lock()
_CONVERSATION_API_CACHE: dict[str, tuple[int, bytes]] = {}


def resolve_ui_dist_dir(ui_dist_dir: Path | None = None) -> Path:
    if ui_dist_dir is not None:
        return ui_dist_dir.resolve()
    return (Path(__file__).resolve().parents[3] / "frontend" / "dist").resolve()


def _load_conversation_api_body(conversation_path: Path) -> tuple[bytes | None, bytes | None]:
    cache_key = str(conversation_path.resolve())
    try:
        stat_result = conversation_path.stat()
    except OSError:
        return None, b"conversation log not found"
    version = int(stat_result.st_mtime_ns)

    with _CONVERSATION_API_CACHE_LOCK:
        cached = _CONVERSATION_API_CACHE.get(cache_key)
        if cached is not None and cached[0] == version:
            return cached[1], None

    try:
        payload = json.loads(conversation_path.read_text(encoding="utf-8"))
    except OSError:
        return None, b"conversation log not found"
    except json.JSONDecodeError:
        return None, b"conversation log is invalid JSON"

    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    with _CONVERSATION_API_CACHE_LOCK:
        _CONVERSATION_API_CACHE[cache_key] = (version, body)
    return body, None


def resolve_conversation_ui_response(
    request_path: str,
    conversation_path: Path,
    ui_dist_dir: Path,
) -> tuple[int, str, bytes]:
    index_path = ui_dist_dir / "index.html"

    if request_path == "/api/conversation":
        body, error = _load_conversation_api_body(conversation_path)
        if error is not None:
            status = HTTPStatus.NOT_FOUND if error == b"conversation log not found" else HTTPStatus.INTERNAL_SERVER_ERROR
            return status, "text/plain; charset=utf-8", error
        assert body is not None
        return HTTPStatus.OK, "application/json; charset=utf-8", body

    if not index_path.exists():
        return (
            HTTPStatus.NOT_FOUND,
            "text/plain; charset=utf-8",
            b"frontend build not found. Run: cd frontend && npm install && npm run build",
        )

    if request_path in ("/", ""):
        return HTTPStatus.OK, "text/html; charset=utf-8", index_path.read_bytes()

    static_candidate = (ui_dist_dir / request_path.lstrip("/")).resolve()
    if static_candidate.exists() and static_candidate.is_file() and static_candidate.is_relative_to(ui_dist_dir):
        mime, _ = mimetypes.guess_type(static_candidate.name)
        content_type = f"{mime}; charset=utf-8" if mime and mime.startswith("text/") else (mime or "application/octet-stream")
        return HTTPStatus.OK, content_type, static_candidate.read_bytes()

    return HTTPStatus.OK, "text/html; charset=utf-8", index_path.read_bytes()


def create_conversation_handler(path: Path, ui_dist_dir: Path):
    conversation_path = path.resolve()
    static_root = ui_dist_dir.resolve()

    class ConversationHandler(BaseHTTPRequestHandler):
        def _send_response(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: ANN401
            return

        def do_GET(self) -> None:  # noqa: N802
            request_path = urlparse(self.path).path
            status, content_type, body = resolve_conversation_ui_response(
                request_path=request_path,
                conversation_path=conversation_path,
                ui_dist_dir=static_root,
            )
            self._send_response(status=status, content_type=content_type, body=body)

    return ConversationHandler


def _rounds_from_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rounds_value = payload.get("rounds")
    if not isinstance(rounds_value, list):
        return []
    rounds: list[dict[str, Any]] = []
    for index, round_item in enumerate(rounds_value, start=1):
        if not isinstance(round_item, dict):
            continue
        round_value = round_item.get("round")
        round_number = int(round_value) if isinstance(round_value, int) else index
        returncode_value = round_item.get("codex_returncode")
        returncode = returncode_value if isinstance(returncode_value, int) else None
        messages: list[dict[str, Any]] = []
        for message in round_item.get("messages") if isinstance(round_item.get("messages"), list) else []:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            content = message.get("content")
            if isinstance(role, str) and isinstance(content, str):
                message_payload = {"role": role, "content": content}
                if isinstance(message.get("timestamp"), str) and message["timestamp"].strip():
                    message_payload["timestamp"] = message["timestamp"].strip()
                messages.append(message_payload)
        rounds.append({"round": round_number, "codex_returncode": returncode, "messages": messages})
    return rounds


def serve_conversation_ui(path: Path, host: str, port: int, ui_dist_dir: Path | None = None) -> None:
    dist_dir = resolve_ui_dist_dir(ui_dist_dir)
    handler_cls = create_conversation_handler(path=path, ui_dist_dir=dist_dir)
    tui_renderer = TuiConversationRenderer()
    with ThreadingHTTPServer((host, port), handler_cls) as server:
        print(f"\nConversation UI: http://{host}:{port}")
        print(f"Frontend dist dir: {dist_dir}")
        print("Type 'q' to stop viewer.")
        print("Viewer commands: q, quit, exit, tui")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            while True:
                raw = prompt_input("viewer> ", profile="viewer").strip().lower()
                if raw in {"q", "quit", "exit"}:
                    break
                if raw == "tui":
                    try:
                        payload = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        print("Failed to load conversation log.")
                        continue
                    session_payload = payload.get("session") if isinstance(payload.get("session"), dict) else {}
                    view = build_conversation_view(
                        created_at=str(payload.get("created_at") or ""),
                        repo_path=str(payload.get("repo_path") or ""),
                        goal=str(payload.get("goal") or ""),
                        status=str(payload.get("status") or ""),
                        codex_session_id=str(
                            payload.get("codex_session_id")
                            or session_payload.get("session_id")
                            or session_payload.get("id")
                            or ""
                        )
                        or None,
                        sla_session_id=str(payload.get("sla_session_id") or "") or None,
                        max_rounds=int(payload.get("max_rounds") or 0),
                        codex_token_usage_total=payload.get("codex_token_usage_total") or {},
                        rounds=_rounds_from_payload(payload),
                    )
                    print(tui_renderer.render(view))
                    continue
                if raw in {"", "help"}:
                    print("Viewer commands: q, quit, exit, tui")
                    continue
                print("Unknown command. Use q to stop viewer.")
        except (EOFError, KeyboardInterrupt):
            pass
        finally:
            server.shutdown()
            worker.join(timeout=5)
            print("\nViewer stopped.")
