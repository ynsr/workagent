# Pipeline Web UI Control Plane Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (**Native** approach — explicitly selected by the user) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the dedicated `workagent pipeline` Web UI control plane (Pipelines list/detail, collapsible wave accordion with #364 retry lineage, native SVG DAG overview, inline recovery & gate approval, visual builder with synced JSON/YAML & `--dry-run` preview, Pipeline Templates CRUD tab, and bidirectional orchestrator run linking).

**Architecture:** Minimal read-only backend enrichments in `src/workagent/pipeline_read.py`, `store_pipelines.py`, and `web_pipelines_routes.py` expose aggregate wave/item counts, `parent_run_id` filtering, inlined #364 `step_attempts` flow lineage, coordinator log tail, and JSON/YAML spec parsing. The React 18 frontend reuses the existing global `/api/events` CDC SSE stream (`useServerEvents.ts`), TanStack Query SWR hooks, `ArtifactReaderDialog` (#300), `FlowStepper` (#364), `SortableList`, and strict `web/DESIGN.md` primitives with zero new npm dependencies.

**Tech Stack:** Python `>=3.10`, FastAPI, SQLite WAL, PyYAML, pytest · React 18, TypeScript `~5.9.2`, Vite 7, TanStack Query v5, Radix Accordion/Tabs/Dialog/Popover/Tooltip, `@dnd-kit/*`, `@mynaui/icons-react`, `react-markdown`, `sonner`, Vitest + Testing Library.

**Spec:** [2026-12-25-pipeline-web-ui-design.md](../specs/2026-12-25-pipeline-web-ui-design.md)

**Execution Method:** Native (`superpowers:executing-plans`)

## Global Constraints

- **Zero new npm dependencies** — reuse packages already in `web/package.json`.
- **Zero business logic in frontend** — validation, YAML parsing, flow-attempt enrichment, and preflight collision checks live in Python.
- **`web/DESIGN.md` strict compliance** — semantic `--status-*` tokens, `StatusGlyph`/`StatusLabel`, `Button`/`Pressable`/`Tooltip`, `tabular-nums` for counts/durations/timestamps, sentence case everywhere, zero raw `<button>` outside `web/src/components/ui/`, zero hardcoded hex/RGB, zero `uppercase`, motion `<=150ms` transform/opacity only with reduced-motion support.
- **Strict destructive confirmations** — `useConfirm()` with `force: true` (no `"Don't ask again"` opt-out checkbox) on `Cancel` pipeline, `Delete` pipeline, and `Delete` pipeline template, naming the target and consequence.
- **File size budget** — every new or rewritten source file targets `<=500` lines (split by responsibility).
- **Testing & isolation** — backend tests use `tests/conftest.py` isolated config (never touch real `~/.config/workagent/`); frontend tests colocated as `*.test.{ts,tsx}`.

## Review Focus

1. **Stale/deleted foreign references (`flow_id`, `run_id`, `parent_run_id`)** — When a linked flow or run row no longer exists in SQLite, `GET /api/pipelines/{id}` must return `null` for `item.flow` / `item.run` / `parent_run` rather than crashing with 500. *(Pinned in Task 1)*
2. **Missing coordinator log file & tail clamping** — `GET /api/pipelines/{id}/log` must return `200 {lines: [], exists: false}` before the coordinator writes a log file, clamp `tail` to `1..2000`, and return `404` for unknown pipelines. *(Pinned in Task 2)*
3. **Invalid or empty JSON/YAML in Builder tab switch** — Switching from the JSON/YAML tab back to Visual Builder with malformed syntax or a schema error must display the backend error inline and refuse to overwrite valid builder state. *(Pinned in Task 7)*
4. **Mutual exclusion in `PipelineRetryDialog`** — Selecting **Fresh linked retry** (`fresh_retry: true`) must disable/clear the steer prompt and never send both `fresh_retry: true` and non-empty `prompt` (which the backend rejects with `400`). *(Pinned in Task 5)*
5. **Strict no-opt-out confirmation on `Cancel`/`Delete`** — Cancelling or deleting a pipeline or deleting a pipeline template must pass `force: true` to `useConfirm()` so no opt-out checkbox appears even if the user previously opted out of other actions. *(Pinned in Tasks 4, 5, 8)*

---

### Task 1: Backend pipeline list/detail read-enrichment & `parent_run_id` filter

