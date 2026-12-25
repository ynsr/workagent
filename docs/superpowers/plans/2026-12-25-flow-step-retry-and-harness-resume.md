# Flow Step Retry Lineage and Interactive Harness-Session Resume Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add GitLab-style linked retried step runs (`retry_of_run_id`, `attempt_number`, `failure_phase`) and in-place interactive AI harness-session resume (`continued_from_run_id`) to `workagent flow`, exposed consistently across SQLite, CLI, REST API, and Web UI.

**Architecture:** Extend `runs` in `state.db` with three nullable/defaulted columns (`retry_of_run_id`, `attempt_number`, `failure_phase`) plus `flow_pre_execution` / `flow_post_execution` session types so flow-level hooks become first-class child runs without adding a `flow_steps` table. Propagate `failure_phase` via `HarnessError(failure_phase=...)` from hooks, hybrid steps, and harness steps, then dispatch `flow run --resume <id>` cleanly between interactive harness continuation (via `cli_adhoc`, auto-advancing on exit `0`) and linked retry creation (via `retry_of_run_id` + `attempt_number + 1`). Project `step_attempts` and `recovery` from `runs` inside `enrich_flows_with_runs` so CLI (`flow show --json`), REST API (`GET /api/flows`, `GET /api/runs/{id}`), and Web UI (`FlowStepper`, `Flows`, `RunDetail`) stay thin and consistent.

**Tech Stack:** Python `>=3.10` (`uv`, Typer, SQLite WAL, FastAPI, pytest), TypeScript `~5.9.2` (React 18, Vite 7, Vitest 3, Testing Library, ESLint 9).

**Spec:** `docs/superpowers/specs/2026-12-25-flow-step-retry-and-harness-resume-design.md`

## Global Constraints

- Python `>=3.10` via `uv`; no new dependencies; no ruff/mypy configured.
- No new `flow_steps` table; preserve `flows.effective_steps`, `flows.step_results` (1:1 with `effective_steps`), and `step_run_ids` (latest run per step).
- Closed `FAILURE_PHASES = ("", "pre_execution", "harness", "post_execution", "deterministic")`; `HarnessError(..., failure_phase: str = "")` keeps default `""` for backward compatibility.
- New `runs` `session_type` values: `"flow_pre_execution"` and `"flow_post_execution"`, with `step_index = NULL` (keeping `step_index` strictly `0..N-1`).
- CLI↔Web parity enforced by `tests/test_webapp_data.py::test_specs_mirror_cli_flags` (`--prompt` and `--fresh-retry` mirrored in `src/workagent/web_args.py`).
- CLI help catalog budgets & tags enforced by `tests/test_cli_help.py`.
- Frontend calls API only; all recovery mode decisions come from `flow.recovery` returned by the API.
- Standalone `workagent action run` / `sync` / `cleanup` behavior stays backward-compatible when not inside a flow.
- Keep all test runs isolated (never touch real `~/.config/workagent/`); use `tmp_path` / `isolated_config`.

## Review Focus

1. **Missing/deleted transcript file on disk when resuming a harness failure:** `has_resumable_session(run_row)` returns `False` when `file_path` no longer exists (or is 0 bytes) and no `conversation_id` / `chat_url` / `acp_session_id` exists in metadata, so `flow run --resume` automatically falls back to a GitLab-style fresh retried step run instead of failing inside `cli_adhoc`. (Pinned in Task 3 & Task 5.)
2. **Custom `action` step fails in `post_execution` after a successful interactive harness resume:** When the resumed harness turn exits `0`, `cli_flow_run.py` runs the action's `post_execution` hook; if that hook fails, it records `failure_phase="post_execution"` and marks the flow `failed` at `idx`, so the next `--resume` creates a fresh retried step run instead of re-resuming the harness session. (Pinned in Task 5.)
3. **`--resume <id> --from-step N` re-executing an already-succeeded step:** Re-running any step `i >= N` that already has a prior run for `(flow_id, step_index=i)` automatically sets `retry_of_run_id = prev["id"]` and `attempt_number = prev["attempt_number"] + 1`, while keeping steps `< N` intact and marking prior failed/paused `< N` as `skipped`. (Pinned in Task 5.)
4. **Resuming a flow whose only failure is flow-level `post_execution`:** When `--resume <id>` is called without `--from-step`, all steps `0..N-1` succeeded, and flow-level `post_execution` failed, the runner skips steps `0..N-1` and only creates a new `flow_post_execution` retry run linked via `retry_of_run_id`. (Pinned in Task 5.)
5. **Deleted prior run row (`ON DELETE SET NULL`):** Deleting an earlier run sets `retry_of_run_id = NULL` on the retry row; `enrich_flows_with_runs`, `retried_by_map`, `GET /api/runs/{id}`, and `RunDetail.tsx` handle `retry_of_run_id = None` / `retried_by_run_id = None` gracefully without errors. (Pinned in Task 2 & Task 7.)

---

### Task 1: Failure Phase Enum & `HarnessError.failure_phase`

**Files:**
- Modify: `src/workagent/errors.py`
- Modify: `tests/test_errors.py`

**Interfaces:**
- Consumes: existing `HarnessError(message: str, exit_code: int = 1)`
- Produces: `FAILURE_PHASES: tuple[str, ...] = ("", "pre_execution", "harness", "post_execution", "deterministic")` and `HarnessError(message: str, exit_code: int = 1, *, failure_phase: str = "")` with `.failure_phase` attribute.

- [ ] **Step 1: Write the failing tests in `tests/test_errors.py`**

