# Run Page UI Redesign & Parent Run Worktree Linkage — Design Spec

**Issue:** `ynsr/workagent#314`
**Date:** 2026-12-17
**Status:** Approved for implementation planning
**Related split issues:**
- `#317` — Overhaul `flow run` resume semantics (`--resume`, `--from-step`, fresh by default) and add Flow Run copy/clipboard import
- `#318` — Prepend PR/MR title (or linked issue summary) to `review` and `fix-comments` prompts

## 1. Goal & Scope

Make the Run detail page calm, scannable, and action-focused (aligned with `web/DESIGN.md`), ensure Re-run and Copy are always available on every failed/finished run (with an option to edit the command before executing), and fix parent-run worktree linkage and soft-deleted worktree visibility on the Runs and Flows pages.

### In Scope (#314)
1. **Parent-run `worktree_ref` linkage (DB + live backfill + API)**:
   - Ensure parent runs (`flow`, web-launched `start`/`review`, etc.) reliably populate `runs.worktree_ref` (which already carries `REFERENCES worktrees(ref_key) ON DELETE CASCADE`) both on creation/adoption and via a one-time idempotent SQLite migration for historical rows.
   - Expose `worktree_ref` in `GET /api/runs` and `GET /api/runs/{run_id}` responses.
2. **Soft-deleted worktree visibility when filtered**:
   - Keep soft-deleted worktrees hidden on Runs and Flows when unfiltered.
   - Automatically pass `include_deleted=true` to `GET /api/runs` and `GET /api/flows` whenever a worktree filter is active.
   - Add a worktree `SearchableSelect` (`?worktree=`) to `Runs.tsx` matching `worktree_ref` directly (while keeping `?target=` backward-compatible), and include soft-deleted worktrees labeled `<ref> (deleted)` in both `Runs.tsx` and `Flows.tsx` dropdowns.
