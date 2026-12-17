# Run Page UI Redesign & Worktree Linkage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Redesign the Run detail page (`RunDetail.tsx`) for clarity with a unified `Re-run ▾` split button and editable command modal, fix parent-run `worktree_ref` linkage at the DB/API level, and show soft-deleted worktree runs/flows when filtered by worktree.

**Architecture:** Backend adds live parent-run `worktree_ref` propagation (`insert_run` + `cli_flow_run.py`), an idempotent SQLite backfill migration, `worktree_ref` in run summaries, and `worktree`/`include_deleted` query params on `GET /api/runs` and `GET /api/flows`. Frontend introduces `RunRerunMenu` (split button + `EditCommandDialog` + Flow Wizard handoff), collapses `RunResumeActions` to `Resume ▾`, declutters `RunDetail.tsx` per `web/DESIGN.md`, and adds a soft-deleted-aware worktree `SearchableSelect` to `Runs.tsx` and `Flows.tsx`.

**Tech Stack:** Python 3.10+, FastAPI, SQLite (`store_sqlite.py`), pytest, React 18, TypeScript (strict), Tailwind CSS, Radix Popover, `@mynaui/icons-react`, TanStack Query, Vitest + Testing Library.

**Spec:** `docs/superpowers/specs/2026-12-17-run-page-redesign-and-worktree-linkage-design.md`

## Global Constraints

- Follow `web/DESIGN.md`: near-neutral palette, status glyph over badge soup, progressive disclosure, sentence case, zero layout shift, no new npm dependencies.
- Backend stdout is data-only; logs/progress go to stderr.
- Never touch real `~/.config/workagent/` in tests; use `isolated_config` / `tmp_path`.
- All changes must pass `uv run pytest -q`, `cd web && npm test`, `npm run typecheck`, `npm run lint`, and `npm run build`.
- Preserve `web/API_CONTRACT.md` parity with backend endpoints.
- Keep Flow CLI overhaul (`#317`) and Review/Fix Comments prompt summary (`#318`) out of scope for this branch.

## Review Focus

- **Multi-worktree parent runs (`review --all`)**: Backfilling `parent_run_id`'s `worktree_ref` from children must NOT misattribute a batch `review --all` parent run to whichever single child ran first; only backfill when all child `worktree_ref`s agree (and skip `--all` parents live) — pinned in Task 1.
- **Unbalanced quotes or empty input in Edit & Re-run**: `parseWorkagentCommand` must return a clear inline error on unclosed quotes or empty command instead of throwing or submitting malformed args — pinned in Task 3.
- **Dangling/missing `worktree_ref` FK violation**: Backfilling `runs.worktree_ref` from `flows.worktree_ref` or child runs must verify the target `ref_key` exists in `worktrees` so `FOREIGN KEY` constraints never fail on orphaned rows — pinned in Task 1.
- **Deleted worktree label round-trip in `SearchableSelect`**: Selecting `<ref> (deleted)` in `Runs.tsx` or `Flows.tsx` must strip the ` (deleted)` suffix before writing `?worktree=<ref>` and calling the API, while displaying the matching label when `?worktree=<ref>` is loaded from URL — pinned in Task 6.
- **`FlowWizard` handoff when template is missing or `--steps` is malformed**: Clicking "Open in Flow Wizard" from `EditCommandDialog` must surface a clear error toast without crashing when the template label does not exist or `--steps` JSON fails to parse — pinned in Task 4.

---

### Task 1: Parent-Run `worktree_ref` Backfill Migration & Live Propagation

**Files:**
- Modify: `src/workagent/store_sqlite.py:1530-1565` (`insert_run`), `src/workagent/store_sqlite.py:2540-2550` (`init_db`), add `_migrate_backfill_parent_worktree_ref`
- Modify: `src/workagent/cli_flow_run.py:538-568` (backfill `_flow_parent_rid` on link & `skip_steps`)
- Modify: `src/workagent/web_runs.py:595-625` (`_summary`), `src/workagent/web_runs.py:795-820` (`_persisted_summary`)
- Test: `tests/test_run_hierarchy.py`

**Interfaces:**
- Consumes: `runs.worktree_ref` FK (`REFERENCES worktrees(ref_key) ON DELETE CASCADE`), `store_sqlite.adopt_run`, `flows.worktree_ref`.
- Produces: `_migrate_backfill_parent_worktree_ref(conn) -> None`, automatic parent `worktree_ref` propagation in `insert_run`, and `"worktree_ref": str | None` on `_summary()` and `_persisted_summary()`.

- [ ] **Step 1: Write failing tests in `tests/test_run_hierarchy.py`**

