# shellcheck shell=zsh
# Status helpers for showing current Git worktree and accumulated token usage.
# Source this file from ~/.zshrc, then call `sla_prompt_statusline` in RPROMPT.

: "${SLA_TOKEN_COUNTER_FILE:=${XDG_STATE_HOME:-$HOME/.local/state}/sla/token_count}"

# Return 0 when the current directory is inside a Git worktree.
sla_in_git_worktree() {
  git rev-parse --is-inside-work-tree >/dev/null 2>&1
}

# Detect the current worktree name.
# - For linked worktrees: parse .../.git/worktrees/<name>
# - For main checkout: return "main"
sla_current_worktree_name() {
  local git_dir worktree_name

  if ! sla_in_git_worktree; then
    return 1
  fi

  git_dir="$(git rev-parse --git-dir 2>/dev/null)" || return 1

  if [[ "$git_dir" == *"/.git/worktrees/"* ]]; then
    worktree_name="${git_dir##*/worktrees/}"
    print -r -- "$worktree_name"
    return 0
  fi

  if [[ "$git_dir" == *"/.git/worktrees/"*"/"* ]]; then
    worktree_name="${git_dir##*/worktrees/}"
    worktree_name="${worktree_name%%/*}"
    print -r -- "$worktree_name"
    return 0
  fi

  print -r -- "main"
}

# Ensure parent directory for token counter exists.
sla_token_counter_init() {
  local dir
  dir="${SLA_TOKEN_COUNTER_FILE:h}"
  mkdir -p "$dir"
}

# Get total token count. Prints 0 when no counter exists.
sla_token_get() {
  if [[ -r "$SLA_TOKEN_COUNTER_FILE" ]]; then
    <"$SLA_TOKEN_COUNTER_FILE" tr -d '[:space:]'
  else
    print -r -- "0"
  fi
}

# Set total token count to an absolute value.
sla_token_set() {
  local total="$1"
  [[ -n "$total" ]] || total=0
  [[ "$total" =~ '^[0-9]+$' ]] || {
    print -u2 -- "sla_token_set: numeric value required"
    return 1
  }

  sla_token_counter_init || return 1
  print -r -- "$total" >| "$SLA_TOKEN_COUNTER_FILE"
}

# Add a delta to current token count.
sla_token_add() {
  local delta="$1"
  local current total

  [[ -n "$delta" ]] || delta=0
  [[ "$delta" =~ '^[0-9]+$' ]] || {
    print -u2 -- "sla_token_add: numeric delta required"
    return 1
  }

  current="$(sla_token_get)"
  [[ "$current" =~ '^[0-9]+$' ]] || current=0

  total=$(( current + delta ))
  sla_token_set "$total"
}

# Build right prompt segment: [worktree: xxx] [tokens: nnn]
sla_prompt_statusline() {
  local wt tokens

  wt="-"
  if sla_in_git_worktree; then
    wt="$(sla_current_worktree_name 2>/dev/null)"
    [[ -n "$wt" ]] || wt="-"
  fi

  tokens="$(sla_token_get 2>/dev/null)"
  [[ "$tokens" =~ '^[0-9]+$' ]] || tokens=0

  print -r -- "[worktree: ${wt}] [tokens: ${tokens}]"
}
