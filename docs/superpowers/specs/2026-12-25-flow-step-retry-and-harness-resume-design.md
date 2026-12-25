# Flow Step Retry Lineage and Interactive Harness-Session Resume Design

> Issue: [#364](https://github.com/ynsr/workagent/issues/364)
> Date: 2026-12-25
> Status: Approved Design (Spec Review)

## 1. Intent, Goals & Context

Issue `#364` is the foundation of the multi-worktree pipeline orchestration suite (unblocking `#365` pipeline engine, `#366` orchestrator URI/watchdog, and `#370` Pipelines Web UI).

Today, when a `workagent flow` step fails or pauses:
- There is no structured lineage linking failed attempts to retried attempts.
- There is no distinction between resuming an existing AI harness session in place vs. creating a new linked step run for deterministic or hook failures.
- Flow-level `pre_execution` and `post_execution` hooks do not create `runs` rows, so hook failures lack attempt history and standalone retry semantics.

This design introduces a **two-mode step recovery model**:
1. **Interactive harness-session resume (default for harness failures):** When a harness-centric step fails during its harness phase and has a resumable session (`session_file`, `conversation_id`, or ACP session), `flow run --resume <id>` continues that existing session in place (linked via `continued_from_run_id`, keeping the same `attempt_number`). Exiting `0` auto-advances the flow; exiting `2` (`WAITING_USER_RESPONSE`) keeps the flow `paused` for another interactive turn; exiting `1` keeps it `failed`.
2. **GitLab-style linked retried step run (deterministic/hook failures, missing session, or `--fresh-retry`):** Retrying creates a new child `runs` row linked to the previous attempt via `retry_of_run_id` and incremented `attempt_number`, preserving complete audit history while advancing the flow along the new retry branch.

## 2. Data Model & SQLite Migration (`src/workagent/store_sqlite.py`)

### 2.1 New `runs` Columns

Add three columns to the `runs` table (in `CREATE TABLE IF NOT EXISTS runs` DDL for fresh DBs and via an idempotent `_migrate_runs_retry_lineage(conn)` invoked from `init_db`):

- `retry_of_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL` — previous attempt's `runs.id` when this row is a GitLab-style fresh retry.
- `attempt_number INTEGER NOT NULL DEFAULT 1` — 1-based attempt number for this step (or flow-level hook).
- `failure_phase TEXT NOT NULL DEFAULT ''` — phase where failure occurred (`""`, `"pre_execution"`, `"harness"`, `"post_execution"`, or `"deterministic"`).

Add an index for reverse lineage lookups:

```sql
CREATE INDEX IF NOT EXISTS idx_runs_retry_of ON runs(retry_of_run_id)
  WHERE retry_of_run_id IS NOT NULL;
```

No new `flow_steps` table is introduced. Per-step attempt history is projected directly from `runs` while preserving `flows.effective_steps`, `flows.step_results` (1:1 with `effective_steps`), and `step_run_ids` (latest run per step) for full backward compatibility.

### 2.2 Lineage Distinction

| Operation | `retry_of_run_id` | `continued_from_run_id` | `attempt_number` | `flow_id` / `step_index` |
|---|---|---|---|---|
| Initial step run | `NULL` | `NULL` | `1` | same |
| Interactive harness resume turn | `NULL` | `<failed_run_id>` | **same** as failed run | same |
| GitLab-style fresh retry (`--fresh-retry`, deterministic/hook failure, missing session, or `--from-step` re-run) | `<prev_latest_run_id>` | `NULL` | `prev.attempt_number + 1` | same |

### 2.3 Flow-Level Hook Runs

Flow-level `pre_execution` and `post_execution` hooks create child `runs` rows with:
- `flow_id = <flow_id>`
- `parent_run_id = <flow_parent_run_id>`
- `step_index = NULL` (keeps `step_index` strictly `0..N-1`)
- `session_type = "flow_pre_execution"` or `"flow_post_execution"`
- `metadata.step = "pre_execution"` or `"post_execution"`
- `failure_phase = "pre_execution"` or `"post_execution"` on failure

### 2.4 Store Helper Updates

- `insert_run(...)`: accept optional `retry_of_run_id: int | None = None`, `attempt_number: int = 1`, `failure_phase: str = ""`.
- `finish_run(path, run_id, state, *, exit_code=..., failure_phase: str | None = None)`: persist `failure_phase` when provided.
- `set_run_failure_phase(path, run_id, failure_phase: str) -> None`: backfill `failure_phase` on an already-failed row when not yet set (since `_run_harness()` already finalizes its run row before raising `HarnessError`).
- `_run_dict(...)` / `get_run(...)` / `list_runs(...)` / `runs_by_parent(...)`: include `retry_of_run_id`, `attempt_number`, `failure_phase` (and add all three columns to `_schema_current()` so `init_db` never skips the migration).
- `latest_step_run(path, flow_id, *, step_index: int | None = None, session_type: str | None = None) -> dict | None`: returns the latest `runs` row matching `(flow_id, step_index)` for regular steps, or `(flow_id, session_type)` with `step_index IS NULL` for flow-level hooks.
- `retried_by_map(path, run_ids: list[int]) -> dict[int, int]`: maps `retry_of_run_id -> latest child runs.id` for computing `retried_by_run_id` in run API responses without N+1 queries.

## 3. Failure Phase Attribution

Define the closed set of values in `src/workagent/errors.py`:

```python
FAILURE_PHASES = ("", "pre_execution", "harness", "post_execution", "deterministic")
```

Add an optional keyword argument `failure_phase: str = ""` to `HarnessError.__init__` (default `""` for backward compatibility).

Attribution rules by step kind:

| Step / Hook | `failure_phase` on Failure |
|---|---|
| Flow-level `pre_execution` hook | `"pre_execution"` |
| Flow-level `post_execution` hook | `"post_execution"` |
| Custom `action` step | `"pre_execution"` if failure occurred in action's pre-hook; `"harness"` if failure occurred in the AI harness invocation; `"post_execution"` if failure occurred in action's post-hook (`cli_action.py` raises `HarnessError(..., failure_phase=...)`). |
| Hybrid steps (`sync`, `cleanup`) | `"harness"` when failure occurs inside conflict-resolution, `auto_sync`, or `auto_fix_tests` harness execution; otherwise `"deterministic"` (`cli_sync.py` / `cli_cleanup.py`). |
| Pure harness steps (`start`, `review`, `fix_comments`, `prodtest_plan`, `fix_ci`, `prodtest_run`) | `"harness"` when a harness session was launched for the step run; otherwise `"deterministic"` (e.g., invalid ref, repo guard, missing link, or pre-launch failure). |
| Deterministic steps (`release`, `rollback`) | `"deterministic"`. |

If an exception carries an explicit `failure_phase` in `FAILURE_PHASES` (non-empty), `cli_flow_run.py` preserves it. Otherwise it falls back to the step kind rule above (checking whether the child run row has a recorded session/transcript or launched harness metadata).

## 4. Two-Mode Recovery Engine (`src/workagent/cli_flow_run.py`, `src/workagent/cli_flow_steps.py`)

### 4.1 Resumable Session Check

Add `_has_resumable_session(run_row: dict | None) -> bool`:
- Returns `True` when `run_row` is non-empty and at least one of the following holds:
  - `file_path` resolves to an existing, non-empty transcript file.
  - `metadata.conversation_id` is non-empty (Antigravity `agy` resume).
  - `metadata.chat_url` is non-empty (Gemini Web `gmd` resume).
  - `metadata.acp_session_id` is non-empty (ACP `session/load`).

### 4.2 Recovery Mode Decision

For a failed or paused step run `prev_run` (without `--fresh-retry`):
- If `status == "failed"` and `prev_run["failure_phase"] == "harness"` and `_has_resumable_session(prev_run)` and `not fresh_retry`:
  → **`resume_session`** (interactive harness-session resume).
- If `status == "paused"` and `prev_run["failure_phase"] in ("", "harness")` and `_has_resumable_session(prev_run)` and `not fresh_retry`:
  → **`resume_session`** (interactive harness-session resume; paused `WAITING_USER_RESPONSE` runs have `failure_phase == ""`).
- Otherwise:
  → **`retry_step`** (GitLab-style fresh retried step run).

### 4.3 Interactive Harness-Session Resume Execution

When `flow run --resume <id>` resolves to `resume_session` for step `idx` (with `prev_run`):
1. Build the prompt: use `--prompt` if supplied; otherwise build a concise default diagnostic prompt referencing the failed step kind, flow id, and the previous run's error summary/tail.
2. Execute the continuation turn via `cli_flow_steps._call(cli_adhoc.adhoc.__wrapped__, [key], ...)` (`continue_run=int(prev_run["id"])`, `follow_up=True`, `prompt=prompt`, inheriting the step's `harness`/`model`/`effort`/`run_mode`/`acp` config) adopting a pre-created continuation row (`_begin_step_run` + `_ADOPT_RUN_ID`) with:
   - `flow_id = fid`
   - `parent_run_id = _flow_parent_rid`
   - `step_index = idx`
   - `continued_from_run_id = int(prev_run["id"])`
   - `retry_of_run_id = None`
   - `attempt_number = int(prev_run.get("attempt_number") or 1)`
   Also propagate `metadata.conversation_id` inside `cli_adhoc.py` when continuing an `agy` run so `agy` session resume reuses the conversation ID.
3. Handle the continuation turn's exit code:
   - **Exit `0`:** If `kind == "action"` and the custom action defines a non-empty `post_execution` script, run that `post_execution` hook in the worktree (if it fails, record `failure_phase="post_execution"`, mark the flow `failed` at `idx`, and exit `1` so the next `--resume` creates a fresh retried step run). Otherwise record step `ok`, increment `current_step` to `idx + 1`, and **auto-advance** the flow loop to remaining steps.
   - **Exit `2` (`WAITING_USER_RESPONSE`):** Mark the flow `paused` at `idx` and exit `2` so the user or orchestrator can send another interactive turn.
   - **Exit `1` (or other non-zero):** Record `failure_phase="harness"` on the continuation run row, keep the flow `failed` at `idx`, and exit with that code.

Note: If a user manually opens an external OS terminal via `POST /api/runs/{id}/resume` outside the flow runner, the flow state is untouched; once resolved externally they advance via `workagent flow run --resume <id> --from-step <next>`.

### 4.4 Post-Execution-Only Retry

When `flow run --resume <id>` is called **without** `--from-step` (detected *before* `start_idx` / `step_results` truncation so all `N` completed step results stay preserved):
- If all steps `0..N-1` already succeeded (`ok`/`done`/`skipped`) and the flow failed in flow-level `post_execution`:
  - Skip the `0..N-1` step loop entirely.
  - Look up the latest `flow_post_execution` run via `latest_step_run(db, fid, session_type="flow_post_execution")`.
  - Create a new `flow_post_execution` child run with `retry_of_run_id = prev.id` and `attempt_number = prev.attempt_number + 1`.
  - Re-run `tpl["post_execution"]`. On exit `0`, mark the flow `done`. On failure, record `failure_phase="post_execution"` and mark the flow `failed`.

### 4.5 Backward Compatibility of `--from-step N`

`flow run --resume <id> --from-step N` preserves existing semantics:
- Step results strictly before `N` are preserved; any prior `failed`/`paused` entry at `< N` is marked `skipped`.
- When executing any step `i >= N`, look up `prev = latest_step_run(db, fid, step_index=i)`. If `prev` exists, automatically set `retry_of_run_id = int(prev["id"])` and `attempt_number = int(prev.get("attempt_number") or 1) + 1` on the new step run row.

## 5. CLI, REST API & Read Projections

### 5.1 CLI Flags (`workagent flow run`)

Add two options to `flow_run` in `src/workagent/cli_flow_run.py`:
- `--prompt TEXT` — optional follow-up prompt sent into the resumed harness session. Requires `--resume`; rejected with `--fresh-retry` (exit `2`).
- `--fresh-retry` — boolean flag forcing a new GitLab-style retried step run (`retry_of_run_id`, `attempt_number + 1`) instead of resuming the existing harness session. Requires `--resume` (exit `2`).

Update:
- `src/workagent/web_args.py` (`SPECS` / `BOOL_FLAGS` / `VAL_FLAGS` / `_validate_args`) to mirror both flags (enforced by `tests/test_webapp_data.py::test_specs_mirror_cli_flags`).
- `src/workagent/cli_help_catalog.py` and `src/workagent/cli_help_subcommands*.py` (enforced by `tests/test_cli_help.py`).
- `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`.

### 5.2 Flow Projections (`store_flows.py::enrich_flows_with_runs`)

Keep existing fields unchanged (`step_run_ids`, `latest_run_id`, `latest_run_at`, `step_results`). Add:

- `step_attempts: dict[str, list[dict]]` — keyed by `"0"`, `"1"`, …, and `"pre_execution"` / `"post_execution"` when flow-level hook runs exist. Each element contains:
  ```json
  {
    "run_id": "db-105",
    "state": "failed",
    "exit_code": 1,
    "attempt_number": 2,
    "retry_of_run_id": "db-100",
    "continued_from_run_id": null,
    "failure_phase": "harness",
    "created_at": "2026-12-25T03:00:00+00:00",
    "finished_at": "2026-12-25T03:01:00+00:00",
    "resumable": true
  }
  ```
- `recovery: dict | None` — present when `status` is `"failed"` or `"paused"`:
  ```json
  {
    "mode": "resume_session",
    "step_index": 1,
    "phase": "harness",
    "failed_run_id": "db-105",
    "can_fresh_retry": true
  }
  ```
  - `mode` is `"resume_session"` or `"retry_step"`.
  - For flow-level hook failures, `step_index` is `null` and `phase` is `"pre_execution"` or `"post_execution"`.
  - `can_fresh_retry` is `true` when `mode == "resume_session"`.

- `flow_show` includes structured JSON `step_attempts`, `step_run_ids`, and `recovery` (loading with `include_deleted_worktrees=True` so deleted-worktree flows remain inspectable).
- Flow-level `pre_execution` wraps **both** immediate (`current == 0`) and deferred (inside `kind == "start"`) hook executions in `flow_pre_execution` child runs with `failure_phase="pre_execution"`.

### 5.3 Run Projections (`web_runs.py`, `web_runs_routes.py`)

Add to `GET /api/runs` and `GET /api/runs/{run_id}` payloads (both live and persisted `db-<id>` rows):
- `retry_of_run_id: string | null` (formatted `"db-<id>"` or `null`)
- `attempt_number: number` (default `1`)
- `failure_phase: string` (`""` | `"pre_execution"` | `"harness"` | `"post_execution"` | `"deterministic"`)
- `retried_by_run_id: string | null` (formatted `"db-<id>"` or `null`, resolved via `retried_by_map`)

## 6. Web UI (`web/src/`)

No business logic lives in the frontend; all recovery mode decisions come from `flow.recovery` returned by the API.

### 6.1 `web/src/lib/api.ts`

Extend `FlowRow` with `step_attempts?: Record<string, FlowStepAttempt[]>` and `recovery?: FlowRecovery | null`. Extend `Run` / `RunDetail` with `retry_of_run_id?: string | null`, `attempt_number?: number`, `failure_phase?: string`, and `retried_by_run_id?: string | null`.

### 6.2 `web/src/components/FlowStepper.tsx`

- When a step has more than one distinct attempt (`attempt_number > 1` or multiple retry rows in `step_attempts[String(i)]`), render a compact attempt badge (`×2`, `×3`, …) next to the step status glyph with an accessible title (e.g., `"2 attempts"`).

### 6.3 `web/src/pages/Flows.tsx`

In the Flow detail dialog:
- Display per-step attempt history (ordered by attempt number / created time) with clickable links to `/runs/<run_id>`, status badge, `failure_phase` tag (when non-empty), and `retry of db-<id>` / `continued from db-<id>` annotation.
- Display flow-level `pre_execution` and `post_execution` hook attempts when present in `step_attempts`.
- Show recovery controls for **`failed`** flows as well as `paused` flows:
  - When `detail.recovery?.mode === "resume_session"`: primary **"Resume session"** button with an optional inline prompt input (dispatches `flow run --resume <id> [--prompt ...]`) and secondary **"Fresh retry"** button (dispatches `flow run --resume <id> --fresh-retry`).
  - When `detail.recovery?.mode === "retry_step"` (or no recovery object): primary **"Retry step"** button (dispatches `flow run --resume <id>`).

### 6.4 `web/src/pages/RunDetail.tsx`

In the run details / header area:
- If `run.retry_of_run_id` is set, display a clickable lineage link: `Attempt #<attempt_number> · retry of <retry_of_run_id>`.
- If `run.retried_by_run_id` is set, display a clickable lineage link: `Retried by <retried_by_run_id>`.
- If `run.failure_phase` is non-empty on a failed run, display the phase badge (`pre_execution`, `harness`, `post_execution`, `deterministic`).

## 7. Testing & Verification Plan

### 7.1 Backend (`uv run pytest -q`)

- **Schema & Store (`tests/test_store_sqlite.py`, `tests/test_store_flows.py`):**
  - Fresh DB DDL includes `retry_of_run_id`, `attempt_number`, `failure_phase` and `idx_runs_retry_of`.
  - `_migrate_runs_retry_lineage` is idempotent on pre-existing DBs.
  - `latest_step_run` and `retried_by_map` return correct step and hook rows.
  - `enrich_flows_with_runs` attaches `step_attempts` and `recovery` while preserving `step_run_ids`.
- **Attribution & Recovery Engine (`tests/test_cli_flow*.py`):**
  - `HarnessError(..., failure_phase=...)` preserves explicit phase across `action`, `sync`, and `cleanup`.
  - Flow-level `pre_execution` and `post_execution` create child `runs` rows with `step_index = NULL` and `session_type = "flow_pre_execution" | "flow_post_execution"`.
  - Interactive harness resume (exit `0`) continues via `continued_from_run_id`, keeps same `attempt_number`, and auto-advances to `idx + 1`.
  - Interactive harness resume on custom `action` with `post_execution` runs the post-hook after exit `0`; hook failure records `failure_phase = "post_execution"`.
  - Interactive harness resume returning exit `2` keeps flow `paused`; exit `1` keeps flow `failed` with `failure_phase = "harness"`.
  - `--fresh-retry` creates a linked retry row (`retry_of_run_id`, `attempt_number + 1`) even when the failed run has a resumable session.
  - Missing resumable session automatically falls back to a fresh retried step run.
  - `--prompt` requires `--resume` and is rejected with `--fresh-retry` (exit `2`).
  - `--fresh-retry` requires `--resume` (exit `2`).
  - Post-execution-only resume skips steps `0..N-1` and only retries `post_execution` with retry lineage.
  - `--resume <id> --from-step N` preserves `< N` and links re-executed `>= N` runs via `retry_of_run_id` and `attempt_number + 1`.
  - `flow show --json` includes `step_attempts` and `recovery`.
- **Parity & Help (`tests/test_webapp_data.py`, `tests/test_cli_help.py`):**
  - `test_specs_mirror_cli_flags` passes with `--prompt` and `--fresh-retry` on `flow run`.
  - `test_cli_help.py` passes with updated catalog entries.
  - `GET /api/flows` and `GET /api/runs/{id}` expose all new lineage fields.

### 7.2 Frontend (`cd web && npm test && npm run typecheck && npm run lint && npm run build`)

- `FlowStepper.test.tsx`: attempt count badge renders when attempts > 1 and is omitted for single attempts.
- `Flows` dialog tests: renders attempt history links, shows "Resume session" + optional prompt + "Fresh retry" for `resume_session` mode, and "Retry step" for `retry_step` mode.
- `RunDetail.test.tsx`: renders `retry of` and `retried by` clickable links and `failure_phase` badge when present.
