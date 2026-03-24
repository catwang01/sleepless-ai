#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from openai import OpenAI
from pydantic import BaseModel, ConfigDict, Field

from sla.command.init_command import run_init_command
from sla.command.run_command import run_loop
from sla.command.resume_command import run_resume_command
from sla.config import load_supervisor_config
from sla.domain.activity_summary import (
    format_activity_summary,
    freeze_activity_summary,
    new_activity_summary,
    record_activity,
)
from sla.domain.commit_message_policy import (
    normalize_commit_message,
)
from sla.domain.repositories.session_repository import SessionRepository
from sla.infrastructure.session_store import (
    normalize_worktree_session,
    resolve_conversation_log_path,
    resolve_resume_session_id,
    write_conversation_log,
)
from sla.presentation.tui.input import append_prompt_history, clear_prompt_statusline, set_prompt_statusline
from sla.presentation.tui.prompts import TASK_CANCELLED_HISTORY_ENTRY, prompt_next_task_after_done, prompt_task
from sla.presentation.tui.viewer import serve_conversation_ui
import sla.domain.main_agent_loop as main_agent_loop
from sla.infrastructure.codex_service import CodexService
from sla.infrastructure.git_service import GitService
from sla.infrastructure.prompts.prompts import MAIN_AGENT_SYSTEM_PROMPT
from sla.services.openai_json_chat import chat_with_json_extraction
from sla.utils.chat_result import extract_visible_text
from sla.utils.token_usage import format_token_usage
_GIT_SERVICE = GitService(subprocess_module=subprocess)
_CODEX_SERVICE = CodexService(subprocess_module=subprocess)
LOGGER = logging.getLogger(__name__)


class _FirstPartyDebugFilter(logging.Filter):
    _FIRST_PARTY_PREFIXES = ("sla", "simple_codex_loop")

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno != logging.DEBUG:
            return True
        logger_name = (record.name or "").strip()
        if logger_name == "__main__":
            return True
        for prefix in self._FIRST_PARTY_PREFIXES:
            if logger_name == prefix or logger_name.startswith(f"{prefix}."):
                return True
            if prefix == "simple_codex_loop" and logger_name.startswith(f"{prefix}_"):
                return True
        return False


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        force=True,
    )
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        handler.addFilter(_FirstPartyDebugFilter())