**Files:**
- Create: `src/workagent/pipeline_read.py`
- Modify: `src/workagent/store_pipelines.py` (add `parent_run_id: int | None = None` param to `list_pipelines`)
- Modify: `src/workagent/web_pipelines_routes.py` (wire `parent_run_id` query param + `pipeline_read` enrichers)
- Test: `tests/test_webapp_pipelines.py`

**Interfaces:**
- Consumes: `store_sqlite.db_path()`, `store_sqlite.connect()`, `store_flows.enrich_flows_with_runs(db, flows)`, `store_pipelines.list_pipelines()`
- Produces:
  - `store_pipelines.list_pipelines(*, status: str | None = None, parent_run_id: int | None = None, limit: int = 50, db: Path | None = None) -> list[dict[str, Any]]`
  - `pipeline_read.enrich_pipeline_list(pipelines: list[dict[str, Any]], *, db: Path | None = None) -> list[dict[str, Any]]` adding `wave_count`, `completed_waves`, `item_count`, `done_items`, `failed_items`, `running_items`, `repos`
  - `pipeline_read.enrich_pipeline_detail(pipeline: dict[str, Any], *, db: Path | None = None) -> dict[str, Any]` adding `item.flow`, `item.run`, and `parent_run` (each `dict | None`)

- [ ] **Step 1: Write failing tests in `tests/test_webapp_pipelines.py`**

```python
def test_list_pipelines_enrichment_and_parent_run_filter(isolated_config, tmp_path):
    from workagent import store, webapp
    from fastapi.testclient import TestClient

    client = TestClient(webapp.create_app())
    p1 = store.create_pipeline(
        name="parented",
        spec={"name": "parented", "waves": []},
        waves=[
            {"wave_index": 0, "name": "w0"},
            {"wave_index": 1, "name": "w1"},
        ],
        items=[
            {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r1", "repo_key": "org/b"},
            {"item_id": "b", "wave_index": 1, "kind": "action", "ref": "r2", "repo_key": "org/a"},
        ],
        edges=[],
        parent_run_id=42,
    )
    store.update_pipeline_wave(p1["id"], 0, status="done")
    store.update_pipeline_item(p1["id"], "a", status="done")
    store.update_pipeline_item(p1["id"], "b", status="running")

    resp = client.get("/api/pipelines?parent_run_id=42")
    assert resp.status_code == 200
    rows = resp.json()["pipelines"]
    assert len(rows) == 1
    row = rows[0]
    assert row["wave_count"] == 2
    assert row["completed_waves"] == 1
    assert row["item_count"] == 2
    assert row["done_items"] == 1
    assert row["running_items"] == 1
    assert row["failed_items"] == 0
    assert row["repos"] == ["org/a", "org/b"]


def test_get_pipeline_detail_handles_missing_foreign_refs(isolated_config):
    from workagent import store, webapp
    from fastapi.testclient import TestClient

    client = TestClient(webapp.create_app())
    p = store.create_pipeline(
        name="dangling",
        spec={"name": "dangling", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[{"item_id": "a", "wave_index": 0, "kind": "flow", "ref": "r1"}],
        edges=[],
        parent_run_id=99999,
    )
    store.update_pipeline_item(p["id"], "a", flow_id=99999, run_id=99999)

    resp = client.get(f"/api/pipelines/{p['id']}")
    assert resp.status_code == 200
    detail = resp.json()["pipeline"]
    assert detail["parent_run"] is None
    assert detail["items"][0]["flow"] is None
    assert detail["items"][0]["run"] is None
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/test_webapp_pipelines.py -k "enrichment or dangling" -v`
Expected: FAIL (`wave_count` / `parent_run` missing).

- [ ] **Step 3: Implement `parent_run_id` filter in `store_pipelines.py` and read-enrichment in `src/workagent/pipeline_read.py`**