```python
import pytest
from workagent.errors import FAILURE_PHASES, HarnessError, HarnessTimeout


def test_harness_error_default_failure_phase():
    err = HarnessError("boom")
    assert err.exit_code == 1
    assert err.failure_phase == ""


def test_harness_error_explicit_failure_phase():
    for phase in FAILURE_PHASES:
        err = HarnessError("boom", exit_code=1, failure_phase=phase)
        assert err.failure_phase == phase


def test_harness_error_rejects_unknown_failure_phase():
    with pytest.raises(ValueError, match="failure_phase"):
        HarnessError("boom", failure_phase="invalid_phase")


def test_harness_timeout_is_harness_phase():
    err = HarnessTimeout("timed out")
    assert err.exit_code == 1
    assert err.failure_phase == "harness"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_errors.py -k failure_phase -v`
Expected: FAIL (`ImportError: cannot import name 'FAILURE_PHASES'`).

- [ ] **Step 3: Implement `FAILURE_PHASES` and `failure_phase` in `src/workagent/errors.py`**

Add above `class HarnessError`:
```python
#: Closed set of failure phases recorded on runs.failure_phase (#364).
FAILURE_PHASES: tuple[str, ...] = (
    "",
    "pre_execution",
    "harness",
    "post_execution",
    "deterministic",
)
```

Update `HarnessError.__init__` and `HarnessTimeout.__init__`:
```python
class HarnessError(Exception):
    """Fatal harness error with a process exit code."""

    def __init__(self, message: str, exit_code: int = 1,
                 failure_phase: str = "") -> None:
        if failure_phase not in FAILURE_PHASES:
            raise ValueError(
                f"failure_phase must be one of {', '.join(repr(p) for p in FAILURE_PHASES)}"
                f" (got {failure_phase!r})"
            )
        super().__init__(message)
        self.exit_code = exit_code
        self.failure_phase = failure_phase


class HarnessTimeout(HarnessError):
    """Headless harness call exceeded its timeout (child already killed)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, exit_code=1, failure_phase="harness")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_errors.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/errors.py tests/test_errors.py
git commit -m "[364] Add FAILURE_PHASES and HarnessError.failure_phase"
```

---

### Task 2: SQLite Schema Migration, `SESSION_TYPES` & Run Lineage Helpers

**Files:**
- Modify: `src/workagent/store_sqlite.py`
- Modify: `tests/test_store_sqlite.py`

**Interfaces:**
- Consumes: `FAILURE_PHASES` from `src/workagent/errors.py`
- Produces:
  - `runs` columns: `retry_of_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL`, `attempt_number INTEGER NOT NULL DEFAULT 1`, `failure_phase TEXT NOT NULL DEFAULT ''`, index `idx_runs_retry_of`.
  - `_migrate_runs_retry_lineage(conn) -> None` (called in `init_db`).
  - `SESSION_TYPES` includes `"flow_pre_execution"` and `"flow_post_execution"`.
  - `insert_run(..., retry_of_run_id: int | None = None, attempt_number: int = 1, failure_phase: str = "") -> int`
  - `finish_run(path, run_id, state, *, exit_code=None, ..., failure_phase: str | None = None) -> None`
  - `latest_step_run(path: Path, flow_id: int, *, step_index: int | None = None, session_type: str | None = None) -> dict | None`
  - `retried_by_map(path: Path, run_ids: list[int]) -> dict[int, int]`
  - `runs_by_parent(...)` and `list_runs(...)` return `retry_of_run_id`, `attempt_number`, `failure_phase`.
  - `_schema_current()` checks `retry_of_run_id`, `attempt_number`, `failure_phase`.
  - `set_run_failure_phase(path: Path, run_id: int, failure_phase: str) -> None` backfills `failure_phase` on already-failed rows.

- [ ] **Step 1: Write failing tests in `tests/test_store_sqlite.py`**

```python
def test_runs_retry_lineage_schema_and_migration_idempotent(tmp_path):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.init_db(db)
    # Re-running migration on existing DB is idempotent
    with sq.connect(db) as conn:
        sq._migrate_runs_retry_lineage(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
        assert {"retry_of_run_id", "attempt_number", "failure_phase"} <= cols
        idxs = {r[1] for r in conn.execute("PRAGMA index_list(runs)")}
        assert "idx_runs_retry_of" in idxs


def test_insert_finish_and_lineage_helpers(tmp_path):
    from workagent import store_sqlite as sq
    from workagent import store_flows as sf

    db = tmp_path / "state.db"
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t", worktree_ref="")
    fid = flow["id"]

    r1 = sq.insert_run(
        db, "start", ["X"], None, state="running",
        flow_id=fid, step_index=0, session_type="start",
    )
    sq.finish_run(db, r1, "failed", exit_code=1, failure_phase="harness")
    row1 = sq.get_run(db, r1, include_deleted_worktrees=True)
    assert row1["attempt_number"] == 1
    assert row1["retry_of_run_id"] is None
    assert row1["failure_phase"] == "harness"

    r2 = sq.insert_run(
        db, "start", ["X"], None, state="running",
        flow_id=fid, step_index=0, session_type="start",
        retry_of_run_id=r1, attempt_number=2,
    )
    sq.finish_run(db, r2, "finished", exit_code=0)

    latest = sq.latest_step_run(db, fid, step_index=0)
    assert latest is not None and latest["id"] == r2
    assert sq.retried_by_map(db, [r1, r2]) == {r1: r2}

    hook = sq.insert_run(
        db, "flow", ["pre_execution"], None, state="running",
        flow_id=fid, step_index=None, session_type="flow_pre_execution",
        metadata={"step": "pre_execution"},
    )
    sq.finish_run(db, hook, "failed", exit_code=1, failure_phase="pre_execution")
    latest_hook = sq.latest_step_run(db, fid, session_type="flow_pre_execution")
    assert latest_hook is not None and latest_hook["id"] == hook


def test_retry_of_run_id_set_null_on_parent_delete(tmp_path):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.init_db(db)
    r1 = sq.insert_run(db, "sync", ["X"], 1, state="failed", failure_phase="deterministic")
    r2 = sq.insert_run(db, "sync", ["X"], 0, state="finished", retry_of_run_id=r1, attempt_number=2)
    with sq.connect(db) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM runs WHERE id = ?", (r1,))
    row2 = sq.get_run(db, r2, include_deleted_worktrees=True)
    assert row2["retry_of_run_id"] is None
    assert row2["attempt_number"] == 2
    assert sq.retried_by_map(db, [r1, r2]) == {}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_store_sqlite.py -k "retry_lineage or lineage_helpers or set_null_on_parent_delete" -v`
