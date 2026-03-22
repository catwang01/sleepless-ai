from __future__ import annotations

import json
import importlib.util
import logging
import re
import sys
from pathlib import Path

import pytest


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
                "rounds": [{"round": 1, "task": "do work", "codex_returncode": 0}],
            }
        ),
        encoding="utf-8",
    )

    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body><div id='root'></div></body></html>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    status, content_type, body = module.resolve_conversation_ui_response(
        request_path="/api/conversation",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert content_type.startswith("application/json")
    payload = json.loads(body.decode("utf-8"))
    assert payload["goal"] == "ship feature"

    status, _, body = module.resolve_conversation_ui_response(
        request_path="/",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert "<div id='root'></div>" in body.decode("utf-8")

    status, _, body = module.resolve_conversation_ui_response(
        request_path="/assets/app.js",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert "console.log('ok');" in body.decode("utf-8")

    status, _, body = module.resolve_conversation_ui_response(
        request_path="/rounds/1",
        conversation_path=conversation_path,
        ui_dist_dir=dist_dir,
    )
    assert status == 200
    assert "<div id='root'></div>" in body.decode("utf-8")


def test_resolve_conversation_log_path_supports_session_placeholder() -> None:
    module = _load_module()
    rounds = [{"session_id": "123e4567-e89b-12d3-a456-426614174000"}]

    path = module.resolve_conversation_log_path(".sla/sessions/{session_id}.json", rounds)

    assert path.name == "123e4567-e89b-12d3-a456-426614174000.json"


def test_resolve_conversation_log_path_rewrites_legacy_default_name() -> None:
    module = _load_module()
    rounds = [{"session_id": "123e4567-e89b-12d3-a456-426614174000"}]

    path = module.resolve_conversation_log_path(".sla/sessions/conversation.json", rounds)

    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-123e4567-e89b-12d3-a456-426614174000\.json",
        path.name,
    )


def test_resolve_conversation_log_path_keeps_custom_name_without_placeholder() -> None:
    module = _load_module()
    rounds = [{"session_id": "123e4567-e89b-12d3-a456-426614174000"}]

    path = module.resolve_conversation_log_path(".sla/sessions/custom-log.json", rounds)

    assert path.name == "custom-log.json"


def test_resolve_conversation_log_path_rewrites_legacy_default_name_without_session() -> None:
    module = _load_module()
    rounds = [{"session_id": None}, {"session_id_missing": True}]

    with pytest.raises(ValueError, match="Session id is required"):
        module.resolve_conversation_log_path(".sla/sessions/conversation.json", rounds)


def test_resolve_conversation_log_path_prefers_top_level_session_placeholder() -> None:
    module = _load_module()
    rounds = [{"session_id": "sess_legacy_round_value"}]

    path = module.resolve_conversation_log_path(
        ".sla/sessions/{session_id}.json",
        rounds,
        session={"id": "sess_top_level_001"},
    )

    assert path.name == "sess_top_level_001.json"


def test_resolve_conversation_log_path_prefers_top_level_session_id_placeholder() -> None:
    module = _load_module()
    rounds = [{"session_id": "sess_legacy_round_value"}]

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
        session={"id": "sess_top_level_001", "init_time": "2026-03-22-12-30"},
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
                "rounds": [
                    {"session_id": ""},
                    {"session_id": None},
                    {"session_id": "sess_latest_789"},
                ]
            }
        ),
        encoding="utf-8",
    )

    session_id = module.resolve_resume_session_id(str(conversation_path))

    assert session_id == "sess_latest_789"


def test_resolve_resume_session_id_from_top_level_session_in_conversation_log(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session": {"id": "sess_top_level_888"},
                "rounds": [
                    {"session_id": "sess_round_fallback_111"},
                ],
            }
        ),
        encoding="utf-8",
    )

    session_id = module.resolve_resume_session_id(str(conversation_path))

    assert session_id == "sess_top_level_888"


def test_resolve_resume_session_id_from_top_level_session_id_in_conversation_log(tmp_path: Path) -> None:
    module = _load_module()
    conversation_path = tmp_path / "conversation.json"
    conversation_path.write_text(
        json.dumps(
            {
                "session": {"session_id": "sess_top_level_new_888"},
                "rounds": [
                    {"session_id": "sess_round_fallback_111"},
                ],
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
                "rounds": [{"session_id": ""}, {"session_id": None}],
            }
        ),
        encoding="utf-8",
    )

    session_id = module.resolve_resume_session_id(str(conversation_path))

    assert session_id is None


def test_parse_args_defaults_legacy_options_to_run_subcommand() -> None:
    module = _load_module()

    args = module._parse_args(["--config", "dummy.json", "--max-rounds", "3"])

    assert args.command == "run"
    assert args.config == "dummy.json"
    assert args.max_rounds == 3


def test_parse_args_supports_verbose_flag_for_legacy_run_mode() -> None:
    module = _load_module()

    args = module._parse_args(["--verbose", "--config", "dummy.json"])

    assert args.command == "run"
    assert args.verbose is True


def test_parse_args_defaults_max_rounds_to_20() -> None:
    module = _load_module()

    args = module._parse_args(["--config", "dummy.json"])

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
