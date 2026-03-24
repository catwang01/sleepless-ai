# Session Keyed Split Storage Design

## Background

Current session persistence mixes `main agent <-> user` and `main agent <-> subagent` records in one `session.entries` timeline. For subagent records it also embeds `nested_dialogues`, which couples two conversation domains and makes querying and lifecycle management harder.

## Goal

Use one unified session mechanism but split storage by conversation type:

1. `main_user` session: main agent and user conversation timeline.
2. `main_subagent` session: main agent and subagent conversation timeline.

The `main_user` session references related `main_subagent` sessions by `session_key`. New writes must not use `nested_dialogues`.

## Non-goals

1. No redesign of short-term in-memory chat history managers used for prompt context.
2. No migration tooling that rewrites all historical logs in bulk.
3. No event-sourcing or graph-model refactor in this iteration.

## Domain Model Changes

## Session Types

Introduce explicit session type metadata values:

1. `main_user`
2. `main_subagent`

## Session Metadata

Extend persisted session metadata with:

1. `session_key`: unique key of this session instance.
2. `session_type`: one of `main_user` or `main_subagent`.
3. `linked_session_keys`: list of referenced session keys.
4. Existing fields (`round_count`, `codex_token_usage_total`, `session_ref`, `active_worktree_session`) stay.

`linked_session_keys` is authoritative for cross-session references. For this phase, only `main_user` is required to reference subagent sessions.

## Session Entry Model

`SessionEntry` remains flat (`role`, `content`, `timestamp`, `system_state`).

`nested_dialogues` becomes legacy-read-only:

1. Keep parser tolerance for old logs.
2. Stop writing this field for all new records.

## Session Key Strategy

Deterministic, readable key format (without round number):

`<sla_session_id>:<session_type>`

Examples:

1. `sla_001:main_user`
2. `sla_001:main_subagent`

`session_key` is stable for the lifecycle of that session type under the same SLA session.

## Persistence Strategy

Keep same storage mechanism and directory conventions, but persist two independent session payloads (both are long-lived and updated incrementally).

Recommended filenames (derived from `session_key` safely):

1. `.../<init_time>-<sla_session_id>-main_user.json`
2. `.../<init_time>-<sla_session_id>-main_subagent.json`

If current code path is single-log-oriented, introduce a small `SessionPersistenceCoordinator` to dispatch writes to the two payload builders without changing call sites broadly.

## Write Flow

For each execution round:

1. Update and persist `main_subagent` session:
 - main agent instruction to subagent
 - subagent response summary/final message
 - judge decision summary used by main loop
2. Update and persist `main_user` session:
 - user input
 - main agent user-visible response
3. Ensure subagent `session_key` exists in `main_user.metadata.linked_session_keys` with deduplication.

## Read/Compatibility Behavior

Backward compatibility rules:

1. Old payloads without `session_key` or `session_type` are still readable.
2. Missing metadata is inferred with defaults when possible and normalized on next write.
3. Presence of `nested_dialogues` in old data does not fail parsing.

## Error Handling

1. Write order is fixed: `main_subagent` first, then `main_user`.
2. If subagent session write fails, keep round execution result but emit warning and skip user-side link update for that flush attempt.
3. If user session write fails, fail flush path as today to avoid hiding user-facing transcript loss.
4. Link insertion must be idempotent and safe on repeated flush or retry.

## Testing Strategy

## Unit Tests

Update and extend:

1. `tests/test_session_manager.py`
 - verifies split payload generation
 - verifies `linked_session_keys` is populated and deduplicated
 - verifies repeated flush/retry does not duplicate `linked_session_keys`
 - verifies no newly written entry contains `nested_dialogues`
2. `tests/test_service_session.py`
 - verifies compatibility load for old session payloads
 - verifies inferred metadata defaults behavior

## Integration Tests

Add one loop-level integration test (or extend existing loop test):

1. run one full round
2. assert both `main_user` and `main_subagent` persisted
3. assert `main_user` references `main_subagent` by `session_key`

## Acceptance Criteria

1. `main_user` and `main_subagent` are persisted separately.
2. `main_user.metadata.linked_session_keys` references correct subagent sessions.
3. New writes do not include `nested_dialogues`.
4. Token usage aggregation remains correct in subagent session context.
5. Existing and new tests pass.

## Rollout Notes

1. Keep legacy-reading code for at least one release cycle.
2. Add structured debug logs for generated `session_key` and reference linking to ease validation.
3. If downstream tooling consumes old structure, provide a temporary adapter in reader layer rather than preserving nested writes.
