from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal, Mapping, MutableMapping

import json5
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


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

    def resolve_api_key(self, env: Mapping[str, str] | None = None) -> str | None:
        if self.api_key:
            return self.api_key
        env_map = env if env is not None else os.environ
        if self.api_key_env:
            candidate = env_map.get(self.api_key_env)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        fallback = env_map.get("OPENAI_API_KEY")
        if isinstance(fallback, str) and fallback.strip():
            return fallback.strip()
        return None

    def resolve_base_url(self, env: Mapping[str, str] | None = None) -> str | None:
        if self.base_url:
            return self.base_url
        env_map = env if env is not None else os.environ
        fallback = env_map.get("OPENAI_BASE_URL")
        if isinstance(fallback, str) and fallback.strip():
            return fallback.strip()
        return None

    def apply_auth_env(self, env: MutableMapping[str, str] | None = None) -> None:
        env_map = env if env is not None else os.environ
        if self.base_url:
            env_map["OPENAI_BASE_URL"] = self.base_url
        if self.api_key:
            env_map["OPENAI_API_KEY"] = self.api_key
            return
        if not self.api_key_env:
            return
        candidate = env_map.get(self.api_key_env)
        if isinstance(candidate, str) and candidate.strip() and not env_map.get("OPENAI_API_KEY"):
            env_map["OPENAI_API_KEY"] = candidate.strip()


class SupervisorConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    task: str | None = None
    workers: WorkersConfig = Field(default_factory=WorkersConfig)
    manager: ManagerConfig = Field(default_factory=ManagerConfig)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SupervisorConfig":
        return cls.model_validate(raw)


def load_supervisor_config(path: Path | None) -> SupervisorConfig:
    if path is None:
        return SupervisorConfig()

    text = path.read_text(encoding="utf-8")
    data = json5.loads(text)
    if not isinstance(data, dict):
        raise ValueError("config must be a JSON object")

    try:
        return SupervisorConfig.from_dict(data)
    except ValidationError as exc:
        raise ValueError(f"invalid config: {exc}") from exc
