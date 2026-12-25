# Flow Step Retry Lineage and Interactive Harness-Session Resume Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add GitLab CI-style linked retried step runs, explicit `failure_phase` attribution, and in-place interactive harness-session resume with auto-advance to `workagent flow`, exposed consistently across SQLite, CLI, REST API, and Web UI.

**Architecture:** Extend the existing `runs` table (no new `flow_steps` table) with `retry_of_run_id`, `attempt_number`, and `failure_phase`, plus a composite index `(flow_id, step_index, attempt_number)`. A pure classifier module (`src/workagent/flow_recovery.py`) determines whether resuming a failed/paused flow performs an in-place `harness_resume` (same `runs` row, auto-advances on exit `0`/passing verdict, optional `--fresh-retry` escape hatch) or creates a new linked `new_retry_run` row (for hooks, deterministic failures, missing sessions, or `--fresh-retry`). `store_flows.enrich_flows_with_runs` surfaces `step_attempts`, `hook_attempts`, and `recovery` while keeping `step_run_ids` backward-compatible.

**Tech Stack:** Python `>=3.10` (`uv`, Typer, SQLite WAL, FastAPI, pytest), React 18 / TypeScript 5.9 / Vite 7 / Vitest / Testing Library.

**Spec:** `docs/superpowers/specs/2026-12-25-flow-step-retry-and-harness-resume-design.md`

## Global Constraints

- Follow repository conventions: stdout = data only, logs/progress → stderr; exit codes `0` ok, `1` error, `2` usage/needs-human.
- New/rewritten source files stay `<=~500` lines; split by responsibility (`flow_recovery.py` is standalone and `<=250` lines).
- Do not break `flows.effective_steps`, `flows.step_results`, or `step_run_ids`.
- `workagent` tests must run isolated (`tests/conftest.py` redirects `WORKAGENT_CONFIG_DIR` to `tmp_path`).
- CLI flag changes must update `web_args.py`, `cli_help_subcommands.py`, `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, and pass `tests/test_cli_help.py` and `tests/test_webapp_data.py::test_specs_mirror_cli_flags` in the same PR.
- Gates: `uv run pytest -q` and `cd web && npm test && npm run lint && npm run build`.
- Issue reference: `Part of #364` on the Wave 1 Spec/Plan PR; `Closes #364` on the Wave 2 implementation PR.

## Review Focus

1. **Missing or empty transcript on `failure_phase == "harness"`** — `classify_recovery()` must downgrade to `new_retry_run` with `reason="no_resumable_session"` when `session_file` is missing/0 bytes and no `acp_session_id` or `conversation_id` exists (pinned in Task 2).
2. **`SequentialStepLock` released during interactive harness wait** — resuming a harness step must release the repo flock before entering the interactive session and re-acquire it before auto-advancing into any subsequent `sequential` step (pinned in Task 4).
3. **Action `pre_execution` / `post_execution` hook failures** — `cli_action.py` must raise `HarnessError(..., failure_phase="pre_execution"|"post_execution")` instead of returning `None` or calling `sys.exit(1)` so `cli_flow_run.py` records the exact phase (pinned in Task 3).
4. **Post-cleanup `release` retry on a soft-deleted worktree** — resuming a failed `release` step after `cleanup` soft-delete must still load the flow with `include_deleted_worktrees=True` and retry the step with `retry_of_run_id` linked (pinned in Task 4).
5. **Mutually exclusive resume flags** — passing `--continue` together with `--fresh-retry` or `--from-step` must exit `2` in both CLI and `web_args._validate_args` (pinned in Tasks 4 and 5).

---

### Task 1: SQLite Schema Migration & Lineage Helpers

**Files:**
- Modify: `src/workagent/errors.py`
- Modify: `src/workagent/store_sqlite.py:55-80, 361-380, 1447-1452, 1582-1770, 3080-3105`
- Test: `tests/test_store_sqlite.py`

**Interfaces:**
- Consumes: existing `runs` table and `_migrate_runs_parent(conn)` pattern in `src/workagent/store_sqlite.py`.
- Produces:
  - `HarnessError(message, exit_code=1, failure_phase="")`
  - `store_sqlite.FAILURE_PHASES: tuple[str, ...] = ("", "pre_execution", "harness", "post_execution", "deterministic")`
  - `store_sqlite.SESSION_TYPES` extended with `"flow_pre_execution"`, `"flow_post_execution"`
  - `store_sqlite.insert_run(..., retry_of_run_id: int | None = None, attempt_number: int = 1, failure_phase: str = "") -> int`
  - `store_sqlite.finish_run(..., failure_phase: str | None = None) -> None`
  - `store_sqlite.set_run_failure_phase(path: Path, run_id: int, failure_phase: str) -> None`
  - `store_sqlite.reopen_run_for_resume(path: Path, run_id: int) -> None`
  - `store_sqlite.flow_step_attempts(path: Path, flow_id: int) -> dict[int, list[dict]]`

