# Rollback Action and Flow Step Design

> Issue: [#362](https://github.com/ynsr/workagent/issues/362)
> Date: 2026-12-25
> Status: Approved Design (Spec Review)

## 1. Intent & Goals

Provide a branchless release rollback action and flow step for release-able repositories (registered repos with a configured `release_branch`), delegating remote CI rollback triggers and inspection to the existing `gitsmith rollback` CLI.

- **Single cohesive PR**: Wrapper, per-repo defaults, CLI command group, flow step engine, REST API endpoints, Web UI modal/entry points, help catalog, API contract docs, and tests.
- **Safety first**: Require a configured `release_branch`, share `.release.lock` with `workagent release`, require confirmation on TTY / `--yes` or `--dry-run` on non-TTY, and record repo-scoped `runs` audit rows for every non-dry-run apply.
- **Deterministic flow integration**: Support both conditional post-release / post-prodtest safety-net rollbacks (`trigger: "on_failure"`) and standalone rollback flows (`trigger: "always"`) without invoking an AI harness.
- **Discoverable UI**: Expose Rollback from both the Repos page and `ReleaseCard` (even when `diff_count === 0`, the exact state immediately after a release when rollbacks are most likely needed).

## 2. `gitsmith` Wrapper (`src/workagent/gitsmith.py`)

Add three thin JSON-parsing wrappers using `require_gitsmith()` and `run_cmd(..., cwd=repo)`. All three pass `--json`, run with `cwd=repo`, and raise `HarnessError` if stdout cannot be parsed as JSON or returns an unexpected shape.

- `rollback_refs(repo: Path, *, kind: str = "tags", limit: int = 20, provider: str | None = None) -> list[dict]`
  - Calls `gitsmith rollback refs --repo <repo> --kind <kind> --limit <limit> [--provider <provider>] --json`.
  - Returns rows with `{kind, ref, sha, date, subject}` (commits also include `author`).
- `rollback_apply(repo: Path, ref: str, *, branch: str, var: str | None = None, remote: str | None = None, provider: str | None = None, workflow: str | None = None, raw: bool = False, dry_run: bool = False, yes: bool = False) -> dict`
  - Calls `gitsmith rollback apply <ref> --repo <repo> --branch <branch> [--var <var>] [--remote <remote>] [--provider <provider>] [--workflow <workflow>] [--raw] [--dry-run] [--yes] --json`.
  - Returns `{status, dry_run, provider, repo, release_branch, target_ref, target_sha, var_name, raw, pipeline_id, pipeline_status, web_url, payload, actions}`.
- `rollback_status(repo: Path, *, branch: str, var: str | None = None, limit: int = 5, remote: str | None = None, provider: str | None = None) -> list[dict]`
  - Calls `gitsmith rollback status --repo <repo> --branch <branch> [--var <var>] --limit <limit> [--remote <remote>] [--provider <provider>] --json`.
  - Returns rows with `{pipeline_id, status, source, branch, rollback_version, created_at, web_url}`.

## 3. Locking (`src/workagent/release_lock.py`)

- Share `.release.lock` (`release_lock.lock_path(base, repo_name)` and `release_lock.held_lock(path)`) between `workagent release` and non-dry-run `workagent rollback apply` so a release and a rollback can never race on the same repository.
- Update the contention error message in `held_lock` from `"release already running for {name}"` to `"release/rollback already running for {name}"`.

## 4. Per-Repo Rollback Defaults (`store_sqlite.py`, `repos.py`, `cli_repo*.py`)

Add an idempotent SQLite migration on the `repos` table:

- `rollback_var TEXT NOT NULL DEFAULT ''` — custom CI variable name (empty = `gitsmith` default `ROLLBACK_VERSION`).
- `rollback_workflow TEXT NOT NULL DEFAULT ''` — GitHub Actions workflow filename/id (empty = `gitsmith` default).
- `rollback_ref_kind TEXT NOT NULL DEFAULT 'tags'` — default ref picker kind (`tags` or `commits`).

Include these fields in the `repos` table DDL for fresh databases, `repo_to_dict`/load helpers, and `repos.update_repo`.

Expose flags on `workagent repo update NAME`:

- `--rollback-var TEXT`
- `--rollback-workflow TEXT`
- `--rollback-ref-kind TEXT` (validated against `("tags", "commits")`; invalid value exits 2)

`workagent rollback` commands and Web UI rollback endpoints inherit these per-repo defaults unless explicitly overridden by CLI flags or query/body parameters.

## 5. CLI Surface (`src/workagent/cli_rollback.py`)

Register a top-level `workagent rollback` Typer group in `src/workagent/cli.py` (with explicit subcommands matching `gitsmith rollback`, avoiding positional/subcommand ambiguity in `cli_release.py` and ensuring clean introspection by `test_specs_mirror_cli_flags` and `cli_help_catalog.py`).

### 5.1 `workagent rollback apply <repo> [ref]`

Flags:

- `--var TEXT` (defaults to repo's `rollback_var` if set)
- `--workflow TEXT` (defaults to repo's `rollback_workflow` if set)
- `--raw` (treat `ref` as a raw image/version tag without git ref lookup)
- `--remote TEXT` (forwarded to `gitsmith rollback apply --remote`)
- `--provider TEXT` (`github|gitlab`, forwarded to `gitsmith`)
- `--kind TEXT` (`tags|commits`, defaults to repo's `rollback_ref_kind`; used when interactively picking a missing `ref`)
- `--wait / --no-wait` (default `False` on CLI)
- `--timeout TEXT` (default `"15m"`, parsed duration used when `--wait` is enabled)
- `--dry-run` (preview payload/actions without acquiring lock or inserting a `runs` row)
- `--yes / -y` (skip interactive confirmation)
- `--json` (emit JSON result to stdout; logs/prompts to stderr)

Behavior:

1. Resolve `<repo>` via `repos.resolve_repo` / `store.load_repos()`. Require a non-empty `release_branch`; otherwise exit 2 with an actionable hint (`repo update <name> --release-branch <branch>`).
2. If `ref` is omitted:
   - On a TTY: fetch candidates via `gitsmith.rollback_refs(repo_path, kind=effective_kind, provider=provider)` and prompt with `pick.py`. Aborting exits 2 (no target ref selected).
   - On non-TTY: exit 2 requiring an explicit `ref`.
3. Confirmation gate:
   - If `--dry-run`: pass `dry_run=True` to `gitsmith.rollback_apply`, skip `.release.lock`, skip `runs` row creation, and print result.
   - Otherwise, if non-TTY and not `--yes`: exit 2 (`"non-interactive rollback requires --yes or --dry-run"`).
   - If TTY and not `--yes`: prompt for confirmation showing repo name, `release_branch`, target `ref`, `var`, and `raw`.
4. Acquire `.release.lock` via `release_lock.held_lock`.
5. Call `gitsmith.rollback_apply(..., branch=release_branch, yes=True)`.
6. Record a repo-scoped `runs` row (`worktree_ref=None`, `command="rollback"`, `session_type="rollback"`, `initiator_command="rollback"`) with metadata:
   - `repo`, `release_branch`, `target_ref`, `target_sha`, `var_name`, `raw`, `pipeline_id`, `pipeline_status`, `web_url`.
7. If `--wait` is enabled:
   - Poll `gitsmith.rollback_status(repo_path, branch=release_branch, var=effective_var, limit=10, remote=remote, provider=provider)` until the triggered pipeline (matched by `pipeline_id`, or newest matching rollback pipeline on `release_branch` if `pipeline_id` is absent) reaches a terminal status or `--timeout` elapses.
   - Update the `runs` row metadata (`pipeline_status`, `web_url`) and finish state:
     - `success` / `passed` → finish `finished` (exit 0).
     - `failed` / `canceled` / `cancelled` / timeout → finish `failed` (exit 1).
8. If `--wait` is disabled: finish the `runs` row as `finished` (exit 0) once `gitsmith.rollback_apply` succeeds (or `failed`, exit 1 on `HarnessError`).

### 5.2 `workagent rollback refs <repo>`

Flags: `--kind` (defaults to repo's `rollback_ref_kind`), `--limit` (default `20`), `--provider`, `--json`.
Read-only wrapper over `gitsmith.rollback_refs`. Renders a Rich table or JSON on stdout.

### 5.3 `workagent rollback status <repo>`

Flags: `--var` (defaults to repo's `rollback_var`), `--limit` (default `5`), `--remote`, `--provider`, `--json`.
Requires repo's `release_branch` (exit 2 if unset). Read-only wrapper over `gitsmith.rollback_status`. Renders a Rich table or JSON on stdout.

### 5.4 Help Catalog

Update `src/workagent/cli_help_catalog.py` / `cli_help_subcommands*.py` with the `rollback` group and its `apply`, `refs`, and `status` leaf entries using closed safety tags (`mutates-remote` for `apply`, `read-only` for `refs`/`status`), staying within root/group/leaf budgets and passing `tests/test_cli_help.py`.

## 6. Flow Step (`store_flows.py`, `cli_flow_steps.py`, `cli_flow_run.py`, `cli_flow_util.py`)

### 6.1 Template Schema & Validation

- Add `"rollback"` to `STEP_KINDS` and `SEQUENTIAL_ONLY_STEPS` in `src/workagent/store_flows.py`.
- Do NOT add `"rollback"` to `HARNESS_STEP_KINDS` (deterministic `gitsmith` CLI call, no AI harness).
- Mirror the exact constants and validation rules in `web/src/components/ChainEditor.tsx` (`validateChain`).
- Step config keys:
  - `trigger`: `"on_failure"` or `"always"` (default `"on_failure"` when immediately following `release`/`prodtest_run`, otherwise `"always"`).
  - `ref`: optional explicit tag/commit/raw string.
  - `raw`: bool (default `False`).
  - `var`: optional CI variable override.
  - `workflow`: optional GitHub workflow override.
  - `wait`: bool (default `True` inside flow steps).
  - `timeout`: duration string (default `"15m"`).
- Validation rules in `validate_template` (exit 2 on violation):
  - At most one `rollback` step per template.
  - `trigger` must be `"on_failure"` or `"always"`.
  - When `trigger == "on_failure"`: the `rollback` step must immediately follow `release` or `prodtest_run`, and must be the last step in the template.
  - When `trigger == "always"`: allowed as a standalone rollback step (not constrained to follow `release`/`prodtest_run`).
  - Update the `release` and `prodtest_run` placement checks so a trailing `rollback` step is allowed immediately after them (`release -> rollback`, `release -> prodtest_run -> rollback`).

### 6.2 Execution Semantics

Add `run_rollback_step(repo_snapshot: dict, config: dict, json_output: bool, spawn, manual) -> dict` in `src/workagent/cli_flow_steps.py` and dispatch it from `src/workagent/cli_flow_run.py` (with `_step_command_info` returning `("rollback", ["apply", repo], "rollback")`):

- Target ref resolution:
  1. Explicit `config["ref"]` if non-empty.
  2. Otherwise, when running after `release`/`prodtest_run`, fall back to `repo_snapshot["last_release"]["old_tip"]`.
  3. If neither is available, raise `HarnessError("rollback step has no target ref and no last_release.old_tip", exit_code=2)`.
- Lock contention: if `.release.lock` is already held, return `{"skipped": "release-locked", "repo": repo}` (matching `run_release_step`).
- `trigger == "on_failure"`:
  - If the preceding `release` or `prodtest_run` step **succeeded**: mark the `rollback` step `skipped` with detail `"preceding step succeeded"`, and continue to mark the flow `done`.
  - If the preceding `release` or `prodtest_run` step **failed**: do not abort before running `rollback`. Execute `rollback` with `wait=config.get("wait", True)` and `timeout=config.get("timeout", "15m")`, record the `rollback` step result as `done` (with `pipeline_id`/`web_url`) or `failed`, and mark the **overall flow status as `failed`** (because the release/prodtest failed and required rollback).
- `trigger == "always"`:
  - Execute unconditionally; flow finishes `done` on rollback success and `failed` on rollback failure.
- Child run row: created via `_begin_step_run` with `command="rollback"`, `session_type="rollback"`, `flow_id`, `parent_run_id`, `step_index`, and rollback metadata (`repo`, `release_branch`, `target_ref`, `target_sha`, `var_name`, `raw`, `pipeline_id`, `pipeline_status`, `web_url`).

## 7. Web Backend & API Contract (`web_args.py`, `webapp.py`, `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`)

### 7.1 `web_args.py`

- Register `"rollback"` in `SPECS`:
  - `confirm_subs: ("apply",)`
  - `key`: `f"rollback:{_first_positional(args[1:], VAL_FLAGS['rollback apply'])}"` for `apply`, `"rollback:read"` (or repo-scoped) for read-only subs.
- Add `BOOL_FLAGS` and `VAL_FLAGS` entries for:
  - `rollback apply`: bool `("--raw", "--wait", "--no-wait", "--dry-run", "--yes", "-y", "--json")`, val `("--var", "--workflow", "--remote", "--provider", "--kind", "--timeout")`.
  - `rollback refs`: bool `("--json",)`, val `("--kind", "--limit", "--provider")`.
  - `rollback status`: bool `("--json",)`, val `("--var", "--limit", "--remote", "--provider")`.
- Add `--rollback-var`, `--rollback-workflow`, `--rollback-ref-kind` to `VAL_FLAGS["repo update"]`.

### 7.2 REST Endpoints (`src/workagent/webapp.py`)

- `GET /api/repos/{name}/rollback/refs?kind=tags|commits&limit=20`
  - Read-only; resolves repo by `{name}`, inherits repo's `rollback_ref_kind` when `kind` is omitted, calls `gitsmith.rollback_refs`.
  - Returns `404` for unknown repo, `400` for invalid `kind`/`limit`, `200 {"repo", "kind", "refs": [...]}` on success.
- `GET /api/repos/{name}/rollback/status?limit=5`
  - Read-only; resolves repo by `{name}`, requires `release_branch` (`400` if unset), inherits repo's `rollback_var`, calls `gitsmith.rollback_status`.
  - Returns `200 {"repo", "release_branch", "statuses": [...]}` on success.
- Mutations reuse `POST /api/runs` with `{"command": "rollback", "args": ["apply", "<repo>", "<ref>", ...], "confirm": true}` (spawns `sys.executable -m workagent rollback apply ... --yes`). Dry-run previews pass `"--dry-run"` without needing remote mutation.

### 7.3 Docs

Update `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md` in the same PR.

## 8. Web Frontend (`web/src/`)

- **New `web/src/components/RollbackDialog.tsx`**:
  - Destructive confirmation modal displaying repo name and `release_branch`.
  - Tags/Commits toggle backed by `GET /api/repos/{name}/rollback/refs`.
  - Target ref dropdown populated from refs, plus a `--raw` toggle switching to a free-text input.
  - Collapsible advanced options: `--var`, `--workflow`, and `--wait` toggle.
  - **Dry-run preview** button running `POST /api/runs` with `--dry-run` and rendering the preview payload/actions inline.
  - **Recent rollbacks** section backed by `GET /api/repos/{name}/rollback/status` with status badges and external `web_url` links.
  - Primary destructive **Rollback** button triggering `POST /api/runs` (`confirm: true`).
- **`web/src/components/ReleaseCard.tsx`**:
  - Render release-branched repos with a **Rollback** button even when `diff_count === 0` / `!data?.releasable`, so rollback is immediately available right after a release.
  - Keep `ReleaseReadyCount` counting only `data?.releasable` repos.
- **`web/src/pages/ReposPage.tsx`** (and repo edit modal):
  - Show a **Rollback** button on any repo with a configured `release_branch`.
  - Add edit fields for `rollback_var`, `rollback_workflow`, and `rollback_ref_kind` (`tags|commits`).
- **Flow UI**:
  - `web/src/components/ChainEditor.tsx`: add `"rollback"` to `STEP_KINDS`, mirror `validateChain` rules, render step config fields (`trigger`, `ref`, `raw`, `var`, `workflow`, `wait`, `timeout`).
  - `web/src/components/FlowStepper.tsx`: label `rollback: "Rollback"`.
  - `web/src/components/FlowTemplateForm.tsx` & `web/src/components/FlowWizard.tsx`: support templates containing `rollback` steps.
  - `web/src/lib/runs.ts`: add `rollback: "Rollback"` to run kind labels.

## 9. Testing & Verification Plan

### Backend (`uv run pytest`)
- `tests/test_gitsmith_rollback.py`: arg building, `--json` parsing, error handling for `rollback_refs`, `rollback_apply`, `rollback_status`.
- `tests/test_cli_rollback.py`: `apply`/`refs`/`status`, missing `release_branch` (exit 2), interactive picker vs non-TTY (exit 2), lock contention against `.release.lock`, `--dry-run` skips lock & DB row, actual apply records repo-scoped `runs` row with full audit metadata, `--wait` polling terminal states (success/failed/timeout), per-repo defaults inheritance and CLI overrides.
- `tests/test_flow_rollback.py`: `validate_template` rules (`on_failure` placement, `always` standalone, max one rollback, `release -> rollback`, `release -> prodtest_run -> rollback`), `on_failure` skip on success, `on_failure` trigger with `old_tip` fallback keeping flow `failed`, `always` flow finishing `done`, child run row attribution.
- `tests/test_webapp_rollback.py`: `GET /api/repos/{name}/rollback/refs`, `GET /api/repos/{name}/rollback/status`, `POST /api/runs` for `rollback apply`.
- Parity & help gates: `tests/test_webapp_data.py::test_specs_mirror_cli_flags`, `tests/test_cli_help.py`, full `uv run pytest -q`.

### Frontend (`cd web`)
- `RollbackDialog.test.tsx`, `ReleaseCard.test.tsx`, `ChainEditor.test.tsx`, `flowExecution.test.ts`, `runs.test.ts`.
- Gates: `npm test`, `npm run lint`, `npm run build`.
