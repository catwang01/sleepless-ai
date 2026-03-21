from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from .codex_cli import CodexWorkerPool
from .config import SupervisorConfig, load_supervisor_config
from .manager_agent import ManagerRuntime, run_manager_turn
from .tui import prompt_input


def _print_message_block(role: str, message: str) -> None:
    header = f"[{role}]"
    line = "=" * max(28, len(header) + 8)
    print(line)
    print(header)
    print(line)
    print(message)
    print(line)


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
        "--git-worktree",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="If repo_path is a git repo, create per-worker worktree before first codex spawn.",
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


def _load_agents_prompt(path: Path | None) -> str | None:
    if path is None:
        return None
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text or None


def _build_worker_proxy_env(config: SupervisorConfig) -> tuple[dict[str, str], bool]:
    return config.workers.proxy.to_env()


def _resolve_commit_message_model(manager_model: str | None, manager_models: list[str] | None) -> str:
    if isinstance(manager_model, str) and manager_model.strip():
        return manager_model.strip()
    for model in manager_models or []:
        if isinstance(model, str) and model.strip():
            return model.strip()
    return "gpt-5.4-mini"


def _open_editor(initial_text: str) -> Optional[str]:
    editor = shutil.which("vim") or shutil.which("nano") or shutil.which("vi")
    if not editor:
        return None

    tmp_file: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8", suffix=".md") as fh:
            fh.write(initial_text)
            tmp_file = Path(fh.name)

        proc = subprocess.run([editor, str(tmp_file)], check=False)
        if proc.returncode != 0:
            print(f"Editor exited with code {proc.returncode}.")
            return None

        edited = tmp_file.read_text(encoding="utf-8").strip()
        return edited or None
    except OSError as exc:
        print(f"Failed to open editor '{editor}': {exc}")
        return None
    finally:
        if tmp_file is not None:
            tmp_file.unlink(missing_ok=True)


def _read_multiline_prompt(seed: str | None = None) -> Optional[str]:
    print("Multiline mode. Enter lines, then type '.send' to submit.")
    print("Commands: .send, .cancel, .clear, .show")
    lines = seed.splitlines() if seed else []
    if lines:
        print(f"Seeded with previous prompt ({len(lines)} lines).")
    while True:
        try:
            line = prompt_input("... ", profile="multiline")
        except EOFError:
            print()
            return None
        except KeyboardInterrupt:
            print("\nCancelled multiline input.")
            return None

        cmd = line.strip()
        if cmd == ".send":
            text = "\n".join(lines).strip()
            return text or None
        if cmd == ".cancel":
            return None
        if cmd == ".clear":
            lines = []
            print("Cleared.")
            continue
        if cmd == ".show":
            if not lines:
                print("(empty)")
            else:
                print("\n--- prompt preview ---")
                print("\n".join(lines))
                print("--- end preview ---")
            continue
        lines.append(line)


def _read_continuation_prompt(first_line: str) -> Optional[str]:
    print("Continuation mode. End lines with '\\' to keep adding; finish with a line without '\\'.")
    print("Command: /cancel")
    lines = [first_line[:-1]]
    while True:
        try:
            line = prompt_input("... ", profile="multiline")
        except EOFError:
            print()
            return None
        except KeyboardInterrupt:
            print("\nCancelled continuation input.")
            return None

        if line.strip() == "/cancel":
            return None
        if line.endswith("\\"):
            lines.append(line[:-1])
            continue
        lines.append(line)
        text = "\n".join(lines).strip()
        return text or None


def _read_user_prompt(last_prompt: str | None) -> tuple[str, Optional[str]]:
    while True:
        try:
            raw = prompt_input("manager> ", profile="manager")
        except EOFError:
            print()
            return "exit", None
        except KeyboardInterrupt:
            print("\nUse /exit to quit. Current input cancelled.")
            continue

        user_input = raw.strip()
        if not user_input:
            continue

        if user_input.lower() in {"exit", "quit", "/exit"}:
            return "exit", None
        if user_input in {"/help", "help"}:
            print("Commands:")
            print("  /help       Show help")
            print("  /exit       Quit")
            print("  /retry      Resend previous prompt")
            print("  /add TEXT   Append TEXT to previous prompt and submit")
            print("  /multiline  Enter multiline prompt editor")
            print("  TEXT\\       Continue prompt on next lines (end with a non-\\ line)")
            print("  /edit       Open local editor (vim/nano/vi) to edit prompt")
            continue
        if user_input == "/retry":
            if not last_prompt:
                print("No previous prompt to retry.")
                continue
            return "submit", last_prompt
        if user_input == "/multiline":
            edited = _read_multiline_prompt(seed=last_prompt)
            if edited:
                return "submit", edited
            continue
        if user_input == "/edit":
            edited = _open_editor(last_prompt or "")
            if edited:
                return "submit", edited
            print("No prompt submitted from editor.")
            continue
        lowered = user_input.lower()
        if lowered.startswith("/add ") or lowered.startswith("add "):
            parts = user_input.split(maxsplit=1)
            addition = parts[1].strip() if len(parts) > 1 else ""
            if not addition:
                print("Usage: /add TEXT")
                continue
            if last_prompt:
                return "submit", f"{last_prompt}\n{addition}"
            return "submit", addition
        if lowered in {"/add", "add"}:
            print("Usage: /add TEXT")
            continue

        if user_input.endswith("\\"):
            continued = _read_continuation_prompt(user_input)
            if continued:
                return "submit", continued
            continue

        return "submit", user_input


