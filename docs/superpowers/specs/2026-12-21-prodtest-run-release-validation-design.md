# Release-Scoped `prodtest run`, Deployment Verification & Auto-Run — Design Spec

- **Issue:** https://github.com/ynsr/workagent/issues/316
- **Date:** 2026-12-21
- **Status:** Approved

## 1. Problem & Goal

`workagent` already supports single-issue production test execution (`workagent prodtest run <ref>`) and automatic plan discovery (`src/workagent/prodtest_detect.py`, `.workagent/prodtest/plans/<ISSUE>.yaml`). However, four gaps prevent reliable, automated post-release validation:

1. **No post-merge deployment verification in `workagent`**: `workagent release` only checks *default-branch* CI before the FF-only merge (`release_gates.run_ci_gate`), never waiting for the *release-branch* deployment pipeline triggered after merge. Meanwhile, `wait_for_version.py` runs inside the AI harness, wasting LLM tokens and timeouts when a deployment has not landed or has failed.
2. **No release-scoped multi-feature execution or aggregated report**: `workagent prodtest run` only accepts a single issue/worktree ref. When a release ships multiple features/issues, there is no way to collect all prodtest YAML files for that release, execute each with its own dedicated report, and produce an overall release verdict and report.
3. **No `prodtest_run` step in Flows**: `STEP_KINDS` in `store_flows.py` / `ChainEditor.tsx` includes `prodtest_plan` and `release`, and hard-forbids any step after `release`.
4. **No auto-run trigger from standalone `release`**: `ReleaseButton` / `ReleaseCard` and `workagent release` only record `pending_prodtest` in `_prodtest_post_release` without an option to run prodtests automatically after a successful release.

**Goal:** Extend `workagent prodtest run` with release-scoped multi-plan execution, workagent-owned release-branch pipeline + version-check pre-flight gates, per-feature + overall release reports persisted in SQLite and surfaced in the Web UI, a first-class `prodtest_run` Flow step allowed immediately after `release`, and an auto-run toggle on `workagent release` and the Release action card.

## 2. Scope & Non-Goals

- **In scope:** Server-deployed repositories with a configured `release_branch` (e.g., `projectx`, `saman-ipg`), using `.workagent/prodtest.yaml` and `.workagent/prodtest/plans/*.yaml`.
- **Non-goals:**
  - Local/native CLI app release or installation verification (`workagent`, `gemdelegate`, `jira-cli`, etc.) — out of scope for `#316`.
  - Introducing a separate top-level `prodtest-run` command alongside `workagent prodtest run` (we extend `workagent prodtest run` and add Flow step kind `prodtest_run`).
  - Replacing the existing `prodtest-run` skill protocol or YAML plan schema (`validate_plan.py`).

## 3. Architecture & Decisions

### 3.1 Unified CLI Surface (`workagent prodtest run`)

Extend `workagent prodtest run` (`src/workagent/cli_prodtest_run.py`) to support two modes:

1. **Single-issue mode (existing):** `workagent prodtest run <ref> [options]`
   - Preserves existing behavior, adding optional `--deploy-timeout` (default `20m`) and workagent-owned pre-flight gates when running against a release SHA.
2. **Release-scoped batch mode (new):** `workagent prodtest run --repo <name> [--release-sha <sha>] [--old-tip <sha>] [--mr-url <url>] [--deploy-timeout 20m] [shared run flags]`
   - `ref` and `--repo` are mutually exclusive (providing neither or both exits `2`).
   - When `--release-sha` is omitted, fetches `origin/<release_branch>` and uses its tip SHA.
   - When `--old-tip` is omitted, falls back to `prodtest_items` rows for `(repo_key, release_sha)` with `status='pending_prodtest'` (plus any plans changed in the tip commit if no `pending_prodtest` rows exist).

### 3.2 Release-Scoped Plan Discovery (`src/workagent/prodtest_release.py`)

Because `.workagent/prodtest/plans/` accumulates plans across past releases, a release run MUST scope strictly to plans belonging to *this* release:

