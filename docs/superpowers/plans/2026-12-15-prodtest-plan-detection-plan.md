# Prodtest Plan Detection in PR/MR and Release Contexts — Implementation Plan

- **Issue:** https://github.com/ynsr/workagent/issues/290
- **Spec:** `docs/superpowers/specs/2026-12-15-prodtest-plan-detection-design.md`
- **Date:** 2026-12-15

## Overview

Implement automatic detection, persistence, display, and worktree-less execution of prodtest plans across local worktrees, PRs/MRs (local git + cached `gh`/`glab`), and release commits/branches.

---

## Task 1: SQLite Schema Migration & Store Support

**Files:**
- Modify: `src/workagent/store_sqlite.py`
- Modify: `src/workagent/store.py` (if `_PRODTEST_COLS` or wrapper helpers need updates)
- Test: `tests/test_store_sqlite.py` (or `tests/test_prodtest_store.py`)

**Steps:**
1. Add `plan_source TEXT NOT NULL DEFAULT ''`, `plan_ref TEXT NOT NULL DEFAULT ''`, and `repo_key TEXT NOT NULL DEFAULT ''` to the `CREATE TABLE IF NOT EXISTS prodtest_items` DDL in `src/workagent/store_sqlite.py`.
2. Add an idempotent migration function (checking `PRAGMA table_info(prodtest_items)` and `ALTER TABLE prodtest_items ADD COLUMN ...`) and register it in the migrations list.
3. Add `"plan_source"`, `"plan_ref"`, `"repo_key"` to `_PRODTEST_COLS` so `upsert_prodtest()` persists them.
4. Write unit tests verifying:
   - Fresh DB includes the new columns with empty-string defaults.
   - Migrating an older DB without the columns succeeds idempotently.
   - `upsert_prodtest` / `get_prodtest` / `list_prodtests` round-trip `plan_source`, `plan_ref`, `repo_key`.

**Verify:**
```bash
uv run pytest tests/test_store_sqlite.py -q
```

---

## Task 2: Core Detection Engine (`src/workagent/prodtest_detect.py`)

**Files:**
- Create: `src/workagent/prodtest_detect.py`
- Create: `tests/test_prodtest_detect.py`

**Steps:**
1. Define `DetectedPlan` dataclass:
   - `issue_key: str`, `plan_path: str`, `plan_revision: int`, `plan_risk: str`, `plan_diff_hash: str`, `plan_source: str` (`local|git|pr|mr`), `plan_ref: str`, `repo_key: str`, `release_sha: str = ""`, `released_at: str = ""`.
2. Implement YAML metadata extractor `_parse_plan_metadata(raw_bytes, rel_path, mr_number=None)`:
   - Caps read at `DEFAULT_MAX_PLAN_BYTES` (512 KiB).
   - Extracts `issue_key` from YAML `issue` / `issue_key` field, else filename stem (`<KEY>.yaml` or `mr-<N>.yaml`).
   - Extracts `plan_revision`, `plan_risk` (supporting dict `risk.level`), and `plan_diff_hash` (supporting `base.diff_hash`).
3. Implement source scanners:
   - `detect_in_local_dir(base_dir: Path, repo_key: str, plan_ref: str) -> list[DetectedPlan]`
   - `detect_in_git_ref(repo_dir: str, ref_sha: str, repo_key: str, *, release_sha: str = "", released_at: str = "") -> list[DetectedPlan]` using `git ls-tree -r --name-only <ref_sha> .workagent/prodtest/plans` and `git show`.
   - `detect_in_remote_prs(repo_dir: str, repo_key: str, tool: str) -> list[DetectedPlan]` using `gh` (GitHub) / `glab` (GitLab) with 10s subprocess timeout and file cache under `~/.config/workagent/cache/prodtest_plans/` (`WORKAGENT_PRODTEST_REMOTE_TTL_S=300`).
