from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProxyConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    clear_existing: bool = False
    http: str | None = None
    https: str | None = None
    all: str | None = None
    no_proxy: str | None = None

    def to_env(self) -> tuple[dict[str, str], bool]:
        pairs = {
            "http_proxy": self.http,
            "https_proxy": self.https,
            "all_proxy": self.all,
            "no_proxy": self.no_proxy,
        }
        env: dict[str, str] = {}
        for key, value in pairs.items():
            if isinstance(value, str) and value.strip():
                normalized = value.strip()
                env[key] = normalized
                env[key.upper()] = normalized
        return env, self.clear_existing


class WorkersConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    count: int = Field(default=2, ge=1)
    repo_path: str = "."
    codex_bin: str = "codex"
    model: str | None = None
    skip_git_repo_check: bool = True
    full_auto: bool = True
    use_git_worktree: bool = True
    warmup: bool = False
    warmup_prompt: str = (
        "You are worker {worker_id} managed by a parent supervisor. "
        "Reply with exactly: READY-{worker_id}"
    )
    proxy: ProxyConfig = Field(default_factory=ProxyConfig)


class ManagerConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str | None = None
    models: list[str] | None = None
    model_strategy: Literal["round_robin", "first"] = "round_robin"
    api_style: Literal["responses", "chat_completions"] | None = None
    base_url: str | None = None
    api_key: str | None = None
    api_key_env: str | None = None
    agents_file: str = "AGENTS.md"
    prompt: str | None = None

    @field_validator("base_url", "api_key", "api_key_env", mode="before")
    @classmethod
    def _normalize_optional_strings(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            normalized = value.strip()
            return normalized or None
        return value

    @field_validator("models", mode="before")
    @classmethod
    def _normalize_models(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            return [value]
        return value

    def resolve_commit_message_model(self, default: str = "gpt-5.4-mini") -> str:
        if isinstance(self.model, str) and self.model.strip():
            return self.model.strip()
        for model in self.models or []:
            if isinstance(model, str) and model.strip():
                return model.strip()
        return default


class SupervisorConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    task: str | None = None
    workers: WorkersConfig = Field(default_factory=WorkersConfig)
    manager: ManagerConfig = Field(default_factory=ManagerConfig)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SupervisorConfig":
        return cls.model_validate(raw)


__all__ = [
    "ProxyConfig",
    "WorkersConfig",
    "ManagerConfig",
    "SupervisorConfig",
]