- In `store_pipelines.list_pipelines`: build parameterized `WHERE` clauses from optional `status` and `parent_run_id`.
- In `src/workagent/pipeline_read.py` (~120 lines):
  - `enrich_pipeline_list`: two batched `SELECT` queries (`pipeline_waves`, `pipeline_items` filtered by `pipeline_id IN (...)`) aggregating counts and sorted distinct non-empty `repo_key` values.
  - `enrich_pipeline_detail`: batched `SELECT` on `flows` (then `store_flows.enrich_flows_with_runs(path, flow_rows)` where `path: Path`) and batched `SELECT` on `runs` using real schema columns (`id, command, state, worktree_ref, created_at, finished_at, exit_code, harness_name, session_type, metadata`) for all item `run_id`s + `pipeline["parent_run_id"]` (extracting `conversation_id` from `metadata` JSON). Missing IDs map cleanly to `None`.
- In `web_pipelines_routes.py`: call `pipeline_read.enrich_pipeline_list` on `GET /api/pipelines` (adding `parent_run_id: int | None = Query(None)`) and `pipeline_read.enrich_pipeline_detail` on `GET /api/pipelines/{pipeline_id}`.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_webapp_pipelines.py tests/test_store_pipelines.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/pipeline_read.py src/workagent/store_pipelines.py src/workagent/web_pipelines_routes.py tests/test_webapp_pipelines.py
git commit -m "[370] Add read-only pipeline list/detail enrichment and parent_run_id filter"
```

---

### Task 2: Backend coordinator log tail & JSON/YAML spec parser endpoints + API docs

**Files:**
- Modify: `src/workagent/pipeline_spec.py` (extract `parse_spec_text(raw_text: str) -> dict[str, Any]` from `load_spec_from_file`)
- Modify: `src/workagent/web_pipelines_routes.py`
- Modify: `web/API_CONTRACT.md`
- Modify: `web/FEATURE_INVENTORY.md`
- Test: `tests/test_webapp_pipelines.py`

**Interfaces:**
- Consumes: `pipeline_outputs.pipeline_log_path(pipeline_id)`, `pipeline_spec.parse_spec_text(raw_text)`, `pipeline_spec.normalize_and_validate_spec(data)`
- Produces:
  - `GET /api/pipelines/{pipeline_id}/log?tail=200` → `200 {"pipeline_id": str, "lines": list[str], "truncated": bool, "exists": bool}` (`404` unknown)
  - `POST /api/pipelines/parse-spec` body `{"text": str}` → `200 {"spec": dict, "normalized": dict}` (`400` invalid)

- [ ] **Step 1: Write failing tests in `tests/test_webapp_pipelines.py`**

```python
def test_pipeline_log_missing_existing_and_404(isolated_config):
    from workagent import pipeline_outputs, store, webapp
    from fastapi.testclient import TestClient

    client = TestClient(webapp.create_app())
    assert client.get("/api/pipelines/pipe_missing/log").status_code == 404

    p = store.create_pipeline(
        name="logtest",
        spec={"name": "logtest", "waves": []},
        waves=[],
        items=[],
        edges=[],
    )
    r0 = client.get(f"/api/pipelines/{p['id']}/log")
    assert r0.status_code == 200
    assert r0.json() == {"pipeline_id": p["id"], "lines": [], "truncated": False, "exists": False}

    log_path = pipeline_outputs.pipeline_log_path(p["id"])
    log_path.write_text("\n".join(f"line-{i}" for i in range(10)) + "\n", encoding="utf-8")
    r1 = client.get(f"/api/pipelines/{p['id']}/log?tail=3")
    assert r1.status_code == 200
    body = r1.json()
    assert body["exists"] is True
    assert body["truncated"] is True
    assert body["lines"] == ["line-7", "line-8", "line-9"]