4. Implement `record_detected_plan(detected: DetectedPlan) -> str` returning `"discovered" | "updated" | "unchanged"`:
   - New PR/MR/local plan → `status="pending"`.
   - New release plan (`release_sha` set) → `status="pending_prodtest"`.
   - Existing row → never downgrade status; promote `pending` → `pending_prodtest` only if `release_sha` is newly attached; update plan metadata only when missing or `detected.plan_revision > stored` or `detected.plan_diff_hash` changed.
5. Implement `sync_prodtests(repo_names: list[str] | None = None, *, local_only: bool = False) -> dict`:
   - Iterates registered repos (or filtered `repo_names`), scanning active worktrees, release branch tip, and (unless `local_only`) open PRs/MRs.
   - Catches per-repo/remote errors, logs warnings to stderr, and returns `{"discovered": [...], "updated": [...], "unchanged": [...], "warnings": [...]}`.
6. Write unit tests in `tests/test_prodtest_detect.py` covering local disk, real `git init` commits, mocked `gh`/`glab` + cache TTL, YAML `issue` vs. filename matching, invalid YAML resilience, and status preservation rules.

**Verify:**
```bash
uv run pytest tests/test_prodtest_detect.py -q
```

---

## Task 3: Lifecycle Hooks & `workagent prodtest sync` CLI

**Files:**
- Modify: `src/workagent/cli_release.py` (`_prodtest_post_release`)
- Modify: `src/workagent/cli_sync.py` (best-effort local detection hook)
- Modify: `src/workagent/cli_prodtest_list.py` (add `prodtest sync` command + lightweight local fallback in `prodtest_list`)
- Modify: `src/workagent/cli_prodtest.py` (lazy export if needed)
- Modify: `src/workagent/cli_help_catalog.py` / `src/workagent/cli_help_subcommands.py`
- Modify: `src/workagent/web_args.py` (`SPECS` parity for `prodtest sync`)
- Test: `tests/test_cli_release.py`, `tests/test_cli_prodtest.py`, `tests/test_cli_help.py`, `tests/test_webapp_data.py`

**Steps:**
1. Update `_prodtest_post_release` in `src/workagent/cli_release.py` to call `prodtest_detect.detect_in_git_ref(path, pinned, repo_key=..., release_sha=pinned, released_at=released_at)` and attach matched plan metadata when upserting `pending_prodtest` rows (plus discover any newly added plans in `pinned` for released issues).
2. Add a best-effort local detection call in `src/workagent/cli_sync.py` after syncing a worktree/PR/MR.
3. Add `@prodtest_app.command("sync")` in `src/workagent/cli_prodtest_list.py`:
   - Options: `--repo` (`Optional[str]`), `--local-only` (`bool`), `--json` (`bool`).
   - Calls `prodtest_detect.sync_prodtests(...)` and renders Rich table or JSON.
4. Update `cli_help_catalog.py` / `cli_help_subcommands.py` (safety tag: `mutates-local`) and `web_args.py` (`SPECS`).
5. Add tests for `_prodtest_post_release` plan attachment, `prodtest sync` CLI flags & output, help contract, and `test_specs_mirror_cli_flags`.

**Verify:**
```bash
uv run pytest tests/test_cli_release.py tests/test_cli_prodtest.py tests/test_cli_help.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -q
```

---

## Task 4: Plan Viewer & Worktree-Less `prodtest run` / `--all`

**Files:**
- Modify: `src/workagent/prodtest_plan.py`
- Modify: `src/workagent/cli_prodtest.py` (`_resolve_issue_context`)
- Modify: `src/workagent/cli_prodtest_run.py` (`_prodtest_eligibility`, `_run_one`)
- Modify: `src/workagent/cli_prodtest_checks.py` (`_run_locked`)
- Test: `tests/test_prodtest_plan.py`, `tests/test_cli_prodtest.py`

