# Flow Step Retry Lineage and Interactive Harness-Session Resume — Design Spec

- **Issue:** [ynsr/workagent#364](https://github.com/ynsr/workagent/issues/364)
- **Suite:** Multi-Worktree Pipeline Orchestration & Self-Healing — **Wave 1 (Foundation)**
- **Unblocks:** `#365` (`workagent pipeline` engine), `#366` (orchestrator URI & nudges), `#370` (Pipeline Web UI), `#367` (auto-filing bugs)
- **Status:** Draft — Ready for PR Review (Plan Mode)
- **Date:** 2026-12-25

---

## 1. Problem & Goal

When a `workagent flow` step fails or pauses today:
- `runs` has no retry lineage (`retry_of_run_id`, `attempt_number`) and no structured `failure_phase` to distinguish hook/deterministic failures from AI harness failures.
- `store_flows.enrich_flows_with_runs()` exposes only `MAX(id)` per step (`step_run_ids`), hiding prior attempts from both `flow show --json` and the Web UI.
- `cli_flow_run.py` truncates `step_results` on `--resume` without linking the new attempt to the failed run, and flow-level `pre_execution` / `post_execution` hooks create no `runs` rows at all.
- `cli_action.py` swallows `pre_execution` failures by returning `None` and terminates `post_execution` failures via `sys.exit(1)`, preventing `cli_flow_run.py` from attributing the exact failure phase.

**Goal:** Introduce a deterministic two-mode step recovery model for `workagent flow` backed by SQLite run lineage:
1. **In-place interactive harness-session resume (`harness_resume`)** for harness failures (`start`, `review`, `fix_comments`, harness-backed `sync`, `action`, `prodtest_plan`, `fix_ci`, `prodtest_run`) that have a resumable session — attaching to the existing session without minting a new retry branch, then auto-advancing on clean completion.
2. **GitLab CI-style linked retried step runs (`new_retry_run`)** for non-harness steps (`cleanup`, `release`, `rollback`, deterministic `sync`), `pre_execution` / `post_execution` hook failures, missing/corrupted sessions, or explicit `--fresh-retry` — inserting a new `runs` row linked via `retry_of_run_id` and incremented `attempt_number`.

---

## 2. Design Decisions & Grilling Summary

All four deferred design questions from issue `#364` were evaluated against the current codebase. Option A is adopted across Q1–Q4.

> [!NOTE]
> **Review Checkpoints:** Because this PR was produced in Plan Mode (`Plan mode: true`), a human reviewer can override any of Q1–Q4 directly on this PR before Wave 2 implementation begins.

### Q1 — Harness Resume vs. Explicit `--fresh-retry` Escape Hatch
- **Option A (Adopted):** Default `flow run --resume <id>` (and the primary Web UI recovery button) to **in-place session resume** on the existing failed/paused `runs` row when `failure_phase == "harness"` and a resumable session exists (`session_file`, `acp_session_id`, or `conversation_id`). Add an explicit `--fresh-retry` CLI flag (and secondary Web UI "Fresh Retry" button) to force a new linked `retry_of_run_id` attempt when the session itself is corrupted.
- **Option B (Rejected):** Always open the OS terminal and require a second manual `flow run --resume`. Adds manual friction and blocks orchestrator auto-resume in `#366`.
- **Option C (Rejected):** Always mint a new `continued_from_run_id` run row even for interactive harness chat resume. Fragments the step's audit history when the user is simply continuing the same session.

### Q2 — Completion Detection & Auto-Advance After Interactive Harness Fix
- **Option A (Adopted):** Verdict/exit-driven auto-advance with explicit fallback. When the resumed interactive session finishes with exit `0` or a passing verdict (`JOB_DONE` / `INTENTIONALLY_UNCOMMITTED_CHANGES`), `workagent` marks the step `ok`, emits a flow update event (consumed by CDC / `#365` / `#366`), and immediately continues the flow from `step_index + 1`. Provide `workagent flow run --resume <id> --continue` (and Web UI "Mark Resolved & Continue") as an explicit fallback when the user fixed the issue externally or exited without a verdict.
- **Option B (Rejected):** Never auto-advance; always require manual `--from-step N+1`. Breaks unattended resumption in `#365` and `#366`.
- **Option C (Rejected):** Re-run the LLM validation judge after every interactive chat turn. Adds cost, latency, and false failures for quick manual fixes.

### Q3 — Lineage Data Model (`runs` Extension vs. New `flow_steps` Table)
- **Option A (Adopted):** Extend `runs` (there is **no** `flow_steps` table in `state.db` today) with three columns and one composite index:
  - `retry_of_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL`
  - `attempt_number INTEGER NOT NULL DEFAULT 1`
  - `failure_phase TEXT NOT NULL DEFAULT ''`
  - `CREATE INDEX IF NOT EXISTS idx_runs_flow_step_attempt ON runs(flow_id, step_index, attempt_number)`
  Keep `flows.effective_steps` and `flows.step_results` aligned 1:1 and backward-compatible with `flow run --resume --from-step N`. Enrich `flow show --json` and `GET /api/flows` with `step_attempts`, `hook_attempts`, and `recovery`, while preserving `step_run_ids` pointing to the latest attempt per step.
- **Option B (Rejected):** Introduce a normalized `flow_steps` table and migrate JSON out of `flows`. Unnecessary churn across `store_flows.py`, `cli_flow_run.py`, `webapp.py`, and frontend tests for `#364`'s scope.

### Q4 — Explicit `failure_phase` Attribution for Hybrid Steps & Hooks
- **Option A (Adopted):** Track explicit `failure_phase` using the closed enum `("", "pre_execution", "harness", "post_execution", "deterministic")` on every `runs` row. Create real `runs` rows for flow-level `pre_execution` (`step_index = -1`, `session_type = "flow_pre_execution"`) and `post_execution` (`step_index = len(steps)`, `session_type = "flow_post_execution"`). Update `cli_action.py` so action-level hook failures raise `HarnessError` with `failure_phase` set instead of returning `None` or calling `sys.exit(1)`. Hybrid steps (`sync`, `cleanup`, `action`) attribute `failure_phase = "harness"` **only** when a harness session actually started and has a resumable handle; otherwise `"deterministic"`.
- **Option B (Rejected):** Classify solely by `step.kind`. Misclassifies `action` pre/post hook failures and deterministic `sync` failures (dirty worktree, rebase conflicts without harness).

---

## 3. Non-Goals

- Multi-wave pipeline orchestration (`workagent pipeline`) — deferred to `#365`.
- Generalized orchestrator URI, watchdog timeouts, and nudge notifications — deferred to `#366`.
- Pipeline Web UI control plane — deferred to `#370`.
- Auto-filing GitHub issues for tool bugs — deferred to `#367`.
- Removing or renaming `flows.effective_steps`, `flows.step_results`, or `step_run_ids`.

---

## 4. Architecture & Component Design

```mermaid
flowchart TD
    F["Failed / Paused Flow (flow_id)"] --> R{"flow run --resume <id>"}
    R -->|"--continue"| C["Mark current step ok (manual override)<br/>Emit CDC event → Advance step_index + 1"]
    R -->|"--from-step N"| FR["Link retry_of_run_id to latest run of step N<br/>Mint attempt_number + 1 → Run from N"]
    R -->|"default / --fresh-retry"| CL["flow_recovery.classify_recovery(latest_run, fresh_retry)"]
    CL -->|"failure_phase == 'harness'<br/>AND resumable session<br/>AND not fresh_retry"| HR["harness_resume:<br/>Release SequentialStepLock<br/>Reopen same runs row (state='running')<br/>Resume session_file / acp_session_id / conversation_id"]
    CL -->|"pre/post hook, deterministic,<br/>missing session, or --fresh-retry"| NR["new_retry_run:<br/>Insert new runs row<br/>retry_of_run_id = prev.id<br/>attempt_number = prev + 1"]
    HR -->|"exit 0 / passing verdict"| AA["Mark step ok → Re-acquire lock if sequential<br/>Auto-advance to step_index + 1"]
    HR -->|"exit 1 / 2"| PA["Keep step paused/failed<br/>Preserve session handle"]
    NR -->|"exit 0"| AA
    NR -->|"exit 1 / 2"| PA
```

### 4.1 SQLite Schema & Helpers (`src/workagent/store_sqlite.py`)

- Add constant:
  ```python
  FAILURE_PHASES = ("", "pre_execution", "harness", "post_execution", "deterministic")
  ```
- Extend `SESSION_TYPES`: add `"flow_pre_execution"` and `"flow_post_execution"`.
- Update `SCHEMA` for `runs` with:
  - `retry_of_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL`
  - `attempt_number INTEGER NOT NULL DEFAULT 1`
  - `failure_phase TEXT NOT NULL DEFAULT ''`
- Add idempotent migration `_migrate_runs_retry_lineage(conn)` invoked from `init_db()` right after `_migrate_runs_parent(conn)`:
  - Checks `PRAGMA table_info(runs)` and runs `ALTER TABLE runs ADD COLUMN ...` for any missing column.
  - Runs `CREATE INDEX IF NOT EXISTS idx_runs_flow_step_attempt ON runs(flow_id, step_index, attempt_number)`.
- Update `insert_run(...)` to accept optional `retry_of_run_id: int | None = None`, `attempt_number: int = 1`, `failure_phase: str = ""` (validating `failure_phase in FAILURE_PHASES` and `attempt_number >= 1`).
- Update `finish_run(...)` to accept optional `failure_phase: str | None = None`.
- Add helper functions:
  - `set_run_failure_phase(path: Path, run_id: int, failure_phase: str) -> None`
  - `reopen_run_for_resume(path: Path, run_id: int) -> None` — sets `state = 'running'`, `finished_at = ''`, `exit_code = NULL`, `failure_phase = ''` on the existing run row for in-place `harness_resume`.
  - `flow_step_attempts(path: Path, flow_id: int) -> dict[int, list[dict]]` — returns all `runs` rows for `flow_id` with `step_index IS NOT NULL`, grouped by `step_index`, ordered by `(attempt_number ASC, id ASC)`. Each entry includes `id`, `run_id` (`f"db-{id}"`), `step_index`, `attempt_number`, `retry_of_run_id`, `failure_phase`, `state`, `exit_code`, `session_type`, `created_at`, `finished_at`, `duration_ms`, `file_path`, `resumable`.

### 4.2 Recovery Classifier (`src/workagent/flow_recovery.py`, new module, ≤250 lines)

Single pure-logic boundary that decides recovery mode without mutating DB state:

- `RecoveryMode = Literal["harness_resume", "new_retry_run"]`
- `@dataclass(frozen=True) class RecoveryPlan`:
  - `mode: RecoveryMode`
  - `reason: str` (e.g. `"harness_session_resumable"`, `"fresh_retry_requested"`, `"hook_failure:pre_execution"`, `"deterministic_failure"`, `"no_resumable_session"`, `"no_prior_run"`)
  - `target_run_id: int | None` (the `runs.id` to reopen in `harness_resume`, or the `retry_of_run_id` to link from in `new_retry_run`)
  - `next_attempt_number: int` (unchanged for `harness_resume`; `prev.attempt_number + 1` for `new_retry_run`)
  - `session_file: str`
  - `acp_session_id: str`
  - `conversation_id: str`
- `resolve_resumable_session(run_row: dict) -> tuple[str, str, str]`:
  - Resolves `session_file` via `store_sqlite.resolve_transcript_path` (must exist and have `st_size > 0`), plus `metadata.acp_session_id` and `metadata.conversation_id`.
- `classify_recovery(run_row: dict | None, *, fresh_retry: bool = False) -> RecoveryPlan`:
  1. If `run_row is None`: `new_retry_run`, `reason="no_prior_run"`, `next_attempt_number=1`.
  2. If `fresh_retry`: `new_retry_run`, `reason="fresh_retry_requested"`, `target_run_id=row_id`, `next_attempt_number=prev_attempt + 1`.
  3. If `failure_phase in ("pre_execution", "post_execution")`: `new_retry_run`, `reason=f"hook_failure:{failure_phase}"`.
  4. If `failure_phase == "deterministic"`: `new_retry_run`, `reason="deterministic_failure"`.
  5. If `failure_phase == "harness"` (or legacy `failure_phase == ""` and `session_type` in `HARNESS_SESSION_TYPES`): check `resolve_resumable_session(run_row)`. If any resumable handle exists → `harness_resume` (`target_run_id=row_id`, `next_attempt_number=prev_attempt`); else `new_retry_run`, `reason="no_resumable_session"`.
  6. Otherwise: `new_retry_run`, `reason="deterministic_failure"`.

### 4.3 Failure-Phase Attribution & Flow-Level Hook Run Rows

- **`src/workagent/errors.py`**: Optional `failure_phase: str = ""` attribute on `HarnessError` (default `""` for full backward compatibility).
- **`src/workagent/cli_action.py`**:
  - On `pre_execution` failure (`HarnessError`), record the attempt with `failure_phase="pre_execution"` and raise `HarnessError(f"pre-execution failed: {e}", exit_code=1, failure_phase="pre_execution")` instead of returning `None`.
  - On `post_execution` failure (`HarnessError`), raise `HarnessError(f"post-execution failed: {e}", exit_code=1, failure_phase="post_execution")` instead of calling `sys.exit(1)`.
- **`src/workagent/cli_flow_run.py`**:
  - Create real `runs` rows for flow-level hooks:
    - `pre_execution`: `step_index = -1`, `session_type = "flow_pre_execution"`, `failure_phase = "pre_execution"` on failure.
    - `post_execution`: `step_index = len(merged_steps)`, `session_type = "flow_post_execution"`, `failure_phase = "post_execution"` on failure.
  - On step failure (`HarnessError` or non-zero exit), determine `failure_phase`:
    1. If `e.failure_phase` is set (`"pre_execution"` / `"post_execution"` / `"harness"` / `"deterministic"`), use it verbatim.
    2. Else if `kind in sf.HARNESS_STEP_KINDS` and `flow_recovery.has_started_harness_session(child_rid)`, use `"harness"`.
    3. Else use `"deterministic"`.
  - Persist `failure_phase` on the step's `runs` row and include `"failure_phase"` and `"attempt_number"` in the `step_results` entry.

### 4.4 Two-Mode Flow Resume Engine (`src/workagent/cli_flow_run.py`, `src/workagent/store_flows.py`)

- New CLI flags on `workagent flow run`:
  - `--fresh-retry` (bool, default `False`): force a new linked `retry_of_run_id` attempt even when a resumable harness session exists.
  - `--continue` (bool, default `False`): mark the current failed/paused step as `ok` (manual resolution fallback) and continue execution from `step_index + 1`.
  - Validation: reject `--continue` combined with `--fresh-retry` or `--from-step` (exit 2).
- Flow-level hook resume:
  - If the latest failed run is `pre_execution` (`step_index == -1`), re-run `pre_execution` as a new linked attempt (`retry_of_run_id`, `attempt_number + 1`) before step 0.
  - If the latest failed run is `post_execution` (`step_index == len(merged_steps)`), keep all completed steps `0..len-1` untouched and re-run only `post_execution` as a new linked attempt.
- Step-level resume:
  - **In-place `harness_resume`:** Release `SequentialStepLock` while waiting/running interactively so sibling flows on the same repo are not blocked. Call `store_sqlite.reopen_run_for_resume(db, plan.target_run_id)`. Pass `session_file` (and `resume_session_id` / `conversation_id` when applicable) into the step runner. On clean exit `0` or passing verdict (`JOB_DONE` / `INTENTIONALLY_UNCOMMITTED_CHANGES`), mark step `ok`, re-acquire `SequentialStepLock` if the next step is sequential, and auto-advance to `idx + 1`.
  - **Linked `new_retry_run`:** Insert a new `runs` row via `_begin_step_run(..., retry_of_run_id=plan.target_run_id, attempt_number=plan.next_attempt_number)`. Prior failed attempts stay immutable in `runs` for GitLab-style audit history.
- `--from-step N`:
  - Backward-compatible: preserves steps `< N`, clears `>= N`. When step `N` already has a prior run row in `runs`, links the new run via `retry_of_run_id = prev_latest.id` and `attempt_number = prev_latest.attempt_number + 1`.
- **`src/workagent/store_flows.py` (`enrich_flows_with_runs`)**:
  - Preserves `step_run_ids`, `latest_run_id`, `latest_run_at`.
  - Adds:
    - `step_attempts: dict[str, list[dict]]` (keyed by stringified `step_index`, excluding hook sentinels `-1` and `len(effective_steps)`).
    - `hook_attempts: {"pre_execution": list[dict], "post_execution": list[dict]}`.
    - `recovery: {"mode": "harness_resume" | "new_retry_run", "reason": str, "target_run_id": str | None, "step_index": int | None, "failure_phase": str, "attempt_number": int} | None` for `failed` / `paused` flows.
- **`flow show --json`**: Include `step_attempts`, `hook_attempts`, and `recovery` (parsed JSON arrays/objects alongside existing fields).

### 4.5 Web API & Frontend Parity

- **`src/workagent/web_args.py`**: Add `"--fresh-retry"` and `"--continue"` to `BOOL_FLAGS["flow run"]`. Reject `--continue` combined with `--fresh-retry` or `--from-step` in `_validate_args`.
- **`src/workagent/webapp.py` & `src/workagent/web_runs_routes.py`**:
  - `GET /api/flows` already calls `enrich_flows_with_runs`, so it automatically exposes `step_attempts`, `hook_attempts`, and `recovery`.
  - Include `retry_of_run_id`, `attempt_number`, and `failure_phase` in run summaries and detail responses (`GET /api/runs`, `GET /api/runs/{run_id}`).
- **`src/workagent/cli_help_subcommands.py`**: Update `flow run` and `flow show` `HelpMeta` entries for `--fresh-retry`, `--continue`, `step_attempts`, and `recovery`.
- **`web/API_CONTRACT.md` & `web/FEATURE_INVENTORY.md`**: Document the new flags and response fields.
- **`web/src/lib/api.ts`**: Add `StepAttempt`, `FlowRecovery`, `FlowHookAttempts`; extend `FlowRow`, `RunSummary`, and `RunDetail`.
- **`web/src/components/FlowStepper.tsx`**:
  - Show an attempt count badge (e.g. `×2`) on steps with `step_attempts[i].length > 1`.
  - Keep primary click target linking to the latest attempt; show a compact popover/inline attempt list (GitLab CI job-history style) for failed/retried attempts.
  - Render mode-aware action buttons for `failed` / `paused` flows:
    - When `recovery.mode === "harness_resume"`: primary **"Resume session"** (`flow run --resume <id>`), secondary **"Fresh retry"** (`--fresh-retry`), tertiary **"Mark resolved & continue"** (`--continue`).
    - When `recovery.mode === "new_retry_run"`: primary **"Retry step"** (`flow run --resume <id>`).
- **`web/src/pages/Flows.tsx`**: Display per-step attempt history (with `failure_phase` badge and links to `/runs/db-<id>`) in the flow detail dialog and wire the Resume / Fresh Retry / Continue handlers.
- **`web/src/pages/RunDetail.tsx`**: Display a retry lineage banner when `retry_of_run_id` is set or `attempt_number > 1` (linking to the prior attempt) plus a `failure_phase` badge when non-empty.

---

## 5. Error Handling & Edge Cases

1. **Missing or empty transcript on `failure_phase == "harness"`:** `classify_recovery` checks file existence and `st_size > 0` (via `store_sqlite.resolve_transcript_path`). If the file is missing/empty and no ACP/conversation ID exists, it transparently downgrades to `new_retry_run` with `reason="no_resumable_session"`.
2. **`SequentialStepLock` during interactive wait:** Released before entering `harness_resume` and re-acquired before auto-advancing into any subsequent `sequential` step, preventing repo-wide deadlocks while a human chats with the harness.
3. **Soft-deleted worktrees on post-cleanup `release` retry:** Flow lookup on resume always passes `include_deleted_worktrees=True` so retrying a failed `release` step after `cleanup` soft-delete still resolves `repo_snapshot` and `worktree_ref`.
4. **Rollback-after-failure interaction:** If `release` or `prodtest_run` failed and an automatic `on_failure` `rollback` ran after it, `recovery` targets the failed `release`/`prodtest_run` step (`step_index` of the primary failure, not the rollback step).
5. **Mutual exclusivity of flags:** `--continue` + `--fresh-retry` or `--continue` + `--from-step` fails immediately with exit `2` in both CLI and `web_args._validate_args`.
6. **Backward compatibility with existing DB rows:** Migrated rows default to `retry_of_run_id = NULL`, `attempt_number = 1`, `failure_phase = ''`. Legacy failed harness runs (where `failure_phase == ''` and `session_type` is a harness type) still qualify for `harness_resume` if they have a resumable session.

---

## 6. Testing & Verification Strategy

- **Backend unit & integration tests:**
  - `tests/test_store_sqlite.py`: idempotent migration, `FAILURE_PHASES` validation, `reopen_run_for_resume`, `flow_step_attempts` ordering and grouping.
  - `tests/test_flow_recovery.py`: full decision matrix of `classify_recovery` and `resolve_resumable_session` (including missing/empty transcript downgrade and `--fresh-retry`).
  - `tests/test_cli_flow_recovery.py`: end-to-end flow tests covering hook attribution (`action` pre/post raising `HarnessError`, flow-level pre/post creating `runs` rows), in-place `harness_resume` auto-advance, `new_retry_run` linked attempts, `--fresh-retry`, `--continue`, `--from-step` lineage linking, lock release/re-acquire, and post-cleanup `release` retry.
  - `tests/test_cli_help.py` and `tests/test_webapp_data.py::test_specs_mirror_cli_flags`: CLI help and Web API parity gates.
- **Frontend tests:**
  - `web/src/components/FlowStepper.test.tsx`: attempt badge `×N`, attempt history links, mode-aware recovery buttons.
  - `web/src/pages/RunDetail.test.tsx`: retry lineage banner and `failure_phase` badge.
- **Full gates before merging Wave 2:** `uv run pytest -q`, `cd web && npm test && npm run lint && npm run build`.
