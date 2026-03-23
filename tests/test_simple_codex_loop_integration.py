from __future__ import annotations

import json
import importlib.util
import logging
import re
import sys
from pathlib import Path

import pytest

from sla.infrastructure.session_store import (
    normalize_worktree_session,
    read_latest_session_ref_from_conversation_log,
    read_latest_worktree_session_from_conversation_log,
    resolve_resume_session_data_path,
)
from sla.infrastructure.session_store import resolve_session_data_path
from sla.presentation.tui import viewer as tui_viewer


def _load_module():
    module_path = Path(__file__).resolve().parents[1] / "src" / "sla" / "simple_codex_loop.py"
    spec = importlib.util.spec_from_file_location("simple_codex_loop_module", module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_conversation_ui_serves_api_and_static_assets(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "goal": "ship feature",
                "status": "done",
                "session": {"session_id": "sess_ui_001", "entries": []},
            }
        ),
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body><div id='root'></div></body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    status, content_type, body = tui_viewer.resolve_conversation_ui_response(
        request_path="/api/conversation",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert content_type.startswith("application/json")
    payload = json.loads(body.decode("utf-8"))
    assert payload["goal"] == "ship feature"

    status, _, body = tui_viewer.resolve_conversation_ui_response(
        request_path="/",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert "<div id='root'></div>" in body.decode("utf-8")

    status, _, body = tui_viewer.resolve_conversation_ui_response(
        request_path="/assets/app.js",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert "console.log('ok');" in body.decode("utf-8")

    status, _, body = tui_viewer.resolve_conversation_ui_response(
        request_path="/rounds/1",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert "<div id='root'></div>" in body.decode("utf-8")


def test_conversation_ui_api_cache_refreshes_on_file_change(tmp_path: Path) -> None:
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(json.dumps({"goal": "v1"}), encoding="utf-8")
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    status, _, body = tui_viewer.resolve_conversation_ui_response(
        request_path="/api/conversation",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert json.loads(body.decode("utf-8"))["goal"] == "v1"

    conversation_path.write_text(json.dumps({"goal": "v2"}), encoding="utf-8")
    status, _, body = tui_viewer.resolve_conversation_ui_response(
        request_path="/api/conversation",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert json.loads(body.decode("utf-8"))["goal"] == "v2"


def test_normalize_worktree_session_trims_fields_and_optional_session_id() -> None:
    normalized = normalize_worktree_session({"path": " /tmp/w ", "branch": " main ", "session_id": " sess-1 "})

    assert normalized == {"path": "/tmp/w", "branch": "main", "session_id": "sess-1"}


def test_normalize_worktree_session_rejects_invalid_payload() -> None:
    assert normalize_worktree_session(None) is None
    assert normalize_worktree_session({"path": "", "branch": "main"}) is None
    assert normalize_worktree_session({"path": "/tmp/w", "branch": ""}) is None


def test_resolve_conversation_log_path_supports_session_placeholder() -> None:
    module = _load_module()
    rounds: list[dict[str, object]] = []

    path = module.resolve_conversation_log_path(
        ".sla/sessions/{session_id}.json",
        rounds,
        session={"session_id": "123e4567-e89b-12d3-a456-426614174000"},
    )

    assert path.name == "123e4567-e89b-12d3-a456-426614174000.json"


def test_resolve_conversation_log_path_rewrites_legacy_default_name() -> None:
    module = _load_module()
    rounds: list[dict[str, object]] = []

    path = module.resolve_conversation_log_path(
        ".sla/sessions/conversation.json",
        rounds,
        session={"session_id": "123e4567-e89b-12d3-a456-426614174000"},
    )

    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-123e4567-e89b-12d3-a456-426614174000\.json",
        path.name,
    )


def test_resolve_conversation_log_path_keeps_custom_name_without_placeholder() -> None:
    module = _load_module()
    rounds: list[dict[str, object]] = []

    path = module.resolve_conversation_log_path(".sla/sessions/custom-log.json", rounds)

    assert path.name == "custom-log.json"


def test_resolve_conversation_log_path_rewrites_legacy_default_name_without_session() -> None:
    module = _load_module()
    rounds: list[dict[str, object]] = []

    with pytest.raises(ValueError, match="Session id is required"):
        module.resolve_conversation_log_path(".sla/sessions/conversation.json", rounds)


def test_resolve_conversation_log_path_requires_session_id_field() -> None:
    module = _load_module()
    with pytest.raises(ValueError, match="Session id is required"):
        module.resolve_conversation_log_path(
            ".sla/sessions/{session_id}.json",
            rounds=[],
            session={"id": "sess_top_level_001"},
        )


def test_resolve_conversation_log_path_prefers_top_level_session_id_placeholder() -> None:
    module = _load_module()
    rounds: list[dict[str, object]] = []

    path = module.resolve_conversation_log_path(
        ".sla/sessions/{session_id}.json",
        rounds,
        session={"session_id": "sess_top_level_new_001"},
    )

    assert path.name == "sess_top_level_new_001.json"


def test_resolve_conversation_log_path_uses_session_init_time_when_available() -> None:
    module = _load_module()

    path = module.resolve_conversation_log_path(
        ".sla/sessions/conversation.json",
        rounds=[],
        session={"session_id": "sess_top_level_new_001", "init_time": "2026-03-22-11-58"},
    )

    assert path.name == "2026-03-22-11-58-sess_top_level_new_001.json"


def test_resolve_conversation_log_path_supports_init_time_placeholder() -> None:
    module = _load_module()

    path = module.resolve_conversation_log_path(
        ".sla/sessions/{session_id}_{init_time}.dat",
        rounds=[],
        session={"session_id": "sess_top_level_001", "init_time": "2026-03-22-12-30"},
    )

    assert path.name == "sess_top_level_001_2026-03-22-12-30.dat"


def test_discover_session_id_accepts_non_uuid_session_id_fields() -> None:
    module = _load_module()
    output = '\n'.join([
        '{"type":"event","session_id":"sess_abc123"}',
        '{"type":"event","session":{"id":"sess_nested_456"}}',
    ])

    session_id = module.discover_session_id(output)

    assert session_id == "sess_abc123"


def test_discover_token_usage_picks_nested_usage_payload() -> None:
    module = _load_module()
    output = "\n".join(
        [
            '{"type":"event","usage":{"input_tokens":3,"output_tokens":4}}',
            '{"type":"response.completed","response":{"usage":{"input_tokens":8,"output_tokens":13,"total_tokens":21}}}',
        ]
    )

    usage = module.discover_token_usage(output)

    assert usage == {"input_tokens": 8, "output_tokens": 13, "total_tokens": 21}


def test_resolve_resume_session_id_from_conversation_log(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session": {"session_id": "sess_latest_789"}
            }
        ),
        encoding="utf-8",
    )

    session_id = module.resolve_resume_session_id(str(conversation_path))

    assert session_id == "sess_latest_789"


def test_resolve_resume_session_id_requires_session_id_field(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session": {"id": "sess_top_level_888"},
            }
        ),
        encoding="utf-8",
    )

    session_id = module.resolve_resume_session_id(str(conversation_path))

    assert session_id is None


def test_resolve_resume_session_id_from_top_level_session_id_in_conversation_log(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session": {"session_id": "sess_top_level_new_888"},
            }
        ),
        encoding="utf-8",
    )

    session_id = module.resolve_resume_session_id(str(conversation_path))

    assert session_id == "sess_top_level_new_888"