Expected: FAIL (`AttributeError: module 'workagent.store_sqlite' has no attribute '_migrate_runs_retry_lineage'`).

- [ ] **Step 3: Implement migration, DDL, `SESSION_TYPES`, and helpers in `src/workagent/store_sqlite.py`**

1. In `CREATE TABLE IF NOT EXISTS runs` DDL, add after `cost_usd REAL`:
```sql
  retry_of_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL,
  attempt_number INTEGER NOT NULL DEFAULT 1,
  failure_phase TEXT NOT NULL DEFAULT ''
```
2. Add `_migrate_runs_retry_lineage(conn)`:
```python
def _migrate_runs_retry_lineage(conn) -> None:
    """Runs gains retry_of_run_id, attempt_number, and failure_phase (#364)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    if not cols:
        return
    if "retry_of_run_id" not in cols:
        conn.execute(
            "ALTER TABLE runs ADD COLUMN retry_of_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL"
        )
    if "attempt_number" not in cols:
        conn.execute(
            "ALTER TABLE runs ADD COLUMN attempt_number INTEGER NOT NULL DEFAULT 1"
        )
    if "failure_phase" not in cols:
        conn.execute(
            "ALTER TABLE runs ADD COLUMN failure_phase TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_runs_retry_of ON runs(retry_of_run_id)"
        " WHERE retry_of_run_id IS NOT NULL"
    )
```
3. Call `_migrate_runs_retry_lineage(conn)` in `init_db` right after `_migrate_backfill_parent_worktree_ref(conn)`.
4. Extend `SESSION_TYPES`:
```python
SESSION_TYPES = ("start", "review", "sync", "fix_comments", "custom_action",
                 "flow", "flow_pre_execution", "flow_post_execution",
                 "prodtest_plan", "prodtest_run", "fix_ci",
                 "cleanup", "release", "rollback")
```
5. Update `insert_run` signature & `INSERT` column list with `retry_of_run_id: int | None = None`, `attempt_number: int = 1`, `failure_phase: str = ""` (validating `failure_phase in FAILURE_PHASES`).
6. Update `finish_run` signature to accept `failure_phase: str | None = None`; when not `None`, validate against `FAILURE_PHASES` and update `failure_phase = ?`.
7. Add `r.retry_of_run_id, r.attempt_number, r.failure_phase` to `runs_by_parent` and `runs_for_worktree` / list `SELECT` projections (any query that lists explicit columns instead of `SELECT r.*`).
8. Add `latest_step_run` and `retried_by_map`:
```python
def latest_step_run(path: Path, flow_id: int, *,
                    step_index: int | None = None,
                    session_type: str | None = None) -> dict | None:
    """Latest run row for a flow step (by step_index) or flow hook (by session_type)."""
    if not path.exists():
        return None
    with connect(path) as conn:
        conn.row_factory = sqlite3.Row
        if step_index is not None:
            row = conn.execute(
                "SELECT r.* FROM runs r WHERE r.flow_id = ? AND r.step_index = ?"
                " ORDER BY r.id DESC LIMIT 1",
                (int(flow_id), int(step_index)),
            ).fetchone()
        elif session_type:
            row = conn.execute(
                "SELECT r.* FROM runs r WHERE r.flow_id = ? AND r.step_index IS NULL"
                " AND r.session_type = ? ORDER BY r.id DESC LIMIT 1",
                (int(flow_id), session_type),
            ).fetchone()
        else:
            return None
    return _run_dict(row) if row is not None else None


def retried_by_map(path: Path, run_ids: list[int]) -> dict[int, int]:
    """Map retry_of_run_id -> latest child retry runs.id for the given run IDs."""
    if not path.exists() or not run_ids:
        return {}
    ids = [int(i) for i in run_ids if i is not None]
    if not ids:
        return {}
    placeholders = ", ".join("?" for _ in ids)
    out: dict[int, int] = {}
    with connect(path) as conn:
        for parent_id, child_id in conn.execute(
            f"SELECT retry_of_run_id, MAX(id) FROM runs"
            f" WHERE retry_of_run_id IN ({placeholders})"
            f" GROUP BY retry_of_run_id",
            ids,
        ):
            if parent_id is not None and child_id is not None:
                out[int(parent_id)] = int(child_id)
    return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_store_sqlite.py -k "retry_lineage or lineage_helpers or set_null_on_parent_delete" -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/store_sqlite.py tests/test_store_sqlite.py
git commit -m "[364] Add retry lineage columns, migration, and helpers on runs"
```

---

### Task 3: Flow Read Projections (`has_resumable_session`, `step_attempts`, `recovery`)

**Files:**
- Modify: `src/workagent/store_flows.py`
- Create: `tests/test_store_flows.py`

**Interfaces:**
- Consumes: `runs` columns (`id`, `flow_id`, `step_index`, `session_type`, `state`, `exit_code`, `attempt_number`, `retry_of_run_id`, `continued_from_run_id`, `failure_phase`, `file_path`, `metadata`, `created_at`, `finished_at`).
- Produces:
  - `has_resumable_session(run_row: dict | None) -> bool`
  - `enrich_flows_with_runs(db: Path, flows: list[dict]) -> list[dict]` adding `step_attempts: dict[str, list[dict]]` and `recovery: dict | None` while keeping `step_run_ids`, `latest_run_id`, `latest_run_at` unchanged.

