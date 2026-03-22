from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict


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
        resolver = getattr(manager_cfg, "resolve_commit_message_model", None)
        if callable(resolver):
            commit_message_model = resolver()
        else:
            commit_message_model = cls._resolve_commit_message_model_fallback(
                manager_model=getattr(manager_cfg, "model", None),
                manager_models=manager_models,
            )
        return cls(
            config_path=args.config,
            repo_path=Path(args.repo_path or config.workers.repo_path).resolve(),
            codex_bin=args.codex_bin or config.workers.codex_bin,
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
        )

    @staticmethod
    def _resolve_commit_message_model_fallback(
        *,
        manager_model: str | None,
        manager_models: list[str] | None,
    ) -> str:
        if isinstance(manager_model, str) and manager_model.strip():
            return manager_model.strip()
        for model in manager_models or []:
            if isinstance(model, str) and model.strip():
                return model.strip()
        return "gpt-5.4-mini"