def test_parse_spec_json_yaml_and_errors(isolated_config):
    from workagent import webapp
    from fastapi.testclient import TestClient

    client = TestClient(webapp.create_app())
    yaml_text = "name: demo\nwaves:\n  - name: w0\n    items:\n      - id: a\n        kind: action\n        action: review\n        ref: org/repo#1\n"
    r_ok = client.post("/api/pipelines/parse-spec", json={"text": yaml_text})
    assert r_ok.status_code == 200
    assert r_ok.json()["normalized"]["name"] == "demo"

    assert client.post("/api/pipelines/parse-spec", json={"text": ""}).status_code == 400
    assert client.post("/api/pipelines/parse-spec", json={"text": ":::bad:::"}).status_code == 400
    assert client.post("/api/pipelines/parse-spec", json={"text": "- a\n- b\n"}).status_code == 400
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/test_webapp_pipelines.py -k "log_missing or parse_spec" -v`
Expected: FAIL (`404` / `405`).

- [ ] **Step 3: Implement routes in `web_pipelines_routes.py` and update `web/API_CONTRACT.md` & `web/FEATURE_INVENTORY.md`**

- `POST /api/pipelines/parse-spec`: read `text` string, call `ps.parse_spec_text(text)` and `ps.normalize_and_validate_spec(data)`, return `{"spec": data, "normalized": norm}`. Catch `ps.PipelineSpecError` and raise `_err(400, "invalid_spec", str(exc))`.
- `GET /api/pipelines/{pipeline_id}/log`: validate pipeline exists (`404`), clamp `tail: int = Query(200, ge=1, le=2000)`, read lines with `errors="replace"`, slice last `tail`.
- Document both endpoints plus Task 1 enrichments in `web/API_CONTRACT.md` and note Web UI coverage in `web/FEATURE_INVENTORY.md`.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_webapp_pipelines.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/web_pipelines_routes.py web/API_CONTRACT.md web/FEATURE_INVENTORY.md tests/test_webapp_pipelines.py
git commit -m "[370] Add pipeline log tail and parse-spec REST endpoints"
```

---

### Task 3: Frontend API types, TanStack Query hooks, pipeline helpers & CDC SSE wiring

**Files:**
- Modify: `web/src/lib/api.ts`
- Modify: `web/src/lib/queries.ts`
- Create: `web/src/lib/pipelines.ts`
- Modify: `web/src/hooks/useServerEvents.ts`
- Create: `web/src/lib/pipelines.test.ts`
- Create: `web/src/hooks/useServerEvents.test.ts`

**Interfaces:**
- Consumes: `api` fetch helper in `web/src/lib/api.ts`, `queryKeys` in `web/src/lib/queries.ts`, `StatusTone` from `web/src/components/StatusGlyph.tsx`
- Produces:
  - Types: `PipelineSummary`, `PipelineDetail`, `PipelineWave`, `PipelineItem`, `PipelineEdge`, `PipelineTemplate`, `PipelinePreflightResult`, `PipelineLogResponse`, `PipelineParseSpecResponse`
  - Query hooks: `usePipelines(filters?)`, `usePipeline(id)`, `usePipelineLog(id, enabled?)`, `usePipelineTemplates()`, plus mutation hooks (`useCreatePipeline`, `usePausePipeline`, `useResumePipeline`, `useRetryPipeline`, `useSkipPipelineItem`, `useCancelPipeline`, `useApprovePipelineGate`, `useDeletePipeline`, `useCreatePipelineTemplate`, `useUpdatePipelineTemplate`, `useDeletePipelineTemplate`)
  - Helpers in `web/src/lib/pipelines.ts`: `pipelineStatusMeta(status) -> { tone: StatusTone; label: string }`, `formatPipelineElapsed(startedAt, finishedAt, nowMs?) -> string`, `isPipelineActive(status) -> boolean`, `isPipelineTerminal(status) -> boolean`

- [ ] **Step 1: Write failing tests for `pipelines.ts` and CDC SSE invalidations**

```ts
// web/src/lib/pipelines.test.ts
import { describe, expect, it } from "vitest"
import { formatPipelineElapsed, isPipelineActive, pipelineStatusMeta } from "./pipelines"

describe("pipelines helpers", () => {
  it("maps statuses to DESIGN.md tones and sentence-case labels", () => {
    expect(pipelineStatusMeta("waiting_approval")).toEqual({ tone: "needs-you", label: "Waiting gate" })
    expect(pipelineStatusMeta("running")).toEqual({ tone: "working", label: "Running" })
    expect(pipelineStatusMeta("done")).toEqual({ tone: "done", label: "Done" })
    expect(pipelineStatusMeta("failed")).toEqual({ tone: "failed", label: "Failed" })
    expect(pipelineStatusMeta("skipped")).toEqual({ tone: "cancelled", label: "Skipped" })
  })

  it("computes elapsed duration cleanly", () => {
    expect(formatPipelineElapsed("2026-12-25T00:00:00Z", "2026-12-25T00:02:05Z")).toBe("2m 5s")
    expect(formatPipelineElapsed(null, null)).toBe("—")
  })

  it("classifies active vs terminal statuses", () => {
    expect(isPipelineActive("waiting_approval")).toBe(true)
    expect(isPipelineActive("done")).toBe(false)
  })
})
```

