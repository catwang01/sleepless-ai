from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from sla.infrastructure.codex_service import CodexService


class _FakeStream:
    def __init__(self, proc: "_BaseFakePopen", *, lines: list[str] | None = None) -> None:
        self._proc = proc
        self._lines = list(lines or [])

    def readline(self) -> str:
        if self._lines:
            return self._lines.pop(0)
        while self._proc.returncode is None:
            time.sleep(0.01)
        return ""

    def close(self) -> None:
        return None


class _BaseFakePopen:
    def __init__(self) -> None:
        self.returncode: int | None = None
        self.stdin = None
        self.stdout = _FakeStream(self)
        self.stderr = _FakeStream(self)

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.returncode = 124


class _NeverExitPopen(_BaseFakePopen):
    pass


class _ExitSoonPopen(_BaseFakePopen):
    def __init__(self) -> None:
        super().__init__()
        self._started_at = time.monotonic()
        self.stdout = _FakeStream(self, lines=["hello\n"])

    def poll(self) -> int | None:
        if self.returncode is not None:
            return self.returncode
        if time.monotonic() - self._started_at > 0.05:
            self.returncode = 0
        return self.returncode


def test_run_exec_streaming_uses_idle_timeout_when_no_output(tmp_path: Path) -> None:
    fake_subprocess = SimpleNamespace(
        PIPE=object(),
        Popen=lambda *args, **kwargs: _NeverExitPopen(),  # noqa: ARG005, ANN003
    )
    service = CodexService(subprocess_module=fake_subprocess)

    returncode, stdout, stderr = service.run_exec_streaming(
        ["codex", "exec"],
        cwd=tmp_path,
        timeout=0,
        env={},
    )

    assert returncode == 124
    assert stdout == ""
    assert "Idle timed out after 0s without output" in stderr


def test_run_exec_streaming_completes_before_idle_timeout(tmp_path: Path) -> None:
    fake_subprocess = SimpleNamespace(
        PIPE=object(),
        Popen=lambda *args, **kwargs: _ExitSoonPopen(),  # noqa: ARG005, ANN003
    )
    service = CodexService(subprocess_module=fake_subprocess)

    returncode, stdout, stderr = service.run_exec_streaming(
        ["codex", "exec"],
        cwd=tmp_path,
        timeout=1,
        env={},
    )

    assert returncode == 0
    assert stdout == "hello\n"
    assert stderr == ""