def run_codex_exec(
    task: str,
    repo_path: Path,
    codex_bin: str,
    codex_model: str | None,
    skip_git_repo_check: bool,
    full_auto: bool,
    proxy_env: dict[str, str],
    clear_proxy_env: bool,
    use_git_worktree: bool,
    timeout_seconds: int = 300,
    commit_message_api_key: str | None = None,
    commit_message_base_url: str | None = None,
    commit_message_model: str | None = None,
    resume_session_id: str | None = None,
    worktree_session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    LOGGER.debug("Starting codex exec for task length=%s", len(task))
    normalized_resume_session_id = None
    if isinstance(resume_session_id, str) and resume_session_id.strip():
        normalized_resume_session_id = resume_session_id.strip()

    worktree_info = _resolve_active_worktree_session(worktree_session)
    run_repo_path = repo_path
    worktree_initialized = False
    if use_git_worktree and _is_git_repo(repo_path):
        session_changed = _worktree_session_changed(worktree_info, resume_session_id=normalized_resume_session_id)
        if worktree_info is None or session_changed:
            worktree_info = _prepare_codex_worktree(repo_path)
            if normalized_resume_session_id:
                worktree_info["session_id"] = normalized_resume_session_id
            worktree_initialized = True
        run_repo_path = Path(worktree_info["path"])
        LOGGER.debug("Using codex worktree path=%s branch=%s", worktree_info.get("path"), worktree_info.get("branch"))

    with tempfile.NamedTemporaryFile(delete=False) as fh:
        output_file = Path(fh.name)

    cmd = _CODEX_SERVICE.build_exec_command(
        codex_bin=codex_bin,
        output_file=output_file,
        prompt=task,
        model=codex_model,
        full_auto=full_auto,
        skip_git_repo_check=skip_git_repo_check,
        resume_session_id=normalized_resume_session_id,
    )
    LOGGER.debug("Built codex command: %s", cmd)
    env = _build_codex_subprocess_env(proxy_env=proxy_env, clear_proxy_env=clear_proxy_env)
    activity = new_activity_summary()
    def _emit_stdout(line: str) -> None:
        message = _CODEX_SERVICE.format_stream_event_line(line, stream_name="stdout")
        if not message:
            return
        record_activity(activity, message)
        sys.stdout.write(f"[codex] {message}\n")
        sys.stdout.flush()

    def _emit_stderr(line: str) -> None:
        if not _CODEX_SERVICE.should_emit_stderr_line(line):
            return
        message = _CODEX_SERVICE.format_stream_event_line(line, stream_name="stderr")
        if not message:
            return
        record_activity(activity, message)
        sys.stderr.write(f"[codex] {message}\n")
        sys.stderr.flush()

    try:
        returncode, stdout, stderr = _CODEX_SERVICE.run_exec_streaming(
            cmd=cmd,
            cwd=run_repo_path,
            timeout=timeout_seconds,
            env=env,
            stdin_text=task,
            on_stdout_line=_emit_stdout,
            on_stderr_line=_emit_stderr,
        )
    finally:
        final_message = ""
        if output_file.exists():
            final_message = output_file.read_text(encoding="utf-8").strip()
            output_file.unlink(missing_ok=True)

    combined_output = "\n".join([stdout, stderr, final_message])
    discovered_session_id = discover_session_id(combined_output)
    session_id = discovered_session_id or normalized_resume_session_id
    token_usage = discover_token_usage(combined_output)

    result = {
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "final_message": final_message,
        "session_id": session_id,
        "session_id_missing": session_id is None,
        "token_usage": token_usage,
        "command": cmd,
        "activity_summary": freeze_activity_summary(activity),
    }
    if worktree_info is not None:
        if session_id:
            worktree_info["session_id"] = session_id
        commit_result = _commit_codex_worktree_changes(
            worktree_path=Path(worktree_info["path"]),
            branch=worktree_info["branch"],
            commit_message=None,
            commit_message_api_key=commit_message_api_key,
            commit_message_base_url=commit_message_base_url,
            commit_message_model=commit_message_model,
        )
        commit_result["initialized"] = worktree_initialized
        result["worktree"] = commit_result
        result["worktree_session"] = worktree_info
    LOGGER.info("Codex exec finished with returncode=%s session_id=%s", returncode, session_id or "missing")
    return result


def _resolve_active_worktree_session(worktree_session: dict[str, Any] | None) -> dict[str, Any] | None:
    normalized = normalize_worktree_session(worktree_session)
    if normalized is None:
        return None
    worktree_path = Path(normalized["path"])
    if not worktree_path.exists() or not worktree_path.is_dir():
        return None
    return normalized


def _worktree_session_changed(worktree_session: dict[str, Any] | None, *, resume_session_id: str | None) -> bool:
    if not resume_session_id:
        return False
    if worktree_session is None:
        return False
    existing_session_id = worktree_session.get("session_id")
    if not isinstance(existing_session_id, str) or not existing_session_id.strip():
        return False
    return existing_session_id.strip() != resume_session_id.strip()


def _build_codex_subprocess_env(proxy_env: dict[str, str], clear_proxy_env: bool) -> dict[str, str]:
    return _CODEX_SERVICE.build_subprocess_env(proxy_env=proxy_env, clear_proxy_env=clear_proxy_env)


def _git_cmd(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return _GIT_SERVICE.run(args=args, cwd=cwd)


def _is_git_repo(repo_path: Path) -> bool:
    result = _git_cmd(["rev-parse", "--is-inside-work-tree"], cwd=repo_path)
    return result.returncode == 0 and result.stdout.strip() == "true"


def _current_branch(repo_path: Path) -> str | None:
    result = _git_cmd(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_path)
    if result.returncode != 0:
        return None
    branch = result.stdout.strip()
    if not branch or branch == "HEAD":
        return None
    return branch


def _resolve_ref(repo_path: Path, ref: str) -> str | None:
    result = _git_cmd(["rev-parse", ref], cwd=repo_path)
    if result.returncode != 0:
        return None
    resolved = result.stdout.strip()
    return resolved or None


def _list_conflicted_files(repo_path: Path) -> list[str]:
    result = _git_cmd(["diff", "--name-only", "--diff-filter=U"], cwd=repo_path)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _read_stage_file_content(repo_path: Path, path: str, *, stage: int) -> str | None:
    show_result = _git_cmd(["show", f":{stage}:{path}"], cwd=repo_path)
    if show_result.returncode != 0:
        return None
    return show_result.stdout


def _python_syntax_score(content: str) -> int:
    try:
        ast.parse(content)
    except SyntaxError:
        return -2
    return 2


def _json_syntax_score(content: str) -> int:
    try:
        json.loads(content)
    except json.JSONDecodeError:
        return -2
    return 2


def _content_quality_score(path: str, content: str) -> int:
    score = 0
    if not content.strip():
        score -= 1

    suffix = Path(path).suffix.lower()
    if suffix == ".py":
        score += _python_syntax_score(content)
    elif suffix == ".json":
        score += _json_syntax_score(content)

    return score


def _recursive_merge_json_values(
    base_value: Any,
    ours_value: Any,
    theirs_value: Any,
    *,
    preferred_side: str,
) -> Any:
    if ours_value == theirs_value:
        return ours_value
    if ours_value == base_value and theirs_value != base_value:
        return theirs_value
    if theirs_value == base_value and ours_value != base_value:
        return ours_value

    if isinstance(ours_value, dict) and isinstance(theirs_value, dict):
        base_dict = base_value if isinstance(base_value, dict) else {}
        merged: dict[str, Any] = {}
        keys = set(base_dict) | set(ours_value) | set(theirs_value)
        for key in keys:
            merged[key] = _recursive_merge_json_values(
                base_dict.get(key),
                ours_value.get(key),
                theirs_value.get(key),
                preferred_side=preferred_side,
            )
        return merged

    if preferred_side == "ours":
        return ours_value
    return theirs_value


def _deep_merge_json_conflict(base: str, ours: str, theirs: str, *, preferred_side: str) -> str | None:
    try:
        base_value = json.loads(base)
        ours_value = json.loads(ours)
        theirs_value = json.loads(theirs)
    except json.JSONDecodeError:
        return None

    if not isinstance(base_value, dict) or not isinstance(ours_value, dict) or not isinstance(theirs_value, dict):
        return None

    merged = _recursive_merge_json_values(base_value, ours_value, theirs_value, preferred_side=preferred_side)
    return f"{json.dumps(merged, indent=2, sort_keys=True, ensure_ascii=False)}\n"


def _ai_choose_conflict_resolution(
    path: str,
    *,
    phase: str,
    default_side: str,
    base: str | None,
    ours: str | None,
    theirs: str | None,
) -> dict[str, str] | None:
    api_key = os.getenv("SLA_CONFLICT_RESOLVER_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None

    base_url = os.getenv("SLA_CONFLICT_RESOLVER_BASE_URL") or os.getenv("OPENAI_BASE_URL") or None
    model = os.getenv("SLA_CONFLICT_RESOLVER_MODEL") or "gpt-5.4-mini"

    # Keep payload bounded to reduce latency and token cost.
    max_chars = 12000
    base_text = (base or "")[:max_chars]
    ours_text = (ours or "")[:max_chars]
    theirs_text = (theirs or "")[:max_chars]
    prompt_payload = {
        "path": path,
        "phase": phase,
        "default_side": default_side,
        "base": base_text,
        "ours": ours_text,
        "theirs": theirs_text,
    }

    client = OpenAI(api_key=api_key, base_url=base_url)
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a merge conflict resolver. Analyze base/ours/theirs and return one strict JSON object. "
                        "Allowed strategy values: checkout or write_merged_content or defer. "
                        "For checkout, set side to ours or theirs. "
                        "For write_merged_content, provide merged_content. "
                        "If uncertain, return strategy=defer."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(prompt_payload, ensure_ascii=False),
                },
            ],
            temperature=0,
        )
    except Exception:  # noqa: BLE001 - best effort AI guidance
        LOGGER.exception("AI conflict resolution failed for %s", path)
        return None

    payload = chat_result.get("data")
    if not isinstance(payload, dict):
        text = extract_visible_text(chat_result)
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        if isinstance(parsed, dict):
            payload = parsed
    if not isinstance(payload, dict):
        return None

    strategy = payload.get("strategy")
    if strategy == "checkout":
        side = payload.get("side")
        if side in {"ours", "theirs"}:
            return {
                "strategy": "checkout",
                "side": side,
                "reason": f"ai_checkout_{side}",
                "phase": phase,
            }
        return None
    if strategy == "write_merged_content":
        merged_content = payload.get("merged_content")
        if isinstance(merged_content, str) and merged_content:
            return {
                "strategy": "write_merged_content",
                "content": merged_content,
                "reason": "ai_merged_content",
                "phase": phase,
            }
        return None

    return None