In `useServerEvents.test.ts`, assert that CDC events for `pipelines`, `pipeline_waves`, and `pipeline_items` invalidate `["pipelines"]`, and `pipeline_templates` invalidates `["pipeline-templates"]`.

- [ ] **Step 2: Run tests to verify failure**

Run: `cd web && npx vitest run src/lib/pipelines.test.ts src/hooks/useServerEvents.test.ts`
Expected: FAIL (`pipelines.ts` missing / queries not invalidated).

- [ ] **Step 3: Implement API methods, query keys/hooks, `pipelines.ts`, and `useServerEvents.ts` cases**

- Add `case "pipelines": case "pipeline_waves": case "pipeline_items":` → `scheduleInvalidate(["pipelines"])` and `case "pipeline_templates":` → `scheduleInvalidate(queryKeys.pipelineTemplates)` in `useServerEvents.ts` (plus reconnect invalidation in `onOpen`).
- Poll `/api/pipelines` at `15_000ms` when SSE disconnected or any row is active, else `60_000ms`.

- [ ] **Step 4: Run tests to verify pass**

Run: `cd web && npx vitest run src/lib/pipelines.test.ts src/hooks/useServerEvents.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/api.ts web/src/lib/queries.ts web/src/lib/pipelines.ts web/src/lib/pipelines.test.ts web/src/hooks/useServerEvents.ts web/src/hooks/useServerEvents.test.ts
git commit -m "[370] Add pipeline API client, query hooks, helpers, and CDC SSE wiring"
```

---

### Task 4: Pipelines List page (`Pipelines.tsx`)

**Files:**
- Create: `web/src/pages/Pipelines.tsx`
- Create: `web/src/pages/Pipelines.test.tsx`

**Interfaces:**
- Consumes: `usePipelines`, `usePausePipeline`, `useResumePipeline`, `useApprovePipelineGate`, `useDeletePipeline`, `useActiveRepo`, `useConfirm`, `StatusLabel`, `PageHeader`, `Tooltip`, `Button`
- Produces: `export function Pipelines()`

- [ ] **Step 1: Write failing tests in `web/src/pages/Pipelines.test.tsx`**
  - Renders active, waiting-gate, done, and failed pipelines with status glyphs, wave progress (`1 / 3 waves`), elapsed `tabular-nums`, and repo badges.
  - Clicking **Delete** on a terminal pipeline calls `useConfirm()` with `force: true` and names the pipeline ID/name.
  - Status tab filter passes `?status=` query param; empty state renders CTA link to `/pipelines/new`.
- [ ] **Step 2: Run test to verify failure**

