# Pipeline Web UI Control Plane — Design Spec

**Issue:** `ynsr/workagent#370` (depends on `#365` merged; parallel with `#366` unmerged)
**Status:** Design approved (all deferred questions Q1–Q5 resolved interactively; execution method: **Native**)
**Scope:** Dedicated Web UI control plane for `workagent pipeline` plus minimal read-only backend enrichments in `store_pipelines.py` and `web_pipelines_routes.py`. Zero new npm dependencies.

---

## 1. Overview & Settled Decisions

`workagent pipeline` (#365) already provides the SQLite schema, coordinator engine, CLI, REST API (`/api/pipelines*`, `/api/pipeline-templates*`), and SQLite CDC triggers (`pipelines`, `pipeline_waves`, `pipeline_items`, `pipeline_templates`). This spec defines the Web UI counterpart obeying `web/DESIGN.md` and `web/design/03-workagent-application.md`.

### Goals
- List active, paused, waiting-approval, completed, failed, and cancelled pipelines with status glyphs, wave progress (`done/total`), elapsed time (`tabular-nums`), and repo badges.
- Inspect a pipeline's ordered **waves**, each item (`flow` or bare `action`), live step status, **linked GitLab-style retry lineage** from #364 (`step_attempts`), and explicit cross-wave DAG edges.
- Perform inline operational & recovery actions directly from the UI: `pause`, `resume`, `retry` (distinguishing in-place harness chat-resume vs. fresh linked retry), `skip`, `approve-gate`, `cancel`, and `delete` (strict confirmation on destructive actions with opt-out disabled).
- Link each item to its worktree workspace, PR/MR, active harness transcript, and the post-pipeline summary artifact (rendered inside the existing `ArtifactReaderDialog` from #300).
- Create, preview (`--dry-run`), and launch multi-wave pipelines from the UI, with Load/Save template support and a **Pipeline Templates** tab in `AutomationLibrary`.
- Link supervising Orchestrator runs (`parent_run_id`) bidirectionally between `RunDetail` and `PipelineDetail`, degrading gracefully until #366 lands.

### Non-Goals
- No changes to the pipeline coordinator execution semantics, DAG scheduling, or SQLite schema.
- No new npm dependencies (reuse `@radix-ui/react-accordion`, `@radix-ui/react-tabs`, `@dnd-kit/*`, `@mynaui/icons-react`, `react-markdown`, `sonner`, and pure native SVG/CSS for the compact DAG overview).
- No dedicated `/api/pipelines/:id/events` SSE stream (reuse global `/api/events` CDC SSE).
- No fabricated #366 orchestrator URI/watchdog UI controls; only optional read-only display slots when fields exist.

### Settled Design Decisions

| Question | Decision | Rationale |
| --- | --- | --- |
| **Q1 — Navigation** | **Dedicated top-level `Pipelines` sidebar item** (`/pipelines`, `/pipelines/:pipelineId`, `/pipelines/new`) right above `Runs & Flows`, plus `⌘K` Command Palette entries. Mobile `BottomNav` stays at 6 curated items. | Pipelines sit above individual flows/runs and need a dedicated detail & builder surface without crowding `Runs & Flows`. |
| **Q2 — Wave visualization** | **Vertical collapsible wave accordion** (`@radix-ui/react-accordion`) with shared divided item rows, inline dependency chips (`← w0_i0`), and a toggleable **Compact DAG Overview** (pure native SVG/CSS) shown when `edges.length > 0`. | Matches `web/DESIGN.md` ("peer items as a shared list with dividers"), scales to 5+ waves and narrow viewports, keeps inline `FlowStepper` + recovery legible. |
| **Q3 — Builder UX** | **Structured multi-wave form** (with `@dnd-kit` drag-handle reordering via existing `SortableList`) + synced **JSON / YAML** tab (parsed via backend `POST /api/pipelines/parse-spec`) + mandatory-visible `--dry-run` preflight preview before launch. | Serves both interactive point-and-click authoring and power-user YAML/JSON pasting with zero new frontend YAML parser dependencies. |
| **Q4 — Live updates** | **Reuse global `/api/events` CDC SSE stream** (`useServerEvents.ts`) for `pipelines`, `pipeline_waves`, `pipeline_items`, `pipeline_templates` + fallback polling (15s active / 60s SSE connected) + on-demand `GET /api/pipelines/{id}/log?tail=200`. | CDC triggers already exist in `store_sqlite.py:557-560` (`pipeline_edges` is immutable after create); reuses reconnect/debounce/SWR logic and avoids extra SSE connection overhead. |
| **Q5 — Templates** | **"Load from template" & "Save as template" in Builder** + **`Pipeline Templates` tab in `AutomationLibrary`** (`/library?tab=pipeline-templates`, alias `/pipeline-templates`). | Full UI parity with the existing `/api/pipeline-templates` CRUD API. |
| **Execution method** | **Native (`superpowers:executing-plans`)** | User explicitly selected Native execution after spec & plan review. |

---

## 2. Architecture & Data Flow

```text
SQLite (state.db)
  ├─ pipelines / pipeline_waves / pipeline_items / pipeline_edges / pipeline_templates
  ├─ flows / runs (linked via flow_id, run_id, parent_run_id)
  └─ CDC triggers ──► GET /api/events (existing SSE)
                           │
                           ▼
                    useServerEvents.ts ──► invalidates exact TanStack Query keys
                           │
                           ▼
FastAPI (web_pipelines_routes.py)
  ├─ GET  /api/pipelines?status=&parent_run_id=&limit=   (enriched counts + repos)
  ├─ POST /api/pipelines                                 (dry_run preview OR create + spawn)
  ├─ POST /api/pipelines/parse-spec                      (JSON/YAML parse + normalize, read-only)
  ├─ GET  /api/pipelines/{id}                            (enriched item flow/run + parent_run)
  ├─ GET  /api/pipelines/{id}/log?tail=200               (coordinator log tail, read-only)
  ├─ DELETE /api/pipelines/{id}                          (terminal only)
  ├─ POST /api/pipelines/{id}/{pause,resume,retry,skip,cancel,approve-gate}
  └─ CRUD /api/pipeline-templates[/{label}]
                           │
                           ▼
Frontend (React 18 + TanStack Query + web/DESIGN.md primitives)
  ├─ /pipelines                       Pipelines.tsx
  ├─ /pipelines/new                   PipelineBuilder.tsx
  ├─ /pipelines/:pipelineId           PipelineDetail.tsx
  ├─ /library?tab=pipeline-templates  PipelineTemplates.tsx
  └─ /runs/:runId                     RunDetail.tsx (+ LinkedPipelinesCard.tsx)
```

All business logic, spec validation, YAML parsing, flow-attempt enrichment, and preflight collision detection live in Python. The frontend is a thin, SWR-cached control plane that calls only `/api/*`.

---

## 3. Backend Read-Enrichment & API Extensions

Changes are strictly minimal, read-only additions to `src/workagent/store_pipelines.py` and `src/workagent/web_pipelines_routes.py` (keeping both files ≤500 lines; if `store_pipelines.py` nears 500 lines, place enrichment helpers in `src/workagent/pipeline_read.py` or keep it focused).

### 3.1 `GET /api/pipelines?status=<status>&parent_run_id=<int>&limit=50`
- Add optional query parameter `parent_run_id: int | None = Query(None)`.
- Extend each summary object returned by `store_pipelines.list_pipelines()` (via a single grouped SQL query per table, no N+1) with:
  ```json
  {
    "wave_count": 3,
    "completed_waves": 1,
    "item_count": 5,
    "done_items": 2,
    "failed_items": 1,
    "running_items": 1,
    "repos": ["owner/repo-a", "owner/repo-b"]
  }
  ```
- Non-empty distinct `repo_key` values sorted ascending. Empty pipelines return `0` counts and `repos: []`.

### 3.2 `GET /api/pipelines/{pipeline_id}`
- Keep all existing fields (`waves`, `items`, `edges`, `outputs`, `summary_artifact_id`, etc.).
- Add read-only enrichments:
  - For items with `flow_id != null`: fetch matching rows from `flows` (single query), run `store_flows.enrich_flows_with_runs(db: Path, flow_rows)`, and attach `item.flow` containing the enriched flow row (including `effective_steps`, `step_results`, `step_run_ids`, and #364 `step_attempts` retry lineage). If the flow row was deleted, `item.flow = null`.
  - For items with `run_id != null`: fetch matching rows from `runs` (single query using real `runs` schema columns: `id`, `command`, `state`, `worktree_ref`, `created_at`, `finished_at`, `exit_code`, `harness_name`, `session_type`, `metadata`) and attach `item.run = {"id": int, "state": str, "command": str, "worktree_ref": str, "harness_name": str, "session_type": str, "created_at": str, "finished_at": str, "exit_code": int | None, "conversation_id": str}` (where `conversation_id` is extracted from `metadata` JSON if present). `branch`/`pr_url` come from `item.outputs` or `item.flow.repo_snapshot` rather than `runs`. If missing, `item.run = null`.
  - When `pipeline.parent_run_id != null`: attach `pipeline.parent_run = {"id": int, "command": str, "state": str, "worktree_ref": str, "harness_name": str, "created_at": str, "finished_at": str}` (or `null` if missing).
- Note on `store_pipelines.py` line budget: `store_pipelines.py` is currently 473 lines. Put the read-enrichment helper (`enrich_pipeline_list`, `enrich_pipeline_detail`) in a new small module `src/workagent/pipeline_read.py` (~100 lines) called by `web_pipelines_routes.py` so `store_pipelines.py` only gets the `parent_run_id` filter (~10 lines).

### 3.3 `GET /api/pipelines/{pipeline_id}/log?tail=200`
- Validates `pipeline_id` exists (`404` otherwise).
- Reads the last `tail` lines (`1 <= tail <= 2000`, default `200`) from `pipeline_outputs.pipeline_log_path(pipeline_id)`.
- If the log file does not yet exist, returns `200 {"pipeline_id": ..., "lines": [], "truncated": false, "exists": false}`.
- Otherwise returns `200 {"pipeline_id": ..., "lines": [...], "truncated": bool, "exists": true}`.

### 3.4 `POST /api/pipelines/parse-spec`
- Accepts `{"text": "<json or yaml string>"}` (rejects empty or non-string with `400`).
- Uses a shared `pipeline_spec.parse_spec_text(raw_text)` helper (extracted from `load_spec_from_file`) and `pipeline_spec.normalize_and_validate_spec(data)` to validate JSON or YAML without side effects or remote checks.
- Returns `200 {"spec": <raw dict>, "normalized": {"name", "on_failure", "max_concurrency", "max_per_repo", "waves", "edges"}}` or `400 {"error": {"code": "invalid_spec", "message": "..."}}`.
- Note on route ordering: mount `POST /api/pipelines/parse-spec` before any conflicting routes (no conflict with `GET /api/pipelines/{pipeline_id}`, but keep it grouped cleanly).

### 3.5 Docs & Parity
- Update `web/API_CONTRACT.md` (new query param, enrichment fields, `/log`, `/parse-spec`).
- Update `web/FEATURE_INVENTORY.md` (mark Pipeline Web UI routes and pages).

---

## 4. Navigation & Routing

- **`web/src/App.tsx`:**
  - `<Route path="pipelines" element={<Pipelines />} />`
  - `<Route path="pipelines/new" element={<PipelineBuilder />} />`
  - `<Route path="pipelines/:pipelineId" element={<PipelineDetail />} />`
  - `<Route path="pipeline-templates" element={<LegacyTabRedirect to="/library" tab="pipeline-templates" />} />`
- **`web/src/components/layout/AppLayout.tsx`:**
  - Add `{ to: "/pipelines", label: "Pipelines", icon: Layers }` to `NAV_TOP_GROUPS` directly above `Runs & Flows`.
  - Leave `BOTTOM_NAV_ITEMS` at 6 curated items (no overflow on mobile).
- **`web/src/pages/AutomationLibrary.tsx`:**
  - Add `{ id: "pipeline-templates", label: "Pipeline Templates", content: () => <PipelineTemplates /> }` tab alongside `Flow Templates`, `Actions`, and `Schedules`.
- **`web/src/components/CommandPalette.tsx`:**
  - Add Navigation entries for `Pipelines` (`/pipelines`), `New Pipeline` (`/pipelines/new`), and `Pipeline Templates` (`/library?tab=pipeline-templates`).
  - Add a Quick Action: `Create pipeline`.

---

## 5. Pipelines List Page (`web/src/pages/Pipelines.tsx`)

- **Header:** `PageHeader` titled `Pipelines`, compact status summary counts, and primary CTA `New pipeline` (navigates to `/pipelines/new`).
- **Filters:** Segmented status filter tabs (`All`, `Active`, `Paused`, `Waiting gate`, `Done`, `Failed`, `Cancelled`) synced to `?status=` query param. When `useActiveRepo()` is set, filter rows whose `repos` array contains the active repo (with a clear-filter hint).
- **Table / Shared Divided List:** One shared surface with hairline row dividers (`web/DESIGN.md` — no spaced per-row cards):
  - Fixed status glyph slot (`StatusGlyph` + sentence-case label — see §10 mapping).
  - Pipeline name (bold link to `/pipelines/:id`) + short mono ID (`pipe_xxxx`) + optional template badge.
  - Wave progress: `1 / 3 waves` (`tabular-nums`) + compact item summary (`2 done · 1 running · 1 failed`).
  - Elapsed time: live ticking elapsed when active (`started_at → now`), final duration when terminal (`started_at → finished_at`), formatted in `tabular-nums` with exact ISO timestamp tooltip.
  - Repo badges (distinct `repos` chips, max 2 + `+N`).
  - Hover/focus trailing actions (reserved slot, zero layout shift): `Pause`/`Resume` (when valid), `Approve gate` (when `waiting_approval`), `Open`, and `Delete` (terminal only, `destructive-ghost`, strict confirm).
- **States:** Loading skeleton (`TableSkeleton`), SWR refresh overlay (`RefreshOverlay`), actionable `ErrorState` with retry, and real `EmptyState` with CTA to `/pipelines/new`.

---

## 6. Pipeline Detail Page & Wave Visualization

### Files (each ≤500 lines)
- `web/src/pages/PipelineDetail.tsx` — page container, header, controls bar, gate banner, orchestrator link, artifact reader trigger, optional DAG toggle.
- `web/src/components/PipelineWaveAccordion.tsx` — vertical `@radix-ui/react-accordion` rendering ordered waves, wave hooks summary (`pre_wave`/`post_wave`, `hook_status`, `hook_error`), and approval gate banner.
- `web/src/components/PipelineItemRow.tsx` — divided item row inside a wave: status glyph, item ID, kind (`flow` / `action`), target ref/repo, inline dependency chips (`← w0_i0`), `FlowStepper` (when `item.flow` is present, showing #364 `step_attempts` badges & click-to-open run), direct links (Workspace, PR/MR, Run transcript), and inline action buttons (`Retry`, `Skip`).
- `web/src/components/PipelineDagOverview.tsx` — toggleable compact read-only DAG graph using pure native SVG/CSS (column per `wave_index`, cubic Bézier edges connecting `from_item_id → to_item_id`, status glyph nodes, click node to scroll & expand wave). Shown only when `edges.length > 0`.
- `web/src/components/PipelineRetryDialog.tsx` — dialog offering two explicit recovery modes:
  - **Resume harness chat** (`fresh_retry: false`, optional steer `prompt` textarea)
  - **Fresh linked retry** (`fresh_retry: true`, starts a new linked attempt preserving #364 lineage; prompt input disabled to mirror backend mutual-exclusion validation).
- `web/src/components/PipelineLogDrawer.tsx` — slide-over dialog/sheet fetching `GET /api/pipelines/{id}/log?tail=200` on demand with manual Refresh and copy button.

### Header & Operational Controls
- Breadcrumb back to `/pipelines`, pipeline name, status glyph/label, mono ID, template label, elapsed time (`tabular-nums`), concurrency (`max_concurrency` / `max_per_repo`), and `on_failure` policy.
- Action bar (one primary max per state, matching `pipeline_controls.py` state guards so the UI never offers guaranteed-`409` actions):
  - `waiting_approval`: inline banner naming the waiting wave with primary **Approve gate** button (`POST /approve-gate`).
  - `running`: **Pause** (`POST /pause`), **Cancel** (`destructive-ghost`, strict confirm `force: true`).
  - `pausing`: disabled **Pausing…** indicator with **Cancel**.
  - `paused`: primary **Resume** (`POST /resume`), **Retry failed** (if failed items exist), **Cancel**.
  - `failed`: primary **Retry failed** (opens `PipelineRetryDialog` for pipeline-wide or item-level retry), **Delete** (strict confirm `force: true`).
  - `done` / `cancelled`: **View summary** (if `summary_artifact_id` is set → opens existing `ArtifactReaderDialog` with `artifact={summaryArtifactQ.data?.artifact ?? null}`), **Delete** (strict confirm `force: true`).
  - Always available: **Logs** button (opens `PipelineLogDrawer`), **Clone to builder** (`/pipelines/new?from=<id>`).
- Item-level control guards (`PipelineItemRow.tsx`):
  - **Skip**: shown/enabled only when `item.status` is in `("pending", "failed", "paused")` (matches `pipeline_controls.skip_pipeline_item`).
  - **Retry**: shown/enabled only when pipeline status is NOT in `("running", "pausing", "done", "waiting_approval")` and item status is `"failed"` or `"paused"` (matches `pipeline_controls.retry_pipeline`).

### Orchestrator Linking & Graceful #366 Integration
- When `pipeline.parent_run_id` is set, display a compact **Supervising orchestrator** bar linking to `/runs/db-${parent_run_id}` with `parent_run.state` glyph and command label.
- Reserve a collapsed-by-default informational note / section only if #366 fields (e.g., `orchestrator_uri`, `notifications`) are later present on the pipeline payload; do not show dead/empty controls while #366 is unmerged.

### Post-Pipeline Summary Artifact
- When `summary_artifact_id` is non-empty, fetch full artifact metadata via existing `useArtifactDetail(summary_artifact_id)` and pass `artifact={summaryArtifactQ.data?.artifact ?? null}` into `ArtifactReaderDialog` (#300) when the user clicks **View summary** (gracefully disabling/showing a tooltip if the artifact row was deleted).

---

## 7. Visual Pipeline Builder / Launcher (`web/src/pages/PipelineBuilder.tsx`)

### Files (each ≤500 lines)
- `web/src/pages/PipelineBuilder.tsx` — top-level page at `/pipelines/new`, supports `?template=<label>` (preloads template) and `?from=<pipelineId>` (clones spec from existing pipeline). Tabs: **Visual Builder** | **JSON / YAML**.
- `web/src/components/PipelineWaveEditor.tsx` — wave list with `@dnd-kit` `SortableList` reordering, wave name, per-wave `on_failure`, approval gate toggle (`required`, optional message), `pre_wave`/`post_wave` hook command lists, and wave items list.
- `web/src/components/PipelineTargetPicker.tsx` — searchable picker (`SearchableSelect` / popover) sourcing existing worktrees (`useStatusAll`), candidate open PRs (`useCandidatesPrs`), candidate issues (`useCandidatesIssues`), or arbitrary ref string entry.

### Builder Flow & `--dry-run` Preflight Preview
1. Configure pipeline metadata: `name`, `on_failure` (`continue-independent` | `fail-fast`), `max_concurrency`, `max_per_repo`.
2. Add/reorder waves and items (`kind: "flow"` picking from `useFlowTemplates()`, or `kind: "action"` picking from `useActions()` / built-in action list), optional `depends_on` edges targeting earlier items, and optional `extra_prompt` / `run_mode`.
3. Optional **Load from template** selector and **Save as template** dialog (`POST /api/pipeline-templates`).
4. Switching to **JSON / YAML** serializes the current builder spec as formatted JSON. Editing JSON or YAML and clicking **Apply to builder** (or switching back) calls `POST /api/pipelines/parse-spec`; inline error shown on invalid spec and tab switch stays blocked until valid or discarded.
5. **Preview (`--dry-run`)** calls `POST /api/pipelines` with `{spec, dry_run: true}`. Displays resolved waves, item counts, canonical targets, warnings, and any `409 target_collision` errors.
6. **Launch pipeline** calls `POST /api/pipelines` with `{spec, dry_run: false, force}`. If a collision occurred, the user must explicitly toggle **Force past active target collision** (with warning text explaining the consequence) before retrying launch. On `201`, navigate to `/pipelines/${pipeline.id}`.
7. Optional `#366` orchestrator URI note: omit non-functional backend field from the submitted payload until #366 merges; keep builder form extensible.

---

## 8. Pipeline Templates Tab (`web/src/pages/PipelineTemplates.tsx`)

- Rendered inside `AutomationLibrary` at `/library?tab=pipeline-templates` (with `/pipeline-templates` redirect).
- Shared divided list displaying template `name`, mono `label`, `description`, wave count, item count, and `updated_at`.
- Actions per row: **Launch** (navigates to `/pipelines/new?template=<label>`), **Edit** (dialog with name, description, and JSON/YAML spec validated via `POST /api/pipelines/parse-spec` then `PUT /api/pipeline-templates/{label}`), **Delete** (`destructive-ghost`, strict confirm `force: true`).
- Header action: **New template** (dialog → `POST /api/pipeline-templates`).

---

## 9. Orchestrator Run Detail Integration

- New component `web/src/components/LinkedPipelinesCard.tsx`:
  - Accepts `runId: number | string` (extracts numeric DB ID from `db-<n>` or `<n>`).
  - Calls `usePipelines({ parent_run_id: dbId })` — renders `null` when empty or loading without error so non-orchestrator runs have zero visual clutter.
  - Renders a compact divided list matching `SpawnedWorkersCard.tsx`: pipeline name (link to `/pipelines/:id`), `StatusGlyph`, wave progress (`N/M waves`), and elapsed time (`tabular-nums`).
- Mounted in `web/src/pages/RunDetail.tsx` unconditionally above the `hasAcp && viewMode === "structured"` branch so supervising ACP/orchestrator runs always display their linked pipelines (not only raw-log mode).

---

## 10. Design System Compliance (`web/DESIGN.md`)

### Pipeline Status → `StatusGlyph` Mapping

| Pipeline / Wave / Item Status | `StatusTone` | Visual | Label |
| --- | --- | --- | --- |
| `pending` | `idle` | Hollow ring (`text-muted-foreground`) | `Pending` |
| `running` | `working` | Spinner (`text-status-working`, reduced-motion safe) | `Running` |
| `pausing` | `working` | Spinner (`text-status-working`) | `Pausing` |
| `paused` | `idle` | Circle (`text-muted-foreground`) | `Paused` |
| `waiting_approval` | `needs-you` | Alert circle (`text-status-needs-you`) | `Waiting gate` |
| `done` | `done` | Check (`text-status-ready`) | `Done` |
| `failed` | `failed` | X (`text-destructive`) | `Failed` |
| `skipped` | `cancelled` | Ban (`text-muted-foreground`) | `Skipped` |
| `cancelled` | `cancelled` | Ban (`text-muted-foreground`) | `Cancelled` |

### Strict Confirmation Matrix (`useConfirm()`)

| Action | Confirm Dialog? | `force` (no opt-out)? | Message requirement |
| --- | --- | --- | --- |
| `Cancel` pipeline | Yes | `true` | Name pipeline ID/name; state running child processes will be terminated |
| `Delete` pipeline | Yes | `true` | Name pipeline ID/name; state history row will be permanently removed |
| `Delete` pipeline template | Yes | `true` | Name template label/name; state template cannot be recovered |
| `Pause` / `Resume` / `Approve gate` / `Skip` / `Retry` | No (Skip & Retry use inline dialog when input is needed) | N/A | Immediate feedback (<100ms pending state) |

### Guardrails
- Zero raw `<button>` outside `web/src/components/ui/` (use `Button` or `Pressable`).
- Zero hardcoded hex/RGB colors (use semantic `--status-*` and shadcn tokens).
- Zero `uppercase` classes (sentence case everywhere).
- All timestamps, counts, and durations use `tabular-nums`.
- Icon-only buttons require `aria-label` and `<Tooltip>`.
- Motion strictly `<=150ms`, `transform`/`opacity` only, respecting `prefers-reduced-motion`.
- Peer items use shared divided lists (`divide-y divide-border/70`), not spaced bordered cards.
- Every new source file targets **≤500 lines**.

---

## 11. Testing & Verification Strategy

- **Backend (`pytest`):**
  - `tests/test_webapp_pipelines.py`: list enrichment counts/repos, `?parent_run_id=` filter, detail enrichment (`item.flow` with `step_attempts`, `item.run`, `parent_run`, missing-row safety), `GET /api/pipelines/{id}/log` (exists, missing file, tail cap, 404), `POST /api/pipelines/parse-spec` (valid JSON, valid YAML, invalid syntax, non-object, empty).
  - Run `uv run pytest -q` (full suite including `tests/test_webapp_data.py::test_specs_mirror_cli_flags` and `tests/test_ai_rules.py`).
- **Frontend (`vitest` + Testing Library):**
  - Colocated `*.test.{ts,tsx}` for every new module/component/page (`useServerEvents.test.ts` pipeline CDC invalidations, `Pipelines.test.tsx`, `PipelineDetail.test.tsx`, `PipelineDagOverview.test.tsx`, `PipelineBuilder.test.tsx`, `PipelineTemplates.test.tsx`, `LinkedPipelinesCard.test.tsx`, `CommandPalette.test.tsx` / `AppLayout` updates).
  - Verify zero raw `<button>`, zero hardcoded hex, zero `uppercase` in new `web/src/**` files.
  - Run `cd web && npm test && npm run typecheck && npm run lint && npm run build`.
- **Self-review:** Full diff review before PR, keeping `CHANGELOG.md` updated with a single `- ... [370]` line under `## Unreleased` during implementation.