- [ ] **Step 1: Write failing tests in `tests/test_store_flows.py`**

```python
from pathlib import Path
from workagent import store_flows as sf
from workagent import store_sqlite as sq


def test_has_resumable_session_checks_transcript_and_metadata(tmp_path):
    empty_file = tmp_path / "empty.jsonl"
    empty_file.write_text("")
    good_file = tmp_path / "good.jsonl"
    good_file.write_text('{"t":"init"}\n')

    assert sf.has_resumable_session(None) is False
    assert sf.has_resumable_session({"file_path": str(empty_file), "metadata": {}}) is False
    assert sf.has_resumable_session({"file_path": str(tmp_path / "missing.jsonl"), "metadata": {}}) is False
    assert sf.has_resumable_session({"file_path": str(good_file), "metadata": {}}) is True
    assert sf.has_resumable_session({"file_path": "", "metadata": {"conversation_id": "abc"}}) is True
    assert sf.has_resumable_session({"file_path": "", "metadata": {"chat_url": "https://gemini.google.com/app/123"}}) is True
    assert sf.has_resumable_session({"file_path": "", "metadata": {"acp_session_id": "sid-1"}}) is True


def test_enrich_flows_attaches_step_attempts_and_recovery(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    transcript = tmp_path / "s.jsonl"
    transcript.write_text('{"t":"msg"}\n')

    flow = sf.create_flow(
        db, template_label="t", worktree_ref="",
        effective_steps=[{"kind": "start"}, {"kind": "review"}],
    )
    fid = flow["id"]
    sf.update_flow(
        db, fid, status="failed", current_step=1,
        step_results=[
            {"kind": "start", "status": "ok", "detail": "started"},
            {"kind": "review", "status": "failed", "detail": "err"},
        ],
    )
    r0 = sq.insert_run(db, "start", ["X"], 0, state="finished", flow_id=fid, step_index=0, session_type="start")
    r1 = sq.insert_run(
        db, "review", ["X"], 1, state="failed", flow_id=fid, step_index=1,
        session_type="review", file_path=str(transcript), failure_phase="harness",
    )
    hook = sq.insert_run(
        db, "flow", ["pre"], 0, state="finished", flow_id=fid,
        step_index=None, session_type="flow_pre_execution",
        metadata={"step": "pre_execution"},
    )

    enriched = sf.enrich_flows_with_runs(db, [sf.get_flow(db, fid, include_deleted_worktrees=True)])[0]
    assert enriched["step_run_ids"] == {"0": f"db-{r0}", "1": f"db-{r1}"}
    assert [a["run_id"] for a in enriched["step_attempts"]["pre_execution"]] == [f"db-{hook}"]
    assert enriched["step_attempts"]["1"][0]["resumable"] is True
    assert enriched["recovery"] == {
        "mode": "resume_session",
        "step_index": 1,
        "phase": "harness",
        "failed_run_id": f"db-{r1}",
        "can_fresh_retry": True,
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_store_flows.py -v`
Expected: FAIL (`AttributeError: module 'workagent.store_flows' has no attribute 'has_resumable_session'`).

- [ ] **Step 3: Implement `has_resumable_session` and extend `enrich_flows_with_runs` in `src/workagent/store_flows.py`**

Add `has_resumable_session(run_row: dict | None) -> bool`:
```python
def has_resumable_session(run_row: dict | None) -> bool:
    """True when *run_row* carries a resumable harness transcript or session id."""
    if not isinstance(run_row, dict):
        return False
    fp = str(run_row.get("file_path") or "").strip()
    if fp:
        p = Path(fp)
        try:
            if p.is_file() and p.stat().st_size > 0:
                return True
        except OSError:
            pass
    meta = run_row.get("metadata")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            meta = {}
    if isinstance(meta, dict):
        for key in ("conversation_id", "chat_url", "acp_session_id"):
            if str(meta.get(key) or "").strip():
                return True
    return False
```

In `enrich_flows_with_runs`:
- Query all runs for `flow_ids` ordered by `id ASC` selecting `id, flow_id, step_index, session_type, state, exit_code, attempt_number, retry_of_run_id, continued_from_run_id, failure_phase, file_path, metadata, created_at, finished_at`.
- Bucket each run under `str(int(step_index))` when `step_index is not None`, or `"pre_execution"` / `"post_execution"` when `session_type` is `"flow_pre_execution"` / `"flow_post_execution"`.
- Build each attempt dict with `run_id` (`f"db-{id}"`), `state`, `exit_code`, `attempt_number` (`int(v or 1)`), `retry_of_run_id` (`f"db-{v}"` or `None`), `continued_from_run_id` (`f"db-{v}"` or `None`), `failure_phase`, `created_at`, `finished_at`, `resumable`.
- Compute `recovery` for flows with `status in ("failed", "paused")`:
  - Check if `step_results` last entry has `kind in ("pre_execution", "post_execution")` and `status == "failed"` → `phase = kind`, `step_index = None`, `mode = "retry_step"`, `failed_run_id = latest attempt's run_id or None`, `can_fresh_retry = False`.
  - Else look up `step_attempts.get(str(current_step))` latest attempt `last`:
    - `phase = last["failure_phase"] or ""`
  - `mode = "resume_session"` when `status == "failed"` and `phase == "harness"` and `last["resumable"]`, OR when `status == "paused"` and `phase in ("", "harness")` and `last["resumable"]`; else `"retry_step"`.
    - `recovery = {"mode": mode, "step_index": current_step, "phase": phase, "failed_run_id": last["run_id"], "can_fresh_retry": mode == "resume_session"}`.
