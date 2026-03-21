from __future__ import annotations

import stat
from pathlib import Path

from codex_supervisor.codex_cli import CodexWorker

SESSION_ID = "123e4567-e89b-42d3-a456-426614174000"


def _write_fake_codex(path: Path, *, emit_session: bool, emit_usage: bool = False) -> Path:
    script = path / "fake_codex.py"
    session_line = f'print("{SESSION_ID}")' if emit_session else ""
    usage_line = 'print(\'{"usage":{"input_tokens":7,"output_tokens":11,"total_tokens":18}}\')' if emit_usage else ""
    script.write_text(
        "\n".join(
            [
                "#!/usr/bin/env python3",
                "from __future__ import annotations",
                "import sys",
                "from pathlib import Path",
                "",
                "args = sys.argv[1:]",
                "assert args and args[0] == 'exec'",
                "o_idx = args.index('-o')",
                "output_file = Path(args[o_idx + 1])",
                "payload = args[o_idx + 2:]",
                "if payload and payload[0] == 'resume':",
                "    prompt = payload[2]",
                "else:",
                "    prompt = payload[-1]",
                f"{session_line}",
                f"{usage_line}",
                "output_file.write_text(f'FINAL::{prompt}', encoding='utf-8')",
            ]
        ),
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def _write_fake_codex_with_transport_stderr(path: Path) -> Path:
    script = path / "fake_codex_transport.py"
    script.write_text(
        "\n".join(
            [
                "#!/usr/bin/env python3",
                "from __future__ import annotations",
                "import sys",
                "from pathlib import Path",
                "",
                "args = sys.argv[1:]",
                "o_idx = args.index('-o')",
                "output_file = Path(args[o_idx + 1])",
                f'print("{SESSION_ID}")',
                "print('channel closed while reading event stream', file=sys.stderr)",
                "print('UnexpectedContentType: text/plain', file=sys.stderr)",
                "output_file.write_text('FINAL::ok', encoding='utf-8')",
            ]
        ),
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_worker_reuses_session_id_from_previous_run(tmp_path: Path) -> None:
    fake_codex = _write_fake_codex(tmp_path, emit_session=True)
    worker = CodexWorker(
        worker_id=1,
        repo_path=tmp_path,
        codex_bin=str(fake_codex),
        full_auto=False,
        skip_git_repo_check=False,
    )

    first = worker.run("task one", timeout_seconds=10)
    assert first.returncode == 0
    assert first.session_id == SESSION_ID
    assert first.session_id_missing is False
    assert "resume" not in first.command

    second = worker.run("task two", timeout_seconds=10)
    assert second.returncode == 0
    assert second.session_id == SESSION_ID
    assert second.session_id_missing is False
    resume_idx = second.command.index("resume")
    assert second.command[resume_idx + 1] == SESSION_ID


def test_worker_marks_missing_session_id_when_not_found(tmp_path: Path) -> None:
    fake_codex = _write_fake_codex(tmp_path, emit_session=False)
    worker = CodexWorker(
        worker_id=1,
        repo_path=tmp_path,
        codex_bin=str(fake_codex),
        full_auto=False,
        skip_git_repo_check=False,
    )

    result = worker.run("task", timeout_seconds=10)

    assert result.returncode == 0
    assert result.session_id is None
    assert result.session_id_missing is True


def test_worker_extracts_token_usage(tmp_path: Path) -> None:
    fake_codex = _write_fake_codex(tmp_path, emit_session=True, emit_usage=True)
    worker = CodexWorker(
        worker_id=1,
        repo_path=tmp_path,
        codex_bin=str(fake_codex),
        full_auto=False,
        skip_git_repo_check=False,
    )

    result = worker.run("task", timeout_seconds=10)

    assert result.returncode == 0
    assert result.token_usage == {"input_tokens": 7, "output_tokens": 11, "total_tokens": 18}


def test_worker_filters_benign_transport_stderr_when_final_message_exists(tmp_path: Path) -> None:
    fake_codex = _write_fake_codex_with_transport_stderr(tmp_path)
    worker = CodexWorker(
        worker_id=1,
        repo_path=tmp_path,
        codex_bin=str(fake_codex),
        full_auto=False,
        skip_git_repo_check=False,
    )

    result = worker.run("task", timeout_seconds=10)

    assert result.returncode == 0
    assert result.final_message == "FINAL::ok"
    assert result.stderr == ""