def test_resolve_resume_session_id_returns_none_for_invalid_conversation_log(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session": {"id": " "},
            }
        ),
        encoding="utf-8",
    )

    session_id = module.resolve_resume_session_id(str(conversation_path))

    assert session_id is None


def test_read_latest_session_ref_from_conversation_log_reads_id_and_init_time(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session_ref": {
                    "session_id": "sess_top_level_001",
                    "init_time": "2026-03-22-12-30",
                },
                "session": {"session_id": "sess_fallback"},
            }
        ),
        encoding="utf-8",
    )

    ref = read_latest_session_ref_from_conversation_log(conversation_path)

    assert ref == {
        "id": "sess_top_level_001",
        "session_id": "sess_top_level_001",
        "init_time": "2026-03-22-12-30",
    }


def test_read_latest_session_ref_from_conversation_log_falls_back_to_created_at(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "created_at": "2026-03-22T12:30:44+00:00",
                "session": {"session_id": "sess_top_level_001"},
            }
        ),
        encoding="utf-8",
    )

    ref = read_latest_session_ref_from_conversation_log(conversation_path)

    assert ref == {
        "id": "sess_top_level_001",
        "session_id": "sess_top_level_001",
        "init_time": "2026-03-22-12-30",
    }


def test_read_latest_session_ref_from_conversation_log_returns_none_for_invalid_init_time(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session_ref": {
                    "session_id": "sess_top_level_001",
                    "init_time": "not-a-time",
                },
                "session": {"session_id": "sess_top_level_001"},
            }
        ),
        encoding="utf-8",
    )

    ref = read_latest_session_ref_from_conversation_log(conversation_path)

    assert ref is None