```python
def test_insert_child_backfills_parent_worktree_ref(tmp_path):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at) "
            "VALUES ('wt-1', '/tmp/wt-1', 'feat/1', 'r1', '2026-12-17T00:00:00Z')"
        )
    parent_id = sq.insert_run(db, "flow", ["run", "tpl", "gh#1"], None, state="running")
    assert sq.get_run(db, parent_id)["worktree_ref"] is None

    sq.insert_run(
        db, "start", ["wt-1"], 0,
        worktree_ref="wt-1", parent_run_id=parent_id, step_index=0,
    )
    assert sq.get_run(db, parent_id)["worktree_ref"] == "wt-1"


def test_insert_child_does_not_backfill_review_all_parent(tmp_path):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at) "
            "VALUES ('wt-1', '/tmp/wt-1', 'feat/1', 'r1', '2026-12-17T00:00:00Z')"
        )
    parent_id = sq.insert_run(db, "review", ["--all"], None, state="running")
    sq.insert_run(
        db, "review", ["wt-1"], 0,
        worktree_ref="wt-1", parent_run_id=parent_id,
    )
    assert sq.get_run(db, parent_id)["worktree_ref"] is None


def test_migrate_backfill_parent_worktree_ref(tmp_path):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at) "
            "VALUES ('wt-1', '/tmp/wt-1', 'feat/1', 'r1', '2026-12-17T00:00:00Z'),"
            "       ('wt-2', '/tmp/wt-2', 'feat/2', 'r1', '2026-12-17T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO runs (command, args, created_at, state, worktree_ref) "
            "VALUES ('flow', '[\"run\"]', '2026-12-17T00:00:00Z', 'finished', NULL)"
        )
        single_parent = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO runs (command, args, created_at, state, worktree_ref, parent_run_id) "
            "VALUES ('start', '[]', '2026-12-17T00:00:01Z', 'finished', 'wt-1', ?)",
            (single_parent,),
        )
        conn.execute(
            "INSERT INTO runs (command, args, created_at, state, worktree_ref) "
            "VALUES ('review', '[\"--all\"]', '2026-12-17T00:00:00Z', 'finished', NULL)"
        )
        multi_parent = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO runs (command, args, created_at, state, worktree_ref, parent_run_id) "
            "VALUES ('review', '[]', '2026-12-17T00:00:01Z', 'finished', 'wt-1', ?),"
            "       ('review', '[]', '2026-12-17T00:00:02Z', 'finished', 'wt-2', ?)",
            (multi_parent, multi_parent),
        )
        sq._migrate_backfill_parent_worktree_ref(conn)

    assert sq.get_run(db, single_parent)["worktree_ref"] == "wt-1"
    assert sq.get_run(db, multi_parent)["worktree_ref"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_run_hierarchy.py -k "backfill" -v`
Expected: FAIL (parent `worktree_ref` is `None` and `_migrate_backfill_parent_worktree_ref` not defined).

- [ ] **Step 3: Implement migration, live propagation, and summary field**

In `src/workagent/store_sqlite.py`:
1. Add `_migrate_backfill_parent_worktree_ref(conn) -> None`:
```python
def _migrate_backfill_parent_worktree_ref(conn) -> None:
    """Idempotently backfill NULL worktree_ref on parent runs from flows or uniform children."""
    conn.execute(
        "UPDATE runs SET worktree_ref = ("
        "  SELECT f.worktree_ref FROM flows f "
        "  WHERE f.id = runs.flow_id AND f.worktree_ref != '' "
        "    AND EXISTS (SELECT 1 FROM worktrees w WHERE w.ref_key = f.worktree_ref)"
        ") "
        "WHERE (worktree_ref IS NULL OR worktree_ref = '') "
        "  AND flow_id IS NOT NULL "
        "  AND EXISTS ("
        "    SELECT 1 FROM flows f JOIN worktrees w ON w.ref_key = f.worktree_ref "
        "    WHERE f.id = runs.flow_id AND f.worktree_ref != ''"
        "  )"
    )
    conn.execute(
        "UPDATE runs SET worktree_ref = ("
        "  SELECT MIN(c.worktree_ref) FROM runs c "
        "  WHERE c.parent_run_id = runs.id "
        "    AND c.worktree_ref IS NOT NULL AND c.worktree_ref != ''"
        ") "
        "WHERE (worktree_ref IS NULL OR worktree_ref = '') "
        "  AND NOT (command = 'review' AND args LIKE '%\"--all\"%') "
        "  AND (SELECT COUNT(DISTINCT c.worktree_ref) FROM runs c "
        "       WHERE c.parent_run_id = runs.id "
        "         AND c.worktree_ref IS NOT NULL AND c.worktree_ref != '') = 1 "
        "  AND EXISTS ("
        "    SELECT 1 FROM worktrees w "
        "    WHERE w.ref_key = ("
        "      SELECT MIN(c.worktree_ref) FROM runs c "
        "      WHERE c.parent_run_id = runs.id "
        "        AND c.worktree_ref IS NOT NULL AND c.worktree_ref != ''"
        "    )"
        "  )"
    )
```
2. Call `_migrate_backfill_parent_worktree_ref(conn)` in `init_db()` right after `_migrate_run_events(conn)`.
3. In `insert_run()`, right after `INSERT INTO runs ...`, if `parent_run_id is not None and worktree_ref`:
```python
        if parent_run_id is not None and worktree_ref:
            conn.execute(
                "UPDATE runs SET worktree_ref = ? "
                "WHERE id = ? "
                "  AND (worktree_ref IS NULL OR worktree_ref = '') "
                "  AND NOT (command = 'review' AND args LIKE '%\"--all\"%') "
                "  AND EXISTS (SELECT 1 FROM worktrees WHERE ref_key = ?)",
                (worktree_ref, parent_run_id, worktree_ref),
            )
```
4. In `src/workagent/cli_flow_run.py`:
   - In the `_raw_run_id` block (lines 558–565), also backfill `worktree_ref` when `key` is non-empty:
