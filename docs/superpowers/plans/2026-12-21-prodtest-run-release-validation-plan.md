# Release-Scoped `prodtest run`, Deployment Verification & Auto-Run — Implementation Plan

- **Issue:** https://github.com/ynsr/workagent/issues/316
- **Spec:** `docs/superpowers/specs/2026-12-21-prodtest-run-release-validation-design.md`
- **Date:** 2026-12-21

## Overview

Implement workagent-owned post-release deployment verification (release-branch pipeline gate + HTTP/command `version_check`), release-scoped multi-feature `prodtest run` with per-feature and aggregated reports, a first-class `prodtest_run` Flow step after `release`, standalone `release --run-prodtest` + Release card toggle, and Web UI surfacing.

---

## Task 1: SQLite Schema & Store for `prodtest_release_runs`

**Files:**
- Modify: `src/workagent/store_sqlite.py`
- Modify: `src/workagent/store.py`
- Modify: `src/workagent/cdc.py` (if table change notifications list table names)
- Test: `tests/test_store_sqlite.py`

**Steps:**
1. Add `CREATE TABLE IF NOT EXISTS prodtest_release_runs (...)` DDL and index `idx_prodtest_release_runs_repo_started ON prodtest_release_runs(repo_key, started_at DESC)` in `src/workagent/store_sqlite.py`, plus an idempotent migration hook for existing databases.
2. Add store helpers in `src/workagent/store_sqlite.py` and re-export in `src/workagent/store.py`:
   - `insert_prodtest_release_run(...) -> int`
   - `update_prodtest_release_run(run_id: int, **fields) -> None`
   - `get_prodtest_release_run(run_id: int) -> dict | None`
   - `list_prodtest_release_runs(repo_key: str | None = None, limit: int = 20) -> list[dict]`
3. Emit CDC invalidation when release prodtest runs are inserted or updated.
4. Add unit tests verifying fresh DB creation, idempotent migration on legacy DBs, JSON round-trip of `version_gate_json`, `feature_results_json`, and `uncovered_subjects_json`, and repo-filtered listing.

**Verify:**
```bash
uv run pytest tests/test_store_sqlite.py -q
```

---

## Task 2: Deployment Verification Gates (`src/workagent/prodtest_deploy_gate.py`)

**Files:**
- Create: `src/workagent/prodtest_deploy_gate.py`
- Create: `tests/test_prodtest_deploy_gate.py`

**Steps:**
1. Implement release-branch pipeline status probing scoped strictly to `(ref=release_branch, sha=release_sha)`:
   - GitLab (`glab`): `glab api "projects/{encoded}/pipelines?ref={release_branch}&sha={release_sha}"` + job inspection via `refs_ci` helpers (`allow_failure`, repo `ci_ignore` patterns).
   - GitHub (`gh`): `gh api "repos/{proj}/actions/runs?branch={release_branch}&head_sha={release_sha}"` (filtering `ci_ignore`).
2. Implement `wait_for_release_pipeline(tool, repo_path, release_branch, release_sha, timeout_s=1200, grace_s=60) -> dict`:
   - Retry `not_started` during `grace_s` (`WORKAGENT_DEPLOY_PIPELINE_GRACE_S`, default `60`).
   - Keep polling through `pending`, `running`, `created`, `waiting_for_resource`, `preparing`, and `manual` with backoff `5s -> 30s` up to `timeout_s`.
   - Return immediately on `success`, `failure`, `cancelled`, or `timeout` with `{status, url, waited_s, attempts}`.
3. Implement `resolve_expected_version(repo_path, release_sha, version_check_cfg) -> str`:
   - Support `release_sha_short` (7-char prefix), `release_sha`, `release_tag` (`git describe --tags --exact-match`), and `literal` (`expect_literal`).
4. Implement `wait_for_deployed_version(repo_path, release_sha, manifest, *, skip_version_gate=False, env_file=None) -> dict`:
   - Missing `version_check`: if `skip_version_gate` is `True`, return `{status: "skipped", confidence: "low", observed: "", waited_s: 0, attempts: 0}`; otherwise return `{status: "blocked", error: "missing version_check in .workagent/prodtest.yaml (configure version_check or pass --skip-version-gate)"}`.
   - `url` mode: reuse `wait_for_version.py` matching semantics (`contains | exact | regex`, `interval_s`, `timeout_s`, `consecutive`, `https://` enforcement).
   - `command` mode: run shell command in repo cwd (sourcing `env_file`, process-group kill, 30s per-attempt timeout) and apply the same `match` + `consecutive` polling loop on stdout.