3. **Run Page UI Redesign (`RunDetail.tsx`, `RunActions.tsx`, `RunRerunMenu.tsx`)**:
   - Drop unused header links: `"Same worktree runs"` and `"All runs"`.
   - Add a compact top breadcrumb with a `← Parent run <shortId>` link (when `parent_run_id` exists) and a `Workspace: <worktree_ref>` link (when `worktree_ref` exists).
   - Drop the standalone `Start in terminal | Copy` split button and unify into a **`Re-run ▾` split button** available for every terminal run (`succeeded`, `failed`, `needs_input`, `cancelled`):
     - Primary click: Re-run immediately with the original command/args.
     - Dropdown (`▾`): **Edit & Re-run…**, **Copy `workagent` command** (always enabled), and **Start in terminal** / **Copy harness command** (shown only when a `harness command:` exists in the log).
   - While a run is `running`, show **`Cancel`** plus a compact **`⋮` menu** (Copy `workagent` command, and Start in terminal / Copy harness command if already present in the log).
   - Collapse `Resume in terminal | Copy` (`variant="outline"` on `RunDetail`) into a **`Resume ▾` split button** (primary click = Resume in terminal; dropdown = Copy resume command) when `session_file` exists, eliminating duplicate `Copy` buttons in the header.
   - **Edit & Re-run… modal**: compact editable CLI command dialog (`workagent <command> <args...>`) validated via `POST /api/runs`, plus an **"Open in Flow Wizard"** shortcut when the run is a `flow run` (launching `FlowWizard` pre-populated with the run's template, ref, harness/model/effort, and `--steps` overrides).
   - **Decluttered layout**: clean header with status glyph + run kind & short ID + single-line subtitle (`target · started <rel> · <duration>`), quiet inline metadata strip (`model / effort`, `tokens · cost`, `exit code` highlighted only when non-zero), a **collapsed-by-default "Command & details"** disclosure holding the full `workagent ...` command (with Copy button) and `transcript` path, and removal of the always-on SSE technical footer (shown only when verbose mode `getVerbose()` is enabled).

### Out of Scope
- `flow run` CLI flag changes (`--resume`, `--from-step`, dropping `--step-config`/`--skip-steps`/`--fresh`/`--yes`) and `FlowWizard` copy/clipboard-import buttons → tracked in `#317`.
- Prepending PR/MR title or linked issue summary to `review`/`fix-comments` prompts → tracked in `#318`.
- Adding new npm dependencies (reuse existing `@radix-ui/react-popover`, `ActionDialog`, `SearchableSelect`, `StatusGlyph`, `@mynaui/icons-react`).

---

## 2. Backend Design — Worktree Linkage & Soft-Deleted Filtering

### 2.1 Parent Run `worktree_ref` Persistence & Migration
`runs.worktree_ref` already exists with foreign key `REFERENCES worktrees(ref_key) ON DELETE CASCADE` (`src/workagent/store_sqlite.py:61`). Parent runs currently end up with `worktree_ref = NULL` in three cases:
1. A web run is pre-created before the worktree exists (e.g. `flow run <tpl> github:owner/repo#123` or `start github:owner/repo#123`).
2. `cli_flow_run.py` already resolved `key` before the step loop (existing worktree or auto-registered PR), so `new_key != key` inside the `start` branch never fires and `_flow_parent_rid` is never adopted with `worktree_ref=key`.
3. Historical DB rows created before parent backfill existed.

**Fixes:**
- **`store_sqlite.py` — live propagation in `insert_run()`**: When inserting a run with non-empty `worktree_ref` and a non-null `parent_run_id`, execute:
  ```sql
  UPDATE runs
  SET worktree_ref = ?
  WHERE id = ?
    AND (worktree_ref IS NULL OR worktree_ref = '')
    AND EXISTS (SELECT 1 FROM worktrees WHERE ref_key = ?)
  ```
  (Only when the parent has no `worktree_ref` yet; multi-worktree parents like `review --all` are not clobbered if they target multiple worktrees — see guard below.)
  Wait: for multi-worktree parents (`command == 'review'` with `--all` in args), skip parent backfill so a batch `review --all` parent run is never misattributed to whichever child finished first.
- **`cli_flow_run.py` — immediate parent linkage**: When `_flow_parent_rid` is linked to `fid` (lines 555–566) and `key` is already non-empty, also update `runs.worktree_ref = key` (when currently NULL/empty and `key` exists in `worktrees`). Also when `skip_steps` adopts `key` (line 542), call `adopt_run(..., worktree_ref=key)` on `_flow_parent_rid`.
- **`store_sqlite.py` — idempotent migration `_migrate_backfill_parent_worktree_ref(conn)`** registered at the end of `init_db()`:
  1. Backfill from `flows`: for every `runs` row with `(worktree_ref IS NULL OR worktree_ref = '')` and `flow_id IS NOT NULL`, set `worktree_ref = flows.worktree_ref` where `flows.worktree_ref != ''` and exists in `worktrees(ref_key)`.
  2. Backfill from single-worktree children: for remaining `runs` rows with `(worktree_ref IS NULL OR worktree_ref = '')`, find distinct non-empty `worktree_ref` values among child rows (`parent_run_id = r.id`). If `COUNT(DISTINCT worktree_ref) = 1` and that `ref_key` exists in `worktrees`, update `r.worktree_ref` to that value.

### 2.2 Exposing `worktree_ref` & `include_deleted` on `/api/runs` and `/api/flows`
- **`src/workagent/web_runs.py`**:
  - Add `"worktree_ref": (run.db_worktree_ref or None)` to `_summary()`.
  - Add `"worktree_ref": (str(row.get("worktree_ref") or "") or None)` to `_persisted_summary()`.
- **`src/workagent/store_sqlite.py`**:
  - Update `list_runs(path, limit=200, include_deleted_worktrees=False, include_output=True, worktree_ref: str | None = None)` so when `worktree_ref` is given, it filters `WHERE r.worktree_ref = ?` (and honors `include_deleted_worktrees`).
- **`src/workagent/web_runs_routes.py`**:
  - `GET /api/runs`: accept optional query params `worktree: str | None = None` and `include_deleted: bool = False`.
  - Effective `show_deleted = include_deleted or bool(worktree)`.
  - Pass `include_deleted_worktrees=show_deleted` (and `worktree_ref=worktree or None`) to `_sq.list_runs(...)`. Also filter in-memory `live` runs by `worktree` when `worktree` is provided (matching `r.db_worktree_ref == worktree` or `worktree in r.target`).
- **`src/workagent/webapp.py`**:
  - `GET /api/flows`: accept optional query param `include_deleted: bool = False`.
  - Effective `show_deleted = include_deleted or bool(worktree)`.
  - Pass `include_deleted_worktrees=show_deleted` to `store.list_flows(worktree=worktree, include_deleted_worktrees=show_deleted)`.
- **`web/API_CONTRACT.md`**: document `worktree_ref` on Run objects and `worktree` / `include_deleted` query params on `GET /api/runs` and `GET /api/flows`.

---

## 3. Frontend Design — Run Page Redesign & Worktree Filtering

### 3.1 Run Page (`web/src/pages/RunDetail.tsx`)
Follow `web/DESIGN.md` strictly: near-neutral precision instrument, status glyph + semantic color only, progressive disclosure, zero layout shift, no badge soup.

1. **Top Breadcrumb Row** (rendered only if `run.parent_run_id` or `run.worktree_ref` exists):
   - If `run.parent_run_id`: `<Link to="/runs/${run.parent_run_id}">← Parent run ${shortId(run.parent_run_id)}</Link>`
   - If `run.worktree_ref`: `<Link to="/worktrees/${encodeURIComponent(run.worktree_ref)}">Workspace: ${run.worktree_ref}</Link>`
   - Drop `"Same worktree runs"` and `"All runs"` buttons completely.
2. **Clean Header**:
   - Left: `<StatusGlyph>` / `<RunStateBadge>` + title `${runKind(run.command, run.args, run.session_type)} · ${shortId(runId)}` + single-line muted subtitle `${run.target} · started ${relativeTime(run.created)}${duration ? ` · ${duration}` : ""}`.
   - Right (actions — max 3 compact controls):
     - While `isRunning`: `Cancel` (destructive) + compact `⋮` Popover menu containing **Copy `workagent` command** and (if `harnessCmd` exists in log) **Start in terminal** / **Copy harness command**.
     - When terminal (`succeeded` | `failed` | `needs_input` | `cancelled`): **`RunRerunMenu`** (`Re-run ▾` split button):
       - Primary button: `Re-run` (re-executes immediately using `buildRerunArgs`, confirming only when `needsConfirm` is true).
       - Dropdown trigger (`▾`, Popover):
         - **Edit & Re-run…** (opens `EditCommandDialog`)
         - **Copy `workagent` command** (always enabled — copies `workagent ${shellJoin([run.command, ...run.args])}`)
         - Divider + **Start in terminal** & **Copy harness command** (rendered only when a `harness command:` exists in `lines`)
     - When `run.session_file` exists: **`RunResumeActions`** (`variant="outline"` redesigned as a `Resume ▾` split button: primary button opens terminal; `▾` dropdown contains **Copy resume command**, disabled with tooltip if `!transcriptReady`).
     - When `safeChatUrl` exists: `Open in Gemini Web` outline button.
3. **Compact Metadata Strip + Collapsible "Command & details"**:
   - Single quiet flex row (`text-xs text-muted-foreground`) separated by `·`:
     - `exit ${exitCode}` (styled `text-destructive font-medium` when non-zero, muted when 0; omitted while running)
     - `model_id` / `effort` (mono, if present)
     - `tokens · cost` (mono, with breakdown tooltip, if present)
     - Truncation badge (amber, only if `run.truncated`)
     - Inline disclosure toggle button: `Command & details` (collapsed by default, `aria-expanded`)
   - Expanded disclosure panel (subtle `rounded-md border bg-muted/30 px-3 py-2 text-xs font-mono`):
     - `Command`: `workagent <cmd> <args...>` with a one-click Copy icon button
     - `Transcript` (only if `run.session_file`): full path with Copy icon button
4. **Main Content**:
   - `Needs input` callout (only when `isNeedsInput`, concise 1–2 sentences)
   - `QuestionCard` (if `run.pending_question`)
   - `GmdSummaryCard` (if `run.gmd_result`)
   - `Structured` / `Raw` tabs (if `hasAcp`) + `AcpTranscript` or `SpawnedWorkersCard` + `LogViewer`
5. **Footer**:
   - Remove the always-on SSE footer. Show it only when `getVerbose()` is true.

### 3.2 Edit & Re-run Modal (`EditCommandDialog` in `web/src/components/RunRerunMenu.tsx`)
- Uses existing `ActionDialog` primitive.
- Pre-populated `<textarea>` (mono, 3–5 rows) with `workagent ${shellJoin([run.command, ...buildRerunArgs(run.command, run.args, lines)])}`.
- Client-side shell tokenizer (`parseWorkagentCommand(input)` in `web/src/lib/runs.ts`):
  - Handles single quotes, double quotes, and backslash escapes; returns `{ command, args }` or a clear syntax error (e.g. unclosed quote, empty command).
  - Strips an optional leading `workagent` token.
- Validation & execution: submits `{ command, args, confirm: needsConfirm(command, args) ? true : undefined }` to `POST /api/runs`, displaying server validation errors inline in the dialog without closing it.
- **"Open in Flow Wizard" shortcut**: shown in the dialog footer when `parsed.command === "flow" && parsed.args[0] === "run"`. Parses template label, ref, `--harness`, `--model`, `--effort`, and `--steps` JSON via `parseFlowRunArgs(args)` (in `web/src/lib/runs.ts`), looks up the template from `useFlowTemplates()`, closes the modal, and opens `FlowWizard` pre-seeded with those overrides. (If the template is not found or `--steps` JSON is invalid, shows an inline error toast.)

### 3.3 Runs & Flows Worktree Filter + Soft-Deleted Visibility
- **`web/src/lib/api.ts` & `web/src/lib/queries.ts`**:
  - Add `worktree_ref?: string | null` to `Run`.
  - Update `api.runs(opts?: { worktree?: string; includeDeleted?: boolean })` to pass `?worktree=...&include_deleted=true`.
  - Update `api.flows(worktree?: string, opts?: { includeDeleted?: boolean })` to pass `&include_deleted=true`.
  - Update `useRuns(opts)` and `useFlows(worktree, opts)` with cache keys including the filter options.
- **`web/src/pages/Runs.tsx`**:
  - Read `worktreeFilter = (params.get("worktree") ?? "").trim()` and legacy `target = (params.get("target") ?? "").trim()`.
  - Effective filter: `activeWorktree = worktreeFilter || target`.
  - Pass `{ worktree: worktreeFilter || undefined, includeDeleted: Boolean(activeWorktree) }` to `useRuns(...)`.
  - Add a `SearchableSelect` dropdown in the filter bar populated from `useLinks({ includeDeleted: true })` (plus any `worktree_ref` seen in current runs): live worktrees listed first, soft-deleted worktrees labeled `<ref_key> (deleted)`. Selecting an option sets `?worktree=<ref_key>` (and clears legacy `?target=`).
  - Match `worktreeFilter` directly against `r.worktree_ref === worktreeFilter` (falling back to `r.target`/`r.args` only for legacy `?target=`).
- **`web/src/pages/Flows.tsx`**:
  - Pass `{ includeDeleted: Boolean(worktreeFilter) }` to `useFlows(worktreeFilter || undefined, { includeDeleted: Boolean(worktreeFilter) })`.
  - Populate the existing worktree `SearchableSelect` using `useLinks({ includeDeleted: true })` + flow `worktree_ref`s, labeling soft-deleted worktrees as `<ref_key> (deleted)` (stripping the ` (deleted)` suffix when writing `?worktree=`).

---

## 4. Verification Strategy
- **Backend**: `uv run pytest -q` (new unit tests in `tests/test_run_hierarchy.py` and `tests/test_webapp_data.py` covering parent `worktree_ref` migration, live backfill, `review --all` non-clobbering, `GET /api/runs?worktree=...&include_deleted=true`, and `GET /api/flows?worktree=...&include_deleted=true`).
- **Frontend**: `cd web && npm test && npm run typecheck && npm run lint && npm run build` (new/updated tests in `RunDetail.test.tsx`, `RunRerunMenu.test.tsx`, `Runs.test.tsx`, `runs.test.ts`).
