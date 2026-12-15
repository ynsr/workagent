# Prodtest Plan Detection in PR/MR and Release Contexts — Design Spec

- **Issue:** https://github.com/ynsr/workagent/issues/290
- **Date:** 2026-12-15
- **Status:** Approved

## 1. Problem & Goal

Today, `prodtest_items` in SQLite only receives `plan_path`, `plan_revision`, `plan_risk`, and `plan_diff_hash` when `workagent prodtest plan` runs locally. As a result:

1. `workagent release` (`_prodtest_post_release`) upserts `release_sha` and `status='pending_prodtest'` without populating plan metadata, leaving the **Plan** column blank (`—`) on the Prodtests page and disabling plan preview.
2. Prodtest plans committed in PRs/MRs or releases by teammates (or after a local worktree is cleaned up) are never discovered in `prodtest_items`.
3. `workagent prodtest run` and `prodtest run --all` skip items whose plan file is not on disk in an active local worktree, even when the plan exists in `release_sha`.

**Goal:** Automatically detect prodtest plans across local worktrees, PRs/MRs (local git and remote `gh`/`glab`), and release commits/branches; persist their metadata and source in `prodtest_items`; surface them in the Prodtests table and plan viewer; and allow `prodtest run` / `--all` to execute released plans without requiring a local worktree.

## 2. Non-Goals

- Executing `prodtest run` against unreleased PR/MR-only plans (they remain `status='pending'`, previewable and re-plannable until released).
- Replacing the existing YAML plan schema or `validate_plan.py` rules.
- Polling remote PRs/MRs on every `GET /api/prodtests` request (remote lookups only run during `prodtest sync` or cached on-demand plan view).

## 3. Data Model (`store_sqlite.py`)

Add three nullable-default text columns to `prodtest_items` via a new idempotent SQLite migration (following the existing `PRAGMA table_info(prodtest_items)` pattern):

| Column | Type | Default | Semantics |
|---|---|---|---|
| `plan_source` | `TEXT NOT NULL` | `''` | Origin of the detected plan: `local`, `git`, `pr`, `mr`, or `''` (unknown/legacy). |
| `plan_ref` | `TEXT NOT NULL` | `''` | Source locator: commit SHA (`git`), PR/MR URL (`pr`/`mr`), or worktree/repo path (`local`). |
| `repo_key` | `TEXT NOT NULL` | `''` | Registered repo name (or checkout root basename) that owns the plan, enabling worktree-less resolution. |

`plan_path` continues to store the canonical path:
- Absolute path on disk when `plan_source == 'local'`.
- Repo-relative path (e.g. `.workagent/prodtest/plans/PROJ-123.yaml`) when `plan_source in ('git', 'pr', 'mr')`.

This keeps `planBasename()`, search filters, CSV/JSON export, and existing CLI output working without breaking changes.

## 4. Plan Detection Engine (`src/workagent/prodtest_detect.py`)

Create a focused module `src/workagent/prodtest_detect.py` (~250–350 lines) responsible for discovering, parsing, and recording prodtest plans.

### 4.1 Plan Discovery & Matching Rules

In any scanned context (worktree, repo checkout, git commit/tree, or PR/MR diff):
1. Scan `.workagent/prodtest/plans/*.yaml` and `.workagent/prodtest/plans/*.yml`.
2. Parse the YAML (using `yaml.safe_load`, capped at `DEFAULT_MAX_PLAN_BYTES = 512 KiB`) to extract:
   - `issue_key`: from YAML `issue` / `issue_key` field if present; otherwise derived from filename stem (`<KEY>.yaml` → `<KEY>`, `mr-<N>.yaml` → linked issue key if known, else `mr-<N>`).
   - `plan_revision`: `int(parsed.get("revision") or 0)`.
   - `plan_risk`: `parsed.get("risk")` (or `risk.level` when a dict).
   - `plan_diff_hash`: `parsed.get("diff_hash")` or `parsed.get("base", {}).get("diff_hash")`.
3. Invalid/unreadable YAML files are skipped with a stderr warning (never aborting detection for other plans).

### 4.2 Detection Sources & Priority

