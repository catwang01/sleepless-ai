# Codex Supervisor

A parent agent that manages multiple Codex CLI worker sessions via `codex exec` and `codex exec resume`.

## What it does

- Starts with `N` workers (`--workers N`).
- Creates and maintains one Codex session per worker.
- Routes tasks to workers (round-robin or pinned by worker id).
- Uses OpenAI Agents SDK for the manager reasoning/tool orchestration layer.

## Requirements

- Python 3.10+
- `codex` installed and available in `PATH`
- `manager.api_key` configured in your config file

## Install

```bash
pip install -e .
```

## Usage

Using JSON / JSON5 config:

```bash
codex-supervisor --config config.example.json
```

You can also use JSON5 (comments, trailing commas, single quotes):

```bash
codex-supervisor --config config.local.json5
```

JSON structure:

```json
{
  "workers": {
    "count": 3,
    "repo_path": ".",
    "codex_bin": "codex",
    "model": "gpt-5.4-mini",
    "skip_git_repo_check": true,
    "full_auto": true,
    "use_git_worktree": true,
    "warmup": false,
    "warmup_prompt": "You are worker {worker_id} managed by a parent supervisor. Reply with exactly: READY-{worker_id}",
    "proxy": {
      "clear_existing": false,
      "http": null,
      "https": null,
      "all": null,
      "no_proxy": null
    }
  },
  "manager": {
    "agents_file": "AGENTS.md",
    "api_key": "<YOUR_API_KEY>",
    "base_url": null,
    "model": "gpt-5.4",
    "models": ["gpt-5.4", "gpt-5.4-mini"],
    "model_strategy": "round_robin",
    "api_style": "responses",
    "prompt": null
  },
  "task": "optional one-shot task"
}
```

Manager prompt precedence:
- `--manager-prompt` (highest)
- `manager.prompt` in JSON config
- `AGENTS.md` (or `manager.agents_file`)
- built-in default prompt

Manager model routing:
- `manager.models`: list of candidate models
- `manager.model_strategy`: `round_robin` or `first`
- If one model fails, supervisor automatically fails over to the next model.
- `manager.api_style`: `responses` (default) or `chat_completions`

Worker proxy:
- `workers.proxy.clear_existing`: clear inherited proxy env vars before launching worker `codex exec`
- `workers.proxy.http` / `https` / `all` / `no_proxy`: set per-worker proxy env vars

Minimax / OpenAI-compatible setup:
1. Put your key directly in config via `manager.api_key`.
2. Set in config:
   - `manager.api_key`: your key
   - `manager.base_url`: your OpenAI-compatible endpoint (example: `https://api.minimax.chat/v1`)
   - `manager.models`: your Minimax model ids
   - `manager.api_style`: `"chat_completions"` (recommended for Minimax)

One-shot manager task:

```bash
codex-supervisor --workers 3 --task "Split this into 3 subtasks and dispatch to workers."
```

Interactive manager session:

```bash
codex-supervisor --workers 3
```

During a running manager turn, you can control it from the `turn>` prompt:
- `/wait` keep waiting for completion
- `/stop` or `/q` interrupt current turn and return to `manager>` prompt

Examples in interactive mode:

```text
manager> show current worker status
manager> send worker 2 to write unit tests for src/foo.py
manager> ask all workers to produce three alternative refactor plans
manager> /add include edge cases and update tests
```

CLI overrides config when both are provided, for example:

```bash
codex-supervisor --config config.example.json --manager-model gpt-5.4-mini --workers 5
```

## Notes

- By default, commands include `--skip-git-repo-check` and `--full-auto`.
- By default, if `repo_path` is a git repo, each worker creates an isolated git worktree before first spawn.
- Manager can call `finalize_worker(worker_id, commit_message?)` to `git add/commit` in worktree and merge back to base repo.
- If `finalize_worker` omits `commit_message`, the worker will try to generate one via LLM from staged diff using configured manager credentials.
- Warmup is disabled by default. The manager enters the main loop first, then workers are spawned lazily on the first dispatched user task.
- If you want eager startup sessions, set `workers.warmup: true`.
- Worker tool output always includes `session_id` and `session_id_missing`. Treat `session_id_missing: true` as a worker failure signal.

## Conversation UI (React + Vite)

The loop script can serve a standalone React frontend (not inline HTML) that reads data from `/api/conversation`.

Build frontend once:

```bash
cd frontend
npm install
npm run build
```

Run loop and serve UI:

```bash
python scripts/simple_codex_loop.py --config config.json --serve-ui
```

Resume a previous Codex conversation session:

```bash
# resume from a known session id
python scripts/simple_codex_loop.py --config config.json --resume sess_abc123 --task "continue from last step"

# or resume from latest session_id in a saved conversation log
python scripts/simple_codex_loop.py --config config.json --resume .sla/sessions/2026-03-20-18-20-sess_abc123.json --task "continue from last step"
```

The script prints:
- the saved conversation log path on disk
- the UI URL (for example `http://127.0.0.1:8765`)
- the frontend dist directory being served

By default, the log file is saved as `.sla/sessions/<yyyy-MM-dd-HH-mm>-<session-id>.json`.
You can override with `--conversation-log`, and `{session_id}` placeholder is supported.

When UI server is running, use `viewer>` prompt and enter `q` to stop it.