```python
                            with _sq.connect(_db) as _conn:
                                _conn.execute("UPDATE runs SET flow_id = ? WHERE id = ?", (fid, _v))
                                if key:
                                    _conn.execute(
                                        "UPDATE runs SET worktree_ref = ? "
                                        "WHERE id = ? AND (worktree_ref IS NULL OR worktree_ref = '') "
                                        "AND EXISTS (SELECT 1 FROM worktrees WHERE ref_key = ?)",
                                        (key, _v, key),
                                    )
```
5. In `src/workagent/web_runs.py`:
   - In `_summary()`, add `"worktree_ref": (run.db_worktree_ref or None),`.
   - In `_persisted_summary()`, add `"worktree_ref": (str(row.get("worktree_ref") or "") or None),`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_run_hierarchy.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/store_sqlite.py src/workagent/cli_flow_run.py src/workagent/web_runs.py tests/test_run_hierarchy.py
git commit -m "feat(runs): backfill parent run worktree_ref and expose in run summary"
```

---

### Task 2: Backend API `worktree` & `include_deleted` Query Params on `/api/runs` and `/api/flows`

**Files:**
- Modify: `src/workagent/store_sqlite.py:2000-2025` (`list_runs`)
- Modify: `src/workagent/web_runs_routes.py:672-705` (`GET /api/runs`)
- Modify: `src/workagent/webapp.py:862-875` (`GET /api/flows`)
- Modify: `web/API_CONTRACT.md`
- Test: `tests/test_webapp_data.py`

**Interfaces:**
- Consumes: `store_sqlite.list_runs`, `store.list_flows`, `web_runs._summary`, `web_runs._persisted_summary`.
- Produces: `GET /api/runs?worktree=<ref>&include_deleted=<bool>` and `GET /api/flows?worktree=<ref>&include_deleted=<bool>`.

- [ ] **Step 1: Write failing tests in `tests/test_webapp_data.py`**

```python
def test_api_runs_hides_deleted_by_default_and_shows_when_filtered_by_worktree(tmp_path):
    from fastapi.testclient import TestClient
    from workagent import store_sqlite as sq
    from workagent.webapp import create_app

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, deleted_at) "
            "VALUES ('wt-live', '/tmp/wt-live', 'feat/live', 'r1', '2026-12-17T00:00:00Z', ''),"
            "       ('wt-del', '/tmp/wt-del', 'feat/del', 'r1', '2026-12-17T00:00:00Z', '2026-12-17T01:00:00Z')"
        )
    live_rid = sq.insert_run(db, "start", ["wt-live"], 0, worktree_ref="wt-live")
    del_rid = sq.insert_run(db, "start", ["wt-del"], 0, worktree_ref="wt-del")

    client = TestClient(create_app())
    unfiltered = client.get("/api/runs").json()
    ids_unfiltered = {r["id"] for r in unfiltered}
    assert f"db-{live_rid}" in ids_unfiltered
    assert f"db-{del_rid}" not in ids_unfiltered

    filtered = client.get("/api/runs?worktree=wt-del").json()
    ids_filtered = {r["id"] for r in filtered}
    assert ids_filtered == {f"db-{del_rid}"}
    assert filtered[0]["worktree_ref"] == "wt-del"