1. **Local disk (`local`)**: Active linked worktrees (`.workagent/prodtest/plans/`) and registered repo checkouts.
2. **Release git commit/branch (`git`)**:
   - Given a `release_sha` (or `origin/<release_branch>` tip), run `git ls-tree -r --name-only <sha> .workagent/prodtest/plans` and read blobs via `git show <sha>:<rel_path>`.
   - During `workagent release`, inspect the released commit range (`old_tip..pinned`) and `pinned` tree so every released issue's plan is matched and recorded immediately.
3. **PR/MR context (`pr` / `mr`)**:
   - **Local git first**: If the PR/MR branch exists locally (worktree or `origin/<branch>`), inspect it via local git.
   - **Remote fallback (`gh` / `glab`)**: When not present locally (and `--local-only` is not set):
     - GitHub: `gh pr list --state open --json number,url,headRefName,headRefOid,files` (or `gh pr view` for a single PR) to find changed files under `.workagent/prodtest/plans/*.{yaml,yml}`, then fetch raw file content via `gh api repos/{owner}/{repo}/contents/{path}?ref={headRefOid}`.
     - GitLab: `glab mr list` / `glab api projects/:id/merge_requests/{iid}/changes` and `glab api projects/:id/repository/files/{encoded_path}/raw?ref={sha}`.
   - Cache remote plan blobs in `state.db` or `~/.config/workagent/cache/prodtest_plans/` with a configurable TTL (`WORKAGENT_PRODTEST_REMOTE_TTL_S`, default `300`s) and bounded subprocess timeouts (10s).

### 4.3 Upsert & Status Preservation Policy

`record_detected_plan(detected: DetectedPlan)` applies these strict rules:

| Existing row? | Detected context | Resulting `status` | Plan metadata update |
|---|---|---|---|
| No | PR/MR (`pr`, `mr`, `local`) | `pending` | Populate `plan_path`, `plan_revision`, `plan_risk`, `plan_diff_hash`, `plan_source`, `plan_ref`, `repo_key`. |
| No | Release (`git` with `release_sha`) | `pending_prodtest` (+ `release_sha`, `released_at`) | Populate all plan metadata fields. |
| Yes | Any | **Never downgrade/overwrite** existing `status` (only promote `pending` → `pending_prodtest` when a `release_sha` is newly attached). | Backfill empty `plan_path`/`plan_source`/`plan_ref`/`repo_key`, or update when `detected.plan_revision > stored.plan_revision` or `detected.plan_diff_hash != stored.plan_diff_hash` (with non-empty detected hash). |

## 5. Trigger Points & CLI

1. **Release hook (`src/workagent/cli_release.py`)**:
   - In `_prodtest_post_release(path, release_branch, pinned, subjects, released)`: scan `pinned` (`.workagent/prodtest/plans/`) via `prodtest_detect.detect_in_git_ref(repo_path, pinned, repo_key=name)` and attach matched plan metadata alongside `release_sha`, `released_at`, and `status='pending_prodtest'` for each released issue. Also discover any plan added in `old_tip..pinned` whose issue wasn't in `released`.
2. **PR/MR sync hook (`src/workagent/cli_sync.py`)**:
   - Best-effort local detection when syncing a worktree/PR/MR so its plan appears in `prodtest_items` without waiting for a manual sync.
3. **New CLI command: `workagent prodtest sync`**:
   - Flags: `--repo <name>` (optional, repeatable or single repo name; default all registered repos), `--local-only` (skip `gh`/`glab` API calls), `--json`.
   - Scans linked worktrees, release branch tips, and (unless `--local-only`) open PRs/MRs across target repos.
   - Idempotent; prints a summary table (or JSON) of `discovered`, `updated`, and `unchanged` items.
   - Registered in `cli_help_catalog.py` / `cli_help_subcommands*.py` (safety tag: `mutates-local`) and `web_args.py` (`SPECS`).
4. **Lightweight read-time local fallback**:
   - `GET /api/prodtests` and `workagent prodtest list`: for any existing row with empty `plan_path`, perform a fast local-only lookup (worktree/repo/`release_sha` git object — zero network) to populate display fields in the response (and optionally backfill the row).