def _choose_conflict_resolution(
    repo_path: Path,
    path: str,
    *,
    default_side: str,
    phase: str,
) -> dict[str, str]:
    base = _read_stage_file_content(repo_path, path, stage=1)
    ours = _read_stage_file_content(repo_path, path, stage=2)
    theirs = _read_stage_file_content(repo_path, path, stage=3)

    ai_decision = _ai_choose_conflict_resolution(
        path,
        phase=phase,
        default_side=default_side,
        base=base,
        ours=ours,
        theirs=theirs,
    )
    if ai_decision is not None:
        return ai_decision

    if base is not None and ours is not None and theirs is not None and Path(path).suffix.lower() == ".json":
        merged = _deep_merge_json_conflict(base, ours, theirs, preferred_side=default_side)
        if merged is not None:
            return {
                "strategy": "write_merged_content",
                "content": merged,
                "reason": "json_deep_merge",
                "phase": phase,
            }

    if base is not None and ours is not None and theirs is not None:
        if ours == base and theirs != base:
            return {"strategy": "checkout", "side": "theirs", "reason": "ours_matches_base", "phase": phase}
        if theirs == base and ours != base:
            return {"strategy": "checkout", "side": "ours", "reason": "theirs_matches_base", "phase": phase}

    if ours is not None and theirs is not None:
        ours_score = _content_quality_score(path, ours)
        theirs_score = _content_quality_score(path, theirs)
        if ours_score > theirs_score:
            return {"strategy": "checkout", "side": "ours", "reason": "higher_quality_ours", "phase": phase}
        if theirs_score > ours_score:
            return {"strategy": "checkout", "side": "theirs", "reason": "higher_quality_theirs", "phase": phase}

    return {"strategy": "checkout", "side": default_side, "reason": "phase_default", "phase": phase}