def test_api_flows_shows_deleted_worktree_when_filtered(tmp_path):
    from fastapi.testclient import TestClient
    from workagent import store, store_sqlite as sq
    from workagent.webapp import create_app

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, deleted_at) "
            "VALUES ('wt-del', '/tmp/wt-del', 'feat/del', 'r1', '2026-12-17T00:00:00Z', '2026-12-17T01:00:00Z')"
        )
    fl = store.create_flow(template_label="t1", worktree_ref="wt-del")

    client = TestClient(create_app())
    unfiltered = client.get("/api/flows").json()["flows"]
    assert all(f["id"] != fl["id"] for f in unfiltered)

    filtered = client.get("/api/flows?worktree=wt-del").json()["flows"]
    assert [f["id"] for f in filtered] == [fl["id"]]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_webapp_data.py -k "shows_deleted or hides_deleted" -v`
Expected: FAIL (`GET /api/runs?worktree=wt-del` and `GET /api/flows?worktree=wt-del` return empty).

- [ ] **Step 3: Implement query parameters in `store_sqlite.py`, `web_runs_routes.py`, `webapp.py`, and document in `web/API_CONTRACT.md`**

In `src/workagent/store_sqlite.py`:
```python
def list_runs(path: Path, limit: int = 200,
              include_deleted_worktrees: bool = False,
              include_output: bool = True,
              worktree_ref: str | None = None) -> list[dict]:
    """Persisted runs, newest first (drives GET /api/runs)."""
    if not path.exists():
        return []
    with connect(path) as conn:
        conn.row_factory = sqlite3.Row
        out_col = " r.output," if include_output else ""
        q = ("SELECT r.id, r.command, r.args, r.exit_code,"
             f" r.created_at,{out_col} r.truncated, r.validation, r.flow_id,"
             " r.file_path, r.worktree_ref,"
             " r.session_type, r.state, r.harness_name, r.initiator_command,"
             " r.metadata, r.continued_from_run_id,"
             " r.parent_run_id, r.step_index,"
             " r.finished_at, r.duration_ms, r.model_id, r.effort,"
             " r.input_tokens, r.output_tokens, r.cached_tokens, r.cost_usd"
             " FROM runs r LEFT JOIN worktrees w ON w.ref_key = r.worktree_ref")
        clauses: list[str] = []
        params: list[object] = []
        if not include_deleted_worktrees:
            clauses.append(_NOT_DELETED)
        if worktree_ref:
            clauses.append("r.worktree_ref = ?")
            params.append(worktree_ref)
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        q += " ORDER BY r.id DESC LIMIT ?"
        params.append(limit)
        return [_run_dict(r) for r in conn.execute(q, params).fetchall()]
```

In `src/workagent/web_runs_routes.py`:
```python
    @app.get("/api/runs")
    def list_runs(
        worktree: str | None = None,
        include_deleted: bool = False,
    ) -> list[dict]:
        wt_filter = (worktree or "").strip() or None
        show_deleted = bool(include_deleted or wt_filter)
        runs = sorted(registry.runs.values(), key=lambda r: r.created)
        live = [_summary(r) for r in runs]
        if wt_filter:
            live = [
                r for r in live
                if r.get("worktree_ref") == wt_filter or wt_filter in str(r.get("target") or "")
            ]
        live_ids = {str(r["id"]) for r in live}
        live_db_ids = {r.db_run_id for r in runs if r.db_run_id}
        live_by_db_id = {f"db-{r.db_run_id}": r.id for r in runs if r.db_run_id}
        persisted: list[dict] = []
        try:
            from . import store_sqlite as _sq
            db = _sq.db_path()
            for row in _sq.list_runs(
                db,
                include_deleted_worktrees=show_deleted,
                worktree_ref=wt_filter,
            ):
                if int(row["id"]) in live_db_ids or f"db-{row['id']}" in live_ids:
                    continue
                summary = _persisted_summary(row)
                pid = summary.get("parent_run_id")
                if pid and pid in live_by_db_id:
                    summary["parent_run_id"] = live_by_db_id[pid]
                persisted.append(summary)
        except Exception:
            persisted = []
        return live + persisted
```

In `src/workagent/webapp.py`:
```python
    @app.get("/api/flows")
    def get_flows(
        worktree: str | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any]:
        wt_filter = (worktree or "").strip() or None
        show_deleted = bool(include_deleted or wt_filter)
        from . import store_flows as _sf
        from . import store_sqlite as _sq
        flows = _sf.enrich_flows_with_runs(
            _sq.db_path(),
            store.list_flows(
                worktree=wt_filter,
                include_deleted_worktrees=show_deleted,
            ),
        )
        return {"flows": flows}
```

Update `web/API_CONTRACT.md` to document `worktree_ref` on Run responses and `worktree` + `include_deleted` query params on `GET /api/runs` and `GET /api/flows`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_webapp_data.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/store_sqlite.py src/workagent/web_runs_routes.py src/workagent/webapp.py web/API_CONTRACT.md tests/test_webapp_data.py
git commit -m "feat(api): add worktree and include_deleted filters on /api/runs and /api/flows"
```

---

### Task 3: Frontend API Types, Query Hooks & Shell/Flow Command Parsers

**Files:**
- Modify: `web/src/lib/api.ts:455-510`, `web/src/lib/api.ts:740-780`
- Modify: `web/src/lib/queries.ts:20-35`, `web/src/lib/queries.ts:230-245`, `web/src/lib/queries.ts:328-340`
- Modify: `web/src/lib/runs.ts` (add `parseWorkagentCommand`, `parseFlowRunArgs`, `extractHarnessCommand`)
- Test: `web/src/lib/runs.test.ts`

**Interfaces:**
- Consumes: `Run`, `FlowStep` from `@/lib/api`.
- Produces:
  - `Run.worktree_ref?: string | null`
  - `api.runs(opts?: { worktree?: string; includeDeleted?: boolean }): Promise<Run[]>`
  - `api.flows(worktree?: string, opts?: { includeDeleted?: boolean }): Promise<FlowsResponse>`
  - `useRuns(opts?: { worktree?: string; includeDeleted?: boolean })`
  - `useFlows(worktree?: string, opts?: { includeDeleted?: boolean })`
  - `parseWorkagentCommand(input: string): { ok: true; command: string; args: string[] } | { ok: false; error: string }`
  - `parseFlowRunArgs(args: readonly string[]): { ok: true; templateLabel: string; ref: string; harness?: string; model?: string; effort?: string; steps?: FlowStep[] } | { ok: false; error: string }`
  - `extractHarnessCommand(lines: readonly RunLine[]): string`