- [ ] **Step 1: Write failing tests in `tests/test_store_sqlite.py`**

```python
def test_runs_retry_lineage_migration_and_helpers(tmp_path):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.init_db(db)
    # Re-running migration must be idempotent.
    sq.init_db(db)

    r1 = sq.insert_run(
        db, "sync", ["jira:TEST-1"], state="running",
        flow_id=1, step_index=1, session_type="sync",
    )
    sq.finish_run(db, r1, "failed", exit_code=1, failure_phase="deterministic")
    row1 = sq.get_run(db, r1)
    assert row1["retry_of_run_id"] is None
    assert row1["attempt_number"] == 1
    assert row1["failure_phase"] == "deterministic"

    r2 = sq.insert_run(
        db, "sync", ["jira:TEST-1"], state="running",
        flow_id=1, step_index=1, session_type="sync",
        retry_of_run_id=r1, attempt_number=2,
    )
    sq.finish_run(db, r2, "finished", exit_code=0)

    attempts = sq.flow_step_attempts(db, 1)
    assert list(attempts.keys()) == [1]
    assert [a["id"] for a in attempts[1]] == [r1, r2]
    assert [a["attempt_number"] for a in attempts[1]] == [1, 2]
    assert attempts[1][1]["retry_of_run_id"] == r1

    sq.reopen_run_for_resume(db, r1)
    reopened = sq.get_run(db, r1)
    assert reopened["state"] == "running"
    assert reopened["exit_code"] is None
    assert reopened["finished_at"] == ""
    assert reopened["failure_phase"] == ""


def test_runs_rejects_invalid_failure_phase(tmp_path):
    import pytest
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.init_db(db)
    with pytest.raises(ValueError, match="failure_phase"):
        sq.insert_run(db, "sync", [], failure_phase="bogus")
    with pytest.raises(ValueError, match="attempt_number"):
        sq.insert_run(db, "sync", [], attempt_number=0)
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_store_sqlite.py -k "retry_lineage or invalid_failure_phase" -v`
Expected: FAIL (`unexpected keyword argument 'failure_phase'` / missing helpers).

- [ ] **Step 3: Implement minimal changes in `errors.py` and `store_sqlite.py`**

In `src/workagent/errors.py`, add optional `failure_phase: str = ""` to `HarnessError.__init__`:
```python
class HarnessError(Exception):
    def __init__(self, message: str, exit_code: int = 1,
                 failure_phase: str = "") -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.failure_phase = failure_phase
```

In `src/workagent/store_sqlite.py`:
- Add `FAILURE_PHASES = ("", "pre_execution", "harness", "post_execution", "deterministic")` next to `RUN_STATES`.
- Add `"flow_pre_execution"`, `"flow_post_execution"` to `SESSION_TYPES`.
- Add columns to `SCHEMA` (`runs` table):
  ```sql
  retry_of_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL,
  attempt_number INTEGER NOT NULL DEFAULT 1,
  failure_phase TEXT NOT NULL DEFAULT '',
  ```
- Add `_migrate_runs_retry_lineage(conn)` and call it in `init_db()` right after `_migrate_runs_parent(conn)`:
  ```python
  def _migrate_runs_retry_lineage(conn) -> None:
      cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
      if "retry_of_run_id" not in cols:
          conn.execute(
              "ALTER TABLE runs ADD COLUMN retry_of_run_id "
              "INTEGER REFERENCES runs(id) ON DELETE SET NULL"
          )
      if "attempt_number" not in cols:
          conn.execute(
              "ALTER TABLE runs ADD COLUMN attempt_number "
              "INTEGER NOT NULL DEFAULT 1"
          )
      if "failure_phase" not in cols:
          conn.execute(
              "ALTER TABLE runs ADD COLUMN failure_phase "
              "TEXT NOT NULL DEFAULT ''"
          )
      conn.execute(
          "CREATE INDEX IF NOT EXISTS idx_runs_flow_step_attempt "
          "ON runs(flow_id, step_index, attempt_number)"
      )
  ```