Run: `cd web && npx vitest run src/pages/Pipelines.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `web/src/pages/Pipelines.tsx` (<=350 lines)**
  - Shared divided list surface (`divide-y divide-border/70`), fixed status glyph slot, reserved trailing hover/focus action slot, `RefreshOverlay`, `TableSkeleton`, `ErrorState`, `EmptyState`.
  - Zero raw `<button>`, zero hardcoded hex, zero `uppercase`.
- [ ] **Step 4: Run test to verify pass**

Run: `cd web && npx vitest run src/pages/Pipelines.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/pages/Pipelines.tsx web/src/pages/Pipelines.test.tsx
git commit -m "[370] Add Pipelines list page with status glyphs, progress, and inline actions"
```

---

### Task 5: Pipeline Detail page, Wave Accordion, Item Row (#364 lineage) & Recovery Controls

**Files:**
- Create: `web/src/components/PipelineRetryDialog.tsx`
- Create: `web/src/components/PipelineLogDrawer.tsx`
- Create: `web/src/components/PipelineItemRow.tsx`
- Create: `web/src/components/PipelineWaveAccordion.tsx`
- Create: `web/src/pages/PipelineDetail.tsx`
- Create: `web/src/pages/PipelineDetail.test.tsx`

**Interfaces:**
- Consumes: `usePipeline`, `usePipelineLog`, `useArtifactDetail`, `ArtifactReaderDialog`, `FlowStepper`, `usePausePipeline`, `useResumePipeline`, `useRetryPipeline`, `useSkipPipelineItem`, `useCancelPipeline`, `useApprovePipelineGate`, `useDeletePipeline`, `useConfirm`, `Accordion`
- Produces:
  - `export function PipelineDetail()`
  - `export function PipelineWaveAccordion(props)`
  - `export function PipelineItemRow(props)`
  - `export function PipelineRetryDialog(props)`
  - `export function PipelineLogDrawer(props)`

- [ ] **Step 1: Write failing tests in `web/src/pages/PipelineDetail.test.tsx`**
  - Renders ordered waves in vertical accordion, shows `FlowStepper` with #364 `step_attempts` count, dependency chips (`← w0_i0`), and direct Workspace / PR / Run links.
  - **Approval gate banner**: renders primary **Approve gate** button when `status === "waiting_approval"` and calls `POST /approve-gate`.
  - **Retry mutual exclusion (Review Focus #4)**: opening `PipelineRetryDialog`, switching to **Fresh linked retry** disables the prompt input and submits `{ fresh_retry: true }` with no `prompt`.
  - **Strict confirm (Review Focus #5)**: **Cancel** and **Delete** call `useConfirm()` with `force: true`.
  - **Summary artifact**: clicking **View summary** opens `ArtifactReaderDialog` with `artifact={summaryArtifactQ.data?.artifact ?? null}` when `summary_artifact_id` is set (and disables with tooltip if deleted).
  - **State guards**: `Skip` is only enabled for items in `("pending", "failed", "paused")`; item `Retry` is only enabled when pipeline status is not in `("running", "pausing", "done", "waiting_approval")`.
  - **Orchestrator link**: renders link to `/runs/db-${parent_run_id}` when `parent_run_id` is set.
- [ ] **Step 2: Run test to verify failure**

Run: `cd web && npx vitest run src/pages/PipelineDetail.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement the 5 focused components (each <=300 lines)**
  - `PipelineRetryDialog.tsx`: two-mode radio/segmented toggle (**Resume harness chat** vs. **Fresh linked retry**), steer prompt textarea disabled & cleared when `fresh_retry` is selected.
  - `PipelineLogDrawer.tsx`: `Dialog` fetching `usePipelineLog(pipelineId, open)` with Refresh + Copy buttons.
  - `PipelineItemRow.tsx`: divided row with `StatusGlyph`, item ID, kind badge, target/repo, `← dep` chips, `FlowStepper` (when `item.flow` present), direct links, and `Retry`/`Skip` controls (Skip opens small inline reason popover/dialog).
  - `PipelineWaveAccordion.tsx`: `@radix-ui/react-accordion` expanding active/waiting/failed waves by default, showing wave hooks (`pre_wave`/`post_wave`, `hook_error`) and wave approval gate banner.
  - `PipelineDetail.tsx`: header, controls bar, optional supervising orchestrator bar, optional DAG toggle (wired in Task 6), `ArtifactReaderDialog`, `PipelineLogDrawer`, `PipelineRetryDialog`.
- [ ] **Step 4: Run test to verify pass**

Run: `cd web && npx vitest run src/pages/PipelineDetail.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/PipelineRetryDialog.tsx web/src/components/PipelineLogDrawer.tsx web/src/components/PipelineItemRow.tsx web/src/components/PipelineWaveAccordion.tsx web/src/pages/PipelineDetail.tsx web/src/pages/PipelineDetail.test.tsx
git commit -m "[370] Add Pipeline detail page, wave accordion, retry lineage, and recovery controls"
```

---

### Task 6: Native SVG/CSS Compact DAG Overview

**Files:**
- Create: `web/src/components/PipelineDagOverview.tsx`
- Create: `web/src/components/PipelineDagOverview.test.tsx`
- Modify: `web/src/pages/PipelineDetail.tsx` (render toggle button only when `edges.length > 0`)

**Interfaces:**
- Consumes: `waves: PipelineWave[]`, `items: PipelineItem[]`, `edges: PipelineEdge[]`, `onSelectItem: (item: PipelineItem) => void`
- Produces: `export function PipelineDagOverview(props)`

- [ ] **Step 1: Write failing tests in `web/src/components/PipelineDagOverview.test.tsx`**
  - Renders nodes grouped by `wave_index`, renders SVG `<path>` elements matching `edges.length`, and calls `onSelectItem` when a node button is clicked.
- [ ] **Step 2: Run test to verify failure**

