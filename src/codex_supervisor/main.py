from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from typing import Any

import json5

from .codex_cli import CodexWorkerPool
from .manager_agent import ManagerRuntime, run_manager_turn


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-supervisor",
        description="Manager agent that maintains multiple Codex worker sessions.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to JSON/JSON5 config file.",
    )
    parser.add_argument("--workers", type=int, default=None, help="Number of Codex workers.")
    parser.add_argument("--repo-path", type=Path, default=None, help="Repository path for Codex.")
    parser.add_argument("--codex-bin", default=None, help="Codex CLI binary.")
    parser.add_argument("--model", default=None, help="Optional model override for codex workers.")
    parser.add_argument("--manager-model", default=None, help="Optional model override for manager agent.")
    parser.add_argument(
        "--manager-models",
        nargs="+",
        default=None,
        help="Optional manager model list for routing/failover.",
    )
    parser.add_argument(
        "--manager-model-strategy",
        choices=["round_robin", "first"],
        default=None,
        help="Model selection strategy for manager.",
    )
    parser.add_argument(
        "--manager-api-style",
        choices=["responses", "chat_completions"],
        default=None,
        help="Manager inference API style.",
    )
    parser.add_argument(
        "--agents-file",
        type=Path,
        default=None,
        help="Path to AGENTS.md that defines manager system prompt.",
    )
    parser.add_argument(
        "--manager-prompt",
        default=None,
        help="Optional instructions/prompt override for manager agent.",
    )
    parser.add_argument(
        "--skip-git-repo-check",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Pass --skip-git-repo-check to Codex commands.",
    )
    parser.add_argument(
        "--full-auto",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Pass --full-auto to Codex commands.",
    )
    parser.add_argument(
        "--warmup",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Create and pin one session for each worker at startup.",
    )
    parser.add_argument(
        "--warmup-prompt",
        default=None,
        help="Prompt template for worker warmup. Use {worker_id}.",
    )
    parser.add_argument("--task", default=None, help="Optional one-shot task for manager.")
    return parser