def _auto_resolve_conflicted_files(
    repo_path: Path,
    files: list[str],
    *,
    default_side: str,
    phase: str,
) -> tuple[bool, str, list[dict[str, str]]]:
    decision_log: list[dict[str, str]] = []
    for path in files:
        decision = _choose_conflict_resolution(repo_path, path, default_side=default_side, phase=phase)
        strategy = decision.get("strategy")
        if strategy == "write_merged_content":
            content = decision.get("content")
            if content is None:
                return False, f"missing merged content for {path}", decision_log
            target_path = repo_path / path
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(content, encoding="utf-8")
        else:
            side = decision.get("side", default_side)
            checkout = _git_cmd(["checkout", f"--{side}", "--", path], cwd=repo_path)
            if checkout.returncode != 0:
                return False, f"git checkout --{side} failed for {path}: {checkout.stderr.strip()}", decision_log

        add = _git_cmd(["add", "--", path], cwd=repo_path)
        if add.returncode != 0:
            return False, f"git add failed for {path}: {add.stderr.strip()}", decision_log

        decision_log.append(
            {
                "path": path,
                "phase": phase,
                "strategy": decision.get("strategy", "checkout"),
                "side": decision.get("side", "n/a"),
                "reason": decision.get("reason", "unknown"),
            }
        )

    return True, "", decision_log


def _continue_rebase_with_conflict_resolution(
    repo_path: Path,
    *,
    decision_log: list[dict[str, str]] | None = None,
) -> tuple[bool, list[str], str]:
    resolved_conflicts: list[str] = []
    while True:
        conflict_files = _list_conflicted_files(repo_path)
        if conflict_files:
            ok, err, decisions = _auto_resolve_conflicted_files(
                repo_path,
                conflict_files,
                default_side="theirs",
                phase="rebase",
            )
            if not ok:
                return False, resolved_conflicts, err
            if decision_log is not None:
                decision_log.extend(decisions)
            resolved_conflicts.extend(conflict_files)

        continue_result = _git_cmd(["-c", "core.editor=true", "rebase", "--continue"], cwd=repo_path)
        if continue_result.returncode == 0:
            next_conflicts = _list_conflicted_files(repo_path)
            if not next_conflicts:
                return True, resolved_conflicts, ""
            continue
        retry_conflicts = _list_conflicted_files(repo_path)
        if not retry_conflicts:
            return False, resolved_conflicts, continue_result.stderr.strip()


def _prepare_codex_worktree(repo_path: Path) -> dict[str, str]:
    ts = int(time.time() * 1000)
    source_branch = _current_branch(repo_path)
    branch = f"codex-loop-{ts}"
    worktree_root = repo_path / ".sla" / "worktrees"
    worktree_root.mkdir(parents=True, exist_ok=True)
    worktree_path = worktree_root / f"loop-{ts}"

    add_cmd = ["worktree", "add", "-b", branch, str(worktree_path)]
    if source_branch:
        add_cmd.append(source_branch)
    add_result = _git_cmd(add_cmd, cwd=repo_path)
    if add_result.returncode != 0:
        LOGGER.error("Failed to create codex worktree: %s", add_result.stderr.strip())
        raise RuntimeError(f"failed to create codex worktree: {add_result.stderr.strip()}")

    LOGGER.debug("Created codex worktree path=%s branch=%s", worktree_path, branch)
    return {"path": str(worktree_path), "branch": branch}


