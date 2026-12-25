# Multi-Wave Pipeline Orchestration Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the native `workagent pipeline` multi-wave orchestration engine, persistent SQLite store, CLI, REST API (`/api/pipelines*`, `/api/pipeline-templates*`), pre-flight collision guards, `#364` retry delegation, post-pipeline summary artifact, and skill/prompt updates.

**Architecture:** A detached coordinator subprocess (`python -m workagent pipeline _exec <id>`) backed by SQLite (`pipeline_templates`, `pipelines`, `pipeline_waves`, `pipeline_items`, `pipeline_edges`) with CDC → SSE spawns child `workagent flow run` and bare action subprocesses under global/per-repo concurrency caps (`4` / `2`) and `SequentialStepLock`. Pre-flight checks validate specs, DAG acyclicity, repos/refs, harnesses, intra-wave duplicates, and cross-pipeline active target collisions before Wave 1 starts.

**Tech Stack:** Python 3.10+, Typer, Rich, PyYAML (`pyyaml>=6.0`), SQLite (WAL + CDC), FastAPI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-25-multi-wave-pipeline-engine-design.md`

## Global Constraints

- Python `>= 3.10`; add `pyyaml>=6.0` to `pyproject.toml` `[project].dependencies`.
- Every new source file `<= 500` lines; split cleanly by responsibility.
- `stdout` emits data only; logs, progress, and errors go to `stderr`; exit codes: `0` ok, `1` execution error, `2` usage/validation/collision/paused/waiting_approval, `130` interrupted.
- Pipeline IDs use `pipe_<8hex>` (`secrets.token_hex(4)`, retried on PK collision); template labels match `^[a-z0-9_]+$`.
- `_migrate_pipelines(conn)` must run **before** `_migrate_change_log(conn)` in `store_sqlite.init_db`; single-column `id` PKs on `pipeline_waves` and `pipeline_items` ensure `CDC_TABLES` trigger compatibility.
- Tests must stay isolated (`tests/conftest.py` autouse `WORKAGENT_CONFIG_DIR` redirect); never touch real `~/.config/workagent/`.

## Review Focus

1. **`--wave` tokens containing colons in URLs/refs** (e.g. `action:review:https://github.com/ynsr/workagent/pull/380` or `flow:plan:github:ynsr/workagent#365`) must split with `maxsplit=2`, never truncating the ref (pinned in Task 2: `test_parse_wave_shorthand_preserves_colons_in_ref`).
2. **Crash reconciliation across mixed child states** (stale/dead coordinator where one child `flow` is still alive, one already finished `done` in DB, and one is dead mid-run) must reattach to the live child without spawning duplicates, sync the finished child's outputs, and mark the dead child `failed` with `error="coordinator_crash"` (pinned in Task 5: `test_reconcile_mixed_child_states`).
3. **Cross-pipeline active target collision guard** must reject collisions against pipelines in `running`/`pausing`/`paused`/`waiting_approval` (exit `2` / HTTP `409` unless `--force`), while ignoring `done`/`failed`/`cancelled` pipelines and `done`/`skipped`/`cancelled` items (pinned in Task 3: `test_cross_pipeline_collision_ignores_terminal`).
4. **Upstream-only `{{items.<id>.<field>}}` interpolation** referencing a sibling without a `depends_on` edge or a downstream item must fail validation, and referencing a skipped upstream item must resolve to `""` unless `required: true` is set on the upstream item (pinned in Task 2: `test_interpolation_upstream_only_and_skipped_required`).
5. **Lifecycle guards on delete and approve-gate:** `DELETE /api/pipelines/{id}` and `pipeline delete <id>` must reject non-terminal pipelines (`409` / exit `2`), and `POST /api/pipelines/{id}/approve-gate` / `pipeline approve-gate <id>` must reject pipelines not in `waiting_approval` (`409` / exit `2`) (pinned in Tasks 6 & 7).

---

### Task 1: Dependency, SQLite Schema, CDC & `store_pipelines.py`

**Files:**
- Modify: `pyproject.toml`
- Modify: `src/workagent/store_sqlite.py`
- Create: `src/workagent/store_pipelines.py`
- Modify: `src/workagent/store.py`
- Test: `tests/test_store_pipelines.py`

**Interfaces:**
- Consumes: `store_sqlite.db_path()`, `store_sqlite._connect(path)`, `store_sqlite.init_db(path)`
- Produces (re-exported via `src/workagent/store.py`):
  - Exceptions: `PipelineError`, `PipelineNotFoundError`, `PipelineValidationError`, `PipelineConflictError`
  - Constants: `PIPELINE_ACTIVE_STATUSES`, `PIPELINE_TERMINAL_STATUSES`, `PIPELINE_STATUSES`, `WAVE_STATUSES`, `ITEM_STATUSES`
  - Template CRUD: `create_pipeline_template(name, spec, *, label="", description="") -> dict`, `list_pipeline_templates() -> list[dict]`, `get_pipeline_template(label) -> dict | None`, `update_pipeline_template(label, **fields) -> dict`, `delete_pipeline_template(label) -> bool`
  - Pipeline CRUD: `create_pipeline(name, spec, waves, items, edges, *, template_label="", on_failure="continue-independent", max_concurrency=4, max_per_repo=2, parent_run_id=None) -> dict`, `get_pipeline(pipeline_id) -> dict | None`, `list_pipelines(*, status=None, limit=50) -> list[dict]`, `update_pipeline(pipeline_id, **fields) -> dict | None`, `delete_pipeline(pipeline_id) -> bool`
  - Wave/Item/Collision helpers: `update_pipeline_wave(pipeline_id, wave_index, **fields) -> dict | None`, `update_pipeline_item(pipeline_id, item_id, **fields) -> dict | None`, `find_active_target_collisions(targets, *, exclude_pipeline_id="") -> list[dict]`, `find_stale_running_pipelines(stale_seconds=30.0) -> list[dict]`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_store_pipelines.py
from __future__ import annotations

import pytest