- Update `insert_run(...)` to validate `failure_phase in FAILURE_PHASES` and `attempt_number >= 1`, and persist `retry_of_run_id`, `attempt_number`, `failure_phase`.
- Update `finish_run(...)` to accept `failure_phase: str | None = None` (validate when not `None`).
- Add `set_run_failure_phase(path, run_id, failure_phase)`, `reopen_run_for_resume(path, run_id)`, and `flow_step_attempts(path, flow_id)` returning rows grouped by `step_index`, ordered by `(attempt_number ASC, id ASC)`.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_store_sqlite.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/errors.py src/workagent/store_sqlite.py tests/test_store_sqlite.py
git commit -m "[364] Add retry lineage columns and helpers to runs table"
```

---

### Task 2: Two-Mode Recovery Classifier (`flow_recovery.py`)

**Files:**
- Create: `src/workagent/flow_recovery.py`
- Create: `tests/test_flow_recovery.py`

**Interfaces:**
- Consumes: `store_sqlite.resolve_transcript_path`, `store_sqlite.get_run`, `store_sqlite.FAILURE_PHASES`.
- Produces:
  - `HARNESS_SESSION_TYPES: tuple[str, ...]`
  - `RecoveryMode = Literal["harness_resume", "new_retry_run"]`
  - `RecoveryPlan(mode, reason, target_run_id, next_attempt_number, session_file, acp_session_id, conversation_id)`
  - `resolve_resumable_session(run_row: dict) -> tuple[str, str, str]`
  - `has_started_harness_session(run_id: int) -> bool`
  - `classify_recovery(run_row: dict | None, *, fresh_retry: bool = False) -> RecoveryPlan`

- [ ] **Step 1: Write failing tests in `tests/test_flow_recovery.py`**

```python
from workagent.flow_recovery import classify_recovery, resolve_resumable_session


def test_classify_harness_with_session_resumes_in_place(tmp_path):
    t = tmp_path / "s.jsonl"
    t.write_text('{"role":"assistant","content":"hi"}\n')
    row = {
        "id": 10, "attempt_number": 1, "failure_phase": "harness",
        "session_type": "review", "file_path": str(t), "metadata": {},
    }
    plan = classify_recovery(row)
    assert plan.mode == "harness_resume"
    assert plan.target_run_id == 10
    assert plan.next_attempt_number == 1
    assert plan.session_file == str(t)


def test_classify_fresh_retry_forces_new_linked_run(tmp_path):
    t = tmp_path / "s.jsonl"
    t.write_text('{"role":"assistant"}\n')
    row = {
        "id": 10, "attempt_number": 2, "failure_phase": "harness",
        "session_type": "review", "file_path": str(t), "metadata": {},
    }
    plan = classify_recovery(row, fresh_retry=True)
    assert plan.mode == "new_retry_run"
    assert plan.reason == "fresh_retry_requested"
    assert plan.target_run_id == 10
    assert plan.next_attempt_number == 3