def _commit_codex_worktree_changes(
    worktree_path: Path,
    branch: str,
    commit_message: str | None,
    commit_message_api_key: str | None = None,
    commit_message_base_url: str | None = None,
    commit_message_model: str | None = None,
) -> dict[str, Any]:
    status = _git_cmd(["status", "--porcelain"], cwd=worktree_path)
    if status.returncode != 0:
        return {
            "prepared": False,
            "error": "git status failed",
            "returncode": status.returncode,
            "stderr": status.stderr,
            "branch": branch,
            "worktree_path": str(worktree_path),
        }

    if status.stdout.strip():
        add_result = _git_cmd(["add", "-A"], cwd=worktree_path)
        if add_result.returncode != 0:
            return {
                "prepared": False,
                "error": "git add failed",
                "returncode": add_result.returncode,
                "stderr": add_result.stderr,
                "branch": branch,
                "worktree_path": str(worktree_path),
            }

        resolved_message, source = _resolve_commit_message(
            worktree_path=worktree_path,
            commit_message=commit_message,
            api_key=commit_message_api_key,
            base_url=commit_message_base_url,
            model=commit_message_model,
        )
        commit_result = _git_cmd(["commit", "-m", resolved_message], cwd=worktree_path)
        if commit_result.returncode != 0:
            return {
                "prepared": False,
                "error": "git commit failed",
                "returncode": commit_result.returncode,
                "stderr": commit_result.stderr,
                "branch": branch,
                "worktree_path": str(worktree_path),
                "commit_message": resolved_message,
                "commit_message_source": source,
            }

    return {
        "prepared": True,
        "committed": bool(status.stdout.strip()),
        "branch": branch,
        "worktree_path": str(worktree_path),
        "commit_message": resolved_message if status.stdout.strip() else None,
        "commit_message_source": source if status.stdout.strip() else None,
    }


