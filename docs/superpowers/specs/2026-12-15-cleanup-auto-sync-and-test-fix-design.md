# Cleanup Auto-Sync, Auto-Fix Tests, and Dialog Redesign — Design Spec

- **Issue:** [ynsr/workagent#294](https://github.com/ynsr/workagent/issues/294)
- **Date:** 2026-12-15
- **Precursor:** `docs/superpowers/specs/2026-12-12-fix-ci-step-and-cleanup-tests-design.md` (#265)
- **Scope:**
  1. Reactive `--auto-sync` with retry loop and post-push mergeability/CI settle.
  2. `--auto-fix-tests` with multi-ecosystem failure diagnostics, AI harness recovery, and independent re-verification.
  3. Multi-toolchain ecosystem detector & lockfile-preserving `detect_prerelease_command` upgrade (Java Maven/Gradle, Python, Node/JS/TS, Go, Rust, polyglot).
  4. Full CLI, Flow step, and Web API parity.
  5. From-scratch `CleanupDialog` redesign aligned with `web/DESIGN.md`.

---

## 1. CLI Surface & Flag Contract (`workagent cleanup`)

### New Options

| Flag | Type | Default | Description |
|---|---|---|---|
| `--auto-sync` | `bool` | `False` | Reactively sync & retry merge on sync-fixable PR blockers. |
| `--auto-fix-tests` | `bool` | `False` | On `pre-release` test failure, invoke AI harness with structured diagnostics to fix, commit, push, and re-verify. Automatically implies `--run-tests`. |
| `--max-sync-retries` | `int` | `2` | Max auto-sync retry attempts (must be `>= 1`, else exit `2`). |
| `--max-fix-retries` | `int` | `2` | Max auto-fix-tests retry attempts (must be `>= 1`, else exit `2`). |
| `--ci-timeout` | `str` | `"15m"` | Max wait for CI to settle after a recovery push (parsed via `release_util.parse_duration`; invalid value → exit `2`). |
| `--harness` | `str \| None` | `None` | AI harness for recovery runs (`agy`, `omp`, or configured default). |
| `--model` | `str \| None` | `None` | Model override for recovery harness runs. |
| `--effort` | `str \| None` | `None` | Reasoning effort override for recovery harness runs. |
| `--acp` | `bool` | `False` | Run recovery harness over ACP. |
| `--run-mode` | `str \| None` | `None` | Recovery execution mode (`headless` or `acp`; `--acp` is shorthand for `--run-mode acp`). |
| `--env-file` | `str \| None` | `None` | Optional env file passed to recovery harness runs. |
| `--extra-prompt` | `str \| None` | `None` | Extra instructions appended to recovery harness prompts. |

### Mode Compatibility & Mutual Exclusions

- **Supported modes:**
  - Single-worktree `workagent cleanup <ref>`
  - Single-worktree `workagent cleanup <ref> --merge-only`
  - Web `CleanupDialog` (`Remove` and `Merge PR` modes)
  - `cleanup` Flow step
- **Rejected combinations (`EXIT_USAGE` = 2):**
  - `--auto-sync` or `--auto-fix-tests` with `--merged` or `--released` (bulk modes).
  - `--auto-sync` or `--auto-fix-tests` with `--deactivate` or `--db-only`.
  - `--max-sync-retries < 1` or `--max-fix-retries < 1`.
  - Invalid `--ci-timeout` duration string.
  - Invalid `--run-mode` (anything other than `headless` or `acp`), or conflicting `--acp` + `--run-mode headless`.
- **`--auto-fix-tests` ↔ `--run-tests` coupling:**
  - Passing `--auto-fix-tests` automatically sets `run_tests = True` (both CLI and UI).
- **Missing `repos.commands["pre-release"]`:**
  - Fails closed with exit `2` before any git, PR, or worktree mutation.
  - Error message includes the auto-detected command from `detect_prerelease_command(worktree_path)` as an actionable hint:
    ```
    workagent repo update <repo> --pre-release '<detected>'
    ```
- **`--force` interaction:**
  - `--run-tests` and `--auto-fix-tests` are **never** bypassed by `--force`.
  - When `--auto-sync` and `--force` are both set on normal `cleanup <ref>`: attempt auto-sync retries first; fall back to `--force`'s leave-PR-open local cleanup only if retries are exhausted or a non-syncable blocker occurs.

### `--dry-run` Output

`workagent cleanup <ref> --dry-run` prints the resolved execution plan without mutating git, PRs, or DB:
- `auto_sync`, `auto_fix_tests`, `run_tests`
- `max_sync_retries`, `max_fix_retries`, `ci_timeout`, `test_timeout`
- `test_command` (resolved `repos.commands["pre-release"]`, or `<missing>` + detected suggestion)
- `detected_ecosystems` (list of detected toolchains, e.g. `["python:uv", "node:npm(web/)"]`)
- `harness`, `model`, `effort`, `run_mode` (when `auto_sync` or `auto_fix_tests` is enabled)

---

## 2. Architecture & Module Layout

All new backend modules stay `<= 500` lines and keep `cli_cleanup.py`, `cleanup_tests.py`, and `cli_cleanup_merge.py` focused:

| Module | Responsibility |
|---|---|
| `src/workagent/cleanup_ecosystems.py` *(new, ≤350 lines)* | Multi-toolchain detector, lockfile-preserving `detect_prerelease_command` logic, structured ANSI-stripped test failure diagnostics + signature hashing, ecosystem-specific sync/fix prompt hints. |
| `src/workagent/release_gates.py` *(modified)* | Add `CommandFailedError(HarnessError)` carrying `command`, `returncode`, `stdout`, `stderr`; support bounded output capture in `_run_group` / `run_repo_command`. |
| `src/workagent/cleanup_tests.py` *(modified)* | Capture structured failure output via `CommandFailedError`, include auto-detected `--pre-release` hint on missing command. |
| `src/workagent/cleanup_recovery.py` *(new, ≤400 lines)* | Retry orchestrator: test-fix loop, reactive auto-sync loop, post-push mergeability & CI settle waiter, auto-fix prompt builder, loop guardrails. |
| `src/workagent/cli_cleanup.py` & `cli_cleanup_merge.py` *(modified)* | CLI flag definitions, validation, `--dry-run` plan output, delegation to `cleanup_recovery`. |
| `src/workagent/repos.py` *(modified)* | Delegate `detect_prerelease_command(path)` to `cleanup_ecosystems`. |
| `src/workagent/store_flows.py`, `cli_flow_util.py`, `cli_flow_steps.py`, `cli_flow_run.py` *(modified)* | Flow `cleanup` step schema, `CLEANUP_FLAGS`, bulk rejection, and flow-level harness inheritance when recovery is enabled. |
| `src/workagent/web_args.py` & `cli_help_catalog.py` *(modified)* | Web passthrough flag parity (`SPECS`, `BOOL_FLAGS`, `VAL_FLAGS`) and CLI help metadata. |
| `web/src/components/CleanupDialog.tsx`, `web/src/pages/Dashboard.tsx`, `web/src/components/ChainEditor.tsx` *(modified)* | From-scratch `CleanupDialog` redesign, `submitCleanup` argv mapping, and Flow `ChainEditor` recovery controls. |

---

## 3. Multi-Ecosystem Detection & Diagnostics (`cleanup_ecosystems.py`)

### Toolchain Detection (`detect_ecosystems(path) -> list[Ecosystem]`)

Detects **all** active toolchains in a worktree (supporting polyglot repos such as Python + `web/` Node or Java + Node):

| Ecosystem | Detection Markers | Lockfile-Preserving Pre-Release Command |
|---|---|---|
| **Java (Maven)** | `pom.xml` | `mvn clean; rc=0; mvn verify \|\| rc=$?; command -v ft >/dev/null 2>&1 && ft \|\| true; exit $rc` |
| **Java (Gradle)** | `gradlew` or `build.gradle` / `build.gradle.kts` | `./gradlew clean test` (if `gradlew` exists) else `gradle clean test` |
| **Python (uv)** | `uv.lock` | `uv sync --frozen; uv run pytest` |
| **Python (Poetry)** | `poetry.lock` | `poetry install --no-interaction && poetry run pytest` |
| **Python (pyproject)** | `pyproject.toml` (without `uv.lock`/`poetry.lock`) | `pip install -e .; python -m pytest` |
| **Python (requirements)** | `requirements.txt` | `pip install -r requirements.txt; python -m pytest` |
| **Node (pnpm)** | `package.json` + `pnpm-lock.yaml` | `pnpm install --frozen-lockfile && pnpm test` |
| **Node (yarn)** | `package.json` + `yarn.lock` | `yarn install --frozen-lockfile && yarn test` |
| **Node (bun)** | `package.json` + (`bun.lock` or `bun.lockb`) | `bun install --frozen-lockfile && bun test` |
| **Node (npm)** | `package.json` (+ `package-lock.json` or default) | `npm ci && npm test` (if `package-lock.json`) else `npm install && npm test` |
| **Go** | `go.mod` | `go test ./...` |
| **Rust** | `Cargo.toml` | `cargo test` |

- **Polyglot repos:** Checks root markers plus common frontend subdir `web/package.json`. When both a root toolchain and `web/package.json` exist, `detect_ecosystems` returns both and `detect_prerelease_command` composes them (`<root_cmd> && (cd web && <web_cmd>)`).
- **Existing test alignment:** Upgrading `detect_prerelease_command` updates lockfile-preserving defaults (`uv sync --frozen; uv run pytest`, `npm ci && npm test`); existing assertions in `tests/test_cli_release.py` and `tests/test_webapp_data.py` must be updated accordingly while keeping the Maven command contract identical.

### Structured Test Diagnostics (`extract_test_diagnostics`)

`extract_test_diagnostics(worktree_path, ecosystems, stdout, stderr) -> TestDiagnostics` produces:
- `summary: str` — ANSI-stripped, bounded (`<= 12 KB` / `<= 150` lines) diagnostic block combining structured report excerpts and bounded raw tail.
- `failed_tests: list[str]` — normalized failing test identifiers.
- `signature: str` — SHA-256 hex digest of sorted `failed_tests` (or normalized error tail if no structured identifiers were parsed), used for repeat-failure detection.

Per-toolchain extractors:
- **Maven:** Scans `**/target/surefire-reports/*.txt` and `**/target/failsafe-reports/*.txt` (multi-module aware) for failing test classes/cases + stdout/stderr `[ERROR]` lines.
- **Gradle:** Parses `**/build/test-results/**/*.xml` for `<testcase>` elements containing `<failure>` or `<error>` children + stdout/stderr tail.
- **Python (`pytest`):** Extracts `short test summary info` and `FAILED ...` lines + assertion tail.
- **Node (`vitest`/`jest`/`npm`):** Extracts `FAIL ` / `× ` / assertion blocks.
- **Go:** Extracts `--- FAIL:` lines and surrounding failure output.
- **Rust:** Extracts `failures:` section and `test ... FAILED` lines.

### Ecosystem Prompt Hints

- **`build_sync_ecosystem_hints(ecosystems)`** (appended to `cli_sync._sync_one`'s `extra_prompt`):
  - Never hand-edit lockfile conflict markers; regenerate using the native tool:
    - `uv.lock` → `uv lock`
    - `package-lock.json` → `npm install --package-lock-only`
    - `pnpm-lock.yaml` → `pnpm install --lockfile-only`
    - `yarn.lock` → `yarn install`
    - `poetry.lock` → `poetry lock --no-update`
    - `Cargo.lock` → `cargo generate-lockfile`
    - `gradle.lockfile` → `./gradlew dependencies --write-locks`
    - `pom.xml` → resolve XML cleanly and run `mvn validate`
- **`build_fix_tests_ecosystem_hints(ecosystems)`** (included in auto-fix-tests prompt):
  - Ecosystem-specific dependency sync, targeted single-test re-run syntax (`pytest <nodeid>`, `mvn test -Dtest=<Class>`, `./gradlew test --tests <Class>`, `npx vitest run <file>`, `go test -run <Name> ./...`, `cargo test <name>`), and clean build artifact advice.

---

## 4. Control Flow & Retry State Machine

```mermaid
flowchart TD
    A["Phase 1: Validate flags & preconditions"] --> B{"run_tests or auto_fix_tests?"}
    B -->|Yes| C["Run pre-release command"]
    B -->|No| G["Phase 3: Fetch fresh PR state"]
    C -->|Pass| G
    C -->|Fail| D{"auto_fix_tests & attempts < max_fix_retries?"}
    D -->|No| X1["Abort (exit 1)"]
    D -->|Yes| E["Extract TestDiagnostics & check repeat signature"]
    E -->|Same signature| X1
    E -->|New failure| F["Invoke AI harness to fix, commit, push"]
    F -->|Exit 2 WAITING_USER_RESPONSE| X2["Stop (exit 2)"]
    F -->|Non-zero or HEAD unchanged| X1
    F -->|Exit 0 & HEAD moved| C

    G --> H{"PR state / merge attempt"}
    H -->|Merged / ready & merge succeeds| Z["Phase 4: Teardown (skip if --merge-only)"]
    H -->|Non-syncable blocker| I{"--force & not --merge-only?"}
    I -->|Yes| Z
    I -->|No| X1
    H -->|Sync-fixable blocker or merge rejected| J{"auto_sync & attempts < max_sync_retries?"}
    J -->|No| I
    J -->|Yes| K["Fail-closed dirty worktree check"]
    K -->|Dirty| X1
    K -->|Clean| L["Run cli_sync._sync_one with ecosystem hints"]
    L -->|Exit 2| X2
    L -->|Error or no progress| X1
    L -->|Pushed| M["Poll PR mergeability (<=60s) & CI (--ci-timeout)"]
    M --> N{"run_tests enabled & HEAD changed?"}
    N -->|Yes| C
    N -->|No| G
```

### Guardrails & Invariants

1. **Dirty worktree fail-closed:** `sync_mod.dirty_files(wt)` is checked before every auto-sync or auto-fix-tests harness invocation. Never runs `git reset --hard` or `git clean`.
2. **Exit 2 propagation:** If any recovery harness exits with `2` (`WAITING_USER_RESPONSE`), stop immediately and exit `2`.
3. **No-progress detection:** Record `head_before = git rev-parse HEAD` before invoking a recovery harness. If the harness exits `0` with `head_after == head_before`, abort immediately (exit `1`).
4. **Clean & pushed verification:** After an auto-fix harness exits `0`, verify `git status --porcelain` is empty and `git log origin/<branch>..HEAD` is empty; fail closed if unpushed/dirty.
5. **Repeated failure signature:** If `TestDiagnostics.signature` equals the previous fix attempt's signature, abort immediately (exit `1`, `"identical test failure repeated"`).
6. **Independent re-verification:** After every auto-fix harness run, `cleanup` independently re-runs the full `pre-release` command as the authoritative gate.
7. **Post-push host settle:**
   - Poll `refs.fetch_pr_status` every `5s` up to `60s` while host mergeability is `checking`, `unchecked`, or `cannot_be_merged_recheck`.
   - Wait for CI to settle via `fix_ci.poll_and_fetch_ci` with `--ci-timeout` (skips cleanly if no CI is configured).
8. **Sync-fixable vs non-syncable blockers:**
   - **Sync-fixable:** `_pr_conflicted(fresh)`, `_merge_blocked_reason(fresh) in ("need_rebase", "behind")`, or host merge rejection (`HarnessError` matching 405 / out-of-date / conflict / not-mergeable).
   - **Non-syncable (fail fast):** `unresolved`, `discussions_not_resolved`, `blocking_discussions`, `approvals`, `draft`, `requested_changes`, `404` / closed-without-merge.

---

## 5. Prompt Contracts

### Auto-Fix Tests Prompt (`build_fix_tests_prompt`)

Includes:
1. Context: repository name, branch name, exact `pre-release` command that failed, attempt `N / M`.
2. Structured diagnostics block (`TestDiagnostics.summary`, fenced safely with `markdown_fence`).
3. Ecosystem hints (`build_fix_tests_ecosystem_hints(ecosystems)`).
4. Optional `--extra-prompt` text.
5. Mandatory rules:
   - Diagnose the root cause and fix the code, tests, or dependencies.
   - **FORBIDDEN** from deleting, skipping, xfailing, or weakening tests just to make the suite pass.
   - Run the relevant test command locally to verify the fix.
   - Leave `git status` clean, commit your changes, and push to `origin/<branch>` (verify `git log origin/<branch>..HEAD` is empty).
6. `backend.VERDICT_SUFFIX`.

---

## 6. Flow & Web Parity

- **`src/workagent/store_flows.py`:** Extend `cleanup` step allowed options with `auto_sync`, `auto_fix_tests`, `max_sync_retries`, `max_fix_retries`, `ci_timeout`, `harness`, `model`, `effort`, `acp`, `run_mode`, `env_file`, `extra_prompt`.
- **`src/workagent/cli_flow_util.py`:** Add all new flags to `CLEANUP_FLAGS`; reject `auto_sync` / `auto_fix_tests` on bulk cleanup steps (`merged`/`released`).
- **`src/workagent/cli_flow_steps.py` & `cli_flow_run.py`:** Pass new flags in `run_cleanup_step`; inherit flow-level default `harness`, `model`, and `effort` when `auto_sync` or `auto_fix_tests` is enabled and not overridden on the step.
- **`src/workagent/web_args.py`:** Add all new flags to `SPECS["cleanup"]`, `BOOL_FLAGS`, and `VAL_FLAGS` (enforced by `tests/test_webapp_data.py::test_specs_mirror_cli_flags`).
- **`src/workagent/cli_help_catalog.py`:** Update `cleanup` leaf help metadata within strict budgets (`<= 55` lines / `<= 4500` chars; enforced by `tests/test_cli_help.py`).

---

## 7. `CleanupDialog` From-Scratch Redesign (`web/src/components/CleanupDialog.tsx`)

Aligned with `web/DESIGN.md` (dark-first, compact density, semantic color only, zero duplicated copy, truthful single primary CTA):

1. **Header:**
   - Worktree key + monospace branch badge.
   - Concise 1-line subtitle.
2. **Mode Selector (`Tabs`):**
   - For valid worktrees, 4 mutually exclusive tabs:
     - `Remove` (default)
     - `Merge PR`
     - `Deactivate`
     - `DB only`
   - Invalid worktrees skip tabs and render the direct invalid-worktree delete confirmation view.
3. **Contextual Body:**
   - **`Remove` & `Merge PR`:**
     - **Checks & recovery** section:
       - `Run whole repo tests`
       - `Auto-fix test failures & retry` (toggling on auto-enables `Run whole repo tests`; toggling `Run whole repo tests` off disables `Auto-fix`)
       - `Auto-sync & retry`
     - **Recovery** panel (rendered **only** when `autoSync || autoFixTests`):
       - `HarnessPicker` (harness, model, effort)
       - Run mode (`Headless` / `ACP`)
       - Collapsible `Limits & timeouts` (`maxSyncRetries` default `2`, `maxFixRetries` default `2`, `testTimeout` default `"10m"`, `ciTimeout` default `"15m"`)
   - **`Remove` only:**
     - **Teardown** section: `Create Prod Test`, `Hard-delete (no 7-day recovery)`, `Skip state validation`.
   - **`DB only`:**
     - Single `Hard-delete (also remove transcripts)` toggle.
   - **`Deactivate`:**
     - Concise 1-sentence explanation, no toggles.
4. **Live Summary + Collapsible `Accordion` ("Details"):**
   - Single live 1-line summary reflecting the currently selected mode and options.
   - Collapsed-by-default `Accordion` ("Details") revealing the situation→outcome table on demand.
5. **Footer (exactly 2 buttons):**
   - `Cancel` + ONE contextual primary CTA:
     - `Remove` → `Remove worktree` (or `Hard-delete worktree` with destructive variant when hard-delete is checked)
     - `Merge PR` → `Merge PR` (primary)
     - `Deactivate` → `Deactivate` (primary)
     - `DB only` → `Delete from DB` (destructive)
6. **`Dashboard.tsx` (`submitCleanup`) & `ChainEditor.tsx`:**
   - `CleanupOptions` carries `mode`, `runTests`, `autoFixTests`, `autoSync`, `maxSyncRetries`, `maxFixRetries`, `testTimeout`, `ciTimeout`, `harness`, `model`, `effort`, `runMode`, plus existing teardown flags.
   - `submitCleanup` maps these directly to `workagent cleanup` CLI flags.
   - `ChainEditor.tsx` exposes the same `Checks & recovery` + conditional `Recovery` controls on the `cleanup` step (hidden/disabled for bulk modes).

---

## 8. Edge Cases & Safety Matrix

| Scenario | Expected Behavior |
|---|---|
| Dirty worktree before sync/fix | Fail closed (exit `1`), never `git reset --hard` or `git clean`. |
| Harness exits `2` (`WAITING_USER_RESPONSE`) | Stop retry loop immediately, propagate exit `2`. |
| Harness exits `0` with unchanged `HEAD` | Abort immediately (exit `1`, no-progress). |
| Same failing test signature repeats | Abort immediately (exit `1`, identical failure repeated). |
| CI times out after recovery push | Abort (exit `1`) with clear timeout message. |
| Non-syncable PR blocker (draft, approvals, unresolved discussions) | Fail fast without syncing (or `--force` fallback on normal cleanup). |
| Missing `repos.commands["pre-release"]` | Fail closed (exit `2`) with `workagent repo update <repo> --pre-release '<detected>'`. |
| `--force` + `--run-tests` / `--auto-fix-tests` | Tests are NEVER bypassed by `--force`. |
| `--force` + `--auto-sync` | Attempt auto-sync retries first; fall back to leave-PR-open local cleanup only if exhausted. |
| `--auto-sync` / `--auto-fix-tests` + `--merged`/`--released`/`--deactivate`/`--db-only` | Reject with `EXIT_USAGE` (`2`). |
| Polyglot repo (e.g. Python + `web/` Node) | Detect all toolchains, combine hints, extract diagnostics across all active toolchains. |
| Huge / ANSI-colored test output | Strip ANSI, cap diagnostics to `<= 12 KB` / `<= 150` lines. |

---

## 9. Testing & Verification Strategy

- **Unit tests:** `test_cleanup_ecosystems.py`, `test_release_gates.py`, `test_cleanup_tests.py`, `test_cleanup_recovery.py`.
- **CLI & Help tests:** `test_cli_cleanup_recovery.py`, `test_cli_help.py`.
- **Flow & Web parity tests:** `test_flows_cleanup_recovery.py`, `test_webapp_data.py::test_specs_mirror_cli_flags`.
- **Frontend tests:** `CleanupDialog.test.tsx`, `ChainEditor.test.tsx` (Vitest + Testing Library).
- **Gates:** `uv run pytest -q`, `cd web && npm run build && npx vitest run && npx eslint .`.
