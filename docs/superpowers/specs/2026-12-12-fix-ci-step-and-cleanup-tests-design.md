# Predefined Flow Step: Fix CI & Cleanup Whole-Repo Tests — Design Spec

- **Issue:** [ynsr/workagent#265](https://github.com/ynsr/workagent/issues/265)
- **Date:** 2026-12-12
- **Status:** Approved for planning (Plan mode — no implementation in this branch)
- **Approach:** Approach A — Dedicated `workagent fix-ci` CLI + shared `fix_ci.py` + `release_gates.run_repo_command` reuse

---

## 1. Goals, Non-Goals & Constraints

### Goals
1. Add a predefined `fix_ci` flow step backed by a dedicated `workagent fix-ci <ref>` CLI subcommand, using the exact same prompt template as the WorktreeDetails "Fix CI" button (`buildFixCiPrompt` in `web/src/lib/fixCiPrompt.ts`) and supporting all common harness/flow step options.
2. Poll in-progress CI with a configurable timeout (`--ci-timeout`, default `15m`), skip cleanly when CI is already green, not configured, or no PR exists, and run a single harness pass when CI fails.
3. Add `--run-tests` (and `--test-timeout`, default `10m`) to `workagent cleanup`, `CleanupDialog`, and the `cleanup` flow step to execute the repo's configured `pre-release` command (`repos.commands["pre-release"]`) inside the live worktree before merging/closing or tearing down.

### Non-Goals
- No automatic multi-attempt retry loop inside a single `fix_ci` step (users can chain multiple `fix_ci` steps when needed).
- No new repo-level command key (reuses `repos.commands["pre-release"]`).
- No `--run-tests` support on bulk `--merged` or `--released` cleanup modes.
- No changes to `watcher.py`'s existing `auto_fix_ci` prompt or behavior.

### Global Constraints
- **CLI/Web parity (`AGENTS.md`):** Update `src/workagent/web_args.py`, `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, `src/workagent/cli_help_catalog.py`, and `src/workagent/cli_help_subcommands.py`.
- **Test isolation:** All backend tests use `isolated_config`/`tmp_path` (`tests/conftest.py`); zero network calls unless `--allow-network`.
- **File size discipline:** New source modules (`src/workagent/fix_ci.py`, `src/workagent/cli_fix_ci.py`) stay well under 500 lines.

---

## 2. Part 1 — `fix_ci` Flow Step & `workagent fix-ci` CLI

### 2.1 Shared CI Prompt & Polling Module (`src/workagent/fix_ci.py`)
- **Constants:**
  - `CI_LOG_TAIL_LINES = 50`
  - `DEFAULT_CI_TIMEOUT = "15m"`
  - `NOT_STARTED_GRACE_S = 30.0`
  - `POLL_START_S = 5.0`
  - `POLL_MAX_S = 30.0`
- **`markdown_fence(text: str) -> str`:**
  - Returns a backtick fence strictly longer than any run of backticks in `text` (minimum 3), matching `markdownFence` in `web/src/lib/fixCiPrompt.ts`.
- **`build_fix_ci_prompt(failing_checks: Sequence[dict], fallback_ci_url: str | None = None) -> str`:**
  - Exact parity with `buildFixCiPrompt` in `web/src/lib/fixCiPrompt.ts`:
    - When `failing_checks` is empty:
      - Base: `"Investigate and fix the failing CI checks on this branch."`
      - If `fallback_ci_url` is non-empty: append `"\n\nFailing CI job URL: <url>"`.
    - When `failing_checks` is non-empty:
      - Header: `"Investigate and fix the failing CI checks: <name1>, <name2>."` (or fallback header if all names are blank).
      - Blank line + `"Failing CI checks:"`.
      - For each failing check:
        - `"- <name> (<conclusion|status|failed>)"` + (`" — URL: <url>"` when check `url` or `fallback_ci_url` is non-empty).
        - When `log_tail` is non-empty (trimmed to last 50 lines via `refs_ci._tail_log_lines`):
          - `"Last 50 lines of terminal log:"`
          - Opening `markdown_fence(tail)`
          - `tail`
          - Closing `markdown_fence(tail)`
- **`poll_and_fetch_ci(key: str, entry: dict, *, ci_timeout_s: int, poll_start_s: float = 5.0, poll_max_s: float = 30.0, not_started_grace_s: float = 30.0) -> dict`:**
  - Resolves `branch`, `repo`, `cwd` (`worktree` if directory exists, else `repo`), `pr_url` (from `entry["pr_url"]` or `store.lookup_pr_cache(branch, repo)`), and `tool` (`refs_ci.infer_pr_tool(pr_url, cached)`).
  - If no `pr_url` or no `tool`: returns `{"state": "skipped", "reason": "no-pr", "failing_checks": [], "ci_url": ""}`.
  - Polls `refs.fetch_ci_details(tool, pr_url, cwd)` with exponential backoff (`5s → 30s`, capped at `ci_timeout_s`, with one final probe at the deadline):
    - **`success`:** Persists `store.cache_ci_status(...)` and `store.replace_pr_checks(key, checks)`. Returns `{"state": "skipped", "reason": "ci-green", "failing_checks": [], "ci_url": ci_url}`.
    - **`failure`:** Calls `refs_ci.populate_failing_check_logs(tool, checks, cwd=cwd, fallback_url=ci_url)` (soft-fail on log fetch error so check names/URLs are preserved), persists `pr_cache` and `pr_checks`, filters failing checks via `store_timeline.is_failing_check`, and returns `{"state": "failure", "reason": "ci-failed", "failing_checks": failing, "ci_url": ci_url}`.
    - **`not_started` (or `None`):** Retries up to `not_started_grace_s` (30s) in case a fresh push has not yet registered a pipeline on the host; once grace period elapses with still `not_started`, returns `{"state": "skipped", "reason": "no-ci", "failing_checks": [], "ci_url": ""}`.
    - **`running`:** Continues polling until settled; on timeout raises `HarnessError(f"CI timed out waiting for {pr_url} ({ci_timeout_s}s).", exit_code=1)`.

### 2.2 CLI Subcommand (`src/workagent/cli_fix_ci.py`, registered in `src/workagent/cli.py`)
- **Command:** `workagent fix-ci <ref>`
- **Options:**
  - `ref: str` (argument, autocompletion `_complete_refs`)
  - `--launch` / `-L` (`bool = False`)
  - `--terminal` (`bool = False`)
  - `--acp` (`bool = False`)
  - `--run-mode` (`Optional[str] = None`: `preview|headless|acp|terminal`)
  - `--harness` (`Optional[str] = None`)
  - `--model` (`Optional[str] = None`)
  - `--effort` (`Optional[str] = None`)
  - `--extra-prompt` (`Optional[str] = None`)
  - `--env-file` (`Optional[str] = None`)
  - `--session-file` (`Optional[str] = None`)
  - `--ci-timeout` (`str = "15m"`, parsed via `release_util.parse_duration`)
  - `--dry-run` (`bool = False`)
  - `--yes` (`bool = False`)
  - `--json` (`bool = False`)
- **Behavior:**
  - Enforces mutual exclusion of `--launch`, `--terminal`, `--acp`.
  - Resolves worktree via `worktrees.resolve_any(ref, store.load_links())`; validates active status and valid worktree directory.
  - On `--dry-run`: skips polling wait and prints plan `{"key": key, "worktree": wt, "mode": mode, "ci_timeout": ci_timeout, "dry_run": True}` (exit 0).
  - Polls CI via `fix_ci.poll_and_fetch_ci(key, entry, ci_timeout_s=timeout_s)`.
  - If `poll_result["state"] == "skipped"`: logs skip reason to stderr, prints `{"key": key, "status": "skipped", "detail": reason}`, and returns that dict (exit 0, no harness launched).
  - Otherwise builds prompt via `fix_ci.build_fix_ci_prompt(failing_checks, fallback_ci_url=ci_url)` and appends `extra_prompt` via `cli_harness.append_extra_prompt` when provided.
  - Calls `_guard_harness(key, wt)`, then `_run_harness(harness_name, body, wt, repo, True, use_launch, {"command": "fix-ci", "session_metadata": {"action": "fix_ci", "mode": mode}}, json_output, run_key=key, session_file=..., terminal=use_terminal, env_file=..., acp=use_acp, run_mode=run_mode, model=model, effort=effort, session_type="fix_ci")`.

### 2.3 Flow Store, Validation & Runner Integration
- **`src/workagent/store_flows.py`:**
  - Add `"fix_ci"` to `STEP_KINDS` and `HARNESS_STEP_KINDS`.
  - In `validate_template`: enforce `'fix_ci'` steps must come before `'cleanup'` (same guard as `start`, `action`, `prodtest_plan`). Repeatable; default `execution_mode = "sequential"`, parallel allowed.
- **`src/workagent/cli_flow_util.py`:**
  - Add `FIX_CI_FLAGS`:
    ```python
    FIX_CI_FLAGS = (
        ("ci_timeout", "--ci-timeout", "str"),
        ("harness", "--harness", "str"),
        ("acp", "--acp", "bool"),
        ("model", "--model", "str"),
        ("effort", "--effort", "str"),
        ("session_file", "--session-file", "str"),
        ("env_file", "--env-file", "str"),
        ("extra_prompt", "--extra-prompt", "str"),
    )
    ```
  - Add `"fix-ci"` to `TERMINAL_CAPABLE`.
  - Add `"fix-ci": "fix_ci"` and `"fix_ci": "fix_ci"` to `_SESSION_TYPE`.
- **`src/workagent/cli_flow_steps.py`:**
  - Add `run_fix_ci_step(key: str, config: dict, json_output: bool, spawn, manual) -> dict`:
    - Terminal mode: `spawn("fix-ci", [key, *extra], wt, branch=branch, harness=harness)`.
    - Manual/preview mode: `manual("fix-ci", [key, *extra])`.
    - Headless/ACP mode: `_call(cli_fix_ci.fix_ci.__wrapped__, key, yes=True, launch=not bool(config.get("acp")), json_output=json_output, **pick(config, "ci_timeout", "harness", "acp", "model", "effort", "session_file", "env_file", "extra_prompt"))`.
    - When `out` has `status == "skipped"`, return `{"key": key, "status": "skipped", "detail": str(out.get("detail") or "ci-green")}`; else return `{"key": key, "status": "fixed_ci"}`.
- **`src/workagent/cli_flow.py` & `src/workagent/cli_flow_run.py`:**
  - Export `_run_fix_ci_step` seam in `cli_flow.py` and delegate in `cli_flow_run.py`.
  - `_step_command_info`: `if kind == "fix_ci": return "fix-ci", ([flow_key] if flow_key else []), "fix_ci"`.
  - Dispatch branch: `elif kind == "fix_ci": outcome = _run_fix_ci_step(key, config, json_output)`.
  - Flow runner records `status: "skipped"` in `step_results` and advances `current_step` cleanly when `outcome.get("status") == "skipped"`.

### 2.4 Web Backend & Frontend Integration
- **`src/workagent/web_args.py`:** Add `"fix-ci"` to `SPECS`, `BOOL_FLAGS`, and `VAL_FLAGS`.
- **`src/workagent/web_runs.py` & `src/workagent/web_runs_routes.py`:** Add `"fix-ci"` to `_WORKTREE_PREFIXES` and worktree command sets.
- **`src/workagent/cli_help_catalog.py`:** Add `"fix-ci"` `HelpMeta` (panel `"Core Lifecycle"`, safety `("mutates-local", "invokes-harness")`), respecting help line/char budgets.
- **`web/src/components/ChainEditor.tsx`:**
  - Add `"fix_ci"` to `STEP_KINDS`.
  - Add before-cleanup validation in `validateChain`.
  - In `StepConfigForm`: include `fix_ci` in `showHarness` and `showExtraPrompt`; add optional `CI timeout` text input (`idPrefix-ci-timeout`, placeholder `15m`, config key `ci_timeout`).
- **`web/src/components/FlowStepper.tsx`:** Add `fix_ci: "Fix CI"` to `KIND_LABELS`.
- **`web/src/lib/api.ts` & `web/src/lib/runs.ts`:** Add `"fix_ci"` / `"fix-ci"` display labels/types where step kinds or commands are enumerated.

---

## 3. Part 2 — Cleanup Whole-Repo Tests Flag (`--run-tests`)

### 3.1 Shared Gate Execution (`src/workagent/cli_cleanup.py`)
- **`_resolve_prerelease_command(repo_path: Path, entry: dict) -> tuple[str, str]`:**
  - Resolves `(repo_name, pre_release_cmd)` from `store.load_repos()` by matching resolved path or `repo_key`.
- **`_run_cleanup_tests(repo_path: Path, entry: dict, wt_path: str, timeout_s: int, env_file: str | None = None) -> None`:**
  - Resolves `(repo_name, cmd)`. If `not cmd.strip()`:
    - Fail closed with `_fail(f"{repo_name or repo_path.name}: pre-release command missing — configure it with 'workagent repo update <repo> --pre-release <cmd>' before using --run-tests.", EXIT_USAGE)`.
  - Validates `wt_path` exists and is a directory (else `_fail(..., EXIT_GENERAL)`).
  - Calls `release_gates.run_repo_command(repo_name or repo_path.name, "pre-release", cmd, wt_path, timeout_s, env_file)` directly in `wt_path`.
  - Any non-zero exit or timeout raises `HarnessError` (exit 1), aborting cleanup **before** any PR merge/close, remote branch delete, or local teardown. Never bypassed by `--force`.

### 3.2 CLI Flags & Behavior (`src/workagent/cli_cleanup.py`)
- Add options to `cleanup`:
  - `run_tests: bool = typer.Option(False, "--run-tests", help="Run the repo's pre-release test command in the worktree before merging or tearing down.")`
  - `test_timeout: str = typer.Option("10m", "--test-timeout", help="Timeout for --run-tests (e.g. 10m).")`
- Validation:
  - Reject `--run-tests` combined with `--merged` or `--released` (`EXIT_USAGE`).
  - Parse `test_timeout` via `release_util.parse_duration(test_timeout)` when `run_tests` is True.
- `--dry-run`:
  - When `run_tests` is True, resolve the `pre-release` command (failing closed with `EXIT_USAGE` if missing) and include `"run_tests": True` and `"test_command": cmd` in the dry-run report without executing it.
- Execution order:
  - For `--merge-only`: run `_run_cleanup_tests(...)` immediately before `_merge_only_one(...)`.
  - For single cleanup: after TTY confirmation (if any), run `_run_cleanup_tests(...)` immediately before `_ensure_prodtest_row` / `_cleanup_one(...)`.

### 3.3 Flow Step Integration (`store_flows.py`, `cli_flow_util.py`, `cli_flow_steps.py`)
- **`src/workagent/store_flows.py`:** `run_tests` and `test_timeout` are permitted in `cleanup` step config (not in `_BANNED_CLEANUP_FLAGS`).
- **`src/workagent/cli_flow_util.py`:** Add:
  ```python
  CLEANUP_FLAGS = (
      ("merge_only", "--merge-only", "bool"),
      ("run_tests", "--run-tests", "bool"),
      ("test_timeout", "--test-timeout", "str"),
      ("force", "--force", "bool"),
  )
  ```
- **`src/workagent/cli_flow_steps.py`:** In `run_cleanup_step`:
  - Forward `flag_argv(config, *CLEANUP_FLAGS)` in terminal and manual modes (replacing hardcoded `[key]` / `[key, "--merge-only"]`).
  - In headless mode, when `bool(config.get("run_tests", False))`: resolve `entry`, parse `test_timeout` (default `"10m"`), and call `_mod._run_cleanup_tests(...)` before `_merge_only_one` or `_cleanup_one`.

### 3.4 Web Backend & Frontend Integration
- **`src/workagent/web_args.py`:** Add `"--run-tests"` to `BOOL_FLAGS["cleanup"]` and `"--test-timeout"` to `VAL_FLAGS["cleanup"]`.
- **`src/workagent/cli_help_catalog.py`:** Update `cleanup` `key_flags` to include `--run-tests`.
- **`web/src/components/CleanupDialog.tsx`:**
  - Add `runTests` boolean state (`useState(false)`).
  - Render `<CheckRow id="cleanup-run-tests" flag="--run-tests" label="Run whole repo tests" description="Run the repo's configured pre-release test command in the worktree before merging or tearing down" />` when `!invalid`.
  - Include `runTests` in `onClose` payload for both "Remove worktree" (`{ force, hardDelete, createProdtest, runTests }`) and "Merge PR only" (`{ action: "mergeOnly", runTests }`).
  - When `runTests` is checked, prepend `["Pre-cleanup tests", "Runs repo pre-release test command in worktree; aborts if tests fail"]` to the "What will happen" table.
- **`web/src/pages/Dashboard.tsx`:** Forward `"--run-tests"` to `cleanup` args for both normal cleanup and `mergeOnly` when `opts.runTests` is true.
- **`web/src/components/ChainEditor.tsx`:** In `StepConfigForm` (`kind === "cleanup"`), add a `Run whole repo tests (--run-tests)` checkbox (`config.run_tests`).

---

## 4. Error Handling & Edge Cases

| Scenario | Expected Behavior |
|---|---|
| `fix_ci` with no PR tracked | Skip cleanly (`status: "skipped", detail: "no-pr"`), exit 0, flow advances |
| `fix_ci` with CI already green | Skip cleanly (`status: "skipped", detail: "ci-green"`), no harness spawned, exit 0 |
| `fix_ci` with CI `not_started` right after push | Poll up to 30s grace period; if still `not_started`, skip cleanly (`detail: "no-ci"`) |
| `fix_ci` with CI still `running` past `--ci-timeout` | Raise `HarnessError` (exit 1), fail step |
| `fix_ci` log fetch failure | Soft-fail: prompt still includes failing check names and URLs (matches `fixCiPrompt.ts`) |
| `cleanup --run-tests` with missing `pre-release` command | Fail closed (`exit 2`) with `repo update --pre-release` hint (including on `--dry-run`) |
| `cleanup --run-tests` with failing tests (even with `--force`) | Abort (`exit 1`) before PR merge/close or local teardown |
| `cleanup --run-tests` with `--merged` or `--released` | Reject with usage error (`exit 2`) |
| `cleanup --run-tests --merge-only` | Run tests in worktree before squash-merging PR; abort merge on failure |

---

## 5. Testing & Verification Plan

- **Backend (`pytest`):**
  - `tests/test_fix_ci.py`: `build_fix_ci_prompt` parity with `fixCiPrompt.ts`, `poll_and_fetch_ci` state transitions (`running → success`, `running → failure`, timeout, `not_started` grace → skip, `no-pr` → skip, log fetch soft-fail), and `workagent fix-ci` CLI tests.
  - `tests/test_cli_flow.py`: `fix_ci` template validation (before `cleanup`, repeatable, parallel/sequential), headless/ACP/terminal/manual runner, skip propagation, and `cleanup` step `run_tests` forwarding.
  - `tests/test_cli_cleanup.py`: `--run-tests` pass, fail-aborts-before-merge (including with `--force`), missing `pre-release` exit 2, `--merge-only --run-tests`, `--dry-run --run-tests`, and `--merged`/`--released` rejection.
  - `tests/test_webapp_data.py` & `tests/test_cli_help.py`: `SPECS`/`BOOL_FLAGS`/`VAL_FLAGS` parity and CLI help contract + budget checks.
- **Frontend (`vitest`):**
  - `web/src/components/ChainEditor.test.tsx`: `fix_ci` step kind, before-cleanup validation, harness/extra-prompt/ci-timeout fields, and `cleanup` `run_tests` checkbox.
  - `web/src/components/FlowStepper.test.tsx`: `fix_ci` label rendering (`Fix CI`).
  - `web/src/components/CleanupDialog.test.tsx` / `web/src/pages/Dashboard.test.tsx`: `--run-tests` checkbox, live outcome table row, and arg forwarding for both "Remove worktree" and "Merge PR only".
- **Docs parity:** Update `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, and `CHANGELOG.md` during implementation.