class MergeWorktreeContext(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    base_repo_path: Path
    worktree_path: Path
    branch: str
    main_branch: str
    main_ref_before: str | None
    worktree_ref: str


class MergeWorktreeState(BaseModel):
    rebase_conflicts: list[str] = Field(default_factory=list)
    merge_conflicts: list[str] = Field(default_factory=list)
    rebase_resolution_log: list[dict[str, str]] = Field(default_factory=list)
    merge_resolution_log: list[dict[str, str]] = Field(default_factory=list)


MergeWorktreeContext.model_rebuild()


def _collect_files_to_merge(
    *,
    base_repo_path: Path,
    worktree_session: dict[str, Any] | None,
) -> tuple[MergeWorktreeContext | None, dict[str, Any] | None]:
    """Validate and collect merge inputs into a typed worktree context."""
    if worktree_session is None:
        return None, {"merged": False, "skipped": True, "reason": "no_active_worktree"}

    worktree_path_value = worktree_session.get("path")
    branch = worktree_session.get("branch")
    if not isinstance(worktree_path_value, str) or not worktree_path_value.strip():
        return None, {"merged": False, "skipped": True, "reason": "missing_worktree_path"}
    if not isinstance(branch, str) or not branch.strip():
        return None, {"merged": False, "skipped": True, "reason": "missing_worktree_branch"}

    worktree_path = Path(worktree_path_value)
    main_branch = _current_branch(base_repo_path)
    if not isinstance(main_branch, str) or not main_branch.strip():
        return None, {
            "merged": False,
            "error": "unable to resolve current main branch",
        }

    main_ref_before = _resolve_ref(base_repo_path, main_branch)
    worktree_ref = _resolve_ref(base_repo_path, branch)
    if not worktree_ref:
        return None, {
            "merged": False,
            "error": "unable to resolve worktree branch ref",
            "branch": branch,
        }

    context = MergeWorktreeContext(
        base_repo_path=base_repo_path,
        worktree_path=worktree_path,
        branch=branch,
        main_branch=main_branch,
        main_ref_before=main_ref_before,
        worktree_ref=worktree_ref,
    )
    return context, None


def _merge_file_content(context: MergeWorktreeContext, state: MergeWorktreeState) -> dict[str, Any] | None:
    """Run rebase/merge flow and resolve conflicts while preferring main-branch content."""
    rebase_result = _git_cmd(["rebase", "-X", "theirs", context.branch], cwd=context.base_repo_path)
    if rebase_result.returncode != 0:
        state.rebase_conflicts = _list_conflicted_files(context.base_repo_path)
        if not state.rebase_conflicts:
            _git_cmd(["rebase", "--abort"], cwd=context.base_repo_path)
            return {
                "merged": False,
                "error": "git rebase failed",
                "returncode": rebase_result.returncode,
                "stdout": rebase_result.stdout,
                "stderr": rebase_result.stderr,
                "branch": context.branch,
                "main_branch": context.main_branch,
                "rebase_resolution_log": state.rebase_resolution_log,
                "merge_resolution_log": state.merge_resolution_log,
            }
        initial_ok, initial_err, decisions = _auto_resolve_conflicted_files(
            context.base_repo_path,
            state.rebase_conflicts,
            default_side="theirs",
            phase="rebase",
        )
        state.rebase_resolution_log.extend(decisions)
        if not initial_ok:
            _git_cmd(["rebase", "--abort"], cwd=context.base_repo_path)
            return {
                "merged": False,
                "error": "git rebase conflict resolution failed",
                "stderr": initial_err,
                "branch": context.branch,
                "main_branch": context.main_branch,
                "rebase_conflicts": sorted(set(state.rebase_conflicts)),
                "rebase_resolution_log": state.rebase_resolution_log,
                "merge_resolution_log": state.merge_resolution_log,
            }
        rebase_ok, resolved_rebase_conflicts, rebase_err = _continue_rebase_with_conflict_resolution(
            context.base_repo_path,
            decision_log=state.rebase_resolution_log,
        )
        state.rebase_conflicts = sorted(set(state.rebase_conflicts + resolved_rebase_conflicts))
        if not rebase_ok:
            _git_cmd(["rebase", "--abort"], cwd=context.base_repo_path)
            return {
                "merged": False,
                "error": "git rebase conflict resolution failed",
                "stderr": rebase_err,
                "branch": context.branch,
                "main_branch": context.main_branch,
                "rebase_conflicts": state.rebase_conflicts,
                "rebase_resolution_log": state.rebase_resolution_log,
                "merge_resolution_log": state.merge_resolution_log,
            }

    merge_result = _git_cmd(["merge", "--squash", context.branch], cwd=context.base_repo_path)
    if merge_result.returncode != 0:
        state.merge_conflicts = _list_conflicted_files(context.base_repo_path)
        if not state.merge_conflicts:
            return {
                "merged": False,
                "error": "git merge failed",
                "returncode": merge_result.returncode,
                "stdout": merge_result.stdout,
                "stderr": merge_result.stderr,
                "branch": context.branch,
                "main_branch": context.main_branch,
                "main_ref_before": context.main_ref_before,
                "worktree_ref": context.worktree_ref,
                "rebase_conflicts": state.rebase_conflicts,
                "rebase_resolution_log": state.rebase_resolution_log,
                "merge_resolution_log": state.merge_resolution_log,
            }

        ok, err, merge_decisions = _auto_resolve_conflicted_files(
            context.base_repo_path,
            state.merge_conflicts,
            default_side="ours",
            phase="merge",
        )
        state.merge_resolution_log.extend(merge_decisions)
        if not ok:
            return {
                "merged": False,
                "error": "git merge conflict resolution failed",
                "stderr": err,
                "branch": context.branch,
                "main_branch": context.main_branch,
                "rebase_conflicts": state.rebase_conflicts,
                "merge_conflicts": state.merge_conflicts,
                "rebase_resolution_log": state.rebase_resolution_log,
                "merge_resolution_log": state.merge_resolution_log,
            }
    return None


def _write_merged_files(
    context: MergeWorktreeContext,
    state: MergeWorktreeState,
) -> tuple[str | None, dict[str, Any] | None]:
    """Finalize squash merge with a commit and return the post-merge main ref."""
    merge_commit = _git_cmd(["commit", "--no-edit"], cwd=context.base_repo_path)
    if merge_commit.returncode != 0:
        return None, {
            "merged": False,
            "error": "git merge commit failed",
            "returncode": merge_commit.returncode,
            "stdout": merge_commit.stdout,
            "stderr": merge_commit.stderr,
            "branch": context.branch,
            "main_branch": context.main_branch,
            "rebase_conflicts": state.rebase_conflicts,
            "merge_conflicts": state.merge_conflicts,
            "rebase_resolution_log": state.rebase_resolution_log,
            "merge_resolution_log": state.merge_resolution_log,
        }
    return _resolve_ref(context.base_repo_path, context.main_branch), None


def _cleanup_temp_files(
    context: MergeWorktreeContext,
    state: MergeWorktreeState,
    *,
    main_ref_after: str | None,
) -> dict[str, Any] | None:
    """Remove the temporary worktree and return structured failure details on error."""
    remove_result = _git_cmd(["worktree", "remove", str(context.worktree_path), "--force"], cwd=context.base_repo_path)
    if remove_result.returncode != 0:
        return {
            "merged": False,
            "error": "git worktree remove failed",
            "returncode": remove_result.returncode,
            "stdout": remove_result.stdout,
            "stderr": remove_result.stderr,
            "worktree_path": str(context.worktree_path),
            "branch": context.branch,
            "main_branch": context.main_branch,
            "main_ref_before": context.main_ref_before,
            "main_ref_after": main_ref_after,
            "worktree_ref": context.worktree_ref,
            "rebase_conflicts": state.rebase_conflicts,
            "merge_conflicts": state.merge_conflicts,
            "rebase_resolution_log": state.rebase_resolution_log,
            "merge_resolution_log": state.merge_resolution_log,
        }
    return None


def merge_codex_worktree(
    base_repo_path: Path,
    worktree_session: dict[str, Any] | None,
) -> dict[str, Any]:
    context, early_result = _collect_files_to_merge(
        base_repo_path=base_repo_path,
        worktree_session=worktree_session,
    )
    if early_result is not None:
        return early_result
    assert context is not None

    state = MergeWorktreeState()
    merge_error = _merge_file_content(context, state)
    if merge_error is not None:
        return merge_error

    main_ref_after, write_error = _write_merged_files(context, state)
    if write_error is not None:
        return write_error

    cleanup_error = _cleanup_temp_files(context, state, main_ref_after=main_ref_after)
    if cleanup_error is not None:
        return cleanup_error

    return {
        "merged": True,
        "merged_branch": context.branch,
        "main_branch": context.main_branch,
        "main_ref_before": context.main_ref_before,
        "main_ref_after": main_ref_after,
        "worktree_ref": context.worktree_ref,
        "rebase_conflicts": state.rebase_conflicts,
        "merge_conflicts": state.merge_conflicts,
        "rebase_resolution_log": state.rebase_resolution_log,
        "merge_resolution_log": state.merge_resolution_log,
        "removed_worktree_path": str(context.worktree_path),
    }


def _resolve_commit_message(
    worktree_path: Path,
    commit_message: str | None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> tuple[str, str]:
    if commit_message and commit_message.strip():
        return commit_message.strip(), "user"

    generated = _generate_commit_message_from_staged_diff(
        worktree_path,
        api_key=api_key,
        base_url=base_url,
        model=model,
    )
    if generated:
        return generated, "llm"

    return "chore: apply codex worker changes", "fallback"


def _generate_commit_message_from_staged_diff(
    worktree_path: Path,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> str | None:
    if not api_key:
        return None

    files_result = _git_cmd(["diff", "--cached", "--name-status"], cwd=worktree_path)
    if files_result.returncode != 0:
        return None
    files = files_result.stdout.strip()
    if not files:
        return None

    diff_result = _git_cmd(["diff", "--cached", "--unified=0", "--no-color"], cwd=worktree_path)
    if diff_result.returncode != 0:
        return None
    diff_text = diff_result.stdout.strip()
    if not diff_text:
        return None

    commit_message_model = model or "gpt-5.4-mini"
    max_diff_chars = 12000
    truncated = diff_text[:max_diff_chars]
    if len(diff_text) > max_diff_chars:
        truncated += "\n...[truncated]"

    client = OpenAI(api_key=api_key, base_url=base_url)
    try:
        chat_result = chat_with_json_extraction(
            client=client,
            model=commit_message_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You generate git commit messages. "
                        "Return exactly one concise subject line in imperative mood, "
                        "prefer conventional commit format when clear. "
                        "Do not include markdown, quotes, code fences, or explanations."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Changed files:\n{files}\n\nStaged diff:\n{truncated}",
                },
            ],
            temperature=0,
        )
    except Exception:  # noqa: BLE001 - best effort generation
        LOGGER.exception("Commit message generation failed")
        return None

    content = extract_visible_text(chat_result)
    return normalize_commit_message(content)


def discover_session_id(output: str) -> str | None:
    return _CODEX_SERVICE.discover_session_id(output, require_uuid=False)


def discover_token_usage(output: str) -> dict[str, int] | None:
    return _CODEX_SERVICE.discover_token_usage(output)


def _build_run_parser(name: str, *, with_resume_option: bool) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logs (DEBUG). Default only shows WARNING/ERROR logs.",
    )
    parser.add_argument("--config", default=".sla/config.json", help="JSON/JSON5 config path.")
    parser.add_argument("--task", default=None, help="Initial task. If omitted, read from stdin prompt.")
    parser.add_argument("--repo-path", default=None, help="Path where codex exec runs.")
    parser.add_argument("--codex-bin", default=None, help="Codex binary.")
    parser.add_argument("--codex-model", default=None, help="Optional codex model.")
    parser.add_argument("--judge-model", default=None, help="Judge model.")
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=20,
        help="Max Codex conversation rounds per run session (count resets when a session stops).",
    )
    parser.add_argument(
        "--codex-timeout-seconds",
        type=int,
        default=300,
        help="Per codex call idle timeout in seconds (resets on each output line).",
    )
    parser.add_argument("--base-url", default=None, help="Optional OpenAI-compatible base URL.")
    parser.add_argument("--api-key", default=None, help="Optional API key override.")
    parser.add_argument(
        "--conversation-log",
        default=".sla/sessions",
        help="Path to persist conversation log for visualization. Supports {timestamp} and {session_id} placeholders.",
    )
    if with_resume_option:
        parser.add_argument(
            "--resume",
            default=None,
            help="Resume codex session from session id, or from the latest session id in a conversation JSON log path.",
        )
    parser.add_argument("--serve-ui", action="store_true", help="Serve a local UI to visualize the conversation log.")
    parser.add_argument("--ui-host", default="127.0.0.1", help="Host for UI server.")
    parser.add_argument("--ui-port", type=int, default=8765, help="Port for UI server.")
    parser.add_argument(
        "--ui-dist-dir",
        default=None,
        help="Optional path to built React frontend dist directory (default: frontend/dist).",
    )
    return parser


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Simple Codex loop CLI.")
    subparsers = parser.add_subparsers(dest="command")

    init_parser = subparsers.add_parser("init", help="Generate a starter config file.")
    init_parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logs (DEBUG). Default only shows WARNING/ERROR logs.",
    )
    init_parser.add_argument("--output", default=".sla/config.json", help="Path to write config file.")
    init_parser.add_argument("--agents-output", default=".sla/AGENTS.md", help="Path to write AGENTS.md file.")
    init_parser.add_argument("--force", action="store_true", help="Overwrite existing target file.")

    run_parent = _build_run_parser("run", with_resume_option=True)
    subparsers.add_parser("run", help="Run codex->judge loop.", parents=[run_parent])

    resume_parent = _build_run_parser("resume", with_resume_option=False)
    resume_parser = subparsers.add_parser(
        "resume",
        help="Resume loop from session id or conversation log path.",
        parents=[resume_parent],
    )
    resume_parser.add_argument(
        "resume_target",
        help="Session id, or path to a conversation JSON log that includes session.id.",
    )
    subparsers.add_parser("help", help="Show CLI help information.")
    return parser