## 6. Using Detected Plans in Prodtest Actions

1. **`read_prodtest_plan` (`src/workagent/prodtest_plan.py`)**:
   - Extend `_read_plan_bytes` to honor `plan_source`/`plan_ref`/`repo_key`:
     - `local` → read from disk.
     - `git` → `git -C <repo_dir> show <plan_ref>:<plan_path>` (or `release_sha`).
     - `pr` / `mr` → read from local git if present, else cached remote `gh`/`glab` fetch.
   - Return `plan_source`, `plan_ref`, and `repo_key` in the JSON payload.
2. **`workagent prodtest run <ref>` & `prodtest run --all` (`cli_prodtest_run.py`, `cli_prodtest_checks.py`)**:
   - When `_resolve_issue_context` finds no active worktree link, fall back to the `prodtest_items` row (`repo_key` + `release_sha`) to synthesize the minimal repo entry.
   - In `_run_locked`: after checking out `release_sha` into the ephemeral worktree (`checkout`), resolve the plan file inside `checkout / plan_path` (or materialize from `git show <release_sha>:<plan_path>` into `out_dir`) when no local worktree plan exists.
   - In `_prodtest_eligibility` (`--all`): iterate both active links **and** `prodtest_items` rows that have `release_sha` + resolvable plan (deduplicated by `issue_key`), so release-detected plans with no local worktree are eligible for `--all`.
   - PR/MR-only items (`status='pending'`, empty `release_sha`) remain gated from `prodtest run` with the existing clear error (`no release recorded`), while remaining previewable and re-plannable.

## 7. Web API & Frontend

1. **Backend (`src/workagent/webapp.py`, `web/API_CONTRACT.md`)**:
   - `GET /api/prodtests` includes `plan_source`, `plan_ref`, `repo_key` on each row.
   - `GET /api/prodtests/{issue_key}/plan` includes `plan_source`, `plan_ref`, `repo_key` and supports `pr`/`mr` remote fallback.
   - `POST /api/runs` supports `command: "prodtest"`, `args: ["sync", ...]` via `web_args.py` parity.
2. **Frontend (`web/src/lib/api.ts`, `web/src/pages/Prodtests.tsx`, `web/src/components/ProdtestPlanViewer.tsx`)**:
   - Extend `ProdtestRow` and `ProdtestPlanResponse` with optional `plan_source`, `plan_ref`, `repo_key`.
   - Add a **Sync** button in the Prodtests page header actions that launches `prodtest sync` (with toast + refetch on completion).
   - In the **Plan** column: show the clickable preview badge whenever `r.plan_path` is present, with a concise source tag/tooltip (e.g., `PR #42`, `MR !12`, `release abc1234`, or `local`).
   - In `ProdtestPlanViewer`: display the plan source badge and clickable `plan_ref` link when it is a PR/MR URL.

## 8. Error Handling & Testing

- **Offline / CLI missing**: If `gh`/`glab` is unavailable or times out, `prodtest sync` logs a warning to stderr and continues with local git results (exit 0 unless all repos fail).
- **Isolation**: All tests use `tmp_path` + real `git init` repos and mocked `gh`/`glab` subprocesses; never touch real `~/.config/workagent/` or network.
- **Test coverage**:
  - `tests/test_prodtest_detect.py`: local, git commit/range, remote `gh`/`glab` (mocked + cache TTL), YAML `issue` vs. filename matching, status preservation rules.
  - `tests/test_cli_prodtest.py` / `tests/test_cli_release.py`: `prodtest sync` CLI flags & JSON output, `_prodtest_post_release` plan attachment, worktree-less `prodtest run` & `prodtest run --all`.
  - `tests/test_prodtest_plan.py` & `tests/test_webapp_data.py`: `read_prodtest_plan` for `git`/`pr`/`mr`, `/api/prodtests` fields, `test_specs_mirror_cli_flags`, `tests/test_cli_help.py`.
  - `web/src/pages/Prodtests.test.tsx` & `web/src/components/ProdtestPlanViewer.test.tsx`: Sync button, source badge/tooltip, plan preview.
