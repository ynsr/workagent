# Artifact Registry Design

> Issue: [#300](https://github.com/ynsr/workagent/issues/300)
> Date: 2026-12-22
> Status: Proposed (Plan Mode)

## 1. Intent & Goals

Provide a persistent, versioned artifact registry for storing prod test plans, design specs, implementation plans, and any task-generated documentation or files produced during `workagent` workflows.

- **Persistent across worktree teardown**: Registered artifacts survive `workagent cleanup` and hard-deletes so historical specs, plans, and prodtest deliverables remain queryable by artifact Ref ID (`art_<8hex>`), prodtest Ref ID, or historical worktree Ref ID until explicitly removed via `workagent artifact delete` (or `DELETE /api/artifacts/{id}`).
- **File-backed snapshots with append-only history**: Snapshots live under `<config_dir>/artifacts/<art_id>/.versions/v<N>`, indexed in SQLite (`artifacts` and `artifact_versions`).
- **Unified access**: Exposed through the CLI (`workagent artifact add|list|read|update|delete`), REST API (`/api/artifacts*`), Web UI (`WorktreeWorkspace` inspector tab + expandable Markdown reader dialog, and `Prodtests` linked Artifacts drawer), and documented for agents via `skills/using-workagent/SKILL.md`.
- **Live UI updates**: Changes broadcast through the existing SQLite CDC (`change_log`) → `GET /api/events` (SSE) pipeline so CLI-registered artifacts appear immediately in the Web UI.

## 2. Storage Layout & SQLite Schema

### 2.1 Filesystem Layout
- Root directory: `<config_dir>/artifacts/` where `<config_dir>` is `store.config_dir()` (`~/.config/workagent/` or `WORKAGENT_CONFIG_DIR`).
- Per-artifact directory: `<config_dir>/artifacts/<art_id>/.versions/v<N>` (`v1`, `v2`, …, `vN`).
- **ID format**: `art_<8hex>` generated with `secrets.token_hex(4)` (lowercase hex), retried on primary-key collision.
- **Append-only versioning**:
  - `add` writes `.versions/v1` and sets `current_version = 1`.
  - `update` writes `.versions/v<current_version + 1>` and increments `current_version`. Existing versions are never overwritten or deleted on update.
  - Reads default to `current_version` with optional `--version <N>` (CLI) / `?version=<N>` (API).
- **Atomicity & error cleanup**:
  - Write new snapshot bytes to a unique temporary file inside `<config_dir>/artifacts/<art_id>/.versions/` (e.g. `.tmp-<uuid>`), then flush and fsync.
  - On `update`, start a `BEGIN IMMEDIATE` SQLite transaction to serialize concurrent writers, read/increment `current_version`, and insert the new `artifact_versions` row before calling `os.replace(tmp, .versions/v<N>)`. If the transaction fails, unlink only that unique temp file (never a committed `.versions/v<N>`).
  - On `add`, insert the `artifacts` and `artifact_versions` rows inside a transaction before moving the unique temp file into `.versions/v1`; on DB failure, unlink the unique temp file and remove the empty artifact directory.
  - On `delete`, delete the SQLite row first (`artifact_versions` cascades), then remove `<config_dir>/artifacts/<art_id>/` via `shutil.rmtree(..., ignore_errors=True)`.
- **Path-traversal protection**: Resolve snapshot paths strictly inside `<config_dir>/artifacts/<art_id>/.versions/` before read or unlink.

### 2.2 Validation Rules
- **Size cap**: Hard limit of `10 * 1024 * 1024` bytes (10 MiB) per snapshot version, enforced before writing on both CLI (`exit 2`) and REST API (`HTTP 413`).
- **Filename validation**: Basename only, non-empty, max 255 characters. Reject `/`, `\`, exact `.` and `..`, NUL bytes (`\x00`), and ASCII control characters (`0x00`–`0x1f`, `0x7f`). (Substrings like `v1..v2.md` are allowed.)
- **Kind enum**: Closed set `spec | plan | prodtest | doc | other`.
  - Default when omitted: `prodtest` if `prodtest_ref` is non-empty, otherwise `doc`.
  - Invalid kind → `exit 2` (CLI) / `HTTP 400` (API).
- **MIME type detection & override**: `mimetypes.guess_type(filename)` with explicit overrides for:
  - `.md`, `.markdown` → `text/markdown`
  - `.yaml`, `.yml` → `application/yaml`
  - `.json` → `application/json`
  - `.toml` → `application/toml`
  - Fallback when unknown: `text/plain` if content decodes cleanly as UTF-8, else `application/octet-stream`.
  - API-supplied `mime_type` (optional on `POST`/`PUT`) overrides auto-detection only after strict validation against `^[a-zA-Z0-9][a-zA-Z0-9!#$&^_.+-]*/[a-zA-Z0-9][a-zA-Z0-9!#$&^_.+-]*$` (rejects CRLF, parameters, and malformed values to prevent `Content-Type` header injection; invalid → `HTTP 400`).
- **Integrity**: Compute `sha256` hex digest for every snapshot version and persist in both `artifact_versions` and `artifacts`.

### 2.3 SQLite Tables (`src/workagent/store_sqlite.py`)

```sql
CREATE TABLE IF NOT EXISTS artifacts (
  id TEXT PRIMARY KEY NOT NULL,
  filename TEXT NOT NULL,
  worktree_ref TEXT NOT NULL DEFAULT '',
  prodtest_ref TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'doc',
  mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
  size_bytes INTEGER NOT NULL DEFAULT 0,
  current_version INTEGER NOT NULL DEFAULT 1,
  sha256 TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_worktree ON artifacts(worktree_ref);
CREATE INDEX IF NOT EXISTS idx_artifacts_prodtest ON artifacts(prodtest_ref);
CREATE INDEX IF NOT EXISTS idx_artifacts_kind ON artifacts(kind);
CREATE INDEX IF NOT EXISTS idx_artifacts_updated ON artifacts(updated_at DESC);

CREATE TABLE IF NOT EXISTS artifact_versions (
  artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  filename TEXT NOT NULL,
  mime_type TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  rel_path TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  PRIMARY KEY (artifact_id, version)
);
```

- **No foreign key / no `ON DELETE CASCADE` on `worktree_ref` or `prodtest_ref`**: Follows the same pattern as `prodtest_items.worktree_ref`. Teardowns (`cleanup`, `cleanup --hard-delete`, `link remove --hard-delete`, `link destroy-deleted`, `link gc`, serve GC, repo removal, and `prodtest delete`) never delete `artifacts` rows or snapshot files.
- **CDC integration**: Add `("artifacts", "id")` to `CDC_TABLES` in `src/workagent/store_sqlite.py` (with `_migrate_artifacts(conn)` running **before** `_migrate_change_log(conn)` in `init_db` so CDC triggers can be created on existing `state.db` files) so inserts, updates, and deletes trigger `change_log` events pushed over `GET /api/events` (SSE).

### 2.4 Lifecycle Contract
| Event | `artifacts` row | `.versions/v1..vN` files |
|---|---|---|
| `workagent artifact add` | Inserted (`current_version=1`) | `.versions/v1` written |
| `workagent artifact update` | Updated (`current_version=N+1`) | `.versions/v<N+1>` appended |
| `workagent cleanup` / `--hard-delete` | **Preserved** | **Preserved** |
| `link remove --hard-delete` / `destroy-deleted` / `gc` | **Preserved** | **Preserved** |
| `prodtest delete` | **Preserved** | **Preserved** |
| `workagent artifact delete <id>` / `DELETE /api/artifacts/{id}` | Deleted (cascades `artifact_versions`) | Directory removed |

## 3. CLI Specification (`workagent artifact`)

New modules:
- `src/workagent/store_artifacts.py` — file snapshot storage + SQLite CRUD helpers (re-exported via `src/workagent/store.py`).
- `src/workagent/cli_artifact.py` — Typer command group `artifact_app`, registered on `cli.app` via `app.add_typer(artifact_app, name="artifact")`.

All subcommands follow `workagent` CLI conventions: stdout carries data only, logs/errors go to stderr, `--json` supported on every subcommand, exit codes `0` (ok), `1` (error), `2` (usage/validation/ambiguity).

### 3.1 Context Auto-Detection
When `--worktree` or `--prodtest` is omitted on `add` (and as scoping fallback for `read` by filename):
1. **Worktree ref**:
   1. Explicit `--worktree <ref>`
   2. `WORKAGENT_WORKTREE_REF` environment variable
   3. Longest path-boundary match of `Path.cwd().resolve()` against non-deleted registered `worktrees.path` rows (`deleted_at = ''`) in `state.db`, matching `cwd == wt_path or cwd.is_relative_to(wt_path)` after resolving both paths (not raw string prefix matching, which would false-match `/wt/foo-bar` against `/wt/foo`). Returns `worktrees.ref_key` (matching `WorktreeWorkspace.tsx`'s `refKey`).
   4. Empty string `""` (unscoped global artifact)
2. **Prodtest ref**:
   1. Explicit `--prodtest <ref>`
   2. `WORKAGENT_PRODTEST_REF` environment variable
   3. Empty string `""`

Propagate these environment variables at launch time (saving and restoring `os.environ` in a `finally:` block, matching the existing `WORKAGENT_PARENT_RUN_ID` pattern):
- `src/workagent/cli_harness.py` (`_run_harness`): `_run_harness()` does not take a `worktree_ref` parameter; derive `WORKAGENT_WORKTREE_REF` from `run_key` / `result` / `detect_worktree_ref(worktree)` and export it when launching harness runs in a worktree.
- `src/workagent/cli_prodtest_plan.py` and `src/workagent/cli_prodtest_run.py` (`_run_one`): export `WORKAGENT_PRODTEST_REF` before calling `_run_harness`.

### 3.2 Subcommands

- **`workagent artifact add <file> [--name <filename>] [--kind <spec|plan|prodtest|doc|other>] [--worktree <ref>] [--prodtest <ref>] [--note <text>] [--json]`**
  - `<file>` is a local filesystem path or `-` to read from stdin (stdin requires `--name`).
  - Defaults `filename` to `Path(file).name` unless `--name` is given.
  - Enforces 10 MiB cap before writing.
  - Default stdout: `art_<8hex>`. With `--json`: `{"artifact": <ArtifactSummary>}`.

- **`workagent artifact list [--worktree <ref>] [--prodtest <ref>] [--kind <kind>] [--name <pattern>] [--json]`**
  - Lists matching artifacts ordered by `updated_at DESC`.
  - `--name` matches case-insensitive substring or glob (`fnmatch`) against `filename`.
  - Default stdout: Rich table (`ID`, `KIND`, `FILENAME`, `VER`, `SIZE`, `WORKTREE`, `PRODTEST`, `UPDATED`). With `--json`: `{"artifacts": [<ArtifactSummary>, ...]}`.

- **`workagent artifact read <id_or_name> [--version <N>] [--worktree <ref>] [--prodtest <ref>] [--output <path>] [--json]`**
  - Resolves exact `art_<8hex>` ID first; otherwise resolves exact `filename` scoped by `--worktree`/`--prodtest` (or auto-detected worktree).
  - If filename lookup matches multiple artifacts, exits `2` and lists matching `art_<8hex>` IDs on stderr.
  - If `--version` is omitted, reads `current_version`. Unknown version exits `1` (or `2` if `< 1`).
  - Default stdout: raw file bytes/text (or written to `--output <path>`).
  - With `--json`: `{"artifact": <ArtifactSummary>, "version": <ArtifactVersion>, "versions": [<ArtifactVersion>, ...], "content": "<utf8>" | null, "content_base64": "<b64>" | null}`.

- **`workagent artifact update <id> <file> [--name <filename>] [--kind <kind>] [--worktree <ref>] [--prodtest <ref>] [--note <text>] [--json]`**
  - Appends snapshot `.versions/v<current_version + 1>`. `<file>` accepts `-` (stdin).
  - Updates `current_version`, `size_bytes`, `sha256`, `updated_at`, and any explicitly passed metadata flags (`--name`, `--kind`, `--worktree`, `--prodtest`).
  - Default stdout: updated `art_<8hex> v<N>`. With `--json`: `{"artifact": <ArtifactSummary>, "version": <ArtifactVersion>}`.

- **`workagent artifact delete <id> [--yes] [--json]`**
  - Confirms interactively on TTY unless `--yes`. On non-TTY without `--yes`, exits `2`.
  - Deletes DB rows and removes `<config_dir>/artifacts/<art_id>/`.
  - Default stdout: `deleted art_<8hex>`. With `--json`: `{"deleted": "<art_id>"}`.

### 3.3 Help Catalog & Web Parity
- Register the `artifact` group and all 5 subcommands in `src/workagent/cli_help_catalog.py` and `src/workagent/cli_help_subcommands.py` (imported by `cli_help_catalog.py` as `SUBCOMMAND_HELP_META`) using closed safety tags (`mutates-local`, `read-only`, `destructive`), within line/char budgets, passing `tests/test_cli_help.py`.
- Because artifact CRUD is exposed via dedicated REST endpoints `/api/artifacts*` (not spawned through `/api/runs` subprocess passthrough), add `"artifact"` / `path.startswith("artifact ")` to the intentional skip list in `tests/test_webapp_data.py::test_specs_mirror_cli_flags` (matching the existing `service` pattern). Document all endpoints in `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`.

## 4. REST API Contract (`src/workagent/web_artifacts_routes.py`)

Mounted inside `webapp.create_app()`.

### 4.1 JSON-Only Middleware Compatibility
`webapp.py`'s HTTP middleware requires `Content-Type: application/json` on all non-GET requests with bodies (CSRF protection). Accordingly, `POST /api/artifacts` and `PUT /api/artifacts/{art_id}` accept JSON bodies containing **exactly one** of (neither or both → `HTTP 400`):
- `"content": "<utf-8 string>"`, or
- `"content_base64": "<base64-encoded bytes>"`

alongside metadata fields (`filename`, `kind`, `worktree_ref`, `prodtest_ref`, `mime_type`, `note`). Decode `content_base64` with `validate=True` (`HTTP 400` on invalid base64) after enforcing a pre-decode length check (`ceil(10 MiB / 3) * 4`) to avoid memory spikes; both paths enforce the 10 MiB decoded byte cap (`HTTP 413`).

### 4.2 Endpoints
| Method | Path | Query / Body | Response |
|---|---|---|---|
| `GET` | `/api/artifacts` | `?worktree_ref=&prodtest_ref=&kind=&name=` | `200 {"artifacts": [ArtifactSummary, ...]}` |
| `POST` | `/api/artifacts` | JSON `{filename, content\|content_base64, kind?, worktree_ref?, prodtest_ref?, mime_type?, note?}` | `201 {"artifact": ArtifactSummary}` |
| `GET` | `/api/artifacts/{art_id}` | — | `200 {"artifact": ArtifactSummary, "versions": [ArtifactVersion, ...]}` |
| `GET` | `/api/artifacts/{art_id}/content` | `?version=<N>&download=<0\|1>` | `200` raw bytes + `Content-Type: <mime_type>`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`, `Content-Disposition: inline\|attachment; ...` |
| `PUT` | `/api/artifacts/{art_id}` | JSON `{content\|content_base64, filename?, kind?, worktree_ref?, prodtest_ref?, mime_type?, note?}` | `200 {"artifact": ArtifactSummary, "version": ArtifactVersion}` |
| `DELETE` | `/api/artifacts/{art_id}` | — | `200 {"deleted": "<art_id>"}` |

- `Content-Disposition` uses `attachment` when `download=1`, for active document types (`text/html`, `application/xhtml+xml`), or for non-previewable binary types (`application/octet-stream`, etc.); otherwise `inline`. Format filenames safely per RFC 6266 / RFC 5987 (ASCII-safe quoted `filename="..."` fallback escaping/stripping `"` and non-ASCII, plus `filename*=UTF-8''<percent-encoded>` when needed) to prevent header injection and `UnicodeEncodeError` in ASGI/uvicorn.
- `Content-Security-Policy: default-src 'none'; sandbox` is always set on `/api/artifacts/{art_id}/content` so inline SVG or active content opened directly in a browser tab cannot execute scripts in the `workagent` origin.
- `?version=` returns `HTTP 400` when non-integer or `< 1`, and `HTTP 404` when a valid integer `>= 1` does not exist.
- Standard error shape: `{"error": {"code": "<code_str>", "message": "<msg>"}}` with status codes `400` (validation/invalid kind/bad filename/bad base64/invalid version/missing or duplicate content field), `404` (unknown artifact or version), `413` (exceeds 10 MiB).

### 4.3 JSON Shapes
```json
{
  "id": "art_a1b2c3d4",
  "filename": "prodtest-plan.md",
  "worktree_ref": "github:ynsr/workagent#300",
  "prodtest_ref": "github:ynsr/workagent#300",
  "kind": "prodtest",
  "mime_type": "text/markdown",
  "size_bytes": 4120,
  "current_version": 2,
  "sha256": "...",
  "created_at": "2026-12-22T00:00:00Z",
  "updated_at": "2026-12-22T01:00:00Z"
}
```

## 5. Frontend UI Specification (`web/src/`)

### 5.1 Design & Component Rules
- Use only semantic Tailwind tokens from `web/src/index.css` (`bg-background`, `bg-card`, `bg-muted`, `text-foreground`, `text-muted-foreground`, `border-border`, `text-primary`, `bg-accent`, `text-destructive`, etc.) so both light and dark modes render cleanly.
- **Zero hardcoded hex colors** and **zero raw `<button>` elements** in all new or modified artifact UI. Use existing primitives: `@/components/ui/button`, `@/components/ui/badge`, `@/components/ui/select`, and `@/components/LaunchDrawer`. Create `web/src/components/ui/dialog.tsx` wrapping the already-installed `@radix-ui/react-dialog` dependency (since only `alert-dialog.tsx` and `command.tsx` exist today).

### 5.2 Shared Components
- **`web/src/components/ArtifactList.tsx`**
  - Lists artifacts scoped to a `worktreeRef` or `prodtestRef`.
  - Shows kind `Badge` (`spec` / `plan` / `prodtest` / `doc` / `other`), filename, version pill (`vN`), human-readable byte size, relative `updated_at` timestamp (with exact ISO timestamp tooltip), Preview action, Download link/button, and Delete action (with confirmation).
  - Clean empty state when no artifacts exist for the scope.
- **`web/src/components/ArtifactReaderDialog.tsx`**
  - Built on `@/components/ui/dialog` with an **Expand / Restore** toggle button to switch between standard modal width and expanded viewport reading mode for wide tables and code blocks.
  - Header controls: filename, kind badge, version selector (`v1..vN`, defaulting to latest), Copy content button (text/markdown), Download button, Expand toggle, and Close.
  - Content renderers:
    - **Markdown** (`.md` / `.markdown` / `text/markdown`): inline rendering using already-installed `react-markdown` + `remark-gfm`, styled with semantic light/dark utility rules (headings, tables, blockquotes, fenced code blocks, inline code, links, task lists — zero hardcoded hex).
    - **Text / JSON / YAML / TOML / code**: scrollable monospace `<pre>` (`font-mono bg-muted text-foreground border border-border rounded-md p-3`).
    - **Images** (`image/*`): `<img>` referencing `/api/artifacts/{id}/content?version=<N>` with `alt={filename}`. SVG is rendered strictly via `<img>` (never `dangerouslySetInnerHTML`).
    - **Other binary types**: metadata summary card + Download button.

### 5.3 Page Integrations
- **`web/src/pages/WorktreeWorkspace.tsx`**:
  - Extend `InspectorTab` to `"summary" | "flows" | "prodtest" | "artifacts"`.
  - Convert the inspector tab bar to a 4-tab layout using `@/components/ui/button` (no raw `<button>` elements), displaying an artifact count badge on the `Artifacts` tab.
  - Render `<ArtifactList worktreeRef={refKey} onSelect={setActiveArtifact} />` inside the tab; clicking opens `ArtifactReaderDialog`.
- **`web/src/pages/Prodtests.tsx`**:
  - Add a linked Artifacts button/badge per prodtest row that opens a `LaunchDrawer` (matching the existing `previewIssue` drawer pattern) containing `<ArtifactList prodtestRef={r.issue_key} onSelect={setActiveArtifact} />`.
  - Clicking an artifact opens `ArtifactReaderDialog`.

### 5.4 Data Layer & CDC
- `web/src/lib/api.ts`: Add `Artifact`, `ArtifactVersion`, `fetchArtifacts(filters)`, `fetchArtifact(id)`, `fetchArtifactText(id, version?)`, `artifactContentUrl(id, opts?)`, and `deleteArtifact(id)`.
- `web/src/lib/queries.ts`: Add `queryKeys.artifacts(filters)` and `useArtifacts` / `useArtifactDetail` TanStack Query hooks.
- `web/src/hooks/useServerEvents.ts`: Add `case "artifacts": scheduleInvalidate(["artifacts"])` and invalidate `["artifacts"]` on SSE reconnect.

## 6. Agent Skill (`skills/using-workagent/SKILL.md`)

Author `skills/using-workagent/SKILL.md` in this repository with YAML frontmatter (`name: using-workagent`, concise `description`). Cover:
- When and how to register task artifacts (`spec`, `plan`, `prodtest`, `doc`, `other`) with `workagent artifact add`.
- Full CRUD examples (`add`, `list`, `read`, `update`, `delete`) using `--json`, auto-detection vs explicit `--worktree` / `--prodtest` / `--name` / `--version`.
- Persistence across `workagent cleanup` and recommended naming conventions.
- Concise core `workagent` CLI conventions (`--json`, stdout vs stderr, exit codes `0/1/2/130`, ref formats, `--dry-run`/`--yes`, `-h` vs `-hc`).

## 7. Verification Strategy

- **Backend unit & integration tests**:
  - `tests/test_store_artifacts.py`: ID generation, atomic writes, append-only `v1..vN`, concurrent `update` safety, 10 MiB cap, filename traversal rejection (allowing `v1..v2.md`), path-boundary `detect_worktree_ref` (ignoring soft-deleted rows), MIME detection, kind defaults/validation, delete cleanup, and rollback on DB failure.
  - `tests/test_cli_artifact.py`: `add`/`list`/`read`/`update`/`delete` with `--json` and stdin `-`, auto-detection from `WORKAGENT_WORKTREE_REF`/`WORKAGENT_PRODTEST_REF`/`cwd`, ambiguity handling on filename read, non-TTY `--yes` gate, and **survival across `workagent cleanup --hard-delete`**.
  - `tests/test_webapp_artifacts.py`: all REST endpoints (`GET/POST/PUT/DELETE`), base64 binary upload/download, `content`/`content_base64` exclusivity & invalid/oversized base64 rejection, `?version=` `400` vs `404`, `Content-Disposition` (RFC 6266/5987, forced `attachment` for HTML/XHTML) + `X-Content-Type-Options: nosniff` + `Content-Security-Policy: default-src 'none'; sandbox`, and `400`/`404`/`413` error shapes.
  - Existing gates: `tests/test_cli_help.py`, `tests/test_webapp_data.py`, `tests/test_store_sqlite.py`.
- **Frontend tests & gates**:
  - `ArtifactList.test.tsx`, `ArtifactReaderDialog.test.tsx` (Markdown GFM tables/code, expand toggle, version switcher, text/image/binary modes, no raw `<button>` or hex), updated `WorktreeWorkspace.test.tsx`, `Prodtests.test.tsx`, and `useServerEvents.test.ts`.
  - Gates: `cd web && npm test -- --run && npx eslint . && npm run build`.