**Steps:**
1. Update `prodtest_plan._read_plan_bytes` and `read_prodtest_plan`:
   - Resolve `repo_dir` from `item["repo_key"]` via `store.load_repos()` in addition to worktree/entry.
   - Support `plan_source == "git"` (`git show <plan_ref>:<plan_path>`) and `plan_source in ("pr", "mr")` (local git first, else cached remote fetch via `prodtest_detect`).
   - Return `plan_source`, `plan_ref`, `repo_key` in the response dict.
2. Update `cli_prodtest._resolve_issue_context` to fall back to `prodtest_items` (`repo_key` → `store.load_repos()[repo_key]["path"]`) when no active worktree link exists.
3. Update `cli_prodtest_checks._run_locked` so that when `plan_file` is `None` (not on local disk) and `checkout` (ephemeral worktree at `release_sha`) exists, resolve `checkout / item["plan_path"]` (or materialize from `git show <release_sha>:<plan_path>`).
4. Update `cli_prodtest_run._prodtest_eligibility` (`--all`) to also include `prodtest_items` rows with non-empty `release_sha` and a resolvable plan even when no active worktree link exists (deduplicated by `issue_key`), while keeping PR/MR-only items (`release_sha == ""`) skipped as `skipped:no-release`.
5. Add unit/integration tests for worktree-less `prodtest run`, `prodtest run --all`, and `read_prodtest_plan` across `local`/`git`/`pr`/`mr`.

**Verify:**
```bash
uv run pytest tests/test_prodtest_plan.py tests/test_cli_prodtest.py -q
```

---

## Task 5: Web API & Frontend (`Prodtests.tsx`, `ProdtestPlanViewer.tsx`)

**Files:**
- Modify: `src/workagent/webapp.py` (`/api/prodtests` lightweight local fallback)
- Modify: `web/API_CONTRACT.md`
- Modify: `web/src/lib/api.ts` (`ProdtestRow`, `ProdtestPlanResponse`)
- Modify: `web/src/pages/Prodtests.tsx` (Sync button, plan source indicator/tooltip)
- Modify: `web/src/components/ProdtestPlanViewer.tsx` (source badge + clickable `plan_ref` link)
- Test: `tests/test_webapp_data.py`, `web/src/pages/Prodtests.test.tsx`, `web/src/components/ProdtestPlanViewer.test.tsx`

**Steps:**
1. Update `/api/prodtests` in `src/workagent/webapp.py` to run a fast local-only fallback for any row with empty `plan_path` (zero network) and return `plan_source`, `plan_ref`, `repo_key`.
2. Update `web/API_CONTRACT.md` to document the new fields on `/api/prodtests` and `/api/prodtests/{issue_key}/plan`.
3. Update `ProdtestRow` and `ProdtestPlanResponse` in `web/src/lib/api.ts`.
4. In `web/src/pages/Prodtests.tsx`:
   - Add a **Sync** button in `PageHeader` actions that triggers `createRun` with `{ command: "prodtest", args: ["sync"] }`, shows a toast, and refetches `/api/prodtests`.
   - Format a compact source label (e.g. `PR #42`, `MR !12`, `git abc1234`, or `local`) in the Plan column badge/tooltip.
5. In `web/src/components/ProdtestPlanViewer.tsx`:
   - Display `plan_source` badge and a clickable external link when `plan_ref` is an `http(s)://` PR/MR URL.
6. Add frontend tests in `Prodtests.test.tsx` and `ProdtestPlanViewer.test.tsx`, plus backend tests in `tests/test_webapp_data.py`.

**Verify:**
```bash
uv run pytest -q
cd web && npm test -- --run && npx eslint . && npm run build
```

---

## Task 6: Changelog & Final Verification

**Files:**
- Modify: `CHANGELOG.md` (append one bullet under `## Unreleased` ending with `[290]`)

**Verify:**
```bash
uv run pytest -q
cd web && npm run build && npx eslint .
```
