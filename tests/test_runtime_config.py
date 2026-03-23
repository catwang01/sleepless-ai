from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from sla.models.runtime_config import RuntimeConfig


class DummyProxy:
    def to_env(self) -> tuple[dict[str, str], bool]:
        return {}, False


def make_config(*, codex_bin: str = "codex") -> SimpleNamespace:
    proxy = DummyProxy()
    workers = SimpleNamespace(
        repo_path=".",
        codex_bin=codex_bin,
        model=None,
        skip_git_repo_check=True,
        full_auto=True,
        use_git_worktree=True,
        proxy=proxy,
    )
    manager = SimpleNamespace(models=[], model="gpt-5.4-mini", base_url=None, api_key=None)
    notification = SimpleNamespace(enabled=True)
    return SimpleNamespace(manager=manager, workers=workers, notification=notification)


def make_args(**overrides: object) -> SimpleNamespace:
    defaults: dict[str, object] = {
        "config": ".sla/config.json",
        "repo_path": None,
        "codex_bin": None,
        "codex_model": None,
        "judge_model": None,
        "base_url": None,
        "api_key": None,
        "max_rounds": 5,
        "codex_timeout_seconds": 300,
        "conversation_log": ".sla/sessions",
        "resume": None,
        "task": None,
        "serve_ui": False,
        "ui_host": "127.0.0.1",
        "ui_port": 8765,
        "ui_dist_dir": None,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_runtime_config_uses_which_when_codex_bin_not_provided(monkeypatch, tmp_path: Path) -> None:
    resolved = tmp_path / "codex-bin"
    resolved.write_text("", encoding="utf-8")

    which_calls: list[str] = []

    def fake_which(name: str) -> str | None:
        which_calls.append(name)
        if name == "codex":
            return str(resolved)
        return None

    monkeypatch.setattr("shutil.which", fake_which)
    config = make_config()
    args = make_args()

    runtime = RuntimeConfig.from_config_and_args(config=config, args=args)

    assert runtime.codex_bin == str(resolved)
    assert which_calls == ["codex"]


def test_runtime_config_accepts_explicit_codex_path(monkeypatch, tmp_path: Path) -> None:
    explicit = tmp_path / "local-codex"
    explicit.write_text("", encoding="utf-8")
    monkeypatch.setattr("shutil.which", lambda _: None)

    config = make_config()
    args = make_args(codex_bin=str(explicit))

    runtime = RuntimeConfig.from_config_and_args(config=config, args=args)

    assert runtime.codex_bin == str(explicit.resolve())


def test_runtime_config_errors_when_codex_bin_not_found(monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    config = make_config(codex_bin="missing-codex-binary")
    args = make_args()

    with pytest.raises(FileNotFoundError):
        RuntimeConfig.from_config_and_args(config=config, args=args)