from workagent import store
from workagent import store_sqlite as sq


def test_pipeline_schema_and_cdc_triggers():
    db = sq.db_path()
    sq.init_db(db)
    conn = sq._connect(db)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in (
            "pipeline_templates",
            "pipelines",
            "pipeline_waves",
            "pipeline_items",
            "pipeline_edges",
        ):
            assert name in tables
        # Idempotent re-run
        sq._migrate_pipelines(conn)
        triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        for tbl in ("pipeline_templates", "pipelines", "pipeline_waves", "pipeline_items"):
            assert f"trg_cdc_{tbl}_insert" in triggers
    finally:
        conn.close()


def test_pipeline_template_crud():
    spec = {"name": "demo", "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "org/repo#1"}]}]}
    tpl = store.create_pipeline_template(name="Demo Pipe", spec=spec, description="test")
    assert tpl["label"] == "demo_pipe"
    assert store.get_pipeline_template("demo_pipe")["name"] == "Demo Pipe"
    assert len(store.list_pipeline_templates()) == 1
    updated = store.update_pipeline_template("demo_pipe", name="Demo v2", new_label="demo_v2")
    assert updated["label"] == "demo_v2"
    assert store.get_pipeline_template("demo_pipe") is None
    assert store.delete_pipeline_template("demo_v2") is True
    assert store.delete_pipeline_template("demo_v2") is False


def test_pipeline_crud_and_active_collisions():
    p1 = store.create_pipeline(
        name="p1",
        spec={"name": "p1", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[{"item_id": "i1", "wave_index": 0, "kind": "action", "ref": "org/repo#1", "canonical_target": "github:org/repo#1", "repo_key": "repo", "spec_json": "{}"}],
        edges=[],
    )
    assert p1["id"].startswith("pipe_")
    store.update_pipeline(p1["id"], status="running")
    hits = store.find_active_target_collisions(["github:org/repo#1"])
    assert len(hits) == 1 and hits[0]["pipeline_id"] == p1["id"]
    # Self-excluded
    assert store.find_active_target_collisions(["github:org/repo#1"], exclude_pipeline_id=p1["id"]) == []
    # Terminal pipelines ignored
    store.update_pipeline(p1["id"], status="done")
    assert store.find_active_target_collisions(["github:org/repo#1"]) == []
    assert store.delete_pipeline(p1["id"]) is True


def test_delete_non_terminal_pipeline_raises():
    p = store.create_pipeline(name="active", spec={"name": "active", "waves": []}, waves=[], items=[], edges=[])
    store.update_pipeline(p["id"], status="running")
    with pytest.raises(store.PipelineConflictError):
        store.delete_pipeline(p["id"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_store_pipelines.py -v`
Expected: FAIL with `AttributeError: module 'workagent.store' has no attribute 'create_pipeline_template'`.

- [ ] **Step 3: Write minimal implementation**

1. In `pyproject.toml`, update dependencies:
```toml
dependencies = ["typer>=0.12", "rich>=13", "pyyaml>=6.0"]
```
2. In `src/workagent/store_sqlite.py`:
   - Add `_migrate_pipelines(conn)` creating `pipeline_templates`, `pipelines`, `pipeline_waves`, `pipeline_items`, `pipeline_edges` and their indexes exactly per spec §4.1 (single-column `id INTEGER PRIMARY KEY AUTOINCREMENT` on `pipeline_waves` and `pipeline_items`, `UNIQUE (pipeline_id, wave_index)` and `UNIQUE (pipeline_id, item_id)`).
   - Call `_migrate_pipelines(conn)` in `init_db()` **before** `_migrate_change_log(conn)`.
   - Append `("pipeline_templates", "id")`, `("pipelines", "id")`, `("pipeline_waves", "id")`, `("pipeline_items", "id")` to `CDC_TABLES`.
3. Create `src/workagent/store_pipelines.py` implementing all listed exceptions, constants, template CRUD, pipeline/wave/item/edge CRUD, `find_active_target_collisions`, and `find_stale_running_pipelines`. Use `BEGIN IMMEDIATE` for ID collision retry and terminal-only delete guard (`PipelineConflictError` if `status not in PIPELINE_TERMINAL_STATUSES`). Keep file `<= 500` lines.
4. Re-export `store_pipelines` symbols from `src/workagent/store.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_store_pipelines.py tests/test_store_sqlite.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml src/workagent/store_sqlite.py src/workagent/store_pipelines.py src/workagent/store.py tests/test_store_pipelines.py
git commit -m "[365] Add pipeline SQLite schema, CDC triggers, and store_pipelines CRUD"
```

---

### Task 2: Spec Loader, `--wave` Parser, DAG Validator & Interpolation (`pipeline_spec.py`)

**Files:**
- Create: `src/workagent/pipeline_spec.py`
- Test: `tests/test_pipeline_spec.py`

**Interfaces:**
- Consumes: `yaml` (`pyyaml`)
- Produces:
  - `class PipelineSpecError(ValueError)`
  - `load_spec_from_file(path: str) -> dict` (supports `.json`, `.yaml`/`.yml`, and `-` stdin)
  - `parse_wave_shorthand(waves: list[str], *, name: str = "cli-pipeline") -> dict`
  - `normalize_and_validate_spec(raw: dict) -> dict` (returns normalized dict with `waves`, `items_by_id`, `edges` as `list[tuple[str, str]]`, `upstream_map`, defaults `on_failure="continue-independent"`, `max_concurrency=4`, `max_per_repo=2`)
  - `render_template_string(template: str, outputs_by_item: dict[str, dict], *, item_meta: dict[str, dict]) -> str`
  - `format_upstream_context(dep_ids: list[str], outputs_by_item: dict[str, dict]) -> str`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_pipeline_spec.py
from __future__ import annotations

import pytest

from workagent import pipeline_spec as ps


def test_parse_wave_shorthand_preserves_colons_in_ref():
    raw = ps.parse_wave_shorthand(
        [
            "flow:plan_and_pr:github:ynsr/workagent#365,flow:plan_and_pr:https://github.com/ynsr/workagent/issues/366",
            "action:review:https://github.com/ynsr/workagent/pull/380;action:sync:ynsr/workagent#365",
        ],
        name="colons-test",
    )
    assert raw["name"] == "colons-test"
    assert len(raw["waves"]) == 2
    assert raw["waves"][0]["items"][0]["ref"] == "github:ynsr/workagent#365"
    assert raw["waves"][0]["items"][1]["ref"] == "https://github.com/ynsr/workagent/issues/366"
    assert raw["waves"][1]["items"][0]["ref"] == "https://github.com/ynsr/workagent/pull/380"
    assert raw["waves"][1]["items"][1]["action"] == "sync"


def test_load_yaml_and_json_spec(tmp_path):
    yml = tmp_path / "pipe.yaml"
    yml.write_text(
        "name: demo\n"
        "waves:\n"
        "  - name: w0\n"
        "    items:\n"
        "      - id: a\n"
        "        kind: flow\n"
        "        template: start_pr\n"
        "        ref: org/repo#1\n"
        "  - name: w1\n"
        "    items:\n"
        "      - id: b\n"
        "        kind: action\n"
        "        action: review\n"
        "        ref: '{{items.a.pr_url}}'\n",
        encoding="utf-8",
    )
    norm = ps.normalize_and_validate_spec(ps.load_spec_from_file(str(yml)))
    assert norm["on_failure"] == "continue-independent"
    assert norm["max_concurrency"] == 4
    assert norm["max_per_repo"] == 2
    assert ("a", "b") in norm["edges"]


def test_cycle_detection_rejects_cyclic_depends_on():
    raw = {
        "name": "cyc",
        "waves": [{
            "name": "w0",
            "items": [
                {"id": "a", "kind": "action", "action": "sync", "ref": "r#1", "depends_on": ["b"]},
                {"id": "b", "kind": "action", "action": "sync", "ref": "r#2", "depends_on": ["a"]},
            ],
        }],
    }
    with pytest.raises(ps.PipelineSpecError, match="cycle"):
        ps.normalize_and_validate_spec(raw)


def test_interpolation_upstream_only_and_skipped_required():
    raw_bad = {
        "name": "bad-ref",
        "waves": [{
            "name": "w0",
            "items": [
                {"id": "a", "kind": "action", "action": "sync", "ref": "r#1"},
                {"id": "b", "kind": "action", "action": "sync", "ref": "r#2", "depends_on": [], "extra_prompt": "{{items.a.pr_url}}"},
            ],
        }],
    }
    with pytest.raises(ps.PipelineSpecError, match="upstream"):
        ps.normalize_and_validate_spec(raw_bad)

    outputs = {"a": {"status": "skipped", "pr_url": "", "artifact_ids": []}}
    assert ps.render_template_string("url={{items.a.pr_url}}", outputs, item_meta={"a": {"required": False}}) == "url="
    with pytest.raises(ps.PipelineSpecError, match="required"):
        ps.render_template_string("url={{items.a.pr_url}}", outputs, item_meta={"a": {"required": True}})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_pipeline_spec.py -v`
Expected: FAIL with `ImportError: cannot import name 'pipeline_spec'`.

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/pipeline_spec.py` (`<= 500` lines):
- `load_spec_from_file(path)`: reads stdin when `path == "-"`, tries `json.loads` then `yaml.safe_load` (by extension or content).
- `parse_wave_shorthand(waves, name)`: splits each wave on `,` or `;`, splits each token with `token.split(":", 2)` so colons in URLs/refs remain intact, generates `w<wi>_i<ii>` item IDs.
- `normalize_and_validate_spec(raw)`: validates `name`, `on_failure`, `max_concurrency >= 0`, `max_per_repo >= 0`, wave `approval_gate` (`bool | {message}`), `pre_wave`/`post_wave` hooks (`str | list[{cmd, repo?}]`), unique item IDs matching `^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$`, `kind` (`flow` requires exactly one of `template` or non-empty `steps`; `action` requires `action`), default implicit previous-wave edges when `depends_on` is omitted vs explicit `depends_on` list (including `[]`), Kahn's algorithm cycle detection, and regex `\{\{items\.([a-zA-Z0-9_-]+)\.([a-zA-Z0-9_]+)\}\}` check verifying every reference is a strict topological ancestor.
- `render_template_string`: replaces `{{items.<id>.<field>}}`; joins `list` values with `,`; resolves skipped upstream items to `""` unless `item_meta[id].get("required")` is truthy (raises `PipelineSpecError`).
- `format_upstream_context`: returns compact Markdown bullet list of upstream `item_id`, `status`, `pr_url`, `merged_sha`, `branch`, `artifact_ids`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_pipeline_spec.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/pipeline_spec.py tests/test_pipeline_spec.py
git commit -m "[365] Add pipeline spec loader, DAG validator, and template interpolation"
```

---

### Task 3: Pre-Flight Validation & Collision Guards (`pipeline_preflight.py`)

**Files:**
- Create: `src/workagent/pipeline_preflight.py`
- Test: `tests/test_pipeline_preflight.py`

**Interfaces:**
- Consumes: `pipeline_spec.normalize_and_validate_spec`, `store.find_active_target_collisions`, `store.get_template`, `store.load_repos`, `backend.HARNESSES`, `refs.parse_ref`
- Produces:
  - `run_preflight(raw_spec: dict, *, force: bool = False, skip_remote_check: bool = False, exclude_pipeline_id: str = "", remote_checker: Callable[[str, str], tuple[bool, str]] | None = None) -> dict`
  - Returns `{"ok": bool, "collision": bool, "errors": list[str], "warnings": list[str], "normalized": dict, "waves": list[dict], "items": list[dict]}` (where `collision=True` signals HTTP `409` / exit `2`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_pipeline_preflight.py
from __future__ import annotations

from workagent import pipeline_preflight as pf
from workagent import store


def _base_spec(ref1: str, ref2: str | None = None):
    items = [{"id": "a", "kind": "action", "action": "sync", "ref": ref1}]
    if ref2 is not None:
        items.append({"id": "b", "kind": "action", "action": "sync", "ref": ref2})
    return {"name": "pf", "waves": [{"name": "w0", "items": items}]}


def test_intra_wave_duplicate_target_blocks_without_force(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    res = pf.run_preflight(_base_spec("ynsr/workagent#365", "ynsr/workagent#365"), skip_remote_check=True)
    assert res["ok"] is False
    assert res["collision"] is True
    assert any("duplicate" in e.lower() for e in res["errors"])

    forced = pf.run_preflight(_base_spec("ynsr/workagent#365", "ynsr/workagent#365"), force=True, skip_remote_check=True)
    assert forced["ok"] is True
    assert any("duplicate" in w.lower() for w in forced["warnings"])


def test_cross_pipeline_collision_ignores_terminal(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    p = store.create_pipeline(
        name="p1",
        spec={"name": "p1", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[{"item_id": "x", "wave_index": 0, "kind": "action", "ref": "ynsr/workagent#365", "canonical_target": "github:ynsr/workagent#365", "repo_key": "workagent", "spec_json": "{}"}],
        edges=[],
    )
    store.update_pipeline(p["id"], status="running")
    blocked = pf.run_preflight(_base_spec("ynsr/workagent#365"), skip_remote_check=True)
    assert blocked["ok"] is False and blocked["collision"] is True
    assert p["id"] in " ".join(blocked["errors"])

    # Terminal pipeline is ignored
    store.update_pipeline(p["id"], status="done")
    ok = pf.run_preflight(_base_spec("ynsr/workagent#365"), skip_remote_check=True)
    assert ok["ok"] is True


def test_invalid_harness_and_missing_template_rejected(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    monkeypatch.setattr(store, "get_template", lambda _label: None)
    spec = {
        "name": "bad",
        "waves": [{
            "name": "w0",
            "items": [{
                "id": "a",
                "kind": "flow",
                "template": "missing_tpl",
                "ref": "ynsr/workagent#365",
                "harness": "nonexistent_harness",
            }],
        }],
    }
    res = pf.run_preflight(spec, skip_remote_check=True)
    assert res["ok"] is False
    assert any("missing_tpl" in e for e in res["errors"])
    assert any("nonexistent_harness" in e for e in res["errors"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_pipeline_preflight.py -v`
Expected: FAIL with `ImportError: cannot import name 'pipeline_preflight'`.

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/pipeline_preflight.py` (`<= 400` lines) implementing all 5 spec §5 checks:
1. Call `pipeline_spec.normalize_and_validate_spec(raw_spec)`.
2. Check registered repos (`store.load_repos()`), `refs.parse_ref` for non-interpolated refs, and optional `remote_checker` (when `not skip_remote_check`, soft-verify via `refs.fetch_issue_summary` / `refs.fetch_pr_summary` only if un-interpolated).
3. Validate `harness` against `backend.HARNESSES`, `run_mode` in `("headless", "acp", "terminal")`, and `store.get_template(label)` for `kind == "flow"` with `template`.
4. Detect intra-wave duplicate `canonical_target` values between pairs lacking a `depends_on` ordering edge (error unless `force=True`, then warning).
5. Call `store.find_active_target_collisions(targets, exclude_pipeline_id=exclude_pipeline_id)` (error unless `force=True`, then warning).

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_pipeline_preflight.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/pipeline_preflight.py tests/test_pipeline_preflight.py
git commit -m "[365] Add pipeline pre-flight validation and collision guards"
```

---

### Task 4: Core Pipeline Coordinator Engine (`pipeline_engine.py`)

**Files:**
- Create: `src/workagent/pipeline_engine.py`
- Test: `tests/test_pipeline_engine.py`

**Interfaces:**
- Consumes: `store` (`store_pipelines`), `pipeline_spec`, `flow_lock.SequentialStepLock`
- Produces:
  - `SEQUENTIAL_ACTIONS = frozenset({"sync", "cleanup", "release"})`
  - `spawn_coordinator(pipeline_id: str) -> int` (spawns detached `sys.executable -m workagent pipeline _exec <pipeline_id>` with `start_new_session=True`, writes PID to `pipelines.coordinator_pid`)
  - `build_item_command(item: dict, *, rendered_ref: str, rendered_extra_prompt: str, rendered_args: list[str], retry_fresh: bool = False, retry_prompt: str = "") -> list[str]`
  - `collect_item_outputs(item: dict) -> dict`
  - `run_coordinator(pipeline_id: str, *, spawner=None, lock_factory=None, poll_interval: float = 0.05) -> str` (returns terminal/paused status)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_pipeline_engine.py
from __future__ import annotations

import subprocess
import sys

from workagent import pipeline_engine as pe
from workagent import store


def _mk_pipeline(spec_waves, items, edges, *, on_failure="continue-independent", max_concurrency=4, max_per_repo=2):
    return store.create_pipeline(
        name="eng-test",
        spec={"name": "eng-test", "waves": spec_waves},
        waves=spec_waves,
        items=items,
        edges=edges,
        on_failure=on_failure,
        max_concurrency=max_concurrency,
        max_per_repo=max_per_repo,
    )


def test_build_item_command_flow_and_action():
    flow_cmd = pe.build_item_command(
        {"kind": "flow", "spec": {"template": "plan_and_pr", "harness": "agy", "run_mode": "headless"}},
        rendered_ref="ynsr/workagent#365",
        rendered_extra_prompt="upstream ctx",
        rendered_args=[],
    )
    assert flow_cmd[:4] == [sys.executable, "-m", "workagent", "flow"]
    assert "plan_and_pr" in flow_cmd and "--json" in flow_cmd

    act_cmd = pe.build_item_command(
        {"kind": "action", "spec": {"action": "sync"}},
        rendered_ref="ynsr/workagent#365",
        rendered_extra_prompt="",
        rendered_args=["--yes"],
    )
    assert act_cmd[:4] == [sys.executable, "-m", "workagent", "sync"]
    assert "--yes" in act_cmd


def test_concurrency_caps_and_wave_ordering():
    waves = [{"wave_index": 0, "name": "w0"}, {"wave_index": 1, "name": "w1"}]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "b", "wave_index": 0, "kind": "action", "ref": "r#2", "canonical_target": "t2", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "c", "wave_index": 1, "kind": "action", "ref": "r#3", "canonical_target": "t3", "repo_key": "r1", "spec_json": '{"action":"review"}'},
    ]
    edges = [("a", "c"), ("b", "c")]
    p = _mk_pipeline(waves, items, edges, max_concurrency=2, max_per_repo=1)

    events = []
    class FakeProc:
        def __init__(self, item_id, cmd, env):
            self.pid = 1000 + len(events)
            self._item_id = item_id
            events.append(("start", item_id, env.get("WORKAGENT_PIPELINE_ITEM_ID")))
            self._polls = 0
        def poll(self):
            self._polls += 1
            if self._polls >= 2:
                events.append(("done", self._item_id, None))
                return 0
            return None

    status = pe.run_coordinator(
        p["id"],
        spawner=lambda item, cmd, env, log_fh: FakeProc(item["item_id"], cmd, env),
        poll_interval=0.0,
    )
    assert status == "done"
    # max_per_repo=1 means a finished before b started, and c started last
    done_a = next(i for i, e in enumerate(events) if e[:2] == ("done", "a"))
    start_b = next(i for i, e in enumerate(events) if e[:2] == ("start", "b"))
    start_c = next(i for i, e in enumerate(events) if e[:2] == ("start", "c"))
    assert done_a < start_b < start_c


def test_continue_independent_vs_fail_fast():
    waves = [{"wave_index": 0, "name": "w0"}, {"wave_index": 1, "name": "w1"}]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "b", "wave_index": 0, "kind": "action", "ref": "r#2", "canonical_target": "t2", "repo_key": "r2", "spec_json": '{"action":"sync"}'},
        {"item_id": "c", "wave_index": 1, "kind": "action", "ref": "r#3", "canonical_target": "t3", "repo_key": "r1", "spec_json": '{"action":"review"}'},
    ]
    p = _mk_pipeline(waves, items, [("a", "c"), ("b", "c")], on_failure="continue-independent")

    class FakeProc:
        def __init__(self, item_id):
            self.pid = 2000 if item_id == "a" else 2001
            self._rc = 1 if item_id == "a" else 0
            self._done = False
        def poll(self):
            if not self._done:
                self._done = True
                return self._rc
            return self._rc

    status = pe.run_coordinator(
        p["id"],
        spawner=lambda item, cmd, env, log_fh: FakeProc(item["item_id"]),
        poll_interval=0.0,
    )
    assert status == "failed"
    detail = store.get_pipeline(p["id"])
    by_id = {i["item_id"]: i for i in detail["items"]}
    assert by_id["a"]["status"] == "failed"
    assert by_id["b"]["status"] == "done"
    assert by_id["c"]["status"] == "pending"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_pipeline_engine.py -v`
Expected: FAIL with `ImportError: cannot import name 'pipeline_engine'`.

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/pipeline_engine.py` with:
- `spawn_coordinator(pipeline_id)`: spawns `[sys.executable, "-m", "workagent", "pipeline", "_exec", pipeline_id]` with `start_new_session=True`, stdin `DEVNULL`, output redirected to `<config_dir>/pipelines/<pipeline_id>.log`, stores `coordinator_pid` and `status="running"`.
- `build_item_command(...)`: builds `workagent flow run` or `workagent <action>` CLI argv, delegating `#364` resume (`flow run --resume <flow_id> [--fresh-retry] [--prompt ...]`) when `flow_id` is set and retrying.
- `collect_item_outputs(item)`: gathers `status`, `flow_id`, `run_id`, `worktree_ref`, `branch`, `pr_url`, `merged_sha`, `artifact_ids` from `worktrees`, `pr_cache`, `runs`, `flows`, and `artifacts`.
- `run_coordinator(...)`: heartbeat writer (`5s`), wave loop, `max_concurrency` / `max_per_repo` scheduler, `WORKAGENT_PARENT_RUN_ID` + `WORKAGENT_PIPELINE_*` env propagation + `<config_dir>/pipelines/<id>/upstream-<item_id>.json` snapshot file, `SequentialStepLock` wrapping for bare `sync`/`cleanup`/`release`, `continue-independent` vs `fail-fast`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_pipeline_engine.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/pipeline_engine.py tests/test_pipeline_engine.py
git commit -m "[365] Add core pipeline coordinator engine and concurrency scheduler"
```

---

### Task 5: Hooks, Approval Gates, Crash Reconciliation, Control Primitives & Summary Artifact

**Files:**
- Modify: `src/workagent/pipeline_engine.py`
- Modify: `src/workagent/webapp.py` (invoke `reconcile_pipelines()` inside `run_startup_maintenance()`)
- Test: `tests/test_pipeline_engine.py`

**Interfaces:**
- Consumes: `store_artifacts.add_artifact`, `web_runs.CANCEL_GRACE`, `pipeline_engine` helpers from Task 4
- Produces:
  - `run_wave_hooks(pipeline_id, wave, phase, repos, *, runner=None) -> tuple[bool, str]`
  - `reconcile_pipelines(*, stale_seconds: float = 30.0, pid_alive=None) -> dict`
  - `pause_pipeline(pipeline_id) -> dict`
  - `resume_pipeline(pipeline_id, *, spawn=True) -> dict`
  - `retry_pipeline(pipeline_id, *, item_id: str | None = None, fresh_retry: bool = False, prompt: str = "", spawn=True) -> dict`
  - `skip_pipeline_item(pipeline_id, item_id: str, *, reason: str = "") -> dict`
  - `cancel_pipeline(pipeline_id, *, kill_fn=None) -> dict`
  - `approve_pipeline_gate(pipeline_id, *, spawn=True) -> dict`
  - `emit_summary_artifact(pipeline_id) -> str` (returns `art_<8hex>`)

- [ ] **Step 1: Write the failing test**

Append to `tests/test_pipeline_engine.py`:

```python
def test_approval_gate_pauses_and_approve_advances():
    waves = [
        {"wave_index": 0, "name": "w0"},
        {"wave_index": 1, "name": "w1", "approval_gate_json": '{"message":"Approve wave 1"}'},
    ]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "b", "wave_index": 1, "kind": "action", "ref": "r#2", "canonical_target": "t2", "repo_key": "r1", "spec_json": '{"action":"review"}'},
    ]
    p = _mk_pipeline(waves, items, [("a", "b")])

    class OkProc:
        pid = 3001
        def poll(self):
            return 0

    status = pe.run_coordinator(p["id"], spawner=lambda *a, **k: OkProc(), poll_interval=0.0)
    assert status == "waiting_approval"
    detail = store.get_pipeline(p["id"])
    assert detail["waiting_gate_wave"] == 1

    pe.approve_pipeline_gate(p["id"], spawn=False)
    status2 = pe.run_coordinator(p["id"], spawner=lambda *a, **k: OkProc(), poll_interval=0.0)
    assert status2 == "done"
    assert store.get_pipeline(p["id"])["summary_artifact_id"].startswith("art_")


def test_reconcile_mixed_child_states():
    waves = [{"wave_index": 0, "name": "w0"}]
    items = [
        {"item_id": "live_i", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "dead_i", "wave_index": 0, "kind": "action", "ref": "r#2", "canonical_target": "t2", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
    ]
    p = _mk_pipeline(waves, items, [])
    store.update_pipeline(p["id"], status="running", coordinator_pid=999999, heartbeat_at="2020-01-01T00:00:00+00:00")
    store.update_pipeline_item(p["id"], "live_i", status="running", child_pid=111)
    store.update_pipeline_item(p["id"], "dead_i", status="running", child_pid=222)

    report = pe.reconcile_pipelines(stale_seconds=1.0, pid_alive=lambda pid: pid == 111)
    assert p["id"] in report["reconciled"]
    by_id = {i["item_id"]: i for i in store.get_pipeline(p["id"])["items"]}
    assert by_id["live_i"]["status"] == "running"
    assert by_id["dead_i"]["status"] == "failed"
    assert by_id["dead_i"]["error"] == "coordinator_crash"


def test_skip_and_summary_artifact_and_invalid_approve_gate():
    import pytest
    waves = [{"wave_index": 0, "name": "w0"}]
    items = [{"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'}]
    p = _mk_pipeline(waves, items, [])
    store.update_pipeline_item(p["id"], "a", status="failed", error="boom")
    store.update_pipeline(p["id"], status="failed")
    with pytest.raises(store.PipelineConflictError):
        pe.approve_pipeline_gate(p["id"], spawn=False)
    pe.skip_pipeline_item(p["id"], "a", reason="non-blocking")
    assert store.get_pipeline(p["id"])["items"][0]["status"] == "skipped"
    art_id = pe.emit_summary_artifact(p["id"])
    assert art_id.startswith("art_")
    assert store.get_artifact(art_id)["filename"] == f"pipeline-{p['id']}-summary.md"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_pipeline_engine.py -k "approval_gate or reconcile or skip_and_summary" -v`
Expected: FAIL with `AttributeError: module 'workagent.pipeline_engine' has no attribute 'approve_pipeline_gate'`.

- [ ] **Step 3: Write minimal implementation**

Extend `src/workagent/pipeline_engine.py` (keeping total lines `<= 500`, or split hooks/summary into `pipeline_hooks.py` if approaching 500 lines) with:
- `run_wave_hooks` (explicit `repo` or once per distinct repo in wave; sets `hook_status`/`hook_phase`/`hook_error`).
- `approval_gate` pause check before each wave (sets `waiting_approval`, `waiting_gate_wave`, exits coordinator cleanly).
- `reconcile_pipelines` (checks dead `coordinator_pid` or stale `heartbeat_at`, inspects `flows` table for `flow_id`, keeps live `child_pid` running, marks dead unfinalized children `failed` with `error='coordinator_crash'`).
- Control functions: `pause_pipeline`, `resume_pipeline`, `retry_pipeline` (delegates `flow` items to `flow run --resume <flow_id> [--fresh-retry] [--prompt ...]`), `skip_pipeline_item`, `cancel_pipeline` (`os.killpg` `SIGTERM` → `CANCEL_GRACE` → `SIGKILL`), `approve_pipeline_gate` (raises `PipelineConflictError` unless `status == 'waiting_approval'`).
- `emit_summary_artifact`: builds compact Markdown summary and registers it via `store_artifacts.add_artifact(kind="doc", filename=f"pipeline-{pipeline_id}-summary.md", ...)`, saving `summary_artifact_id`.
- Wire `reconcile_pipelines()` into `src/workagent/webapp.py::run_startup_maintenance()` (soft-wrapped in `try/except`).

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_pipeline_engine.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/pipeline_engine.py src/workagent/webapp.py tests/test_pipeline_engine.py
git commit -m "[365] Add pipeline hooks, approval gates, crash reconciliation, and controls"
```

---

### Task 6: CLI Command Group (`src/workagent/cli_pipeline.py`)

**Files:**
- Create: `src/workagent/cli_pipeline.py`
- Modify: `src/workagent/cli.py`
- Test: `tests/test_cli_pipeline.py`

**Interfaces:**
- Consumes: `pipeline_spec`, `pipeline_preflight`, `pipeline_engine`, `store` (`store_pipelines`)
- Produces: Typer `pipeline_app` (registered as `workagent pipeline`) with `validate`, `run`, `list`, `show`, `pause`, `resume`, `retry`, `skip`, `cancel`, `approve-gate`, `delete`, hidden `_exec`, and `template` subgroup (`add`, `list`, `show`, `update`, `delete`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli_pipeline.py
from __future__ import annotations

import json

from typer.testing import CliRunner

from workagent import cli, pipeline_engine, store

runner = CliRunner()


def test_pipeline_validate_and_run_detach_json(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    monkeypatch.setattr(pipeline_engine, "spawn_coordinator", lambda pid: 42424)
    monkeypatch.setenv("WORKAGENT_PARENT_RUN_ID", "77")

    res_val = runner.invoke(
        cli.app,
        ["pipeline", "validate", "--wave", "action:sync:ynsr/workagent#365", "--skip-remote-check", "--json"],
    )
    assert res_val.exit_code == 0, res_val.output
    data = json.loads(res_val.stdout)
    assert data["ok"] is True

    res_run = runner.invoke(
        cli.app,
        ["pipeline", "run", "--wave", "action:sync:ynsr/workagent#365", "--skip-remote-check", "--detach", "--json"],
    )
    assert res_run.exit_code == 0, res_run.output
    out = json.loads(res_run.stdout)
    assert out["pipeline_id"].startswith("pipe_")
    assert out["parent_run_id"] == 77
    assert out["coordinator_pid"] == 42424


def test_pipeline_delete_non_terminal_and_approve_gate_wrong_state(monkeypatch):
    p = store.create_pipeline(name="p1", spec={"name": "p1", "waves": []}, waves=[], items=[], edges=[])
    store.update_pipeline(p["id"], status="running")

    res_del = runner.invoke(cli.app, ["pipeline", "delete", p["id"], "--yes", "--json"])
    assert res_del.exit_code == 2

    res_gate = runner.invoke(cli.app, ["pipeline", "approve-gate", p["id"], "--json"])
    assert res_gate.exit_code == 2


def test_pipeline_template_cli_roundtrip(tmp_path):
    spec_file = tmp_path / "tpl.yaml"
    spec_file.write_text(
        "name: release_tpl\nwaves:\n  - name: w0\n    items:\n      - id: a\n        kind: action\n        action: sync\n        ref: org/repo#1\n",
        encoding="utf-8",
    )
    r1 = runner.invoke(cli.app, ["pipeline", "template", "add", "--name", "Release Tpl", "--file", str(spec_file), "--json"])
    assert r1.exit_code == 0, r1.output
    r2 = runner.invoke(cli.app, ["pipeline", "template", "list", "--json"])
    assert r2.exit_code == 0
    assert json.loads(r2.stdout)[0]["label"] == "release_tpl"
    r3 = runner.invoke(cli.app, ["pipeline", "template", "delete", "release_tpl", "--yes", "--json"])
    assert r3.exit_code == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli_pipeline.py -v`
Expected: FAIL with exit code 2 (`No such command 'pipeline'`).

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/cli_pipeline.py` (`<= 500` lines) implementing all commands listed in spec §9.1 with `--json` support, `EXIT_USAGE` (`2`) on validation/collision/conflict errors, `WORKAGENT_PARENT_RUN_ID` capture on `pipeline run`, and hidden `_exec` command calling `pipeline_engine.run_coordinator(pipeline_id)`. Import `cli_pipeline` in `src/workagent/cli.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_cli_pipeline.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_pipeline.py src/workagent/cli.py tests/test_cli_pipeline.py
git commit -m "[365] Add workagent pipeline CLI and template subcommands"
```

---

### Task 7: REST API Routes (`src/workagent/web_pipelines_routes.py`)

**Files:**
- Create: `src/workagent/web_pipelines_routes.py`
- Modify: `src/workagent/webapp.py` (call `register_pipelines_routes(app)`)
- Test: `tests/test_webapp_pipelines.py`

**Interfaces:**
- Consumes: `store` (`store_pipelines`), `pipeline_preflight`, `pipeline_engine`, `web_args.ApiError`
- Produces: FastAPI endpoints `/api/pipelines*` and `/api/pipeline-templates*` matching spec §10.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_webapp_pipelines.py
from __future__ import annotations

from fastapi.testclient import TestClient

from workagent import pipeline_engine, store, webapp


def _client():
    return TestClient(webapp.create_app(), headers={"Origin": "http://testserver"})


def test_pipeline_rest_crud_and_dry_run(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    monkeypatch.setattr(pipeline_engine, "spawn_coordinator", lambda pid: 51515)
    c = _client()

    spec = {"name": "api-pipe", "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "ynsr/workagent#365"}]}]}
    r_dry = c.post("/api/pipelines", json={"spec": spec, "dry_run": True, "skip_remote_check": True})
    assert r_dry.status_code == 200 and r_dry.json()["ok"] is True

    r_create = c.post("/api/pipelines", json={"spec": spec, "skip_remote_check": True})
    assert r_create.status_code == 201
    pid = r_create.json()["pipeline"]["id"]

    # Non-terminal delete -> 409
    assert c.delete(f"/api/pipelines/{pid}").status_code == 409
    # approve-gate when not waiting_approval -> 409
    assert c.post(f"/api/pipelines/{pid}/approve-gate", json={}).status_code == 409

    # Terminal delete succeeds
    store.update_pipeline(pid, status="done")
    assert c.delete(f"/api/pipelines/{pid}").status_code == 200


def test_pipeline_templates_rest_crud():
    c = _client()
    spec = {"name": "t1", "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "org/repo#1"}]}]}
    r1 = c.post("/api/pipeline-templates", json={"name": "T1", "spec": spec})
    assert r1.status_code == 201
    assert c.get("/api/pipeline-templates").status_code == 200
    assert c.get("/api/pipeline-templates/t1").status_code == 200
    assert c.put("/api/pipeline-templates/t1", json={"name": "T1 Updated"}).status_code == 200
    assert c.delete("/api/pipeline-templates/t1").status_code == 200
    assert c.get("/api/pipeline-templates/t1").status_code == 404
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_webapp_pipelines.py -v`
Expected: FAIL with `404 Not Found`.

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/web_pipelines_routes.py` (`<= 400` lines) exposing all endpoints in spec §10.1 and §10.2, returning `400` on validation errors, `404` on unknown pipeline/template, and `409` on collisions / non-terminal delete / invalid state transitions. Register `register_pipelines_routes(app)` inside `src/workagent/webapp.py::create_app()`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_webapp_pipelines.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/web_pipelines_routes.py src/workagent/webapp.py tests/test_webapp_pipelines.py
git commit -m "[365] Add /api/pipelines and /api/pipeline-templates REST endpoints"
```

---

### Task 8: CLI Help Catalog, Web Parity Skip List & API Docs

**Files:**
- Modify: `src/workagent/cli_help_catalog.py`
- Modify: `src/workagent/cli_help_subcommands.py` (and `cli_help_subcommands_admin.py` if needed for budget)
- Modify: `tests/test_webapp_data.py` (add `path == "pipeline" or path.startswith("pipeline ")` to skip list)
- Modify: `web/API_CONTRACT.md`
- Modify: `web/FEATURE_INVENTORY.md`

**Interfaces:**
- Consumes: `cli_pipeline.pipeline_app` command tree
- Produces: Complete help catalog entries within line/char budgets using closed safety tags (`read-only`, `mutates-local`, `destructive`, `invokes-harness`) and updated API contract docs.

- [ ] **Step 1: Run existing parity/help tests (expect failure after Tasks 6–7)**

Run: `uv run pytest tests/test_cli_help.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v`
Expected: FAIL reporting unregistered `pipeline` help metadata and un-skipped `pipeline` CLI commands in `test_specs_mirror_cli_flags`.

- [ ] **Step 2: Update help catalog, parity skip list, and docs**

1. Add `pipeline` and `pipeline template` entries plus every public subcommand to `cli_help_catalog.py` / `cli_help_subcommands.py` (strictly adhering to root `<=120` lines / `<=12000` chars, group `<=80` lines / `<=6500` chars, leaf `<=55` lines / `<=4500` chars, zero ANSI).
2. Add `path == "pipeline" or path.startswith("pipeline ")` to the intentional skip list in `tests/test_webapp_data.py` line 551 (alongside `service` and `artifact`).
3. Document `/api/pipelines*` and `/api/pipeline-templates*` in `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`.

- [ ] **Step 3: Verify tests pass**

Run: `uv run pytest tests/test_cli_help.py tests/test_webapp_data.py -v`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add src/workagent/cli_help_catalog.py src/workagent/cli_help_subcommands.py tests/test_webapp_data.py web/API_CONTRACT.md web/FEATURE_INVENTORY.md
git commit -m "[365] Register pipeline CLI help catalog, web parity skip, and API docs"
```

---

### Task 9: Skill Update, `opening-pull-requests` Wiring & Changelog

**Files:**
- Modify: `src/workagent/backend.py` (`prompt_for_issue`)
- Modify: `skills/using-workagent/SKILL.md`
- Modify: `CHANGELOG.md` (append-only under `## Unreleased`)
- Test: `tests/test_backend.py`

**Interfaces:**
- Consumes: `prompts.skill_ref("opening-pull-requests", harness)`
- Produces: `prompt_for_issue` includes `opening-pull-requests` instruction for both normal and `plan_mode: true` runs; `using-workagent` documents `workagent pipeline`.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_backend.py`:

```python
def test_prompt_for_issue_includes_opening_pull_requests_skill():
    from workagent import backend

    normal = backend.prompt_for_issue("Title", "Body", "org/repo#1", plan_mode=False, harness="agy")
    assert "opening-pull-requests" in normal

    plan = backend.prompt_for_issue("Title", "Body", "org/repo#1", plan_mode=True, harness="agy")
    assert "opening-pull-requests" in plan

    gmd = backend.prompt_for_issue("Title", "Body", "org/repo#1", plan_mode=False, harness="gmd")
    assert "@opening-pull-requests" in gmd
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_backend.py::test_prompt_for_issue_includes_opening_pull_requests_skill -v`
Expected: FAIL (`AssertionError: assert 'opening-pull-requests' in ...`).

- [ ] **Step 3: Update `backend.py`, `skills/using-workagent/SKILL.md`, and `CHANGELOG.md`**

1. In `src/workagent/backend.py::prompt_for_issue`, append unconditionally:
```python
    pr_skill = _prompts.skill_ref("opening-pull-requests", harness)
    parts.append(f"When opening or updating a PR/MR, use the {pr_skill} skill.")
```
2. In `skills/using-workagent/SKILL.md`, add a concise `## Pipelines (\`workagent pipeline\`)` section documenting `--file`/`--template`/`--wave`, `validate`, `run --dry-run`, `run --detach --json`, `pause`/`resume`/`retry`/`skip`/`cancel`/`approve-gate`, `pipeline template` CRUD, `{{items.<id>.<field>}}` interpolation, `WORKAGENT_PIPELINE_UPSTREAM_JSON`, and `summary_artifact_id`.
3. In `CHANGELOG.md`, append one line under `## Unreleased` (zero `-` lines in diff):
```markdown
- Add native multi-wave pipeline engine, CLI, REST API, and opening-pull-requests prompt wiring [365]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_backend.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/backend.py skills/using-workagent/SKILL.md CHANGELOG.md tests/test_backend.py
git commit -m "[365] Wire opening-pull-requests into start prompts and update using-workagent skill"
```

---

### Task 10: Final Verification Suite

**Files:**
- None (verification only)

- [ ] **Step 1: Run full backend test suite**

Run: `uv run pytest -q`
Expected: PASS (all existing + new pipeline tests green, including `tests/test_ai_rules.py`, `tests/test_cli_help.py`, `tests/test_webapp_data.py`, `tests/test_store_sqlite.py`).

- [ ] **Step 2: Review diff and file sizes**

Run: `wc -l src/workagent/pipeline_*.py src/workagent/store_pipelines.py src/workagent/cli_pipeline.py src/workagent/web_pipelines_routes.py && git status`
Expected: Every new source file `<= 500` lines; clean working tree before opening the implementation PR.