1. Collect candidate issue keys from:
   - Issues discovered in `old_tip..release_sha` (via `issue_status.discover_released_refs` when `old_tip` is known).
   - Plan files added or modified in `old_tip..release_sha` under `.workagent/prodtest/plans/*.{yaml,yml}` (via `git diff --name-only --diff-filter=AM <old_tip>..<release_sha> -- .workagent/prodtest/plans`).
   - `prodtest_items` rows matching `repo_key == <repo>` and `release_sha == <release_sha>` with `status == 'pending_prodtest'`.
2. Resolve each candidate against the commit tree at `release_sha` via `prodtest_detect.detect_in_git_ref(repo_path, release_sha, repo_key=repo_name, ...)`. Deduplicate by `issue_key` in deterministic sorted order.
3. Also record uncovered release commit subjects (commits in `old_tip..release_sha` whose issues have no matching plan) for the overall report.
4. **Zero plans matched:** Exit `0` with `status: "skipped"` and `reason: "no-plans"`, write a minimal `summary.yaml` + `overall-report.md` listing the uncovered commit subjects, persist the release-run record as `skipped`, and do NOT fail the parent Release or Flow.

### 3.3 Workagent-Owned Deployment Verification Gates (`src/workagent/prodtest_deploy_gate.py`)

Before spawning *any* per-feature AI harness session, `workagent` executes two pre-flight gates **once per release** (passing the verified gate outcome down to each harness run with `skip_version_gate: true` so the LLM never re-polls or burns tokens on a broken deploy):

#### Gate 1: Release-Branch Pipeline Gate
Because `workagent release` performs FF-only merges, `release_sha` is identical to the default-branch commit SHA. Querying generic commit statuses (`commits/{sha}/statuses`) would falsely match the pre-merge default-branch CI.

- **GitLab (`glab`)**: Query `projects/{encoded_proj}/pipelines?ref={release_branch}&sha={release_sha}` (newest first), then inspect pipeline jobs (`projects/{encoded_proj}/pipelines/{id}/jobs`), respecting `allow_failure` and repo `ci_ignore` patterns (reusing `refs_ci.py` helpers).
- **GitHub (`gh`)**: Query `repos/{proj}/actions/runs?branch={release_branch}&head_sha={release_sha}` (filtering out `ci_ignore` workflow names).
- **Polling rules**:
  - **Startup grace (`60s`, configurable via `WORKAGENT_DEPLOY_PIPELINE_GRACE_S`)**: Immediately after merge, the host may take several seconds to create the release-branch pipeline. Treat `not_started` as retryable during the grace window; if still `not_started` after grace, mark `BLOCKED` (`no release-branch pipeline started`).
  - **In-progress / manual states**: Keep polling through `pending`, `running`, `created`, `waiting_for_resource`, `preparing`, and `manual` (so a human can trigger a manual prod-deploy job and prodtests auto-start once it succeeds) until `--deploy-timeout` (default `20m`, exponential backoff 5s→30s).
  - **Terminal failure**: Abort immediately on `failed` or `canceled` / `cancelled`, marking the release run and all queued feature items `BLOCKED` with the failing pipeline URL.
  - **Success**: Proceed to Gate 2.

#### Gate 2: Deployed Version Gate
Read `.workagent/prodtest.yaml` from `release_sha` (ephemeral checkout or `git show <release_sha>:.workagent/prodtest.yaml`):

- **Missing `version_check`**:
  - Fail closed (`BLOCKED`) unless `--skip-version-gate` is explicitly set, with a clear message instructing the user to configure `version_check` in `.workagent/prodtest.yaml` or pass `--skip-version-gate`.
  - When `--skip-version-gate` is set, record `version_gate: {status: "skipped", confidence: "low"}` and continue.
- **HTTP probe (`version_check.url`)**:
  - Resolve expected value from `expect_from`: `release_sha_short` (`release_sha[:7]` or configured length), `release_sha`, `release_tag` (via `git describe --tags --exact-match <release_sha>`), or `literal` (`expect_literal`).
  - Poll using existing `wait_for_version.py` logic (`match: contains|exact|regex`, `interval_s`, `timeout_s`, `consecutive`).