def test_classify_missing_or_empty_transcript_downgrades_to_new_retry(tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")
    row = {
        "id": 11, "attempt_number": 1, "failure_phase": "harness",
        "session_type": "start", "file_path": str(empty), "metadata": {},
    }
    plan = classify_recovery(row)
    assert plan.mode == "new_retry_run"
    assert plan.reason == "no_resumable_session"
    assert plan.target_run_id == 11
    assert plan.next_attempt_number == 2


def test_classify_hook_and_deterministic_create_new_retry():
    for phase, expected_reason in (
        ("pre_execution", "hook_failure:pre_execution"),
        ("post_execution", "hook_failure:post_execution"),
        ("deterministic", "deterministic_failure"),
    ):
        row = {
            "id": 12, "attempt_number": 1, "failure_phase": phase,
            "session_type": "custom_action", "file_path": "",
            "metadata": {"acp_session_id": "acp-123"},
        }
        plan = classify_recovery(row)
        assert plan.mode == "new_retry_run"
        assert plan.reason == expected_reason
        assert plan.target_run_id == 12
        assert plan.next_attempt_number == 2


def test_resolve_resumable_session_uses_metadata_ids():
    sf, acp_id, cid = resolve_resumable_session({
        "file_path": "",
        "metadata": {"acp_session_id": "acp-1", "conversation_id": "conv-2"},
    })
    assert sf == ""
    assert acp_id == "acp-1"
    assert cid == "conv-2"


def test_classify_legacy_empty_failure_phase_harness_session(tmp_path):
    t = tmp_path / "legacy.jsonl"
    t.write_text('{"type":"turn"}\n')
    row = {
        "id": 13, "attempt_number": 1, "failure_phase": "",
        "session_type": "fix_comments", "file_path": str(t), "metadata": {},
    }
    plan = classify_recovery(row)
    assert plan.mode == "harness_resume"
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/test_flow_recovery.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'workagent.flow_recovery'`).

- [ ] **Step 3: Create `src/workagent/flow_recovery.py`**

```python
"""Pure two-mode recovery classifier for failed/paused flow steps."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

RecoveryMode = Literal["harness_resume", "new_retry_run"]

HARNESS_SESSION_TYPES: tuple[str, ...] = (
    "start", "review", "fix_comments", "sync",
    "custom_action", "prodtest_plan", "fix_ci", "prodtest_run",
)


@dataclass(frozen=True)
class RecoveryPlan:
    mode: RecoveryMode
    reason: str
    target_run_id: int | None
    next_attempt_number: int
    session_file: str = ""
    acp_session_id: str = ""
    conversation_id: str = ""


def resolve_resumable_session(run_row: dict) -> tuple[str, str, str]:
    """Return (session_file, acp_session_id, conversation_id) if resumable."""
    from . import store_sqlite as _sq
    raw_path = str(run_row.get("file_path") or "").strip()
    resolved = ""
    if raw_path:
        p = _sq.resolve_transcript_path(raw_path)
        try:
            if p is not None and p.is_file() and p.stat().st_size > 0:
                resolved = str(p)
        except OSError:
            resolved = ""
    meta = run_row.get("metadata") if isinstance(run_row.get("metadata"), dict) else {}
    acp_id = str(meta.get("acp_session_id") or "").strip()
    cid = str(meta.get("conversation_id") or "").strip()
    return resolved, acp_id, cid


def has_started_harness_session(run_id: int) -> bool:
    """True if run *run_id* already has any resumable harness session handle."""
    if not run_id:
        return False
    from . import store_sqlite as _sq
    db = _sq.db_path()
    if not db.exists():
        return False
    row = _sq.get_run(db, run_id, include_deleted_worktrees=True)
    if row is None:
        return False
    return any(resolve_resumable_session(row))


def classify_recovery(run_row: dict | None, *,
                      fresh_retry: bool = False) -> RecoveryPlan:
    """Choose in-place harness resume vs. a new linked retried step run."""
    if run_row is None:
        return RecoveryPlan(
            mode="new_retry_run",
            reason="no_prior_run",
            target_run_id=None,
            next_attempt_number=1,
        )
    rid = int(run_row["id"]) if run_row.get("id") is not None else None
    try:
        prev_attempt = max(1, int(run_row.get("attempt_number") or 1))
    except (TypeError, ValueError):
        prev_attempt = 1
    if fresh_retry:
        return RecoveryPlan(
            mode="new_retry_run",
            reason="fresh_retry_requested",
            target_run_id=rid,
            next_attempt_number=prev_attempt + 1,
        )
    phase = str(run_row.get("failure_phase") or "").strip()
    if phase in ("pre_execution", "post_execution"):
        return RecoveryPlan(
            mode="new_retry_run",
            reason=f"hook_failure:{phase}",
            target_run_id=rid,
            next_attempt_number=prev_attempt + 1,
        )
    if phase == "deterministic":
        return RecoveryPlan(
            mode="new_retry_run",
            reason="deterministic_failure",
            target_run_id=rid,
            next_attempt_number=prev_attempt + 1,
        )
    stype = str(run_row.get("session_type") or "").strip()
    is_harness = phase == "harness" or (phase == "" and stype in HARNESS_SESSION_TYPES)
    if is_harness:
        sf, acp_id, cid = resolve_resumable_session(run_row)
        if sf or acp_id or cid:
            return RecoveryPlan(
                mode="harness_resume",
                reason="harness_session_resumable",
                target_run_id=rid,
                next_attempt_number=prev_attempt,
                session_file=sf,
                acp_session_id=acp_id,
                conversation_id=cid,
            )
        return RecoveryPlan(
            mode="new_retry_run",
            reason="no_resumable_session",
            target_run_id=rid,
            next_attempt_number=prev_attempt + 1,
        )
    return RecoveryPlan(
        mode="new_retry_run",
        reason="deterministic_failure",
        target_run_id=rid,
        next_attempt_number=prev_attempt + 1,
    )
```

- [ ] **Step 4: Run test to verify pass**

Run: `uv run pytest tests/test_flow_recovery.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/flow_recovery.py tests/test_flow_recovery.py
git commit -m "[364] Add flow_recovery classifier for two-mode step recovery"
```

---

### Task 3: Failure-Phase Attribution & Flow-Level Hook Run Rows

**Files:**
- Modify: `src/workagent/cli_action.py:375-437`
- Modify: `src/workagent/cli_flow_run.py:165-260, 665-690, 745-810, 910-955`
- Create: `tests/test_cli_flow_recovery.py`

**Interfaces:**
- Consumes: `HarnessError.failure_phase`, `store_sqlite.insert_run`, `store_sqlite.finish_run`, `flow_recovery.has_started_harness_session`.
- Produces:
  - `cli_action.action_run` raises `HarnessError(..., exit_code=1, failure_phase="pre_execution"|"post_execution")` on hook failure.
  - `cli_flow_run._begin_step_run(..., retry_of_run_id=None, attempt_number=1) -> int`
  - `cli_flow_run._finish_step_run(rid, exit_code, tail=None, state=None, failure_phase=None) -> None`
  - Flow-level `pre_execution` hook inserts a `runs` row with `step_index=-1`, `session_type="flow_pre_execution"`.
  - Flow-level `post_execution` hook inserts a `runs` row with `step_index=len(merged_steps)`, `session_type="flow_post_execution"`.

- [ ] **Step 1: Write failing tests in `tests/test_cli_flow_recovery.py`**

```python
import pytest
from workagent import cli_action, cli_flow, store, store_sqlite as sq
from workagent.errors import HarnessError


def test_action_pre_and_post_hook_raise_with_failure_phase(tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr("workagent.worktrees.is_valid_worktree", lambda _p: True)
    monkeypatch.setattr("workagent.store.load_links", lambda: {
        "branch:feat/x": {"worktree": str(wt), "branch": "feat/x", "repo": "r", "active": 1},
    })
    store.create_action(
        name="Pre Fail", label="pre_fail", prompt="do work",
        pre_execution="exit 1",
    )
    with pytest.raises(HarnessError) as exc_info:
        cli_action.action_run.__wrapped__(
            "pre_fail", "branch:feat/x", launch=True, yes=True, json_output=True,
        )
    assert exc_info.value.failure_phase == "pre_execution"

    store.create_action(
        name="Post Fail", label="post_fail", prompt="",
        pre_execution="true", post_execution="exit 1",
    )
    with pytest.raises(HarnessError) as exc_info2:
        cli_action.action_run.__wrapped__(
            "post_fail", "branch:feat/x", launch=True, yes=True, json_output=True,
        )
    assert exc_info2.value.failure_phase == "post_execution"


def test_flow_level_pre_execution_creates_run_row_with_failure_phase(tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    wt.mkdir()
    store.create_template(
        name="HookTpl", label="hook_tpl",
        steps='[{"kind": "sync"}]',
        pre_execution="exit 1",
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **kw: (
        "branch:feat/x", {"worktree": str(wt), "repo": "r"}, None,
    ))
    def boom(*_a, **_kw):
        raise HarnessError("exit 1", exit_code=1, failure_phase="pre_execution")
    monkeypatch.setattr(cli_flow, "_run_repo_command", boom)

    from typer.testing import CliRunner
    from workagent.cli import app
    res = CliRunner().invoke(app, ["flow", "run", "hook_tpl", "branch:feat/x"])
    assert res.exit_code == 1
    db = sq.db_path()
    flows = store.list_flows()
    assert len(flows) == 1
    attempts = sq.flow_step_attempts(db, flows[0]["id"])
    assert -1 in attempts
    assert attempts[-1][0]["session_type"] == "flow_pre_execution"
    assert attempts[-1][0]["failure_phase"] == "pre_execution"
    assert attempts[-1][0]["state"] == "failed"
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_cli_flow_recovery.py -v`
Expected: FAIL (`action_run` returns `None` instead of raising; no `-1` hook row).

- [ ] **Step 3: Implement failure-phase attribution & flow-level hook rows**

- In `src/workagent/cli_action.py`:
  - Replace the `pre_execution` `HarnessError` `return` with `raise HarnessError(f"pre-execution failed: {e}", exit_code=1, failure_phase="pre_execution") from e` (after calling `record_headless_attempt`).
  - Replace the `post_execution` `HarnessError` `_sys2.exit(1)` with `raise HarnessError(f"post-execution failed: {e}", exit_code=1, failure_phase="post_execution") from e`.
- In `src/workagent/cli_flow_run.py`:
  - Add `retry_of_run_id: int | None = None, attempt_number: int = 1` kwargs to `_begin_step_run(...)` and forward them to `insert_run(...)`.
  - Add `failure_phase: str | None = None` kwarg to `_finish_step_run(...)` and forward it to `finish_run(...)`.
  - Add helper `_run_flow_hook(fid, flow_key, phase, script, wt_path, step_index, parent_run_id, retry_of_run_id=None, attempt_number=1)` that inserts a `runs` row (`session_type="flow_pre_execution"` or `"flow_post_execution"`), calls `_run_repo_command`, and finishes with `failure_phase=phase` on `HarnessError`.
  - In the step `except HarnessError as e:` block, compute:
    ```python
    fphase = e.failure_phase or (
        "harness"
        if kind in sf.HARNESS_STEP_KINDS and _frec.has_started_harness_session(child_rid)
        else "deterministic"
    )
    _finish_step_run(child_rid, e.exit_code, [msg], failure_phase=fphase)
    ```
    and pass `failure_phase=fphase, attempt_number=cur_attempt` into `_step_result(...)`.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_cli_flow_recovery.py tests/test_cli_action.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_action.py src/workagent/cli_flow_run.py tests/test_cli_flow_recovery.py
git commit -m "[364] Attribute failure_phase and record flow-level hook runs"
```

---

### Task 4: Two-Mode Flow Resume Engine, `enrich_flows_with_runs` & CLI Help

**Files:**
- Modify: `src/workagent/cli_flow_run.py:300-440, 620-760, 995-1030`
- Modify: `src/workagent/store_flows.py:642-675`
- Modify: `src/workagent/cli_help_subcommands.py:184-230`
- Modify: `tests/test_cli_flow_recovery.py`
- Modify: `tests/test_cli_help.py` (only if assertions check exact strings)

**Interfaces:**
- Consumes: `flow_recovery.classify_recovery`, `store_sqlite.reopen_run_for_resume`, `store_sqlite.flow_step_attempts`.
- Produces:
  - CLI flags on `flow run`: `--fresh-retry`, `--continue` (reject `--continue` with `--fresh-retry` or `--from-step`, exit `2`).
  - `store_flows.enrich_flows_with_runs(db, flows)` attaching:
    - `step_run_ids: dict[str, str]` (unchanged, latest attempt per step)
    - `step_attempts: dict[str, list[dict]]` (steps `0..N-1`)
    - `hook_attempts: {"pre_execution": list[dict], "post_execution": list[dict]}`
    - `recovery: dict | None` (for `failed` / `paused` flows)
  - `flow show --json` including `step_attempts`, `hook_attempts`, `recovery`.

- [ ] **Step 1: Write failing tests in `tests/test_cli_flow_recovery.py`**

Add tests verifying:
1. `--continue` + `--fresh-retry` exits `2`; `--continue` + `--from-step 0` exits `2`.
2. In-place `harness_resume`: failed harness step with non-empty transcript reopens the **same** `runs.id` (no second row created), releases `SequentialStepLock` before running, auto-advances to step `1` on exit `0`, and finishes flow with `status="done"`.
3. `--fresh-retry` on a failed harness step creates a **new** `runs` row with `retry_of_run_id = first_rid` and `attempt_number = 2`.
4. Deterministic step failure (`sync` or post-cleanup `release` on a soft-deleted worktree) creates a new linked `runs` row with `retry_of_run_id = first_rid` and `attempt_number = 2`.
5. `flow show --json` exposes `step_attempts`, `hook_attempts`, and `recovery`.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_cli_flow_recovery.py -v`
Expected: FAIL (`No such option: --fresh-retry`).

- [ ] **Step 3: Implement resume flags, two-mode dispatcher, `enrich_flows_with_runs`, and CLI help**

- In `src/workagent/cli_flow_run.py`:
  - Add Typer options:
    - `fresh_retry: bool = typer.Option(False, "--fresh-retry", help="Force a new linked retry attempt instead of resuming an existing harness session.")`
    - `continue_flow: bool = typer.Option(False, "--continue", help="Mark the current failed/paused step resolved and advance to the next step.")`
  - Guard mutual exclusivity before any DB writes:
    ```python
    if continue_flow and (fresh_retry or from_step is not None):
        _fail("--continue cannot be combined with --fresh-retry or --from-step", EXIT_USAGE)
    if (fresh_retry or continue_flow) and resume_id is None:
        _fail("--fresh-retry/--continue require --resume <flow_id>", EXIT_USAGE)
    ```
  - When `flow_is_resumed` and `continue_flow` is True: mark current step `ok` in `step_results`, set `start_idx = min(current + 1, len(merged_steps))`, and proceed.
  - Before entering the step loop on resume, inspect `sq.flow_step_attempts(db, fid)`:
    - If `plan.mode == "harness_resume"` and `idx == start_idx`: release `seq_lock`, call `sq.reopen_run_for_resume(db, plan.target_run_id)`, reuse `child_rid = plan.target_run_id`, inject `session_file=plan.session_file` into the step's effective `config` (and resume cleanly; on exit `0` re-acquire `seq_lock` if the next step is sequential and continue to `idx + 1`).
    - If `plan.mode == "new_retry_run"` (or `--from-step` targets a step with a prior run): call `_begin_step_run(..., retry_of_run_id=prev_rid, attempt_number=prev_attempt + 1)`.
  - Ensure `store.get_flow(resume_id, include_deleted_worktrees=True)` is used throughout resume (already done at line 330; verify no fallback call drops `include_deleted_worktrees=True`).
- In `src/workagent/store_flows.py`:
  - Extend `enrich_flows_with_runs(db, flows)` to call `store_sqlite.flow_step_attempts(db, fid)` (or a single batched query), splitting `step_index == -1` into `hook_attempts["pre_execution"]`, `step_index >= len(eff_steps)` into `hook_attempts["post_execution"]`, and `0 <= step_index < len(eff_steps)` into `step_attempts[str(idx)]`. For `failed` / `paused` flows, attach `recovery` from `flow_recovery.classify_recovery(...)`.
- In `src/workagent/cli_flow_run.py` (`flow_show`): include `step_attempts`, `hook_attempts`, and `recovery` from `enrich_flows_with_runs`.
- In `src/workagent/cli_help_subcommands.py`: update `"flow run"` (`key_flags` adds `--fresh-retry, --continue`) and `"flow show"` (`output_shape` adds `step_attempts,hook_attempts,recovery`).

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_cli_flow_recovery.py tests/test_cli_help.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_flow_run.py src/workagent/store_flows.py src/workagent/cli_help_subcommands.py tests/test_cli_flow_recovery.py tests/test_cli_help.py
git commit -m "[364] Add two-mode flow resume, --fresh-retry, --continue, and step_attempts"
```

---

### Task 5: Web API Parity & Contract Docs

**Files:**
- Modify: `src/workagent/web_args.py:190` and `_validate_args`
- Modify: `src/workagent/web_runs_routes.py` (include `retry_of_run_id`, `attempt_number`, `failure_phase` in `_persisted_summary` / run detail)
- Modify: `web/API_CONTRACT.md`
- Modify: `web/FEATURE_INVENTORY.md`
- Modify: `tests/test_webapp_data.py`

**Interfaces:**
- Consumes: `store_flows.enrich_flows_with_runs` (already called by `GET /api/flows` in `src/workagent/webapp.py:908`).
- Produces:
  - `BOOL_FLAGS["flow run"]` includes `"--fresh-retry"`, `"--continue"`.
  - `_validate_args("flow", ...)` rejects `--continue` with `--fresh-retry` or `--from-step` (422).
  - Run summary/detail JSON includes `retry_of_run_id: int | None`, `attempt_number: int`, `failure_phase: str`.

- [ ] **Step 1: Write failing parity test in `tests/test_webapp_data.py`**

```python
def test_flow_run_continue_conflicts_with_fresh_retry():
    import pytest
    from workagent.web_args import ApiError, _validate_args

    with pytest.raises(ApiError):
        _validate_args("flow", ["run", "--resume", "1", "--continue", "--fresh-retry"])
    with pytest.raises(ApiError):
        _validate_args("flow", ["run", "--resume", "1", "--continue", "--from-step", "0"])
```

- [ ] **Step 2: Run parity tests to verify failure**

Run: `uv run pytest tests/test_webapp_data.py::test_specs_mirror_cli_flags tests/test_webapp_data.py::test_flow_run_continue_conflicts_with_fresh_retry -v`
Expected: FAIL (missing `--fresh-retry` / `--continue` in `BOOL_FLAGS["flow run"]` and missing conflict check).

- [ ] **Step 3: Update `web_args.py`, `web_runs_routes.py`, `web/API_CONTRACT.md`, and `web/FEATURE_INVENTORY.md`**

- Add `"--fresh-retry"`, `"--continue"` to `BOOL_FLAGS["flow run"]` in `src/workagent/web_args.py`.
- In `_validate_args` for `command == "flow"` and `rest[:1] == ["run"]`, reject `"--continue"` when combined with `"--fresh-retry"` or `"--from-step"`.
- In `src/workagent/web_runs_routes.py`, expose `retry_of_run_id`, `attempt_number`, and `failure_phase` on persisted run summaries and run detail payloads.
- Update `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md` for `--fresh-retry`, `--continue`, `step_attempts`, `hook_attempts`, `recovery`, and run lineage fields.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_webapp_data.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/web_args.py src/workagent/web_runs_routes.py web/API_CONTRACT.md web/FEATURE_INVENTORY.md tests/test_webapp_data.py
git commit -m "[364] Expose flow retry lineage and resume flags in Web API"
```

---

### Task 6: Frontend `FlowStepper` & `Flows` Attempt History + Recovery Controls

**Files:**
- Modify: `web/src/lib/api.ts`
- Modify: `web/src/components/FlowStepper.tsx`
- Modify: `web/src/pages/Flows.tsx`
- Modify: `web/src/components/FlowStepper.test.tsx`

**Interfaces:**
- Consumes: `GET /api/flows` returning `step_attempts`, `hook_attempts`, `recovery`.
- Produces:
  - Types `StepAttempt`, `FlowHookAttempts`, `FlowRecovery` in `web/src/lib/api.ts`.
  - Extended `FlowRow`, `RunSummary`, `RunDetail` interfaces.
  - `FlowStepper` props: optional `onFreshRetry?: (flow: FlowRow) => void`, `onContinue?: (flow: FlowRow) => void`.

- [ ] **Step 1: Write failing tests in `web/src/components/FlowStepper.test.tsx`**

```tsx
it("renders attempt badge and mode-aware harness resume buttons", () => {
  const onResume = vi.fn()
  const onFreshRetry = vi.fn()
  const onContinue = vi.fn()
  const flow = {
    id: 7, template_label: "delivery", worktree_ref: "jira:TEST-7",
    status: "failed", current_step: 1,
    effective_steps: [{ kind: "start" }, { kind: "review" }],
    step_results: [
      { kind: "start", status: "ok", detail: "" },
      { kind: "review", status: "failed", detail: "boom", failure_phase: "harness" },
    ],
    step_attempts: {
      "1": [
        { id: 10, run_id: "db-10", step_index: 1, attempt_number: 1, retry_of_run_id: null, failure_phase: "harness", state: "failed", exit_code: 1 },
        { id: 11, run_id: "db-11", step_index: 1, attempt_number: 2, retry_of_run_id: 10, failure_phase: "harness", state: "failed", exit_code: 1 },
      ],
    },
    recovery: {
      mode: "harness_resume", reason: "harness_session_resumable",
      target_run_id: "db-11", step_index: 1, failure_phase: "harness", attempt_number: 2,
    },
  } as FlowRow
  render(
    <FlowStepper flow={flow} onResume={onResume} onFreshRetry={onFreshRetry} onContinue={onContinue} />,
  )
  expect(screen.getByText("×2")).toBeInTheDocument()
  fireEvent.click(screen.getByRole("button", { name: /resume session/i }))
  expect(onResume).toHaveBeenCalledWith(flow)
  fireEvent.click(screen.getByRole("button", { name: /fresh retry/i }))
  expect(onFreshRetry).toHaveBeenCalledWith(flow)
  fireEvent.click(screen.getByRole("button", { name: /mark resolved/i }))
  expect(onContinue).toHaveBeenCalledWith(flow)
})
```

- [ ] **Step 2: Run test to verify failure**

Run: `cd web && npx vitest run src/components/FlowStepper.test.tsx`
Expected: FAIL (`Unable to find element with text: ×2`).

- [ ] **Step 3: Update `api.ts`, `FlowStepper.tsx`, and `Flows.tsx`**

- Add `StepAttempt`, `FlowHookAttempts`, `FlowRecovery` to `web/src/lib/api.ts`; add optional fields `step_attempts?`, `hook_attempts?`, `recovery?` to `FlowRow` and `retry_of_run_id?`, `attempt_number?`, `failure_phase?` to `RunSummary` / `RunDetail`.
- In `FlowStepper.tsx`: show `×{attempts.length}` badge when `attempts.length > 1`; render mode-aware recovery buttons (`Resume session` / `Fresh retry` / `Mark resolved & continue` when `recovery?.mode === "harness_resume"`, or `Retry step` otherwise).
- In `Flows.tsx`: wire `onFreshRetry` (`["run", "--resume", String(flow.id), "--fresh-retry"]`) and `onContinue` (`["run", "--resume", String(flow.id), "--continue"]`), and render per-step attempt links with `failure_phase` badges in the detail dialog.

- [ ] **Step 4: Run test to verify pass**

Run: `cd web && npx vitest run src/components/FlowStepper.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/api.ts web/src/components/FlowStepper.tsx web/src/pages/Flows.tsx web/src/components/FlowStepper.test.tsx
git commit -m "[364] Show step attempt counts and mode-aware recovery actions in FlowStepper"
```

---

### Task 7: Frontend `RunDetail` Retry Lineage Banner & Full Verification Gate

**Files:**
- Modify: `web/src/pages/RunDetail.tsx`
- Modify: `web/src/pages/RunDetail.test.tsx`
- Modify: `CHANGELOG.md`

**Interfaces:**
- Consumes: `RunDetail.retry_of_run_id`, `RunDetail.attempt_number`, `RunDetail.failure_phase` from Task 5/6.
- Produces: Lineage banner linking to `/runs/db-<retry_of_run_id>` when `retry_of_run_id` is set or `attempt_number > 1`, plus a `failure_phase` badge when non-empty.

- [ ] **Step 1: Write failing test in `web/src/pages/RunDetail.test.tsx`**

```tsx
it("renders retry lineage banner and failure_phase badge", async () => {
  // Mock GET /api/runs/db-42 returning retry_of_run_id: 41, attempt_number: 2, failure_phase: "pre_execution"
  renderRunDetail("db-42")
  expect(await screen.findByText(/attempt 2/i)).toBeInTheDocument()
  expect(screen.getByRole("link", { name: /db-41/i })).toHaveAttribute("href", "/runs/db-41")
  expect(screen.getByText("pre_execution")).toBeInTheDocument()
})
```

- [ ] **Step 2: Run test to verify failure**

Run: `cd web && npx vitest run src/pages/RunDetail.test.tsx`
Expected: FAIL (`attempt 2` not found).

- [ ] **Step 3: Implement lineage banner in `RunDetail.tsx` and update `CHANGELOG.md`**

- In `web/src/pages/RunDetail.tsx`: render a compact lineage banner beneath the page header when `run.retry_of_run_id != null || (run.attempt_number ?? 1) > 1`, linking to `/runs/db-${run.retry_of_run_id}`, and a badge showing `run.failure_phase` when non-empty.
- Append one line under `## Unreleased` in `CHANGELOG.md`:
  `- Add GitLab-style retried step runs and interactive harness-session resume for flows [364]`

- [ ] **Step 4: Run full verification gates**

Run: `uv run pytest -q && cd web && npm test && npm run lint && npm run build`
Expected: All backend tests, frontend tests, ESLint, and Vite/tsc production build PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/pages/RunDetail.tsx web/src/pages/RunDetail.test.tsx CHANGELOG.md
git commit -m "[364] Add retry lineage banner to RunDetail and update changelog"
```