async def _run_manager_turn_interruptible(runtime: ManagerRuntime, user_input: str) -> tuple[bool, Optional[str]]:
    task = asyncio.create_task(run_manager_turn(runtime, user_input))
    try:
        while True:
            input_task = asyncio.create_task(asyncio.to_thread(prompt_input, "turn> ", "turn"))
            done, pending = await asyncio.wait({task, input_task}, return_when=asyncio.FIRST_COMPLETED)

            if task in done:
                input_task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                return False, await task

            try:
                raw = input_task.result()
            except EOFError:
                raw = "/wait"
            cmd = raw.strip().lower()
            if cmd in {"/stop", "stop", "/cancel", "cancel", "/q", "q", "quit"}:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                return True, None
            if cmd in {"", "/wait", "wait"}:
                continue
            print("Turn still running. Use /wait to continue waiting or /stop (/q) to interrupt.")
    except KeyboardInterrupt:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        return True, None


async def _run(args: argparse.Namespace) -> int:
    config = load_supervisor_config(args.config)
    manager_api_key = config.manager.api_key
    if not manager_api_key:
        print("manager.api_key is required in config.")
        return 2
    manager_base_url = config.manager.base_url

    workers = args.workers if args.workers is not None else config.workers.count
    repo_path = args.repo_path if args.repo_path is not None else Path(config.workers.repo_path)
    codex_bin = args.codex_bin if args.codex_bin is not None else config.workers.codex_bin
    worker_model = args.model if args.model is not None else config.workers.model
    skip_git_repo_check = (
        args.skip_git_repo_check if args.skip_git_repo_check is not None else config.workers.skip_git_repo_check
    )
    full_auto = args.full_auto if args.full_auto is not None else config.workers.full_auto
    use_git_worktree = args.git_worktree if args.git_worktree is not None else config.workers.use_git_worktree
    warmup = args.warmup if args.warmup is not None else config.workers.warmup
    warmup_prompt = args.warmup_prompt if args.warmup_prompt is not None else config.workers.warmup_prompt
    task = args.task if args.task is not None else config.task
    manager_model = args.manager_model if args.manager_model is not None else config.manager.model
    manager_models = args.manager_models if args.manager_models is not None else config.manager.models
    if manager_models is None and manager_model is not None:
        manager_models = [manager_model]
    model_strategy = (
        args.manager_model_strategy if args.manager_model_strategy is not None else config.manager.model_strategy
    )
    manager_api_style = args.manager_api_style if args.manager_api_style is not None else config.manager.api_style
    if manager_api_style is None:
        base_url = manager_base_url or ""
        if "minimax" in base_url.lower():
            manager_api_style = "chat_completions"
        else:
            manager_api_style = "responses"
    agents_file = args.agents_file if args.agents_file is not None else Path(config.manager.agents_file)
    file_prompt = _load_agents_prompt(agents_file)
    manager_prompt = args.manager_prompt
    if manager_prompt is None:
        manager_prompt = config.manager.prompt
    if manager_prompt is None:
        manager_prompt = file_prompt
    worker_proxy_env, clear_worker_proxy_env = _build_worker_proxy_env(config)

    pool = CodexWorkerPool(
        workers=workers,
        repo_path=repo_path,
        codex_bin=codex_bin,
        model=worker_model,
        full_auto=full_auto,
        use_git_worktree=use_git_worktree,
        skip_git_repo_check=skip_git_repo_check,
        proxy_env=worker_proxy_env,
        clear_proxy_env=clear_worker_proxy_env,
        commit_message_api_key=manager_api_key,
        commit_message_base_url=manager_base_url,
        commit_message_model=_resolve_commit_message_model(manager_model, manager_models),
    )
    runtime = ManagerRuntime(
        pool=pool,
        manager_instructions=manager_prompt,
        manager_models=manager_models,
        model_strategy=model_strategy,
        api_style=manager_api_style,
        manager_api_key=manager_api_key,
        manager_base_url=manager_base_url,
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
        _print_message_block("user", task)
        response = await run_manager_turn(runtime, task)
        _print_message_block("main agent", response)
        return 0

    print("Interactive manager mode. Type '/help' for commands.")
    last_prompt: str | None = None
    while True:
        action, user_input = _read_user_prompt(last_prompt=last_prompt)
        if action == "exit":
            break
        if user_input is None:
            continue

        _print_message_block("user", user_input)
        print("Running manager turn. Type /stop or /q to interrupt, /wait to keep waiting.")
        was_interrupted, turn_response = await _run_manager_turn_interruptible(runtime, user_input)
        if was_interrupted:
            print("Interrupted current manager turn. Back to prompt.")
            continue

        last_prompt = user_input
        if turn_response is None:
            continue
        _print_message_block("main agent", turn_response)
    return 0


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