- [ ] **Step 1: Write failing unit tests in `web/src/lib/runs.test.ts`**

```ts
import {
  extractHarnessCommand,
  parseFlowRunArgs,
  parseWorkagentCommand,
} from "./runs"

describe("parseWorkagentCommand", () => {
  it("strips optional leading workagent token and handles quoted args", () => {
    expect(
      parseWorkagentCommand(`workagent flow run my_tpl "github:o/r#1" --steps '[{"kind":"start"}]'`),
    ).toEqual({
      ok: true,
      command: "flow",
      args: ["run", "my_tpl", "github:o/r#1", "--steps", '[{"kind":"start"}]'],
    })
  })

  it("rejects empty input and unclosed quotes", () => {
    expect(parseWorkagentCommand("   ")).toMatchObject({ ok: false })
    expect(parseWorkagentCommand(`workagent review "unclosed`)).toMatchObject({ ok: false })
  })
})

describe("parseFlowRunArgs", () => {
  it("extracts template, ref, harness/model/effort, and --steps JSON", () => {
    const res = parseFlowRunArgs([
      "run", "start_review", "github:o/r#314",
      "--harness", "omp", "--model", "gpt-5", "--effort", "high",
      "--steps", '[{"kind":"start","config":{"repo":"workagent"}}]',
    ])
    expect(res).toEqual({
      ok: true,
      templateLabel: "start_review",
      ref: "github:o/r#314",
      harness: "omp",
      model: "gpt-5",
      effort: "high",
      steps: [{ kind: "start", config: { repo: "workagent" } }],
    })
  })

  it("returns an error on malformed --steps JSON", () => {
    expect(parseFlowRunArgs(["run", "tpl", "ref", "--steps", "{bad"])).toMatchObject({ ok: false })
  })
})

describe("extractHarnessCommand", () => {
  it("rejoins multi-line single-quoted harness command from the latest occurrence", () => {
    const cmd = extractHarnessCommand([
      { seq: 1, text: "harness command: cd /wt && omp 'line 1" },
      { seq: 2, text: "line 2'" },
    ])
    expect(cmd).toBe("cd /wt && omp 'line 1\nline 2'")
  })
})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd web && npx vitest run src/lib/runs.test.ts`
Expected: FAIL (exports not found).

- [ ] **Step 3: Implement types, query hooks, and parsers**

In `web/src/lib/runs.ts`:
```ts
export type ParsedCommandResult =
  | { ok: true; command: string; args: string[] }
  | { ok: false; error: string }

/** Shell-like tokenizer for `workagent <command> <args...>` strings. */
export function parseWorkagentCommand(input: string): ParsedCommandResult {
  const tokens: string[] = []
  let cur = ""
  let inSingle = false
  let inDouble = false
  let escaped = false
  let hasToken = false

  for (let i = 0; i < input.length; i++) {
    const ch = input[i]!
    if (escaped) {
      cur += ch
      escaped = false
      hasToken = true
      continue
    }
    if (inSingle) {
      if (ch === "'") inSingle = false
      else cur += ch
      continue
    }
    if (inDouble) {
      if (ch === "\\") escaped = true
      else if (ch === '"') inDouble = false
      else cur += ch
      continue
    }
    if (ch === "\\") {
      escaped = true
      hasToken = true
    } else if (ch === "'") {
      inSingle = true
      hasToken = true
    } else if (ch === '"') {
      inDouble = true
      hasToken = true
    } else if (/\s/.test(ch)) {
      if (hasToken) {
        tokens.push(cur)
        cur = ""
        hasToken = false
      }
    } else {
      cur += ch
      hasToken = true
    }
  }
  if (escaped || inSingle || inDouble) {
    return { ok: false, error: "Unclosed quote or trailing escape in command." }
  }
  if (hasToken) tokens.push(cur)
  if (tokens[0] === "workagent") tokens.shift()
  if (tokens.length === 0 || !tokens[0]) {
    return { ok: false, error: "Command cannot be empty." }
  }
  return { ok: true, command: tokens[0], args: tokens.slice(1) }
}

export type ParsedFlowRunResult =
  | {
      ok: true
      templateLabel: string
      ref: string
      harness?: string
      model?: string
      effort?: string
      steps?: import("./api").FlowStep[]
    }
  | { ok: false; error: string }