Run: `cd web && npx vitest run src/components/PipelineDagOverview.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `PipelineDagOverview.tsx` (<=200 lines)**
  - Pure native CSS layout + SVG cubic Bézier connector overlay (computed from deterministic column/row coordinates — zero layout libs, zero hardcoded hex; uses `stroke="currentColor"` with semantic Tailwind text classes).
  - Node click triggers `onSelectItem`, expanding the target wave accordion and scrolling the row into view.
- [ ] **Step 4: Run tests to verify pass**

Run: `cd web && npx vitest run src/components/PipelineDagOverview.test.tsx src/pages/PipelineDetail.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/PipelineDagOverview.tsx web/src/components/PipelineDagOverview.test.tsx web/src/pages/PipelineDetail.tsx
git commit -m "[370] Add native SVG compact DAG overview for pipelines with edges"
```

---

### Task 7: Visual Pipeline Builder / Launcher with synced JSON/YAML tab & `--dry-run` preview

**Files:**
- Create: `web/src/components/PipelineTargetPicker.tsx`
- Create: `web/src/components/PipelineWaveEditor.tsx`
- Create: `web/src/pages/PipelineBuilder.tsx`
- Create: `web/src/pages/PipelineBuilder.test.tsx`

**Interfaces:**
- Consumes: `useStatusAll`, `useCandidatesPrs`, `useCandidatesIssues`, `useFlowTemplates`, `useActions`, `usePipelineTemplates`, `usePipeline`, `api.parsePipelineSpec`, `useCreatePipeline`, `useCreatePipelineTemplate`, `SortableList`, `Tabs`
- Produces: `export function PipelineBuilder()`

- [ ] **Step 1: Write failing tests in `web/src/pages/PipelineBuilder.test.tsx`**
  - Adds a wave and an item, clicks **Preview (`--dry-run`)**, asserts `POST /api/pipelines` called with `dry_run: true`, renders resolved wave summary and warnings.
  - **Invalid YAML/JSON sync (Review Focus #3)**: switches to **JSON / YAML** tab, enters invalid YAML, clicks **Apply to builder**, asserts error is displayed inline and builder state is preserved.
  - **Collision override**: simulates `409 target_collision`, shows collision error and explicit `force` checkbox before allowing relaunch with `force: true`.
  - **Load template**: `?template=demo` pre-populates waves/items from `usePipelineTemplates()`.
- [ ] **Step 2: Run test to verify failure**

Run: `cd web && npx vitest run src/pages/PipelineBuilder.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement the 3 components (each <=400 lines)**
  - `PipelineTargetPicker.tsx`: searchable popover combining worktrees, candidate PRs, candidate issues, and custom raw ref entry.
  - `PipelineWaveEditor.tsx`: `@dnd-kit` `SortableList` (`web/src/components/ui/sortable.tsx`) wave/item reordering, per-wave `on_failure`, approval gate toggle, `pre_wave`/`post_wave` hooks, item `kind`/`template`/`action`/`depends_on`/`extra_prompt`/`run_mode` fields.
  - `PipelineBuilder.tsx`: metadata header, **Visual Builder** | **JSON / YAML** tabs (`api.parsePipelineSpec`), **Load from template** / **Save as template**, **Preview (`--dry-run`)** panel, and **Launch pipeline** button.
- [ ] **Step 4: Run test to verify pass**

Run: `cd web && npx vitest run src/pages/PipelineBuilder.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/PipelineTargetPicker.tsx web/src/components/PipelineWaveEditor.tsx web/src/pages/PipelineBuilder.tsx web/src/pages/PipelineBuilder.test.tsx
git commit -m "[370] Add visual Pipeline Builder with JSON/YAML sync and dry-run preview"
```

---

### Task 8: Pipeline Templates management tab in Automation Library

**Files:**
- Create: `web/src/pages/PipelineTemplates.tsx`
- Create: `web/src/pages/PipelineTemplates.test.tsx`

**Interfaces:**
- Consumes: `usePipelineTemplates`, `useCreatePipelineTemplate`, `useUpdatePipelineTemplate`, `useDeletePipelineTemplate`, `api.parsePipelineSpec`, `useConfirm`
- Produces: `export function PipelineTemplates()`

