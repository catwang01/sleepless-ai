from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from sla.config import resolve_commit_message_model


def _resolve_codex_bin(raw_value: str | None) -> str:
    """
    Resolve the codex binary path.

    - If the value includes path components (absolute or contains separators), ensure it exists.
    - Otherwise, look it up on PATH via shutil.which.
    """
    if raw_value is None:
        raise ValueError("codex_bin is required; provide --codex-bin or set config.workers.codex_bin.")
    candidate = raw_value.strip()
    if not candidate:
        raise ValueError("codex_bin is required; provide --codex-bin or set config.workers.codex_bin.")

    path_candidate = Path(candidate).expanduser()
    has_path_component = path_candidate.is_absolute() or path_candidate.name != candidate
    if has_path_component:
        if path_candidate.exists():
            return str(path_candidate.resolve())
        raise FileNotFoundError(f"codex binary '{candidate}' not found at {path_candidate}")

    resolved = shutil.which(candidate)
    if resolved:
        return str(Path(resolved))
    raise FileNotFoundError(f"codex binary '{candidate}' not found on PATH; set --codex-bin or config.workers.codex_bin.")


class RuntimeConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    config_path: str
    repo_path: Path
    codex_bin: str
    codex_model: str | None
    skip_git_repo_check: bool
    full_auto: bool
    use_git_worktree: bool
    proxy_env: dict[str, str]
    clear_proxy_env: bool
    manager_model: str
    judge_model: str
    commit_message_model: str | None
    base_url: str | None
    api_key: str | None
    max_rounds: int
    codex_timeout_seconds: int
    conversation_log: str
    resume: str | None
    task: str | None
    serve_ui: bool
    ui_host: str
    ui_port: int
    ui_dist_dir: Path | None
    notifications_enabled: bool
    notify_on_agent_error: bool
    notify_on_sla_breach: bool

    @classmethod
    def from_config_and_args(
        cls,
        *,
        config: Any,
        args: Any,
    ) -> RuntimeConfig:
        manager_models = [m for m in (config.manager.models or []) if m]
        manager_model = (manager_models[0] if manager_models else None) or config.manager.model or "gpt-5.4-mini"
        judge_model = args.judge_model or (manager_models[0] if manager_models else None) or config.manager.model or "gpt-5.4-mini"
        manager_cfg = config.manager
        base_url = args.base_url if args.base_url is not None else manager_cfg.base_url
        api_key = args.api_key if args.api_key is not None else manager_cfg.api_key
        proxy_env, clear_proxy_env = config.workers.proxy.to_env()
        commit_message_model = resolve_commit_message_model(
            manager_model=getattr(manager_cfg, "model", None),
            manager_models=manager_models,
        )
        notification_cfg = getattr(config, "notification", None)
        is_windows = sys.platform.startswith("win")
        notifications_enabled = bool(getattr(notification_cfg, "enabled", True))
        notify_on_agent_error = bool(getattr(notification_cfg, "notify_on_agent_error", is_windows))
        notify_on_sla_breach = bool(getattr(notification_cfg, "notify_on_sla_breach", is_windows))
        codex_bin = _resolve_codex_bin(args.codex_bin or config.workers.codex_bin)
        return cls(
            config_path=args.config,
            repo_path=Path(args.repo_path or config.workers.repo_path).resolve(),
            codex_bin=codex_bin,
            codex_model=args.codex_model if args.codex_model is not None else config.workers.model,
            skip_git_repo_check=config.workers.skip_git_repo_check,
            full_auto=config.workers.full_auto,
            use_git_worktree=getattr(config.workers, "use_git_worktree", True),
            proxy_env=proxy_env,
            clear_proxy_env=clear_proxy_env,
            manager_model=manager_model,
            judge_model=judge_model,
            commit_message_model=commit_message_model,
            base_url=base_url,
            api_key=api_key,
            max_rounds=args.max_rounds,
            codex_timeout_seconds=args.codex_timeout_seconds,
            conversation_log=args.conversation_log,
            resume=args.resume,
            task=args.task,
            serve_ui=bool(args.serve_ui),
            ui_host=args.ui_host,
            ui_port=int(args.ui_port),
            ui_dist_dir=Path(args.ui_dist_dir).resolve() if args.ui_dist_dir else None,
            notifications_enabled=notifications_enabled,
            notify_on_agent_error=notify_on_agent_error,
            notify_on_sla_breach=notify_on_sla_breach,
        )