- **Command probe (`version_check.command`, new optional mode)**:
  - Mutually exclusive with `url`. Runs a configured shell command (in repo cwd with `env_file` sourced, bounded per-attempt timeout `30s`, process-group kill) and applies the same `match` + `expect_from` + `interval_s` + `timeout_s` + `consecutive` polling loop to stdout.
  - Enables non-HTTP services (e.g., k8s/SSH/admin CLI version checks) without special-casing `workagent`.
- **Gate outcome**:
  - `matched` → record `{status: "matched", observed, waited_s, attempts}` and proceed to feature execution.
  - `timeout` / `error` → abort before spawning any harness; persist release run as `BLOCKED` and write `overall-report.md` with the gate diagnostics.

### 3.4 Multi-Feature Execution & Rollup Reports

1. **Sequential, continue-on-failure execution**:
   - Create a single parent release run directory:
     `<repo>/.workagent/prodtest/runs/<YYYY-MM-DDTHH-MM-SSZ>-release-<short_sha>/`
   - Create a shared read-only ephemeral checkout at `release_sha` (reusing `release_worktree.prepare`).
   - Execute each feature plan **sequentially** (preventing prod test-subject contention) into its own dedicated subdirectory `<parent_run_dir>/<safe_issue_key>/`.
   - Pass `skip_version_gate=True` + the verified `version_gate` metadata into each feature run so the harness skips redundant version polling while still including gate evidence in reports.
   - Continue executing remaining features even if an earlier feature returns `FAIL` or `BLOCKED` (catching per-feature `HarnessError` / timeout so one failure never aborts the rest).
   - Each feature produces its own `<subdir>/results.yaml`, `<subdir>/report.md`, and `<subdir>/prodtest-gaps.md`, posts its redacted `report.md` comment to its own issue, updates its `prodtest_items` row, and runs its own `fix_mode` follow-up policy.
2. **Deterministic Overall Release Report**:
   - Overall verdict rollup precedence: `FAIL` (if any feature failed) > `BLOCKED` (if none failed and any blocked, or pre-flight gate blocked) > `PASS` (all features passed) > `SKIPPED` (zero plans).
   - Write `<parent_run_dir>/summary.yaml` and redacted `<parent_run_dir>/overall-report.md` containing:
     - Header: repo, release branch, `release_sha`, timestamp range, overall verdict badge.
     - Deployment verification section: release-branch pipeline status + URL, version gate status + observed value + wait time.
     - Per-feature results table: issue key, plan revision/risk, verdict, failed case count, link/path to dedicated `report.md` and `prodtest-gaps.md`, follow-up issue/MR URLs.
     - Uncovered commits section (if any commits in `old_tip..release_sha` had no prodtest plan).
   - Best-effort post redacted `overall-report.md` as a comment on the release MR/PR when `mr_url` is known (capped at `_REPORT_POST_CAP`).

### 3.5 SQLite Storage (`store_sqlite.py`)

Add a new table `prodtest_release_runs` via idempotent DDL/migration:

| Column | Type | Semantics |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Unique release prodtest run ID. |
| `repo_key` | `TEXT NOT NULL` | Registered repo name. |
| `release_branch` | `TEXT NOT NULL DEFAULT ''` | Target release branch (e.g. `master`). |
| `release_sha` | `TEXT NOT NULL` | Pinned release commit SHA. |
| `old_tip` | `TEXT NOT NULL DEFAULT ''` | Previous release tip SHA (for commit-range audit). |
| `mr_url` | `TEXT NOT NULL DEFAULT ''` | Release MR/PR URL if known. |
| `status` | `TEXT NOT NULL` | `running \| passed \| failed \| blocked \| skipped`. |
| `pipeline_status` | `TEXT NOT NULL DEFAULT ''` | Release-branch CI gate result (`success \| failure \| cancelled \| timeout \| skipped`). |
| `pipeline_url` | `TEXT NOT NULL DEFAULT ''` | Release-branch pipeline URL. |
| `version_gate_json` | `TEXT NOT NULL DEFAULT '{}'` | Serialized version gate result (`status`, `observed`, `waited_s`, `attempts`). |
| `run_dir` | `TEXT NOT NULL DEFAULT ''` | Parent release run directory on disk. |
| `report_file` | `TEXT NOT NULL DEFAULT ''` | Path to `overall-report.md`. |
| `feature_results_json` | `TEXT NOT NULL DEFAULT '[]'` | Per-feature rollup list (`issue_key`, `status`, `report_file`, `gaps_file`, `failed_cases`, `fix`). |
| `uncovered_subjects_json` | `TEXT NOT NULL DEFAULT '[]'` | Commit subjects without prodtest coverage. |
| `started_at` | `TEXT NOT NULL` | ISO-8601 UTC start timestamp. |
| `finished_at` | `TEXT NOT NULL DEFAULT ''` | ISO-8601 UTC finish timestamp. |