- [ ] **Step 1: Write failing tests in `web/src/pages/PipelineTemplates.test.tsx`**
  - Lists templates with wave/item counts and **Launch** link to `/pipelines/new?template=<label>`.
  - Creates a template after validating spec via `parsePipelineSpec`.
  - **Strict confirm (Review Focus #5)**: **Delete** calls `useConfirm()` with `force: true` and names the template label.
- [ ] **Step 2: Run test to verify failure**

Run: `cd web && npx vitest run src/pages/PipelineTemplates.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `web/src/pages/PipelineTemplates.tsx` (<=320 lines)**
  - Shared divided list, New/Edit dialog with JSON/YAML spec textarea validated via `POST /api/pipelines/parse-spec`, `Delete` with `force: true` confirm.
- [ ] **Step 4: Run test to verify pass**

Run: `cd web && npx vitest run src/pages/PipelineTemplates.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/pages/PipelineTemplates.tsx web/src/pages/PipelineTemplates.test.tsx
git commit -m "[370] Add Pipeline Templates tab in Automation Library"
```

---

### Task 9: Navigation, Routing, Command Palette & Orchestrator Run Detail Linking

**Files:**
- Create: `web/src/components/LinkedPipelinesCard.tsx`
- Create: `web/src/components/LinkedPipelinesCard.test.tsx`
- Modify: `web/src/pages/RunDetail.tsx` (mount `<LinkedPipelinesCard runId={runId} />` unconditionally above the `hasAcp && viewMode === "structured"` branch so ACP/orchestrator runs always show it)
- Modify: `web/src/App.tsx` (`/pipelines`, `/pipelines/new`, `/pipelines/:pipelineId`, `/pipeline-templates` redirect)
- Modify: `web/src/components/layout/AppLayout.tsx` (`Pipelines` top-level sidebar item using `Layers` from `@/components/ui/icon` directly above `Runs & Flows`; keep `BOTTOM_NAV_ITEMS` at 6 items)
- Modify: `web/src/components/CommandPalette.tsx` (add `Pipelines`, `New Pipeline`, `Pipeline Templates` nav routes + `Create pipeline` quick action)
- Modify: `web/src/pages/AutomationLibrary.tsx` (add `Pipeline Templates` tab at `id: "pipeline-templates"`)
- Modify: `CHANGELOG.md` (single append-only `- ... [370]` line under `## Unreleased`)

**Interfaces:**
- Consumes: `usePipelines({ parent_run_id })`, `StatusGlyph`, `formatPipelineElapsed`, plus page exports from Tasks 4–8
- Produces: `export function LinkedPipelinesCard({ runId }: { runId: string | number })`

- [ ] **Step 1: Write failing test in `web/src/components/LinkedPipelinesCard.test.tsx`**
  - Renders `null` when no pipelines match `parent_run_id`.
  - Parses `"db-42"` to `42`, queries `usePipelines({ parent_run_id: 42 })`, and renders linked pipeline name, status glyph, wave count, and link to `/pipelines/:id`.
- [ ] **Step 2: Run test to verify failure**

Run: `cd web && npx vitest run src/components/LinkedPipelinesCard.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `LinkedPipelinesCard.tsx` (<=100 lines), mount in `RunDetail.tsx`, wire routes/sidebar/CommandPalette/AutomationLibrary, and add `CHANGELOG.md` line**
- [ ] **Step 4: Run full verification suite & DESIGN.md audit**

```bash
uv run pytest -q
cd web && npm test && npm run typecheck && npm run lint && npm run build
# Audit new UI files for raw <button>, hardcoded hex, and uppercase class:
rg -n "<button|#[0-9a-fA-F]{3,8}|\buppercase\b" \
  web/src/pages/Pipeline*.tsx web/src/components/Pipeline*.tsx web/src/components/LinkedPipelinesCard.tsx || true
```
Expected: All pytest, vitest, tsc, eslint, and vite build pass with zero errors; audit returns zero violations.

- [ ] **Step 5: Commit & open PR**

```bash
git add web/src/components/LinkedPipelinesCard.tsx web/src/components/LinkedPipelinesCard.test.tsx \
  web/src/pages/RunDetail.tsx web/src/App.tsx web/src/components/layout/AppLayout.tsx \
  web/src/components/CommandPalette.tsx web/src/pages/AutomationLibrary.tsx CHANGELOG.md
git commit -m "[370] Wire Pipelines navigation, templates tab, and RunDetail linking"
```