- For non-failed/non-paused flows, set `recovery = None`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_store_flows.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/store_flows.py tests/test_store_flows.py
git commit -m "[364] Project step_attempts and recovery mode in enrich_flows_with_runs"
```

---

### Task 4: Hook & Hybrid Failure Attribution (`cli_action.py`, `cli_sync.py`, `cli_cleanup.py`)

**Files:**
- Modify: `src/workagent/cli_action.py`
- Modify: `src/workagent/cli_sync.py`
- Modify: `src/workagent/cleanup_recovery.py`
- Modify: `src/workagent/cli_adhoc.py`
- Create: `tests/test_cli_flow_retry.py`

**Interfaces:**
- Consumes: `HarnessError(..., failure_phase=...)` from Task 1.
- Produces:
  - When `WORKAGENT_FLOW_ID` is set in env (inside a flow step), `cli_action.py` raises `HarnessError(..., failure_phase="pre_execution")` on pre-hook failure and `HarnessError(..., failure_phase="post_execution")` on post-hook failure (instead of swallowing or calling `sys.exit(1)` directly). Standalone `action run` behavior outside a flow is unchanged.
  - `cleanup_recovery.py` tags harness autofix/autosync failures with `failure_phase="harness"`.
  - `cli_sync.py` tags conflict-resolution harness failures with `failure_phase="harness"` and deterministic git/rebase failures with `failure_phase="deterministic"`.

- [ ] **Step 1: Write failing attribution tests in `tests/test_cli_flow_retry.py`**

```python
import os
import pytest
from workagent.errors import HarnessError


def test_action_pre_execution_failure_raises_phase_inside_flow(monkeypatch, tmp_path):
    from workagent import cli_action, release_gates, store, store_custom_actions as sca, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    sca.create_action(db, name="PreFail", label="prefail", prompt="do it", pre_execution="exit 3")
    wt = tmp_path / "wt"
    wt.mkdir()
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    monkeypatch.setattr(release_gates, "run_repo_command", lambda *a, **k: (_ for _ in ()).throw(HarnessError("bad pre")))
    monkeypatch.setenv("WORKAGENT_FLOW_ID", "1")

    with pytest.raises(HarnessError) as exc_info:
        cli_action.action_run.__wrapped__("prefail", "k1", launch=True, yes=True)
    assert exc_info.value.failure_phase == "pre_execution"


def test_action_post_execution_failure_raises_phase_inside_flow(monkeypatch, tmp_path):
    from workagent import cli_action, release_gates, store, store_custom_actions as sca, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    sca.create_action(db, name="PostFail", label="postfail", prompt="", post_execution="exit 4")
    wt = tmp_path / "wt"
    wt.mkdir()
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    monkeypatch.setattr(release_gates, "run_repo_command", lambda *a, **k: (_ for _ in ()).throw(HarnessError("bad post")))
    monkeypatch.setenv("WORKAGENT_FLOW_ID", "1")

    with pytest.raises(HarnessError) as exc_info:
        cli_action.action_run.__wrapped__("postfail", "k1", launch=True, yes=True)
    assert exc_info.value.failure_phase == "post_execution"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_cli_flow_retry.py -v`
Expected: FAIL (pre-hook returns `None`; post-hook calls `sys.exit(1)`).

- [ ] **Step 3: Update `cli_action.py`, `cli_sync.py`, `cleanup_recovery.py`**

In `src/workagent/cli_action.py`:
- In pre-execution `except HarnessError as e:` block, after `record_headless_attempt(...)`, add:
```python
            if os.environ.get("WORKAGENT_FLOW_ID"):
                raise HarnessError(str(e), exit_code=e.exit_code or 1,
                                   failure_phase="pre_execution") from e
            return
```
- In post-execution `except HarnessError as e:` block, add:
```python
            if os.environ.get("WORKAGENT_FLOW_ID"):
                raise HarnessError(str(e), exit_code=e.exit_code or 1,
                                   failure_phase="post_execution") from e
            import sys as _sys2
            _sys2.exit(1)
```
(Ensure `import os` is present at top of `cli_action.py`.)

In `src/workagent/cli_sync.py`:
- Around `_resolve_conflicts` / harness call inside `_sync_local_merge`, re-raise `HarnessError` with `failure_phase="harness"` if `e.failure_phase == ""`.

In `src/workagent/cleanup_recovery.py`:
- Around the AI harness fix/sync invocation, re-raise `HarnessError` with `failure_phase="harness"` if `e.failure_phase == ""`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_cli_flow_retry.py tests/test_cli_action.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_action.py src/workagent/cli_sync.py src/workagent/cleanup_recovery.py tests/test_cli_flow_retry.py
git commit -m "[364] Attribute pre/post hook and hybrid harness failure phases"
```

---

### Task 5: Two-Mode Flow Recovery Engine & CLI Flags (`--prompt`, `--fresh-retry`)

**Files:**
- Modify: `src/workagent/cli_flow_run.py`
- Modify: `tests/test_cli_flow_retry.py`

**Interfaces:**
- Consumes: `FAILURE_PHASES` (Task 1), `insert_run(..., retry_of_run_id, attempt_number, failure_phase)` / `finish_run(..., failure_phase)` / `latest_step_run` (Task 2), `has_resumable_session` / `enrich_flows_with_runs` (Task 3).
- Produces:
  - `workagent flow run` options `--prompt TEXT` and `--fresh-retry` (both require `--resume`; `--prompt` + `--fresh-retry` rejected with exit `2`).
  - `_infer_failure_phase(kind, err, child_rid)`
  - `_begin_hook_run(fid, phase, banner, *, parent_run_id, retry_of_run_id, attempt_number)`
  - `_run_interactive_resume(fid, idx, step, key, prev_run, prompt, config, json_output, parent_run_id)`
  - Flow-level `pre_execution` / `post_execution` child `runs` rows (`step_index=None`, `session_type="flow_pre_execution" | "flow_post_execution"`).
  - Post-execution-only resume when all steps `0..N-1` succeeded and `post_execution` failed.
  - Automatic `retry_of_run_id` + `attempt_number + 1` linkage on `--from-step N` re-execution and fresh retries.
  - `flow show --json` includes `step_attempts`, `step_run_ids`, and `recovery`.

