#!/usr/bin/env bash
set -euo pipefail

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "Error: this command must run inside a git repository." >&2
  exit 1
fi

target_branch="${1:-}"
if [[ -z "$target_branch" ]]; then
  current_branch="$(git symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
  if [[ -n "$current_branch" ]]; then
    target_branch="$current_branch"
  else
    target_branch="main"
  fi
fi

git config --local "branch.${target_branch}.mergeoptions" "--squash"

echo "Configured local git option: branch.${target_branch}.mergeoptions=--squash"
echo "Verify with: git config --local --get branch.${target_branch}.mergeoptions"
