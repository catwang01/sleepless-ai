#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from openai import OpenAI

try:
    from codex_supervisor.config import load_supervisor_config
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from codex_supervisor.config import load_supervisor_config


JUDGE_SYSTEM_PROMPT = """You are a strict reviewer for a coding worker.
You receive:
1) the original goal
2) the latest worker task
3) the latest worker output

Decide whether the worker should continue.
Return JSON only:
{
  "done": boolean,
  "next_task": string,
  "reason": string
}

Rules:
- done=true only when the goal is achieved with no meaningful next action.
- if done=false, next_task must be concrete and actionable.
- do not include markdown.
"""


def run_codex_exec(
    task: str,
    repo_path: Path,
    codex_bin: str,
    codex_model: str | None,
    skip_git_repo_check: bool,
    full_auto: bool,
    proxy_env: dict[str, str],
    clear_proxy_env: bool,
) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile(delete=False) as fh:
        output_file = Path(fh.name)

    cmd = [codex_bin, "exec", "-o", str(output_file)]
    if skip_git_repo_check:
        cmd.append("--skip-git-repo-check")
    if full_auto:
        cmd.append("--full-auto")
    if codex_model:
        cmd += ["-m", codex_model]
    cmd.append(task)

    env = os.environ.copy()
    if clear_proxy_env:
        for key in (
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "no_proxy",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "NO_PROXY",
        ):
            env.pop(key, None)
    env.update(proxy_env)

    proc = subprocess.run(
        cmd,
        cwd=repo_path,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    final_message = ""
    if output_file.exists():
        final_message = output_file.read_text(encoding="utf-8").strip()
        output_file.unlink(missing_ok=True)

    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "final_message": final_message,
        "command": cmd,
    }


def judge_next_step(
    client: OpenAI,
    judge_model: str,
    goal: str,
    last_task: str,
    codex_result: dict[str, Any],
) -> dict[str, Any]:
    user_payload = {
        "goal": goal,
        "last_task": last_task,
        "codex_returncode": codex_result["returncode"],
        "codex_final_message": codex_result["final_message"],
        "codex_stderr_tail": "\n".join(codex_result["stderr"].splitlines()[-20:]),
    }
    try:
        resp = client.chat.completions.create(
            model=judge_model,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
        )
        content = (resp.choices[0].message.content or "").strip()
    except Exception as exc:  # noqa: BLE001
        return {
            "done": False,
            "next_task": "Continue from previous result, fix any blocking errors, and report concrete progress.",
            "reason": f"judge_request_failed: {exc}",
        }

    data: dict[str, Any]
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        # Try extracting a JSON object if model wrapped it with extra text.
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(content[start : end + 1])
            except json.JSONDecodeError:
                data = {}
        else:
            data = {}

    if not isinstance(data.get("done"), bool):
        data["done"] = False
    if not isinstance(data.get("next_task"), str):
        data["next_task"] = "Continue from previous result, fix issues, and move toward finishing the original goal."
    if not isinstance(data.get("reason"), str):
        data["reason"] = "judge_returned_non_json_or_empty"
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description="Minimal codex->judge->codex loop.")
    parser.add_argument("--config", default="config.json", help="JSON/JSON5 config path.")
    parser.add_argument("--task", default=None, help="Initial task. If omitted, read from stdin prompt.")
    parser.add_argument("--repo-path", default=None, help="Path where codex exec runs.")
    parser.add_argument("--codex-bin", default=None, help="Codex binary.")
    parser.add_argument("--codex-model", default=None, help="Optional codex model.")
    parser.add_argument("--judge-model", default=None, help="Judge model.")
    parser.add_argument("--max-rounds", type=int, default=8, help="Max loop rounds.")
    parser.add_argument("--base-url", default=None, help="Optional OpenAI-compatible base URL.")
    parser.add_argument("--api-key", default=None, help="Optional API key override.")
    args = parser.parse_args()
    config = load_supervisor_config(Path(args.config) if args.config else None)

    repo_path = Path(args.repo_path or config.workers.repo_path).resolve()
    codex_bin = args.codex_bin or config.workers.codex_bin
    codex_model = args.codex_model if args.codex_model is not None else config.workers.model
    skip_git_repo_check = config.workers.skip_git_repo_check
    full_auto = config.workers.full_auto
    proxy_env, clear_proxy_env = config.workers.proxy.to_env()

    judge_model = args.judge_model or (
        (config.manager.models or [None])[0] or config.manager.model or "gpt-5.4-mini"
    )
    base_url = args.base_url if args.base_url is not None else config.manager.base_url
    api_key = args.api_key if args.api_key is not None else config.manager.api_key
    if not api_key:
        api_key_env = config.manager.api_key_env
        if isinstance(api_key_env, str) and api_key_env:
            api_key = os.getenv(api_key_env)
    if not api_key:
        api_key = os.getenv("OPENAI_API_KEY")

    task = args.task or input("task> ").strip()
    if not task:
        print("Empty task.")
        return 2

    if not api_key:
        print("Missing API key. Provide manager.api_key / manager.api_key_env in config, or --api-key.")
        return 2

    client = OpenAI(api_key=api_key, base_url=base_url or os.getenv("OPENAI_BASE_URL"))
    goal = task
    current_task = task

    for i in range(1, args.max_rounds + 1):
        print(f"\n[Round {i}] task: {current_task}")
        codex_result = run_codex_exec(
            task=current_task,
            repo_path=repo_path,
            codex_bin=codex_bin,
            codex_model=codex_model,
            skip_git_repo_check=skip_git_repo_check,
            full_auto=full_auto,
            proxy_env=proxy_env,
            clear_proxy_env=clear_proxy_env,
        )
        print(f"[Round {i}] codex returncode: {codex_result['returncode']}")
        if codex_result["final_message"]:
            print(f"[Round {i}] codex final:\n{codex_result['final_message']}")
        elif codex_result["stderr"]:
            print(f"[Round {i}] codex stderr tail:\n" + "\n".join(codex_result["stderr"].splitlines()[-20:]))

        decision = judge_next_step(
            client=client,
            judge_model=judge_model,
            goal=goal,
            last_task=current_task,
            codex_result=codex_result,
        )
        print(f"[Round {i}] judge: {json.dumps(decision, ensure_ascii=False)}")

        if decision["done"]:
            print("\nDone: judge says no further meaningful action.")
            return 0

        next_task = decision.get("next_task", "").strip()
        if not next_task:
            print("\nStop: judge did not provide next_task.")
            return 1
        current_task = next_task

    print("\nStop: reached max rounds.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