export function parseFlowRunArgs(args: readonly string[]): ParsedFlowRunResult {
  if (args[0] !== "run") {
    return { ok: false, error: "Not a `flow run` command." }
  }
  const positional: string[] = []
  let harness: string | undefined
  let model: string | undefined
  let effort: string | undefined
  let steps: import("./api").FlowStep[] | undefined
  for (let i = 1; i < args.length; i++) {
    const a = args[i]!
    if (a === "--harness" && i + 1 < args.length) { harness = args[++i]; continue }
    if (a === "--model" && i + 1 < args.length) { model = args[++i]; continue }
    if (a === "--effort" && i + 1 < args.length) { effort = args[++i]; continue }
    if (a === "--steps" && i + 1 < args.length) {
      const raw = args[++i]!
      try {
        const parsed = JSON.parse(raw)
        if (!Array.isArray(parsed)) return { ok: false, error: "--steps must be a JSON array." }
        steps = parsed as import("./api").FlowStep[]
      } catch (e) {
        return { ok: false, error: `Invalid --steps JSON: ${e instanceof Error ? e.message : String(e)}` }
      }
      continue
    }
    if (a.startsWith("-")) continue
    positional.push(a)
  }
  const [templateLabel = "", ref = ""] = positional
  if (!templateLabel || !ref) {
    return { ok: false, error: "Flow run requires both template label and target ref." }
  }
  return { ok: true, templateLabel, ref, harness, model, effort, steps }
}