def _load_json_config(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    text = path.read_text(encoding="utf-8")
    try:
        data = json5.loads(text)
    except Exception:
        # Keep strict JSON fallback for compatibility in case JSON5 parsing fails.
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("config must be a JSON object")
    return data


def _cfg(config: dict[str, Any], dotted_key: str, default: Any) -> Any:
    cur: Any = config
    for key in dotted_key.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur


def _load_agents_prompt(path: Path | None) -> str | None:
    if path is None:
        return None
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text or None


def _build_worker_proxy_env(config: dict[str, Any]) -> tuple[dict[str, str], bool]:
    proxy_cfg = _cfg(config, "workers.proxy", {})
    if not isinstance(proxy_cfg, dict):
        return {}, False

    clear_existing = bool(proxy_cfg.get("clear_existing", False))
    pairs = {
        "http_proxy": proxy_cfg.get("http"),
        "https_proxy": proxy_cfg.get("https"),
        "all_proxy": proxy_cfg.get("all"),
        "no_proxy": proxy_cfg.get("no_proxy"),
    }
    out: dict[str, str] = {}
    for key, value in pairs.items():
        if isinstance(value, str) and value.strip():
            normalized = value.strip()
            out[key] = normalized
            out[key.upper()] = normalized
    return out, clear_existing


def _resolve_manager_auth(config: dict[str, Any]) -> None:
    manager_cfg = config.get("manager", {})
    if not isinstance(manager_cfg, dict):
        return

    base_url = manager_cfg.get("base_url")
    if isinstance(base_url, str) and base_url.strip():
        os.environ["OPENAI_BASE_URL"] = base_url.strip()

    api_key = manager_cfg.get("api_key")
    if isinstance(api_key, str) and api_key.strip():
        os.environ["OPENAI_API_KEY"] = api_key.strip()
        return

    api_key_env = manager_cfg.get("api_key_env")
    if isinstance(api_key_env, str) and api_key_env.strip():
        candidate = os.getenv(api_key_env.strip())
        if candidate and not os.getenv("OPENAI_API_KEY"):
            os.environ["OPENAI_API_KEY"] = candidate


async def _run(args: argparse.Namespace) -> int:
    config = _load_json_config(args.config)
    _resolve_manager_auth(config)
    if not os.getenv("OPENAI_API_KEY"):
        print("OPENAI_API_KEY is required (or set manager.api_key / manager.api_key_env in config).")
        return 2

    workers = args.workers if args.workers is not None else _cfg(config, "workers.count", 2)
    repo_path = args.repo_path if args.repo_path is not None else Path(_cfg(config, "workers.repo_path", "."))
    codex_bin = args.codex_bin if args.codex_bin is not None else _cfg(config, "workers.codex_bin", "codex")
    worker_model = args.model if args.model is not None else _cfg(config, "workers.model", None)
    skip_git_repo_check = args.skip_git_repo_check if args.skip_git_repo_check is not None else _cfg(
        config, "workers.skip_git_repo_check", True
    )
    full_auto = args.full_auto if args.full_auto is not None else _cfg(config, "workers.full_auto", True)
    warmup = args.warmup if args.warmup is not None else _cfg(config, "workers.warmup", False)
    warmup_prompt = args.warmup_prompt if args.warmup_prompt is not None else _cfg(
        config,
        "workers.warmup_prompt",
        "You are worker {worker_id} managed by a parent supervisor. Reply with exactly: READY-{worker_id}",
    )
    task = args.task if args.task is not None else _cfg(config, "task", None)
    manager_model = args.manager_model if args.manager_model is not None else _cfg(config, "manager.model", None)
    manager_models = args.manager_models if args.manager_models is not None else _cfg(config, "manager.models", None)
    if isinstance(manager_models, str):
        manager_models = [manager_models]
    if manager_models is None and manager_model is not None:
        manager_models = [manager_model]
    model_strategy = (
        args.manager_model_strategy
        if args.manager_model_strategy is not None
        else _cfg(config, "manager.model_strategy", "round_robin")
    )
    manager_api_style = args.manager_api_style if args.manager_api_style is not None else _cfg(
        config, "manager.api_style", None
    )
    if manager_api_style is None:
        base_url = os.environ.get("OPENAI_BASE_URL", "")
        if "minimax" in base_url.lower():
            manager_api_style = "chat_completions"
        else:
            manager_api_style = "responses"
    agents_file = args.agents_file if args.agents_file is not None else Path(_cfg(config, "manager.agents_file", "AGENTS.md"))
    file_prompt = _load_agents_prompt(agents_file)
    manager_prompt = args.manager_prompt
    if manager_prompt is None:
        manager_prompt = _cfg(config, "manager.prompt", None)
    if manager_prompt is None:
        manager_prompt = file_prompt
    worker_proxy_env, clear_worker_proxy_env = _build_worker_proxy_env(config)

    pool = CodexWorkerPool(
        workers=workers,
        repo_path=repo_path,
        codex_bin=codex_bin,
        model=worker_model,
        full_auto=full_auto,
        skip_git_repo_check=skip_git_repo_check,
        proxy_env=worker_proxy_env,
        clear_proxy_env=clear_worker_proxy_env,
    )
    runtime = ManagerRuntime(
        pool=pool,
        manager_instructions=manager_prompt,
        manager_models=manager_models,
        model_strategy=model_strategy,
        api_style=manager_api_style,
    )

    if warmup:
        warmup_results = pool.warmup(warmup_prompt)
        print("Warmup complete:")
        print(
            json.dumps(
                [
                    {
                        "worker_id": r.worker_id,
                        "session_id": r.session_id,
                        "returncode": r.returncode,
                        "final_message": r.final_message,
                    }
                    for r in warmup_results
                ],
                ensure_ascii=False,
                indent=2,
            )
        )

    if task:
        response = await run_manager_turn(runtime, task)
        print(response)
        return 0

    print("Interactive manager mode. Type 'exit' to quit.")
    while True:
        try:
            user_input = input("manager> ").strip()
        except EOFError:
            print()
            break
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            break
        response = await run_manager_turn(runtime, user_input)
        print(response)
    return 0


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