Also add an index on `(repo_key, started_at DESC)` and CDC notification on insert/update.

### 3.6 Standalone `release --run-prodtest` & Release Action Card

- **CLI (`src/workagent/cli_release.py`)**:
  - Add flags to `workagent release`:
    - `--run-prodtest / --no-run-prodtest` (default `False`): auto-run release-scoped `prodtest run` after `_prodtest_post_release`.
    - `--prodtest-fix-mode` (default `report-only`: `report-only | issue | issue+mr`).
    - `--deploy-timeout` (default `20m`).
    - `--skip-version-gate` (default `False`).
  - When `--run-prodtest` is enabled and merge succeeds (`merged: True`):
    - Invoke the release-scoped prodtest runner directly at the end of `run_release`, passing `repo=name`, `release_sha=pinned`, `old_tip=old_tip`, `mr_url=mr_url`, `fix_mode=prodtest_fix_mode`, `deploy_timeout=deploy_timeout`, `skip_version_gate=skip_version_gate`, `launch=True`, `no_tty=True`.
    - Attach `"prodtest": <summary_dict>` to the returned JSON result while preserving `"merged": True`.
    - If overall prodtest status is `FAIL` or `BLOCKED`, print the JSON/summary and exit `1` with a clear stderr message (`released <sha>, but prodtest <FAIL|BLOCKED>`). If `PASS` or `SKIPPED`, exit `0`.
- **Web UI (`web/src/components/ReleaseButton.tsx`, `web/src/lib/releasePrefs.ts`)**:
  - Add a *"Run prodtests after release"* checkbox (persisted in `release.prefs.v1` or per-menu state) and a compact `Fix mode` selector (`report-only` / `issue` / `issue+mr`, shown when enabled) inside the `ReleaseButton` options popover.
  - Show `Prodtest: auto (report-only)` in the release confirmation dialog `details` when enabled, and append `--run-prodtest` + `--prodtest-fix-mode <mode>` to the `release` CLI args.

### 3.7 First-Class `prodtest_run` Flow Step

- **Flow rules (`src/workagent/store_flows.py`, `web/src/components/ChainEditor.tsx`, `web/src/lib/flowExecution.ts`)**:
  - Add `"prodtest_run"` to `STEP_KINDS`, `HARNESS_STEP_KINDS`, and `SEQUENTIAL_ONLY_STEPS` (both Python and TypeScript).
  - Relax the release-last ordering rule:
    - At most one `release` step and at most one `prodtest_run` step per template.
    - `prodtest_run` is allowed **only** immediately after `release` (and must be the final step when present).
    - `release` must still be either the final step or immediately followed only by `prodtest_run`.
- **Step execution (`src/workagent/cli_flow_steps.py`, `src/workagent/cli_flow_run.py`, `src/workagent/cli_flow_util.py`)**:
  - Add `PRODTEST_RUN_FLAGS` (`fix_mode`, `deploy_timeout`, `skip_version_gate`, `harness`, `acp`, `model`, `effort`, `env_file`, `session_file`, `extra_prompt`).
  - `run_prodtest_run_step(repo_snapshot, release_output, config, json_output, spawn, manual)`:
    - Repo-scoped (runs once per repo after `release`, just like `run_release_step`).
    - Reads `release_sha`, `old_tip`, `mr_url`, and `released_issues` from the preceding `release` step's persisted output (falling back to the repo's `release_branch` tip and `pending_prodtest` items if resumed independently).
    - Invokes the release-scoped prodtest runner; returns `{"repo": repo, "status": "passed|skipped", ...}` on success/skip, or raises `HarnessError` on `FAIL`/`BLOCKED` so the Flow pauses/fails cleanly with independent retry/resume.