- [ ] **Step 1: Write failing tests in `tests/test_cli_flow_retry.py`**

Add tests covering:
1. `--prompt` without `--resume` exits 2; `--fresh-retry` without `--resume` exits 2; `--prompt` + `--fresh-retry` exits 2.
2. Interactive harness resume (mocked `cli_adhoc.adhoc.__wrapped__` returning exit 0) continues with `continued_from_run_id=prev_id`, same `attempt_number`, and auto-advances to `idx + 1`.
3. Interactive harness resume returning exit 2 keeps flow `paused` at `idx`.
4. Interactive harness resume on custom `action` with `post_execution` runs the post-hook after exit 0; hook failure records `failure_phase="post_execution"` and keeps flow `failed`.
5. `--fresh-retry` creates a new row with `retry_of_run_id=prev_id` and `attempt_number=2` even when a resumable transcript exists.
6. Missing transcript on disk falls back to fresh retry (`retry_of_run_id=prev_id`, `attempt_number=2`).
7. Post-execution-only failure on flow-level `post_execution` skips steps `0..N-1` on `--resume` and retries only `flow_post_execution` with `retry_of_run_id` + `attempt_number=2`.
8. `--resume <id> --from-step 0` re-executing an already-succeeded step links `retry_of_run_id` and increments `attempt_number`.
9. `flow show <id> --json` includes `step_attempts`, `step_run_ids`, and `recovery`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_cli_flow_retry.py -v`
Expected: FAIL (unknown options `--prompt` / `--fresh-retry`).

- [ ] **Step 3: Implement in `src/workagent/cli_flow_run.py`**

1. Add options to `flow_run`:
```python
    prompt: Optional[str] = typer.Option(None, "--prompt", help="Follow-up prompt for interactive harness-session resume (requires --resume)."),
    fresh_retry: bool = typer.Option(False, "--fresh-retry", help="Force a new linked retry step run instead of resuming the existing harness session (requires --resume)."),
```
2. Validate flag combinations immediately after `from_step` check:
```python
    if prompt is not None and resume_id is None:
        _fail("--prompt requires --resume <flow_id>", EXIT_USAGE)
    if fresh_retry and resume_id is None:
        _fail("--fresh-retry requires --resume <flow_id>", EXIT_USAGE)
    if prompt is not None and fresh_retry:
        _fail("--prompt cannot be combined with --fresh-retry", EXIT_USAGE)
```
3. Extend `_begin_step_run` to accept `retry_of_run_id: int | None = None`, `attempt_number: int = 1`, and forward them to `_sq.insert_run(...)`.
4. Extend `_finish_step_run` to accept `failure_phase: str | None = None` and forward it to `_sq.finish_run(...)`.
5. Add `_infer_failure_phase(kind: str, err: HarnessError, child_rid: int) -> str`:
   - If `err.failure_phase`: return `err.failure_phase`.
   - If `kind in ("release", "rollback")`: return `"deterministic"`.
   - If `kind in ("start", "review", "fix_comments", "prodtest_plan", "fix_ci", "prodtest_run")`: check `_sq.get_run(db, child_rid)` and return `"harness"` if `has_resumable_session(row)` or `row.get("file_path")`, else `"deterministic"`.
   - Else (`sync`, `cleanup`, `action`): return `"deterministic"`.
6. Add `_begin_hook_run(fid, phase, banner, *, parent_run_id, retry_of_run_id=None, attempt_number=1) -> int` inserting a `runs` row with `step_index=None`, `session_type=f"flow_{phase}"`, `metadata={"origin": "flow-hook", "flow_id": fid, "step": phase}`.
7. Before entering the step loop, detect **post-execution-only resume**: when `flow_is_resumed and from_step is None and not fresh_retry` and all `merged_steps` already succeeded and the last `step_results` entry is `{"kind": "post_execution", "status": "failed"}`, skip the step loop and jump directly to retrying `post_execution` with `retry_of_run_id=prev_hook["id"]` and `attempt_number=prev_hook["attempt_number"] + 1`.
8. For each step `idx` in `range(current, len(merged_steps))`:
   - Look up `prev_run = _sq.latest_step_run(db, fid, step_index=idx)`.
   - If `flow_is_resumed and idx == current and not fresh_retry and prev_run and prev_run.get("failure_phase") == "harness" and sf.has_resumable_session(prev_run)`:
     - Run interactive continuation via `cli_adhoc.adhoc.__wrapped__` (`continue_run=prev_run["id"]`, `follow_up=True`, `prompt=prompt or default_diagnostic_prompt`, `yes=True`, `run_mode=...`, `harness=...`, `model=...`, `effort=...`) with `WORKAGENT_FLOW_ID`, `WORKAGENT_PARENT_RUN_ID`, `WORKAGENT_STEP_INDEX`.
     - Stamp `attempt_number = int(prev_run.get("attempt_number") or 1)` on the created continuation run (if returned or newest row for `(fid, idx)`).
     - On exit `0`: if `kind == "action"` and the action has non-empty `post_execution`, execute it via `_run_repo_command`; on failure finish/record `failure_phase="post_execution"`, update flow to `failed` at `idx`, and exit `1`. Otherwise append `ok`, advance `current_step=idx + 1`, and `continue`.
     - On exit `2`: append `paused`, update flow to `paused` at `idx`, return with exit `2`.
     - On other non-zero exit: record `failure_phase="harness"`, append `failed`, update flow to `failed` at `idx`, exit with that code.
   - Otherwise (initial run, fresh retry, deterministic/hook failure, missing session, or `--from-step` re-run):
     - If `prev_run`: pass `retry_of_run_id=int(prev_run["id"])`, `attempt_number=int(prev_run.get("attempt_number") or 1) + 1` to `_begin_step_run(...)`.
     - On `HarnessError as e`: compute `phase = _infer_failure_phase(kind, e, child_rid)` and call `_finish_step_run(child_rid, e.exit_code, [msg], failure_phase=phase)`.
9. Wrap flow-level `pre_execution` and `post_execution` executions with `_begin_hook_run` / `_finish_step_run(..., failure_phase=phase)` (linking `retry_of_run_id` / `attempt_number + 1` when retrying a failed hook).
10. In `flow_show`, pass `[flow]` through `sf.enrich_flows_with_runs(_sq.db_path(), [flow])[0]` so `step_attempts`, `step_run_ids`, and `recovery` appear in `flow show --json`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_cli_flow_retry.py tests/test_cli_flow.py tests/test_cli_flow_gaps.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_flow_run.py tests/test_cli_flow_retry.py
git commit -m "[364] Implement two-mode flow recovery, hook runs, and --prompt/--fresh-retry"
```