def test_read_latest_worktree_session_from_conversation_log_reads_top_level_field(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "worktree_session": {
                    "path": "/tmp/worktree-1",
                    "branch": "codex-loop-1",
                    "session_id": "sess_top_level_001",
                }
            }
        ),
        encoding="utf-8",
    )

    worktree = read_latest_worktree_session_from_conversation_log(conversation_path)

    assert worktree == {
        "path": "/tmp/worktree-1",
        "branch": "codex-loop-1",
        "session_id": "sess_top_level_001",
    }


def test_read_latest_worktree_session_from_conversation_log_prefers_system_state(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "system_state": {
                    "current_session_id": "sess_system_001",
                    "current_worktree_path": "/tmp/worktree-system",
                    "worktrees": {
                        "/tmp/worktree-system": {
                            "path": "/tmp/worktree-system",
                            "branch": "codex-loop-system",
                            "session_id": "sess_system_001",
                        }
                    },
                },
                "worktree_session": {
                    "path": "/tmp/worktree-top",
                    "branch": "codex-loop-top",
                },
            }
        ),
        encoding="utf-8",
    )

    worktree = read_latest_worktree_session_from_conversation_log(conversation_path)

    assert worktree == {
        "path": "/tmp/worktree-system",
        "branch": "codex-loop-system",
        "session_id": "sess_system_001",
    }


def test_read_latest_worktree_session_from_conversation_log_falls_back_to_session_metadata(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session": {
                    "metadata": {
                        "active_worktree_session": {
                            "path": "/tmp/worktree-2",
                            "branch": "codex-loop-2",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    worktree = read_latest_worktree_session_from_conversation_log(conversation_path)

    assert worktree == {
        "path": "/tmp/worktree-2",
        "branch": "codex-loop-2",
    }


def test_resolve_session_data_path_builds_expected_filename(tmp_path: Path) -> None:
    resolved = resolve_session_data_path(
        storage_dir=tmp_path,
        session_id="sess_top_level_001",
        init_time="2026-03-22-12-30",
        suffix=".dat",
    )

    assert resolved == (tmp_path / "sess_top_level_001_2026-03-22-12-30.dat").resolve()


def test_resolve_session_data_path_rejects_invalid_init_time(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Invalid session init_time format"):
        resolve_session_data_path(
            storage_dir=tmp_path,
            session_id="sess_top_level_001",
            init_time="2026/03/22 12:30",
        )


def test_resolve_resume_session_data_path_locates_existing_code_file(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session_ref": {
                    "session_id": "sess_top_level_001",
                    "init_time": "2026-03-22-12-30",
                }
            }
        ),
        encoding="utf-8",
    )
    code_file = tmp_path / "sess_top_level_001_2026-03-22-12-30.dat"
    code_file.write_text("print('ok')\n", encoding="utf-8")

    resolved = resolve_resume_session_data_path(
        str(conversation_path),
        storage_dir=tmp_path,
    )

    assert resolved == code_file.resolve()


def test_resolve_resume_session_data_path_returns_none_when_code_file_missing(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session_ref": {
                    "session_id": "sess_top_level_001",
                    "init_time": "2026-03-22-12-30",
                }
            }
        ),
        encoding="utf-8",
    )

    resolved = resolve_resume_session_data_path(
        str(conversation_path),
        storage_dir=tmp_path,
    )

    assert resolved is None


def test_resolve_resume_session_data_path_keeps_sessions_isolated(tmp_path: Path) -> None:
    module = _load_module()
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True)

    session_a_log = tmp_path / "session-a.json"
    session_b_log = tmp_path / "session-b.json"
    session_a_log.write_text(
        json.dumps(
            {
                "session_ref": {
                    "session_id": "sess_A",
                    "init_time": "2026-03-22-10-00",
                }
            }
        ),
        encoding="utf-8",
    )
    session_b_log.write_text(
        json.dumps(
            {
                "session_ref": {
                    "session_id": "sess_B",
                    "init_time": "2026-03-22-10-05",
                }
            }
        ),
        encoding="utf-8",
    )

    file_a = storage_dir / "sess_A_2026-03-22-10-00.dat"
    file_b = storage_dir / "sess_B_2026-03-22-10-05.dat"
    file_a.write_text("A", encoding="utf-8")
    file_b.write_text("B", encoding="utf-8")

    resolved_a = resolve_resume_session_data_path(str(session_a_log), storage_dir=storage_dir)
    resolved_b = resolve_resume_session_data_path(str(session_b_log), storage_dir=storage_dir)

    assert resolved_a == file_a.resolve()
    assert resolved_b == file_b.resolve()
    assert resolved_a != resolved_b