def _parse_args_with_parser(parser: argparse.ArgumentParser, argv: list[str] | None = None) -> argparse.Namespace:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    return parser.parse_args(raw_args or ["help"])


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = _build_parser()
    return _parse_args_with_parser(parser, argv)


def _run_init(args: argparse.Namespace) -> int:
    return run_init_command(
        output=args.output,
        agents_output=args.agents_output,
        force=args.force,
    )


def _run_loop(args: argparse.Namespace) -> int:
    return run_loop(
        args,
        load_supervisor_config=load_supervisor_config,
        run_codex_exec=run_codex_exec,
        merge_codex_worktree=merge_codex_worktree,
        resolve_conversation_log_path=resolve_conversation_log_path,
        write_conversation_log=write_conversation_log,
        openai_client_factory=OpenAI,
        resolve_resume_session_id_fn=resolve_resume_session_id,
        session_repository_factory=SessionRepository,
        prompt_task_fn=prompt_task,
        freeze_activity_summary_fn=freeze_activity_summary,
        new_activity_summary_fn=new_activity_summary,
        format_activity_summary_fn=format_activity_summary,
        format_token_usage_fn=format_token_usage,
        main_agent_system_prompt=MAIN_AGENT_SYSTEM_PROMPT,
        judge_next_step_fn=main_agent_loop.judge_next_step,
        build_round_messages_fn=main_agent_loop.build_round_messages,
        prompt_next_task_after_done_fn=prompt_next_task_after_done,
        serve_conversation_ui_fn=serve_conversation_ui,
        append_prompt_history_fn=append_prompt_history,
        set_prompt_statusline_fn=set_prompt_statusline,
        clear_prompt_statusline_fn=clear_prompt_statusline,
        task_cancelled_history_entry=TASK_CANCELLED_HISTORY_ENTRY,
    )


def main() -> int:
    parser = _build_parser()
    args = _parse_args_with_parser(parser)
    _configure_logging(bool(getattr(args, "verbose", False)))
    LOGGER.debug("CLI command selected: %s", getattr(args, "command", None))
    if args.command == "help":
        parser.print_help()
        return 0
    if args.command == "init":
        return _run_init(args)
    if args.command == "resume":
        return run_resume_command(args, _run_loop)
    return _run_loop(args)


def sla() -> int:
    return main()


__all__ = [
    "discover_session_id",
    "discover_token_usage",
    "main",
    "merge_codex_worktree",
    "run_codex_exec",
    "sla",
]


if __name__ == "__main__":
    raise SystemExit(main())