export function extractHarnessCommand(lines: readonly RunLine[]): string {
  let start = -1
  for (let i = lines.length - 1; i >= 0; i--) {
    if (/harness command:\s*\S/.test(lines[i]?.text ?? "")) {
      start = i
      break
    }
  }
  if (start < 0) return ""
  const first = (lines[start]?.text ?? "").replace(/^.*harness command:\s*/, "")
  let cmd = first.trimEnd()
  const unbalanced = (s: string) => (s.match(/'/g) ?? []).length % 2 === 1
  for (let i = start + 1; i < lines.length && unbalanced(cmd); i++) {
    cmd += `\n${lines[i]?.text ?? ""}`
  }
  return cmd.trim()
}
```

Update `web/src/lib/api.ts` (`worktree_ref?: string | null` on `Run`, query params on `api.runs` and `api.flows`) and `web/src/lib/queries.ts` (`useRuns(opts)` and `useFlows(worktree, opts)`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd web && npx vitest run src/lib/runs.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/api.ts web/src/lib/queries.ts web/src/lib/runs.ts web/src/lib/runs.test.ts
git commit -m "feat(web): add worktree_ref API types, filter params, and command parsers"
```

---

### Task 4: `RunRerunMenu` Split Button, `EditCommandDialog` (+ Flow Wizard Handoff) & `Resume ▾` Split Button

**Files:**
- Create: `web/src/components/RunRerunMenu.tsx`
- Create: `web/src/components/RunRerunMenu.test.tsx`
- Modify: `web/src/components/RunActions.tsx:35-105` (collapse `variant="outline"` of `RunResumeActions` into `Resume ▾` split button)
- Modify: `web/src/components/FlowWizard.tsx:22-55` (accept optional `initialSteps`, `initialHarness`, `initialModel`, `initialEffort` props so `EditCommandDialog` can pre-seed `FlowWizard`)

**Interfaces:**
- Consumes: `parseWorkagentCommand`, `parseFlowRunArgs`, `extractHarnessCommand`, `buildRerunArgs`, `needsConfirm`, `commandAction`, `commandLabel` from `@/lib/runs`; `Popover`, `PopoverTrigger`, `PopoverContent` from `@/components/ui/popover`; `ActionDialog` from `@/components/LinkDialogs`; `FlowWizard` from `@/components/FlowWizard`.
- Produces:
  - `RunRerunMenu({ run, lines, isRunning }: { run: RunDetail; lines: RunLine[]; isRunning: boolean })`
  - `FlowWizard` optional initial override props: `initialSteps?: FlowStep[]`, `initialHarness?: string`, `initialModel?: string`, `initialEffort?: string`.

- [ ] **Step 1: Write failing tests in `web/src/components/RunRerunMenu.test.tsx`**

```tsx
import { describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { RunRerunMenu } from "./RunRerunMenu"
import type { RunDetail } from "@/lib/api"

const baseRun: RunDetail = {
  id: "db-42",
  command: "review",
  args: ["github:o/r#1"],
  state: "failed",
  exit_code: 1,
  truncated: false,
  created: 1700000000,
  target: "review:github:o/r#1",
  session_file: "",
  transcript_ready: false,
  session_type: "review",
  worktree: "/tmp/wt",
  last_seq: 1,
  lines: [],
}

function renderMenu(run: RunDetail, isRunning = false) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <RunRerunMenu run={run} lines={run.lines} isRunning={isRunning} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe("RunRerunMenu", () => {
  it("shows Re-run split button for failed runs and exposes Edit & Copy in dropdown", async () => {
    renderMenu(baseRun, false)
    expect(screen.getByRole("button", { name: /^Re-run$/i })).toBeEnabled()
    fireEvent.click(screen.getByRole("button", { name: /more re-run options/i }))
    expect(await screen.findByRole("menuitem", { name: /Edit & Re-run/i })).toBeInTheDocument()
    expect(screen.getByRole("menuitem", { name: /Copy workagent command/i })).toBeInTheDocument()
    expect(screen.queryByRole("menuitem", { name: /Start in terminal/i })).not.toBeInTheDocument()
  })

  it("shows Start in terminal and Copy harness command only when harness command exists in log", async () => {
    renderMenu({ ...baseRun, lines: [{ seq: 1, text: "harness command: cd /wt && omp 'hi'" }] }, false)
    fireEvent.click(screen.getByRole("button", { name: /more re-run options/i }))
    expect(await screen.findByRole("menuitem", { name: /Start in terminal/i })).toBeInTheDocument()
    expect(screen.getByRole("menuitem", { name: /Copy harness command/i })).toBeInTheDocument()
  })

  it("shows compact actions menu without Re-run primary button while running", async () => {
    renderMenu({ ...baseRun, state: "running" }, true)
    expect(screen.queryByRole("button", { name: /^Re-run$/i })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /more run actions/i }))
    expect(await screen.findByRole("menuitem", { name: /Copy workagent command/i })).toBeInTheDocument()
  })

  it("opens Edit & Re-run dialog and shows Open in Flow Wizard for flow run", async () => {
    const flowRun: RunDetail = {
      ...baseRun,
      command: "flow",
      args: ["run", "tpl_a", "github:o/r#1"],
    }
    renderMenu(flowRun, false)
    fireEvent.click(screen.getByRole("button", { name: /more re-run options/i }))
    fireEvent.click(await screen.findByRole("menuitem", { name: /Edit & Re-run/i }))
    await waitFor(() => {
      expect(screen.getByLabelText(/Command/i)).toHaveValue("workagent flow run tpl_a github:o/r#1")
    })
    expect(screen.getByRole("button", { name: /Open in Flow Wizard/i })).toBeInTheDocument()
  })
})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd web && npx vitest run src/components/RunRerunMenu.test.tsx`
Expected: FAIL (`RunRerunMenu` does not exist).

- [ ] **Step 3: Implement `RunRerunMenu.tsx`, update `RunActions.tsx`, and add initial override props to `FlowWizard.tsx`**

Implement:
- `web/src/components/RunRerunMenu.tsx`:
  - Renders either the compact `⋮` Popover trigger (when `isRunning`) or the `Re-run ▾` split button (when terminal).
  - Dropdown items use `role="menuitem"`, keyboard-accessible focus, and close on select:
    - `Edit & Re-run…` (terminal runs)
    - `Copy workagent command` (always enabled)
    - Conditional separator + `Start in terminal` + `Copy harness command` (only when `extractHarnessCommand(lines)` is non-empty)
  - `EditCommandDialog` validates via `parseWorkagentCommand`, displays inline error text on parse or server failure, submits via `useCreateRun()`, and renders `Open in Flow Wizard` when `command === "flow" && args[0] === "run"` (handling missing template or invalid `--steps` JSON with a toast error).
- `web/src/components/RunActions.tsx`:
  - For `variant="outline"`, render `Resume in terminal` primary button + `▾` Popover trigger containing `Copy resume command` (disabled with tooltip when `!canCopy`). Keep `variant="icon"` unchanged for `RunsTable`.
- `web/src/components/FlowWizard.tsx`:
  - Accept optional `initialSteps`, `initialHarness`, `initialModel`, `initialEffort` props to seed `useState` defaults when opened from `RunRerunMenu`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd web && npx vitest run src/components/RunRerunMenu.test.tsx src/components/FlowWizard.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/RunRerunMenu.tsx web/src/components/RunRerunMenu.test.tsx web/src/components/RunActions.tsx web/src/components/FlowWizard.tsx
git commit -m "feat(web): add unified Re-run split menu, Edit & Re-run dialog, and Resume split button"
```

---

### Task 5: Decluttered `RunDetail.tsx` Redesign

**Files:**
- Modify: `web/src/pages/RunDetail.tsx`
- Modify: `web/src/pages/RunDetail.test.tsx`

**Interfaces:**
- Consumes: `RunRerunMenu` from `@/components/RunRerunMenu`, `RunResumeActions` from `@/components/RunActions`, `getVerbose` from `@/lib/settings`, `run.parent_run_id`, `run.worktree_ref`.
- Produces: Decluttered Run page with breadcrumb (`← Parent run`, `Workspace`), clean header, compact metadata strip + collapsible `Command & details` disclosure, no `"Same worktree runs"`, no `"All runs"`, no standalone `Start in terminal | Copy`, and verbose-only SSE footer.

- [ ] **Step 1: Update and add failing tests in `web/src/pages/RunDetail.test.tsx`**

Add tests asserting:
- `"Same worktree runs"` and `"All runs"` links are NOT rendered.
- When `parent_run_id` is set, a link `Parent run <shortId>` points to `/runs/<parent_run_id>`.
- When `worktree_ref` is set, a link `Workspace: <worktree_ref>` points to `/worktrees/<encoded>`.
- `Command & details` is collapsed by default; clicking it reveals the full `workagent ...` command and transcript path.
- `Re-run` button is visible for `failed` and `succeeded` runs (not only `needs_input`).
- SSE footer is hidden when `getVerbose()` is false.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd web && npx vitest run src/pages/RunDetail.test.tsx`
Expected: FAIL on the new assertions.

- [ ] **Step 3: Refactor `web/src/pages/RunDetail.tsx`**

Apply the decluttered layout from Spec §3.1:
- Remove `RunHarnessCommandAction` (now inside `RunRerunMenu`), `Same worktree runs`, `All runs`, and `handleRerun` (delegated to `RunRerunMenu`).
- Render top breadcrumb bar when `run.parent_run_id || run.worktree_ref`.
- Render clean `PageHeader` with `title={`${runKind(run.command, run.args, run.session_type)} · ${shortId(runId)}`}`, concise single-line `description`, and compact `actions` (`Cancel` when running, `RunRerunMenu`, `RunResumeActions` when `run.session_file`, `Open in Gemini Web` when `safeChatUrl`).
- Render quiet single-line metadata strip (`RunStateBadge`, exit code, model/effort, tokens/cost, truncation pill, and `Command & details` toggle button) + collapsible details panel with copyable command and transcript path.
- Gate the SSE footer behind `getVerbose()`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd web && npx vitest run src/pages/RunDetail.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/pages/RunDetail.tsx web/src/pages/RunDetail.test.tsx
git commit -m "feat(web): redesign RunDetail page with breadcrumb, collapsible details, and unified actions"
```

---

### Task 6: Worktree `SearchableSelect` & Soft-Deleted Visibility on `Runs.tsx` and `Flows.tsx`

**Files:**
- Modify: `web/src/pages/Runs.tsx`
- Modify: `web/src/pages/Flows.tsx`
- Modify: `web/src/pages/Runs.test.tsx`

**Interfaces:**
- Consumes: `useRuns({ worktree, includeDeleted })`, `useFlows(worktree, { includeDeleted })`, `useLinks({ includeDeleted: true })`, `SearchableSelect`.
- Produces: Worktree dropdown on `Runs.tsx` (`?worktree=`) matching `worktree_ref` directly (with `?target=` backward compatibility), `<ref> (deleted)` option labels on both `Runs.tsx` and `Flows.tsx`, and automatic `include_deleted=true` when a worktree filter is active.

- [ ] **Step 1: Write failing tests in `web/src/pages/Runs.test.tsx`**

Add tests asserting:
- Unfiltered `Runs` calls `api.runs` without `includeDeleted: true`.
- Selecting a soft-deleted worktree (`wt-del (deleted)`) from the worktree dropdown sets `?worktree=wt-del` (stripped of ` (deleted)`), calls `api.runs({ worktree: "wt-del", includeDeleted: true })`, and displays runs matching `worktree_ref === "wt-del"` including parent runs.
- Legacy `?target=wt-del` URL param still passes `includeDeleted: true` and filters runs.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd web && npx vitest run src/pages/Runs.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement worktree dropdown & soft-deleted handling in `Runs.tsx` and `Flows.tsx`**

Add a shared helper (or small inline helper in `Runs.tsx` and `Flows.tsx`):
```ts
const DELETED_SUFFIX = " (deleted)"
function stripDeletedSuffix(option: string): string {
  return option.endsWith(DELETED_SUFFIX)
    ? option.slice(0, -DELETED_SUFFIX.length)
    : option
}
```
- In `Runs.tsx`:
  - Read `worktreeFilter = (params.get("worktree") ?? "").trim()` and `target = (params.get("target") ?? "").trim()`.
  - Call `useRuns({ worktree: worktreeFilter || undefined, includeDeleted: Boolean(worktreeFilter || target) })`.
  - Call `useLinks({ includeDeleted: true })` to build `worktreeOptions` (`(all worktrees)`, live `ref_key`s sorted, then deleted `ref_key + " (deleted)"` sorted).
  - Render `SearchableSelect` in the filter bar; on change, set `?worktree=<stripped>` and delete legacy `?target`.
  - In `filterRuns`, when `worktreeFilter` is set, match `r.worktree_ref === worktreeFilter` (falling back to `r.target`/`r.args` only when legacy `target` is used).
- In `Flows.tsx`:
  - Pass `{ includeDeleted: Boolean(worktreeFilter) }` to `useFlows(worktreeFilter || undefined, { includeDeleted: Boolean(worktreeFilter) })`.
  - Build `worktreeOptions` from `useLinks({ includeDeleted: true })` + current flow `worktree_ref`s, labeling soft-deleted worktrees with ` (deleted)` and stripping the suffix on select.

- [ ] **Step 4: Run full frontend & backend verification gates**

Run:
```bash
uv run pytest -q
cd web && npm test && npm run typecheck && npm run lint && npm run build
```
Expected: All backend tests, frontend tests, typecheck, lint, and production build PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/pages/Runs.tsx web/src/pages/Flows.tsx web/src/pages/Runs.test.tsx
git commit -m "feat(web): add worktree filter with soft-deleted support to Runs and Flows"
```