def test_parse_args_requires_explicit_subcommand_for_run_options() -> None:
    module = _load_module()
    with pytest.raises(SystemExit):
        module._parse_args(["--config", "dummy.json", "--max-rounds", "3"])


def test_parse_args_requires_explicit_subcommand_for_verbose() -> None:
    module = _load_module()
    with pytest.raises(SystemExit):
        module._parse_args(["--verbose", "--config", "dummy.json"])


def test_parse_args_defaults_max_rounds_to_20() -> None:
    module = _load_module()

    args = module._parse_args(["run", "--config", "dummy.json"])

    assert args.command == "run"
    assert args.max_rounds == 20


def test_parse_args_defaults_to_help_without_args() -> None:
    module = _load_module()

    args = module._parse_args([])

    assert args.command == "help"


def test_parse_args_accepts_help_subcommand() -> None:
    module = _load_module()

    args = module._parse_args(["help"])

    assert args.command == "help"


def test_main_without_args_prints_help(monkeypatch, capsys) -> None:
    module = _load_module()
    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py"])

    exit_code = module.main()
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "Simple Codex loop CLI." in output
    assert "{init,run,resume,help}" in output


def test_main_init_creates_config_file(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    output_path = tmp_path / "config.local.json"
    agents_output_path = tmp_path / "AGENTS.local.md"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "simple_codex_loop.py",
            "init",
            "--output",
            str(output_path),
            "--agents-output",
            str(agents_output_path),
        ],
    )

    exit_code = module.main()

    assert exit_code == 0
    content = output_path.read_text(encoding="utf-8")
    assert '"workers"' in content
    assert '"manager"' in content
    agents_content = agents_output_path.read_text(encoding="utf-8")
    assert "manager agent for a Codex worker pool" in agents_content


def test_parse_args_defaults_config_to_dot_sla_path() -> None:
    module = _load_module()

    args = module._parse_args(["run"])

    assert args.command == "run"
    assert args.config == ".sla/config.json"


def test_main_configures_warning_logging_by_default(monkeypatch) -> None:
    module = _load_module()
    captured: dict[str, object] = {}

    def fake_basic_config(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(module.logging, "basicConfig", fake_basic_config)
    monkeypatch.setattr(module, "_run_loop", lambda _args: 0)
    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy.json"])

    exit_code = module.main()

    assert exit_code == 0
    assert captured["level"] == logging.WARNING
    assert "%(asctime)s" in str(captured["format"])
    assert "%(levelname)s" in str(captured["format"])
    assert "%(message)s" in str(captured["format"])


def test_main_configures_debug_logging_when_verbose_enabled(monkeypatch) -> None:
    module = _load_module()
    captured: dict[str, object] = {}

    def fake_basic_config(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(module.logging, "basicConfig", fake_basic_config)
    monkeypatch.setattr(module, "_run_loop", lambda _args: 0)
    monkeypatch.setattr(sys, "argv", ["simple_codex_loop.py", "run", "--config", "dummy.json", "--verbose"])

    exit_code = module.main()

    assert exit_code == 0
    assert captured["level"] == logging.DEBUG


def test_configure_logging_filters_third_party_debug_records() -> None:
    module = _load_module()
    module._configure_logging(verbose=True)
    root_logger = module.logging.getLogger()
    assert root_logger.handlers
    handler = root_logger.handlers[0]

    external_debug = logging.LogRecord(
        name="httpx",
        level=logging.DEBUG,
        pathname=__file__,
        lineno=1,
        msg="external debug",
        args=(),
        exc_info=None,
    )
    first_party_debug = logging.LogRecord(
        name="sla.infrastructure.session_store",
        level=logging.DEBUG,
        pathname=__file__,
        lineno=1,
        msg="first party debug",
        args=(),
        exc_info=None,
    )
    external_warning = logging.LogRecord(
        name="httpx",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="external warning",
        args=(),
        exc_info=None,
    )

    assert bool(handler.filter(external_debug)) is False
    assert bool(handler.filter(first_party_debug)) is True
    assert bool(handler.filter(external_warning)) is True


def test_configure_logging_allows_simple_codex_loop_debug_records() -> None:
    module = _load_module()
    module._configure_logging(verbose=True)
    root_logger = module.logging.getLogger()
    assert root_logger.handlers
    handler = root_logger.handlers[0]

    module_debug = logging.LogRecord(
        name="simple_codex_loop_module",
        level=logging.DEBUG,
        pathname=__file__,
        lineno=1,
        msg="module debug",
        args=(),
        exc_info=None,
    )

    assert bool(handler.filter(module_debug)) is True
