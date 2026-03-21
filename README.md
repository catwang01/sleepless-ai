# Codex Supervisor

A simple Codex loop CLI that runs `codex exec`, judges progress, and continues until done.

## What it does

- Runs a minimal `codex -> judge -> codex` loop.
- Supports resuming from a previous Codex `session_id`.
- Persists conversation logs under `.sla/sessions` by default.
- Optionally serves a local conversation UI.

## Requirements

- Python 3.10+
- `codex` installed and available in `PATH`
- `manager.api_key` configured in your config file (or `--api-key`)

## Install

```bash
pip install -e .
```

## Usage

Initialize config (one-time):

```bash
sla init
# or local executable entrypoint
./codex init
# or module entrypoint
python -m codex init
```

This creates `.sla/config.json` and `.sla/AGENTS.md` by default.

Run with JSON / JSON5 config:

```bash
sla run --config .sla/config.json
# or:
./codex run --config .sla/config.json
# or:
python -m codex run --config .sla/config.json
```

Equivalent module invocation from terminal:

```bash
python -m sla.simple_codex_loop run --config .sla/config.json
```

You can also use JSON5 (comments, trailing commas, single quotes):

```bash
sla run --config config.local.json5
```

Config structure:

```json
{
  "workers": {
    "repo_path": ".",
    "codex_bin": "codex",
    "model": "gpt-5.4-mini",
    "skip_git_repo_check": true,
    "full_auto": true,
    "use_git_worktree": true
  },
  "manager": {
    "api_key": "<YOUR_API_KEY>",
    "base_url": null,
    "model": "gpt-5.4-mini",
    "models": ["gpt-5.4-mini"]
  }
}
```

CLI overrides config when both are provided:

```bash
sla run --config .sla/config.json --codex-model gpt-5.4-mini --judge-model gpt-5.4-mini --max-rounds 10
```

## Notes

- Primary commands are `sla init`, `sla run`, and `sla resume`.
- If `repo_path` is a git repo and `workers.use_git_worktree=true`, each round runs in an isolated worktree and merges back.
- By default, conversation logs are written into `.sla/sessions`.

## Zsh Statusline (worktree + token counter)

This repo includes `scripts/worktree_token_status.zsh` for prompt status display:

- Worktree name: auto-detected from the current Git worktree (`main` for primary checkout).
- Token total: reads/writes a local counter file (default: `${XDG_STATE_HOME:-$HOME/.local/state}/sla/token_count`).

Add to `~/.zshrc`:

```zsh
source /absolute/path/to/sleepless-ai/scripts/worktree_token_status.zsh

# Optional: use a custom counter file
# export SLA_TOKEN_COUNTER_FILE="$HOME/.cache/sla/tokens.total"

setopt PROMPT_SUBST
RPROMPT='$(sla_prompt_statusline)'
```

Token update APIs (for external command/API hook):

```zsh
# absolute update: set total to 1250
sla_token_set 1250

# delta update: add 73 to current total
sla_token_add 73

# read current total
sla_token_get
```

Prompt output format:

```text
[worktree: main] [tokens: 1250]
```

Since `RPROMPT` is evaluated each prompt refresh, changing directories across worktrees updates the worktree name automatically.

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
sla run --config .sla/config.json --serve-ui
```

Resume a previous Codex conversation session:

```bash
# resume from a known session id
sla resume --config .sla/config.json sess_abc123 --task "continue from last step"

# or resume from latest session_id in a saved conversation log
sla resume --config .sla/config.json .sla/sessions/2026-03-20-18-20-sess_abc123.json --task "continue from last step"
```

The script prints:
- the saved conversation log path on disk
- the UI URL (for example `http://127.0.0.1:8765`)
- the frontend dist directory being served

By default, the log file is saved as `.sla/sessions/<yyyy-MM-dd-HH-mm>-<session-id>.json`.
You can override with `--conversation-log`, and `{session_id}` placeholder is supported.

When UI server is running, use `viewer>` prompt and enter `q` to stop it.