- **ChainEditor UI (`web/src/components/ChainEditor.tsx`)**:
  - Render `prodtest_run` step fields: `Fix mode` (`report-only` / `issue` / `issue+mr`), `Deploy timeout` (default `20m`), `Skip version gate` checkbox, plus standard `HarnessPicker` / `RunMode` / `extra_prompt`.
  - Allow inserting `prodtest_run` after `release` in `STEP_ORDER` and `defaultStepKindForInsert`.

### 3.8 Web API & Prodtests Page Surfacing

- **Backend (`src/workagent/webapp.py`, `src/workagent/web_args.py`, `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`)**:
  - Update `web_args.py` (`SPECS`, `BOOL_FLAGS`, `VAL_FLAGS`) for the new `prodtest run` and `release` flags (verified by `test_specs_mirror_cli_flags`).
  - Add read-only endpoints:
    - `GET /api/prodtest-releases` — list recent `prodtest_release_runs` (optional `?repo=<name>&limit=20`).
    - `GET /api/prodtest-releases/{run_id}` — release run detail including redacted `overall-report.md` content and per-feature report links.
- **Frontend (`web/src/pages/Prodtests.tsx`, `web/src/lib/api.ts`, `web/src/lib/queries.ts`)**:
  - Add a **Release Runs** section/tab on the `Prodtests` page displaying recent release-scoped prodtest runs (repo, release SHA, pipeline badge, version gate badge, overall verdict, feature pass/fail counts, expandable/modal viewer for `overall-report.md` and per-feature `report.md`), plus a **"Run for release"** launch option in `ProdtestLaunch`.

## 4. Safety, Redaction & Error Handling

- All persisted reports (`overall-report.md`, `summary.yaml`, MR comments, and API responses) pass through `prodtest_redact.redact()`.
- `version_check.command` executes in its own process group (`start_new_session=True`), respects `env_file`, enforces a 30s per-attempt timeout, and never prints env values.
- Existing per-issue lock (`prodtest_lock.held_issue_lock`) is still acquired per feature; a release-level lock (`prodtest_lock.held_release_lock(lock_base, repo_name)`) prevents overlapping release prodtest runs on the same repo.
- `cli_help_catalog.py` / `cli_help_subcommands.py` updated for all new CLI flags and verified by `tests/test_cli_help.py`.

## 5. Verification Strategy

- **Backend (`uv run pytest -q`)**:
  - `tests/test_prodtest_deploy_gate.py`: GitLab/GitHub `(ref, sha)` pipeline scoping (ensuring default-branch CI never false-passes), 60s `not_started` grace, `manual`/`running` polling, `failed`/`canceled` fast-fail, HTTP + `command` `version_check` probes, fail-closed missing `version_check`.
  - `tests/test_prodtest_release.py`: `old_tip..release_sha` plan scoping (ignoring stale older plans), zero-plan `skipped` path, sequential continue-on-failure execution, `FAIL > BLOCKED > PASS` rollup, redacted `overall-report.md` + `summary.yaml`, MR comment posting.
  - `tests/test_cli_release.py`: `--run-prodtest` chaining, `merged: true` preservation, exit code on `PASS`/`SKIPPED` vs `FAIL`/`BLOCKED`.
  - `tests/test_flows.py` / `tests/test_cli_flow.py`: `prodtest_run` step validation (only after `release`, max 1, sequential-only) and end-to-end `cleanup -> release -> prodtest_run` handoff & resume fallback.
  - `tests/test_store_sqlite.py`, `tests/test_webapp_data.py::test_specs_mirror_cli_flags`, `tests/test_cli_help.py`.
- **Frontend (`cd web && npm test -- --run && npx eslint . && npm run build`)**:
  - `ReleaseButton.test.tsx`, `ChainEditor.test.tsx`, `Prodtests.test.tsx`, `ProdtestLaunch.test.tsx`.
