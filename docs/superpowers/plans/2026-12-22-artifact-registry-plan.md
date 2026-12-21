# Artifact Registry Implementation Plan

> Spec: [`docs/superpowers/specs/2026-12-22-artifact-registry-design.md`](../specs/2026-12-22-artifact-registry-design.md)
> Issue: [#300](https://github.com/ynsr/workagent/issues/300)

## Execution Steps

1. **Schema, migrations & CDC (`src/workagent/store_sqlite.py`)**
   - Add `artifacts` and `artifact_versions` tables (plus indexes `idx_artifacts_worktree`, `idx_artifacts_prodtest`, `idx_artifacts_kind`, `idx_artifacts_updated`) to `SCHEMA`.
   - Keep `worktree_ref` and `prodtest_ref` as plain indexed `TEXT NOT NULL DEFAULT ''` columns with **no foreign key / no `ON DELETE CASCADE`** so artifacts survive `workagent cleanup`, `link remove --hard-delete`, `link destroy-deleted`, `link gc`, and `prodtest delete`.
   - Add an idempotent migration `_migrate_artifacts(conn)` creating the tables and indexes for existing `state.db` files, invoked in `init_db` **before** `_migrate_change_log(conn)`.
   - Add `("artifacts", "id")` to `CDC_TABLES` so CLI/API mutations trigger `change_log` events pushed over `GET /api/events`.
   - Verify: `uv run pytest tests/test_store_sqlite.py -q`

2. **Artifact storage module & facade (`src/workagent/store_artifacts.py`, `src/workagent/store.py`)**
   - Create `src/workagent/store_artifacts.py` implementing:
     - Constants: `MAX_ARTIFACT_BYTES = 10 * 1024 * 1024`, `VALID_KINDS = ("spec", "plan", "prodtest", "doc", "other")`.
     - Validation helpers: `validate_filename` (basename only, max 255 chars, reject `/`, `\`, exact `.` and `..`, NUL, control chars; allow substrings like `v1..v2.md`), `normalize_kind` (default `prodtest` when `prodtest_ref` set else `doc`), `detect_mime_type` (explicit overrides for `.md`/`.markdown`, `.yaml`/`.yml`, `.json`, `.toml`, fallback UTF-8 `text/plain` vs `application/octet-stream`), `validate_mime_type` (strict `type/subtype` regex rejecting CRLF/parameters for API overrides), `generate_artifact_id` (`art_<8hex>` via `secrets.token_hex(4)`).
     - Path helper: `artifacts_root()` (`store.config_dir() / "artifacts"`) and safe path resolution strictly within `<config_dir>/artifacts/<art_id>/.versions/`.
     - Atomic snapshot writer (unique `.tmp-<uuid>` temp file in `.versions/` → fsync → reserve next version under `BEGIN IMMEDIATE` SQLite transaction → `os.replace(tmp, .versions/v<N>)`), unlinking only the unique temp file on DB transaction failure so concurrent `update` calls never corrupt a committed snapshot.
     - CRUD operations: `add_artifact`, `list_artifacts(worktree_ref, prodtest_ref, kind, name_pattern)`, `get_artifact(art_id)`, `list_artifact_versions(art_id)`, `resolve_artifact(id_or_name, worktree_ref, prodtest_ref)` (raises ambiguity error listing matching IDs), `read_artifact_content(art_id, version)`, `update_artifact(art_id, ...)`, `delete_artifact(art_id)` (DB row first, then `shutil.rmtree(..., ignore_errors=True)`).
     - Context helper: `detect_worktree_ref(cwd)` returning `worktrees.ref_key` using longest path-boundary match (`cwd == wt_path or cwd.is_relative_to(wt_path)` after `.resolve()`) against non-deleted `worktrees.path` rows (`deleted_at = ''`).
   - Re-export the artifact helpers through `src/workagent/store.py`.
   - Add `tests/test_store_artifacts.py` covering ID format, append-only `v1..vN`, concurrent `update` safety, 10 MiB cap, filename traversal rejection (while allowing `v1..v2.md`), path-boundary `detect_worktree_ref` (rejecting `/wt/foo-bar` for `/wt/foo` and soft-deleted rows), MIME detection, kind defaults/validation, DB-failure rollback, and delete cleanup.
   - Verify: `uv run pytest tests/test_store_artifacts.py -q`

3. **CLI command group, auto-detection & help catalog**
   - Create `src/workagent/cli_artifact.py` with Typer group `artifact_app` registered on `cli.app` in `src/workagent/cli.py` (`app.add_typer(artifact_app, name="artifact")`):
     - `add <file> [--name] [--kind] [--worktree] [--prodtest] [--note] [--json]` (supports `-` stdin with required `--name`).
     - `list [--worktree] [--prodtest] [--kind] [--name] [--json]` (Rich table by default; `{"artifacts": [...]}` with `--json`).
     - `read <id_or_name> [--version] [--worktree] [--prodtest] [--output] [--json]` (raw bytes/text to stdout or `--output`; JSON includes metadata, `versions`, and `content` or `content_base64`).
     - `update <id> <file> [--name] [--kind] [--worktree] [--prodtest] [--note] [--json]` (appends `v<N+1>`; supports `-` stdin).
     - `delete <id> [--yes] [--json]` (TTY confirm unless `--yes`; non-TTY without `--yes` exits `2`).
     - Auto-detect `--worktree` (`--worktree` → `WORKAGENT_WORKTREE_REF` → `cwd` match → `""`) and `--prodtest` (`--prodtest` → `WORKAGENT_PRODTEST_REF` → `""`).
   - Export `WORKAGENT_WORKTREE_REF` in `src/workagent/cli_harness.py` (`_run_harness`, derived from `run_key` / `result` / `detect_worktree_ref(worktree)` and saved/restored in `finally:` matching `WORKAGENT_PARENT_RUN_ID`), and `WORKAGENT_PRODTEST_REF` in `src/workagent/cli_prodtest_plan.py` and `src/workagent/cli_prodtest_run.py` (`_run_one`) before calling `_run_harness`.
   - Register `artifact` group and all 5 subcommands in `src/workagent/cli_help_catalog.py` and `src/workagent/cli_help_subcommands.py` (`SUBCOMMAND_HELP_META`) with valid safety tags and within line/char budgets.
   - Add `tests/test_cli_artifact.py` covering all 5 subcommands, `--json`, stdin `-`, env/`cwd` auto-detection, filename ambiguity exit `2`, non-TTY delete gate, and persistence across `workagent cleanup --hard-delete`.
   - Verify: `uv run pytest tests/test_cli_artifact.py tests/test_cli_help.py -q`

4. **REST API endpoints, parity & API docs**
   - Create `src/workagent/web_artifacts_routes.py` and mount it in `src/workagent/webapp.py` (`create_app()`):
     - `GET /api/artifacts` (`?worktree_ref=&prodtest_ref=&kind=&name=`) → `200 {"artifacts": [...]}`.
     - `POST /api/artifacts` (JSON `{filename, content|content_base64, kind?, worktree_ref?, prodtest_ref?, mime_type?, note?}`, requiring **exactly one** of `content` or `content_base64`, `validate=True` base64 with pre-decode length check `ceil(10 MiB / 3) * 4`) → `201 {"artifact": ...}`.
     - `GET /api/artifacts/{art_id}` → `200 {"artifact": ..., "versions": [...]}`.
     - `GET /api/artifacts/{art_id}/content` (`?version=&download=`, `400` on non-integer/`< 1` version) → raw bytes with `Content-Type`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`, and RFC 6266 / RFC 5987 safe `Content-Disposition: inline|attachment; ...` (forcing `attachment` for `download=1`, `text/html`, `application/xhtml+xml`, and non-previewable binary types).
     - `PUT /api/artifacts/{art_id}` (JSON `{content|content_base64, ...}`, same exclusivity and pre-decode base64 rules) → `200 {"artifact": ..., "version": ...}`.
     - `DELETE /api/artifacts/{art_id}` → `200 {"deleted": art_id}`.
     - Standard error shape `{"error": {"code", "message"}}` (`400`, `404`, `413` on >10 MiB).
   - Add `"artifact"` / `path.startswith("artifact ")` to the intentional skip list in `tests/test_webapp_data.py::test_specs_mirror_cli_flags` (served by dedicated REST routes, not `/api/runs`).
   - Document endpoints and schema in `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`.
   - Add `tests/test_webapp_artifacts.py` testing CRUD, binary base64 round-trip, `content`/`content_base64` exclusivity & invalid/oversized base64 rejection, version selection (`400` vs `404`), response headers (`CSP: default-src 'none'; sandbox`, `nosniff`, RFC 5987 `Content-Disposition`, forced `attachment` for HTML/XHTML), and `400`/`404`/`413` responses.
   - Verify: `uv run pytest tests/test_webapp_artifacts.py tests/test_webapp_data.py -q`

5. **Frontend API, CDC & shared artifact components (`web/src/`)**
   - `web/src/lib/api.ts`: Add `Artifact`, `ArtifactVersion`, `fetchArtifacts`, `fetchArtifact`, `fetchArtifactText`, `artifactContentUrl`, and `deleteArtifact`.
   - `web/src/lib/queries.ts`: Add `queryKeys.artifacts(filters)` and `useArtifacts` / `useArtifactDetail` hooks.
   - `web/src/hooks/useServerEvents.ts`: Add `case "artifacts": scheduleInvalidate(["artifacts"])` and invalidate `["artifacts"]` on reconnect.
   - Create `web/src/components/ui/dialog.tsx` wrapping the already-installed `@radix-ui/react-dialog` package (used by `ArtifactReaderDialog`).
   - Create `web/src/components/ArtifactList.tsx` using only semantic tokens from `web/src/index.css` and shadcn primitives (`Button`, `Badge`, zero raw `<button>`, zero hardcoded hex). Include kind badge, filename, version pill, size, relative timestamp with exact tooltip, preview, download, and confirmed delete.
   - Create `web/src/components/ArtifactReaderDialog.tsx` using `@/components/ui/dialog`, expand/restore toggle, version selector (`v1..vN`), copy & download buttons, inline Markdown via `react-markdown` + `remark-gfm` styled with semantic light/dark classes, monospace `<pre>` for text/JSON/YAML/TOML, `<img>` for images (including SVG safely via `<img>`), and download card for other binary types.
   - Add colocated tests `web/src/components/ArtifactList.test.tsx`, `web/src/components/ArtifactReaderDialog.test.tsx`, and update `web/src/hooks/useServerEvents.test.ts`.
   - Verify: `cd web && npm test -- --run`

6. **WorktreeWorkspace & Prodtests UI integration (`web/src/pages/`)**
   - `web/src/pages/WorktreeWorkspace.tsx`: Extend `InspectorTab` to `"summary" | "flows" | "prodtest" | "artifacts"`, switch the inspector tab bar to shadcn `Button` components (no raw `<button>` elements), show artifact count badge on `Artifacts`, render `<ArtifactList worktreeRef={refKey} />`, and open `ArtifactReaderDialog` on select.
   - `web/src/pages/Prodtests.tsx`: Add a linked Artifacts action/badge per row opening a `LaunchDrawer` (matching the existing `previewIssue` drawer pattern) with `<ArtifactList prodtestRef={r.issue_key} />` and `ArtifactReaderDialog`.
   - Update/add colocated tests for `WorktreeWorkspace` and `Prodtests`.
   - Verify: `cd web && npm test -- --run && npx eslint . && npm run build`

7. **Agent skill, changelog & full verification**
   - Create `skills/using-workagent/SKILL.md` with YAML frontmatter (`name: using-workagent`, `description`) covering artifact CRUD (`add|list|read|update|delete --json`, auto-detection, `--worktree`/`--prodtest`/`--kind`/`--name`/`--version`, cleanup persistence) and concise core `workagent` CLI conventions (`--json`, stdout/stderr split, exit codes, refs, `--dry-run`/`--yes`, `-h`/`-hc`).
   - Append a single line to `CHANGELOG.md` under `## Unreleased` ending with `[300]`.
   - Verify: `uv run pytest -q && (cd web && npm test -- --run && npx eslint . && npm run build)`