5. Write comprehensive unit tests in `tests/test_prodtest_deploy_gate.py` covering:
   - FF-only same-SHA isolation (default-branch pipeline green does NOT satisfy release-branch gate).
   - `not_started` startup grace recovery vs. post-grace timeout.
   - `manual` -> `running` -> `success` transition.
   - Immediate abort on `failed` / `cancelled`.
   - HTTP probe, `command` probe, `release_tag`/`literal`/`release_sha_short` resolution, missing `version_check` fail-closed vs `--skip-version-gate`.

**Verify:**
```bash
uv run pytest tests/test_prodtest_deploy_gate.py -q
```

---

## Task 3: Release-Scoped Plan Discovery, Multi-Feature Runner & Rollup Reports (`src/workagent/prodtest_release.py`)

**Files:**
- Create: `src/workagent/prodtest_release.py`
- Modify: `src/workagent/prodtest_lock.py` (add `held_release_lock(lock_base, repo_key)`)
- Modify: `src/workagent/cli_prodtest_checks.py` (accept optional pre-verified `version_gate` dict + shared `checkout` override so per-feature runs don't re-clone or re-poll version)
- Modify: `src/workagent/cli_prodtest_run.py` (add `--repo`, `--release-sha`, `--old-tip`, `--mr-url`, `--deploy-timeout` options and dispatch to release-scoped runner)
- Create: `tests/test_prodtest_release.py`
- Modify: `tests/test_cli_prodtest_run.py`

**Steps:**
1. Add `held_release_lock(lock_base, repo_key)` to `src/workagent/prodtest_lock.py`.
2. In `src/workagent/prodtest_release.py`, implement `collect_release_plans(repo_name, repo_path, release_sha, old_tip="") -> tuple[list[DetectedPlan], list[str]]`:
   - Collect candidate issue keys from `old_tip..release_sha` commit refs (`issue_status.discover_released_refs`), added/modified plan files in `old_tip..release_sha` (`git diff --name-only --diff-filter=AM`), and `prodtest_items` rows for `(repo_name, release_sha)` with `status='pending_prodtest'`.
   - Resolve against `prodtest_detect.detect_in_git_ref(repo_path, release_sha, repo_key=repo_name, release_sha=release_sha)`.
   - Return `(sorted_unique_plans, uncovered_commit_subjects)`.
3. Implement `render_overall_report(summary: dict) -> str`:
   - Render deterministic Markdown (redacted via `prodtest_redact.redact`) with release metadata, pipeline & version gate evidence, per-feature verdict table (linking dedicated `report.md` and `prodtest-gaps.md`), failure highlights, and uncovered commits.
4. Implement `run_release_prodtests(...) -> dict`:
   - Acquire `held_release_lock`.
   - Create parent run dir `<repo>/.workagent/prodtest/runs/<ts>-release-<short_sha>/` and insert `prodtest_release_runs` row (`status='running'`).
   - Collect plans. If zero plans: write minimal `summary.yaml` + `overall-report.md`, update DB row to `skipped`, return `{status: "skipped", reason: "no-plans", ...}`.
   - Prepare shared read-only ephemeral checkout at `release_sha` (`release_worktree.prepare`).
   - Run Gate 1 (`wait_for_release_pipeline`) and Gate 2 (`wait_for_deployed_version`). On gate failure/block: mark release run and queued items `blocked`, write `summary.yaml` + `overall-report.md`, post MR comment if `mr_url`, return `blocked`.
   - Loop sequentially over each collected plan:
     - Run single-feature `_run_locked` into `<parent_run_dir>/<safe_issue_key>/` with `skip_version_gate=True` and pre-verified `version_gate` metadata.
     - Catch per-feature `HarnessError` / timeout so remaining features still run; record per-feature status, report paths, failed cases, and fix URLs.
   - Compute overall verdict (`FAIL` > `BLOCKED` > `PASS`), write `summary.yaml` + redacted `overall-report.md`, update `prodtest_release_runs`, and best-effort post redacted `overall-report.md` to `mr_url` (capped at `_REPORT_POST_CAP`).
5. Wire `--repo`, `--release-sha`, `--old-tip`, `--mr-url`, `--deploy-timeout` into `prodtest_run` in `src/workagent/cli_prodtest_run.py` (validating mutual exclusion of `ref` and `--repo`).
6. Write unit/integration tests in `tests/test_prodtest_release.py` and `tests/test_cli_prodtest_run.py`.

**Verify:**
```bash
uv run pytest tests/test_prodtest_release.py tests/test_cli_prodtest_run.py -q
```

---

## Task 4: Standalone `release --run-prodtest` Integration

**Files:**
- Modify: `src/workagent/cli_release.py`
- Test: `tests/test_cli_release.py`

**Steps:**
1. Add CLI flags to `release` in `src/workagent/cli_release.py`:
   - `--run-prodtest / --no-run-prodtest` (default `False`)
   - `--prodtest-fix-mode` (default `"report-only"`, validated against `("report-only", "issue", "issue+mr")`)
   - `--deploy-timeout` (default `"20m"`)
   - `--skip-version-gate` (default `False`)
   - Reject `--prodtest-fix-mode` / `--deploy-timeout` / `--skip-version-gate` on `release fix-default` (matching existing option guards).
2. Pass these parameters into `run_release(...)`. After `_prodtest_post_release(...)`:
   - Include `"old_tip": old_tip` in the release result dict (also consumed by Flow `prodtest_run` step).
   - When `run_prodtest` is `True` and `merged` is `True` (and not `dry_run`):
     - Call `prodtest_release.run_release_prodtests(repo=name, release_sha=pinned, old_tip=old_tip, mr_url=mr_url, fix_mode=prodtest_fix_mode, deploy_timeout=deploy_timeout, skip_version_gate=skip_version_gate, launch=True, no_tty=True, env_file=env_file, harness=harness, json_output=json_output)`.
     - Attach `"prodtest": pt_summary` to the returned dict (preserving `"merged": True`).
     - If `pt_summary["status"] in ("failed", "blocked")`: print result (`_print_result`) and raise/exit `1` with stderr message `f"released {pinned}, but prodtest {pt_summary['status'].upper()}"`.
3. Add tests in `tests/test_cli_release.py` for `--run-prodtest` on `PASS`, `SKIPPED`, `FAIL`, and `BLOCKED`, plus `--dry-run` preview.

**Verify:**
```bash
uv run pytest tests/test_cli_release.py -q
```

---

## Task 5: First-Class `prodtest_run` Flow Step

**Files:**
- Modify: `src/workagent/store_flows.py`
- Modify: `src/workagent/cli_flow_util.py`
- Modify: `src/workagent/cli_flow_steps.py`
- Modify: `src/workagent/cli_flow_run.py`
- Test: `tests/test_flows.py`, `tests/test_cli_flow.py`, `tests/test_cli_flow_util.py`

**Steps:**
1. In `src/workagent/store_flows.py`:
   - Add `"prodtest_run"` to `STEP_KINDS`, `HARNESS_STEP_KINDS`, and `SEQUENTIAL_ONLY_STEPS`.
   - Update `validate_template`:
     - At most one `prodtest_run` step.
     - `prodtest_run` requires a `release` step immediately preceding it (`prodtest_run` must be the last step when present).
     - `release` must be either the last step or immediately followed only by `prodtest_run`.
2. In `src/workagent/cli_flow_util.py`:
   - Add `PRODTEST_RUN_FLAGS` (`fix_mode`, `deploy_timeout`, `skip_version_gate`, `harness`, `acp`, `model`, `effort`, `env_file`, `session_file`, `extra_prompt`).
3. In `src/workagent/cli_flow_steps.py`:
   - Implement `run_prodtest_run_step(repo_snapshot, release_output, config, json_output, spawn, manual) -> dict`:
     - Resolve `repo` from `repo_snapshot`.
     - Extract `release_sha = (release_output or {}).get("pinned_sha")`, `old_tip = (release_output or {}).get("old_tip")`, `mr_url = (release_output or {}).get("mr_url")`.
     - Handle `terminal` / `preview` / `dry_run` modes via `spawn("prodtest", ["run", "--repo", repo, ...])` / `manual(...)`.
     - Execute `prodtest_release.run_release_prodtests(...)`; return `{"repo": repo, "status": out["status"], **out}` on `passed`/`skipped`, or raise `HarnessError` on `failed`/`blocked`.
4. In `src/workagent/cli_flow_run.py`:
   - Wire `kind == "prodtest_run"` in step dispatch, terminal command builder, and repo-scoped post-release execution (passing the prior `release` step's saved output dict).
5. Add unit/integration tests for template validation, ordering rejections (e.g. `prodtest_run` without `release`, step after `prodtest_run`, two `prodtest_run` steps), and end-to-end `cleanup -> release -> prodtest_run` handoff & resume fallback.

**Verify:**
```bash
uv run pytest tests/test_flows.py tests/test_cli_flow.py tests/test_cli_flow_util.py -q
```

---

## Task 6: Web API, CLI Parity, Help Catalog & Docs

**Files:**
- Modify: `src/workagent/web_args.py`
- Modify: `src/workagent/webapp.py`
- Modify: `src/workagent/cli_help_catalog.py` / `src/workagent/cli_help_subcommands.py`
- Modify: `web/API_CONTRACT.md`
- Modify: `web/FEATURE_INVENTORY.md`
- Test: `tests/test_webapp_data.py`, `tests/test_cli_help.py`

**Steps:**
1. Update `src/workagent/web_args.py` (`SPECS`, `BOOL_FLAGS`, `VAL_FLAGS`) for:
   - `prodtest run`: `--repo`, `--release-sha`, `--old-tip`, `--mr-url`, `--deploy-timeout`.
   - `release`: `--run-prodtest`, `--no-run-prodtest`, `--prodtest-fix-mode`, `--deploy-timeout`, `--skip-version-gate`.
   - Update `SPECS["prodtest"]["key"]` to handle `prodtest run --repo <name>` cleanly (`f"prodtest:release:{repo}"`).
2. Add read-only routes to `src/workagent/webapp.py`:
   - `GET /api/prodtest-releases` (optional `repo`, `limit` query params).
   - `GET /api/prodtest-releases/{run_id}` (returns DB row + redacted `overall_report_md` text read from `report_file` if present; 404 if unknown).
3. Update `cli_help_catalog.py` / `cli_help_subcommands.py` with the new flags and examples (respecting line/char budgets).
4. Update `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`.
5. Run parity and help contract tests.

**Verify:**
```bash
uv run pytest tests/test_webapp_data.py tests/test_cli_help.py -q
```

---

## Task 7: Frontend UI (Release Card Toggle, Flow ChainEditor, Prodtests Release Runs)

**Files:**
- Modify: `web/src/lib/api.ts`
- Modify: `web/src/lib/queries.ts`
- Modify: `web/src/lib/releasePrefs.ts`
- Modify: `web/src/lib/flowExecution.ts`
- Modify: `web/src/components/ReleaseButton.tsx`
- Modify: `web/src/components/ChainEditor.tsx`
- Modify: `web/src/pages/Prodtests.tsx`
- Modify: `web/src/pages/ProdtestLaunch.tsx`
- Test: `web/src/components/ReleaseButton.test.tsx`, `web/src/components/ChainEditor.test.tsx`, `web/src/pages/Prodtests.test.tsx`, `web/src/pages/ProdtestLaunch.test.tsx`

**Steps:**
1. **`releasePrefs.ts` & `ReleaseButton.tsx`**:
   - Add `runProdtest: boolean` (default `false`) and `prodtestFixMode: "report-only" | "issue" | "issue+mr"` (default `"report-only"`) to persisted release prefs.
   - Add *"Run prodtests after release"* checkbox and conditional `Fix mode` selector to the `ReleaseButton` popover menu.
   - Include `Prodtest` row in confirmation dialog `details` and append `--run-prodtest`, `--prodtest-fix-mode <mode>` to `args` when enabled.
2. **`flowExecution.ts` & `ChainEditor.tsx`**:
   - Add `"prodtest_run"` to `STEP_KINDS`, `STEP_ORDER` (after `"release"`), and `SEQUENTIAL_ONLY_STEPS`.
   - Update `validateChain` to mirror backend ordering rules (`release` last or followed only by `prodtest_run`; `prodtest_run` only immediately after `release`, max 1).
   - Render `prodtest_run` step configuration UI (`Fix mode`, `Deploy timeout`, `Skip version gate`, `HarnessPicker`, `RunMode`, `extra_prompt`).
3. **`api.ts`, `queries.ts`, `Prodtests.tsx`, `ProdtestLaunch.tsx`**:
   - Add `ProdtestReleaseRun` types, `api.prodtestReleases()`, `api.prodtestRelease(id)`, and `useProdtestReleases()` query hook (invalidated via CDC).
   - Add a **Release Runs** section/tab to `Prodtests.tsx` showing repo, release SHA, pipeline + version gate badges, overall verdict, per-feature summary, and a modal/drawer to inspect redacted `overall-report.md` and per-feature reports.
   - Add a **"By release (repo)"** target toggle in `ProdtestLaunch.tsx` that dispatches `prodtest run --repo <name> [--release-sha ...] [--deploy-timeout ...]`.
4. Add/update Vitest tests for all touched components.

**Verify:**
```bash
cd web && npm test -- --run && npx eslint . && npm run build
uv run pytest -q
```