---

### Task 6: Web API Parity, Run Lineage Exposure, Help Catalog & Docs

**Files:**
- Modify: `src/workagent/web_args.py`
- Modify: `src/workagent/web_runs.py`
- Modify: `src/workagent/web_runs_routes.py`
- Modify: `src/workagent/cli_help_subcommands.py`
- Modify: `web/API_CONTRACT.md`
- Modify: `web/FEATURE_INVENTORY.md`
- Modify: `CHANGELOG.md`
- Modify: `tests/test_webapp_data.py`

**Interfaces:**
- Consumes: `--prompt` and `--fresh-retry` CLI flags (Task 5); `retry_of_run_id`, `attempt_number`, `failure_phase`, `retried_by_map` (Task 2); `step_attempts`, `recovery` (Task 3).
- Produces:
  - `web_args.py`: `BOOL_FLAGS["flow run"]` adds `"--fresh-retry"`, `VAL_FLAGS["flow run"]` adds `"--prompt"`.
  - `web_runs.py`: `_persisted_summary` and `run_summary` emit `retry_of_run_id: str | None`, `attempt_number: int`, `failure_phase: str`, `retried_by_run_id: str | None`.
  - `cli_help_subcommands.py`: updated `flow run` & `flow show` metadata within leaf budget.
  - Updated `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, and `CHANGELOG.md`.

- [ ] **Step 1: Write failing parity and API lineage tests in `tests/test_webapp_data.py`**

```python
def test_api_run_detail_exposes_retry_lineage(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from workagent import store_sqlite as sq, webapp

    db = sq.db_path()
    sq.init_db(db)
    r1 = sq.insert_run(db, "sync", ["X"], 1, state="failed", failure_phase="deterministic")
    r2 = sq.insert_run(db, "sync", ["X"], 0, state="finished", retry_of_run_id=r1, attempt_number=2)

    client = TestClient(webapp.create_app())
    d1 = client.get(f"/api/runs/db-{r1}").json()
    d2 = client.get(f"/api/runs/db-{r2}").json()
    assert d1["attempt_number"] == 1
    assert d1["failure_phase"] == "deterministic"
    assert d1["retried_by_run_id"] == f"db-{r2}"
    assert d2["attempt_number"] == 2
    assert d2["retry_of_run_id"] == f"db-{r1}"
    assert d2["retried_by_run_id"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_webapp_data.py::test_specs_mirror_cli_flags tests/test_webapp_data.py::test_api_run_detail_exposes_retry_lineage -v`
Expected: FAIL (flag drift for `--fresh-retry`/`--prompt`, missing lineage keys).

- [ ] **Step 3: Update `web_args.py`, `web_runs.py`, `cli_help_subcommands.py`, and docs**

1. `src/workagent/web_args.py`:
   - Add `"--fresh-retry"` to `BOOL_FLAGS["flow run"]`.
   - Add `"--prompt"` to `VAL_FLAGS["flow run"]`.
2. `src/workagent/web_runs.py`:
   - In `_persisted_summary` (accept optional `retried_by: dict[int, int] | None = None`, falling back to `_sq.retried_by_map(db, [rid_val])` when `None`), emit:
     ```python
     "retry_of_run_id": (f"db-{row['retry_of_run_id']}" if row.get("retry_of_run_id") is not None else None),
     "attempt_number": int(row.get("attempt_number") or 1),
     "failure_phase": str(row.get("failure_phase") or ""),
     "retried_by_run_id": (f"db-{retried_id}" if retried_id is not None else None),
     ```
   - Batch-compute `retried_by = _sq.retried_by_map(db, [int(r["id"]) for r in rows if r.get("id") is not None])` in the persisted list endpoint path to avoid N+1 queries.
   - In live `Run` summary (`to_dict`), include default `"retry_of_run_id": None`, `"attempt_number": 1`, `"failure_phase": ""`, `"retried_by_run_id": None`.
3. `src/workagent/cli_help_subcommands.py`: update `"flow run"` and `"flow show"` descriptions/examples to document `--prompt`, `--fresh-retry`, and `step_attempts`/`recovery`.
4. `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`: document `step_attempts`, `recovery`, `retry_of_run_id`, `attempt_number`, `failure_phase`, `retried_by_run_id`, `--prompt`, `--fresh-retry`.
5. `CHANGELOG.md`: append one bullet under `## Unreleased`:
   `- Add GitLab-style retried step runs and interactive harness-session resume for flows [364]`

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_webapp_data.py tests/test_cli_help.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/web_args.py src/workagent/web_runs.py src/workagent/cli_help_subcommands.py web/API_CONTRACT.md web/FEATURE_INVENTORY.md CHANGELOG.md tests/test_webapp_data.py
git commit -m "[364] Expose flow retry lineage and flags in web API and CLI help"
```

---

### Task 7: Web UI Attempt Badges, Recovery Controls & Run Lineage

**Files:**
- Modify: `web/src/lib/api.ts`
- Modify: `web/src/components/FlowStepper.tsx`
- Modify: `web/src/pages/Flows.tsx`
- Modify: `web/src/pages/RunDetail.tsx`
- Modify: `web/src/components/FlowStepper.test.tsx`
- Create: `web/src/pages/Flows.test.tsx`
- Modify: `web/src/pages/RunDetail.test.tsx`

**Interfaces:**
- Consumes: `FlowRow.step_attempts`, `FlowRow.recovery`, `Run.retry_of_run_id`, `Run.attempt_number`, `Run.failure_phase`, `Run.retried_by_run_id` from Task 6.
- Produces:
  - Compact `×N` badge on steps with `>1` attempts in `FlowStepper`.
  - Per-step attempt history + hook attempts + two-mode recovery controls (`Resume session` with optional inline prompt + `Fresh retry` for `resume_session`, `Retry step` for `retry_step`) in `Flows` detail dialog.
  - Lineage links (`Attempt #N · retry of db-X`, `Retried by db-Y`) and `failure_phase` badge in `RunDetail`.

- [ ] **Step 1: Write failing frontend tests**

- In `web/src/components/FlowStepper.test.tsx`: assert `×2` badge renders when `step_attempts["0"]` has 2 entries (or `attempt_number: 2`), and no badge when only 1 attempt.
- Create `web/src/pages/Flows.test.tsx`: verify detail dialog shows attempt history links to `/runs/db-100` & `/runs/db-105`, renders `Resume session` + inline prompt input + `Fresh retry` when `recovery.mode === "resume_session"`, and renders `Retry step` when `recovery.mode === "retry_step"`.
- In `web/src/pages/RunDetail.test.tsx`: assert `Attempt #2 · retry of db-100`, `Retried by db-105`, and `harness` failure phase badge render with clickable links when present, and nothing breaks when `retry_of_run_id` is `null`.

- [ ] **Step 2: Run frontend tests to verify they fail**

Run: `cd web && npx vitest run src/components/FlowStepper.test.tsx src/pages/Flows.test.tsx src/pages/RunDetail.test.tsx`
Expected: FAIL on missing attempt badges, recovery controls, and lineage links.

- [ ] **Step 3: Implement UI updates**

1. `web/src/lib/api.ts`: add `FlowStepAttempt`, `FlowRecovery`, extend `FlowRow` with `step_attempts?: Record<string, FlowStepAttempt[]>` and `recovery?: FlowRecovery | null`, extend `Run` with `retry_of_run_id?: string | null`, `attempt_number?: number`, `failure_phase?: string`, `retried_by_run_id?: string | null`.
2. `web/src/components/FlowStepper.tsx`: compute `attempts` per step from `flow.step_attempts?.[String(i)]` (using `Math.max(list.length, max(attempt_number))`); render `<span className="text-[10px] text-muted-foreground" title={`${attempts} attempts`}>×{attempts}</span>` when `attempts > 1`.
3. `web/src/pages/Flows.tsx`:
   - Pass optional `{ freshRetry?: boolean; prompt?: string }` to `handleResume` / `handleResumeFor`, forwarding `["--fresh-retry"]` or `["--prompt", prompt]` in `flow run --resume <id>` args.
   - In the detail dialog footer for `failed` / `paused` flows:
     - When `detail.recovery?.mode === "resume_session"`: inline prompt input + primary **"Resume session"** button + secondary **"Fresh retry"** button.
     - Otherwise: primary **"Retry step"** button (keeping existing `Resume from step N` and `Copy command` buttons on `paused`).
   - Inside each step row in the dialog, render `step_attempts[String(i)]` when length > 1 (clickable links to `/runs/<run_id>`, state, `failure_phase`, `retry of ...` / `continued from ...`), plus `pre_execution` / `post_execution` hook attempt groups if present.
4. `web/src/pages/RunDetail.tsx`: render clickable `Attempt #<n> · retry of <id>`, `Retried by <id>`, and `failure_phase` badge (when `run.state === "failed"` and `run.failure_phase` is non-empty) in the details header.

- [ ] **Step 4: Run full frontend checks**

Run: `cd web && npm test && npm run typecheck && npm run lint && npm run build`
Expected: PASS (0 errors).

- [ ] **Step 5: Run full backend test suite**

Run: `uv run pytest -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add web/src/lib/api.ts web/src/components/FlowStepper.tsx web/src/pages/Flows.tsx web/src/pages/RunDetail.tsx web/src/components/FlowStepper.test.tsx web/src/pages/Flows.test.tsx web/src/pages/RunDetail.test.tsx
git commit -m "[364] Add flow step attempt badges, recovery controls, and run lineage UI"
```

---

## Self-Review Checklist

1. **Spec coverage:** Every spec section maps to a task — Section 2 (Task 2), Section 3 (Tasks 1 & 4), Section 4 (Tasks 3 & 5), Section 5 (Tasks 5 & 6), Section 6 (Task 7), Section 7 (all tasks + full gates in Task 7).
2. **Placeholder scan:** No TBDs, TODOs, or vague steps.
3. **Type consistency:** `FAILURE_PHASES`, `retry_of_run_id`, `attempt_number`, `failure_phase`, `retried_by_run_id`, `step_attempts`, `recovery`, `has_resumable_session`, `latest_step_run`, `retried_by_map` match identically across all tasks.
4. **Review Focus:** All 5 failure modes are listed above and pinned to explicit tasks (Tasks 2, 3, 5, 7).
