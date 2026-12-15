# Cleanup Auto-Sync, Auto-Fix Tests, and Dialog Redesign — Implementation Plan

> **Spec:** `docs/superpowers/specs/2026-12-15-cleanup-auto-sync-and-test-fix-design.md`
> **Issue:** #294

**Goal:** Add `--auto-sync` and `--auto-fix-tests` recovery loops (with multi-ecosystem diagnostics and lockfile-preserving defaults) to `workagent cleanup` (CLI, Flow step, Web API), and redesign `CleanupDialog` from scratch to match `web/DESIGN.md`.

**Architecture:**
- `src/workagent/cleanup_ecosystems.py` handles multi-toolchain detection (Java Maven/Gradle, Python, Node/JS/TS, Go, Rust, polyglot), lockfile-preserving `detect_prerelease_command`, ANSI-stripped bounded test failure diagnostics + signature hashing, and ecosystem prompt hints.
- `src/workagent/release_gates.py` introduces `CommandFailedError(HarnessError)` to preserve bounded `stdout`/`stderr`/`returncode` on command failure.
- `src/workagent/cleanup_recovery.py` orchestrates the test-fix loop, reactive auto-sync loop, post-push mergeability/CI settle waiter, prompt building, and loop guardrails.
- `cli_cleanup.py`, `cli_cleanup_merge.py`, `store_flows.py`, `cli_flow_*.py`, `web_args.py`, and `cli_help_catalog.py` wire CLI/Flow/Web parity.
- `web/src/components/CleanupDialog.tsx` is rebuilt from scratch around a 4-tab mode selector (`Remove`, `Merge PR`, `Deactivate`, `DB only`), contextual sections, conditional `Recovery` panel, collapsible `Details` accordion, and a single contextual primary CTA.

**Tech Stack:** Python `>=3.10` (`uv`, `pytest`, `Typer`), TypeScript `~5.9`, React `18`, Vite `7`, Vitest `3`, Radix/shadcn UI primitives (`Tabs`, `Accordion`, `Switch`, `Checkbox`, `AlertDialog`).

## Global Constraints
- All tests run offline; mock `gh`/`glab`, subprocesses, and AI harnesses (`tests/conftest.py` isolation).
- Strict TDD: write failing tests first, verify failure, implement minimal code, verify pass.
- New source files `<= 500` lines; do not refactor unrelated large files.
- Fail closed on dirty worktrees, missing `pre-release` commands (exit `2`), invalid flags/combos (exit `2`), and `WAITING_USER_RESPONSE` (exit `2`).
- `--run-tests` / `--auto-fix-tests` are never bypassed by `--force`.
- Update `cli_help_catalog.py` (within leaf budget `<= 55` lines / `<= 4500` chars), `web_args.py` (mirror parity gate), `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, and `CHANGELOG.md` (append-only `[294]`).
- Commit format: `[294] imperative summary`. Never commit to `main`.

## Review Focus (Edge Cases)
1. Dirty worktree before auto-sync or auto-fix-tests → fail closed (exit `1`), never `git reset --hard`.
2. Harness exits `2` (`WAITING_USER_RESPONSE`) → stop immediately, propagate exit `2`.
3. Harness exits `0` with unchanged `HEAD` → abort immediately (exit `1`, no-progress).
4. Identical failing test signature on consecutive fix attempts → abort immediately (exit `1`).
5. `--force` + `--auto-sync` tries sync retries first, falls back to leave-PR-open local cleanup only if exhausted; `--force` never bypasses `--run-tests` / `--auto-fix-tests`.
6. `--auto-fix-tests` implies `--run-tests`; both rejected with `--merged`, `--released`, `--deactivate`, `--db-only` (exit `2`).
7. Post-push settle polls mergeability (`<= 60s`) and waits for CI (`--ci-timeout`, skipping cleanly when no CI); if `HEAD` changed during sync and `run_tests` is on, tests re-run before merge retry.
8. `CleanupDialog` hides `Recovery` panel unless `autoSync || autoFixTests`, couples `autoFixTests` → `runTests`, and renders exactly 2 footer buttons.

---

## File Structure Map

| File | Action | Responsibility |
|---|---|---|
| `src/workagent/cleanup_ecosystems.py` | Create (≤350L) | Multi-toolchain detection, pre-release command generation, structured test diagnostics + signature, sync/fix prompt hints. |
| `src/workagent/repos.py` | Modify | Delegate `detect_prerelease_command` to `cleanup_ecosystems`. |
| `src/workagent/release_gates.py` | Modify | Add `CommandFailedError(HarnessError)` + bounded output capture in `_run_group`/`run_repo_command`. |
| `src/workagent/cleanup_tests.py` | Modify | Capture `CommandFailedError`, emit auto-detected `--pre-release` hint on missing command. |
| `src/workagent/cleanup_recovery.py` | Create (≤400L) | Auto-fix-tests loop, reactive auto-sync loop, post-push mergeability + CI settle waiter, prompts, guardrails. |
| `src/workagent/cli_cleanup.py` | Modify | Add CLI flags, validation, `--dry-run` plan, wire `cleanup_recovery`. |
| `src/workagent/cli_cleanup_merge.py` | Modify | Wire reactive auto-sync + test re-run into `--merge-only` path. |
| `src/workagent/cli_help_catalog.py` | Modify | Update `cleanup` leaf help metadata within budget. |
| `src/workagent/store_flows.py`, `cli_flow_util.py`, `cli_flow_steps.py`, `cli_flow_run.py` | Modify | Flow `cleanup` step schema, `CLEANUP_FLAGS`, bulk rejection, flow-level harness inheritance. |
| `src/workagent/web_args.py` | Modify | Register new `cleanup` flags in `SPECS`, `BOOL_FLAGS`, `VAL_FLAGS`. |
| `web/src/components/CleanupDialog.tsx` | Rewrite | From-scratch redesign (4-tab mode selector, contextual body, conditional Recovery panel, Details accordion, 2-button footer). |
| `web/src/pages/Dashboard.tsx` | Modify | Map new `CleanupOptions` to CLI argv in `submitCleanup`. |
| `web/src/components/ChainEditor.tsx` | Modify | Add `Checks & recovery` + conditional `Recovery` fields to `cleanup` flow step. |
| `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, `README.md`, `CHANGELOG.md` | Modify | Document new flags, UI, and append `[294]` changelog line. |

---

## Task 1: Multi-Ecosystem Detection & Structured Diagnostics

**Files:**
- Create `src/workagent/cleanup_ecosystems.py`, `tests/test_cleanup_ecosystems.py`
- Modify `src/workagent/repos.py`, `tests/test_cli_release.py`, `tests/test_webapp_data.py`

**Interfaces:**
- Consumes: `pathlib.Path`, `re`, `hashlib`, `xml.etree.ElementTree`.
- Produces:
  - `@dataclass(frozen=True) class Ecosystem(kind: str, tool: str, root: Path, subdir: str = "")`
  - `@dataclass(frozen=True) class TestDiagnostics(summary: str, failed_tests: tuple[str, ...], signature: str)`
  - `detect_ecosystems(path: Path) -> list[Ecosystem]`
  - `detect_prerelease_command(path: str | Path) -> str | None` (returns `None` when no toolchain is detected)
  - `extract_test_diagnostics(worktree_path: Path, ecosystems: list[Ecosystem], stdout: str, stderr: str, max_bytes: int = 12288, max_lines: int = 150) -> TestDiagnostics`
  - `build_sync_ecosystem_hints(ecosystems: list[Ecosystem]) -> str`
  - `build_fix_tests_ecosystem_hints(ecosystems: list[Ecosystem]) -> str`

- [ ] Step 1: Write failing tests in `tests/test_cleanup_ecosystems.py` covering:
  - Single-toolchain detection & `detect_prerelease_command` for Maven (`pom.xml`), Gradle (`gradlew` & `build.gradle`), Python (`uv.lock`, `poetry.lock`, `pyproject.toml`, `requirements.txt`), Node (`pnpm-lock.yaml`, `yarn.lock`, `bun.lock`, `package-lock.json`, bare `package.json`), Go (`go.mod`), Rust (`Cargo.toml`).
  - Polyglot detection (root `uv.lock` + `web/package.json` + `web/package-lock.json`).
  - `extract_test_diagnostics` for Maven surefire `.txt`, Gradle JUnit `.xml`, pytest `FAILED` summary, vitest/jest `FAIL`, Go `--- FAIL:`, Rust `test ... FAILED`, ANSI stripping, `max_bytes`/`max_lines` bounding, and deterministic `signature` equality for identical failures vs inequality for different failures.
  - `build_sync_ecosystem_hints` and `build_fix_tests_ecosystem_hints` output for detected toolchains.
- [ ] Step 2: Run `uv run pytest tests/test_cleanup_ecosystems.py -q` → verify failure (module missing).
- [ ] Step 3: Implement `src/workagent/cleanup_ecosystems.py` (≤350 lines) and update `repos.detect_prerelease_command` to delegate to it.
- [ ] Step 4: Update lockfile-preserving expectations in `tests/test_cli_release.py` and `tests/test_webapp_data.py` if any assert the old `uv sync; uv run pytest` or `npm test` strings.
- [ ] Step 5: Run `uv run pytest tests/test_cleanup_ecosystems.py tests/test_cli_release.py tests/test_webapp_data.py -q` → verify all pass.
- [ ] Step 6: Commit: `git commit -m "[294] Add multi-ecosystem detection and structured test diagnostics"`.

---

## Task 2: Structured Command Failure Capture & Actionable Missing-Command Hint

**Files:**
- Modify `src/workagent/release_gates.py`, `src/workagent/cleanup_tests.py`
- Modify/Create `tests/test_release_gates.py`, `tests/test_cleanup_tests.py`

**Interfaces:**
- Consumes: `errors.HarnessError`, `cleanup_ecosystems.detect_prerelease_command`.
- Produces:
  - `class CommandFailedError(HarnessError):` with attributes `command: str`, `returncode: int`, `stdout: str`, `stderr: str`.
  - `release_gates.run_repo_command(..., capture_output: bool = False)` raising `CommandFailedError` when `capture_output=True` and command fails/times out.
  - `cleanup_tests.run_cleanup_tests(..., capture_output: bool = False)` raising `CommandFailedError` on test failure and including `workagent repo update <repo> --pre-release '<detected>'` when `pre-release` is missing.

- [ ] Step 1: Write failing tests in `tests/test_release_gates.py` and `tests/test_cleanup_tests.py`:
  - Failing command with `capture_output=True` raises `CommandFailedError` (subclass of `HarnessError`) with captured `stdout`, `stderr`, `returncode`.
  - Missing `pre-release` command raises `HarnessError(exit_code=2)` containing `workagent repo update <repo> --pre-release '<detected>'` when a toolchain is detected.
- [ ] Step 2: Run `uv run pytest tests/test_release_gates.py tests/test_cleanup_tests.py -q` → verify failure.
- [ ] Step 3: Implement `CommandFailedError` and bounded output capture in `release_gates.py` and update `cleanup_tests.py`.
- [ ] Step 4: Run `uv run pytest tests/test_release_gates.py tests/test_cleanup_tests.py -q` → verify pass.
- [ ] Step 5: Commit: `git commit -m "[294] Capture structured test failure output and suggest pre-release command"`.

---

## Task 3: Cleanup Recovery Orchestrator (`cleanup_recovery.py`)

**Files:**
- Create `src/workagent/cleanup_recovery.py`, `tests/test_cleanup_recovery.py`

**Interfaces:**
- Consumes: `cleanup_ecosystems`, `cleanup_tests`, `release_gates.CommandFailedError`, `cli_sync._sync_one`, `sync.dirty_files`, `refs.fetch_pr_status`, `fix_ci.poll_and_fetch_ci`, `cli_harness`, `backend.VERDICT_SUFFIX`.
- Produces:
  - `@dataclass class RecoveryConfig(auto_sync: bool, auto_fix_tests: bool, max_sync_retries: int, max_fix_retries: int, ci_timeout_s: int, test_timeout_s: int, harness: str | None, model: str | None, effort: str | None, run_mode: str, env_file: str | None, extra_prompt: str | None)`
  - `build_fix_tests_prompt(repo: str, branch: str, cmd: str, diag: TestDiagnostics, ecosystems: list[Ecosystem], attempt: int, max_attempts: int, extra_prompt: str | None = None) -> str`
  - `is_sync_fixable_blocker(fresh: dict | None, merge_err: HarnessError | None = None) -> bool`
  - `wait_post_push_settle(ref_ctx, ci_timeout_s: int, mergeability_timeout_s: int = 60, poll_s: int = 5, ...) -> dict | None`
  - `run_tests_with_autofix(repo_name: str, wt: Path, branch: str, cfg: RecoveryConfig, ...) -> bool` (returns `True` if `HEAD` changed during recovery)
  - `run_merge_with_autosync(ref_ctx, repo_name: str, wt: Path, branch: str, cfg: RecoveryConfig, merge_fn, ...) -> dict`

- [ ] Step 1: Write failing unit tests in `tests/test_cleanup_recovery.py` (all external calls monkeypatched/injected):
  - `is_sync_fixable_blocker`: returns `True` for `conflicted`, `need_rebase`, `behind`, 405/out-of-date `HarnessError`; returns `False` for `draft`, `approvals`, `unresolved`, `requested_changes`, `404`.
  - `run_tests_with_autofix`:
    - Passes on first run → harness not called.
    - Fails once, harness fixes & advances `HEAD`, re-run passes → succeeds.
    - Harness exits `2` (`WAITING_USER_RESPONSE`) → immediately raises `HarnessError(exit_code=2)`.
    - Harness exits `0` but `HEAD` unchanged → immediately raises `HarnessError(exit_code=1)` (no-progress).
    - Identical `TestDiagnostics.signature` repeats → immediately aborts (exit `1`).
    - Dirty worktree before fix → fails closed (exit `1`).
    - Exhausts `max_fix_retries` → fails (exit `1`).
  - `wait_post_push_settle`: polls through `checking` → `mergeable`, then calls `poll_and_fetch_ci` (skips cleanly if no CI; raises on CI timeout).
  - `run_merge_with_autosync`:
    - Sync-fixable blocker → calls `_sync_one` with ecosystem hints, settles, re-runs tests if `HEAD` changed & `run_tests`, retries merge → succeeds.
    - Non-syncable blocker → fails fast without calling `_sync_one`.
    - Dirty worktree → fails closed without calling `_sync_one`.
- [ ] Step 2: Run `uv run pytest tests/test_cleanup_recovery.py -q` → verify failure.
- [ ] Step 3: Implement `src/workagent/cleanup_recovery.py` (≤400 lines).
- [ ] Step 4: Run `uv run pytest tests/test_cleanup_recovery.py -q` → verify pass.
- [ ] Step 5: Commit: `git commit -m "[294] Add cleanup auto-sync and auto-fix-tests recovery orchestrator"`.

---

## Task 4: Wire CLI (`cli_cleanup.py`, `cli_cleanup_merge.py`, `cli_help_catalog.py`)

**Files:**
- Modify `src/workagent/cli_cleanup.py`, `src/workagent/cli_cleanup_merge.py`, `src/workagent/cli_help_catalog.py`
- Create `tests/test_cli_cleanup_recovery.py`

**Interfaces:**
- Consumes: `cleanup_recovery`, `release_util.parse_duration`.
- Produces: CLI flags `--auto-sync`, `--auto-fix-tests`, `--max-sync-retries`, `--max-fix-retries`, `--ci-timeout`, `--harness`, `--model`, `--effort`, `--acp`, `--run-mode`, `--env-file`, `--extra-prompt` on `workagent cleanup`.

- [ ] Step 1: Write failing CLI tests in `tests/test_cli_cleanup_recovery.py` (invalid inputs first):
  - `--auto-sync` / `--auto-fix-tests` with `--merged`, `--released`, `--deactivate`, `--db-only` → exit `2`.
  - `--max-sync-retries 0` or `--max-fix-retries 0` or bad `--ci-timeout` → exit `2`.
  - `--auto-fix-tests` implies `run_tests=True`.
  - `--dry-run` prints resolved recovery plan (`auto_sync`, `auto_fix_tests`, `max_sync_retries`, `max_fix_retries`, `ci_timeout`, `detected_ecosystems`, `harness`, `run_mode`) without mutating.
  - `--force` + `--auto-sync` tries auto-sync first, falls back to local cleanup only after retries exhausted; `--force` + `--run-tests` never bypasses tests.
  - Both normal `cleanup <ref>` and `cleanup <ref> --merge-only` invoke `cleanup_recovery`.
- [ ] Step 2: Run `uv run pytest tests/test_cli_cleanup_recovery.py -q` → verify failure.
- [ ] Step 3: Implement CLI wiring in `cli_cleanup.py`, `cli_cleanup_merge.py`, and update `cli_help_catalog.py` (staying within leaf line/char budget).
- [ ] Step 4: Run `uv run pytest tests/test_cli_cleanup_recovery.py tests/test_cli_help.py -q` → verify pass.
- [ ] Step 5: Commit: `git commit -m "[294] Wire auto-sync and auto-fix-tests flags into cleanup CLI"`.

---

## Task 5: Flow Step & Web Arg Parity

**Files:**
- Modify `src/workagent/store_flows.py`, `src/workagent/cli_flow_util.py`, `src/workagent/cli_flow_steps.py`, `src/workagent/cli_flow_run.py`, `src/workagent/web_args.py`
- Create `tests/test_flows_cleanup_recovery.py`

**Interfaces:**
- Consumes: `CLEANUP_FLAGS`, `SPECS["cleanup"]`, `BOOL_FLAGS`, `VAL_FLAGS`.
- Produces: Flow `cleanup` step support for all recovery/harness options + flow-level `harness`/`model`/`effort` inheritance when `auto_sync` or `auto_fix_tests` is enabled (append new flags after index `0` in `CLEANUP_FLAGS` so `merge_only` stays at `CLEANUP_FLAGS[0]` for `cli_flow_steps.py`'s `CLEANUP_FLAGS[1:]` slice); full `web_args.py` parity.

- [ ] Step 1: Write failing tests in `tests/test_flows_cleanup_recovery.py`:
  - `validate_template` accepts new `cleanup` options and rejects `auto_sync`/`auto_fix_tests` on bulk cleanup steps.
  - `run_cleanup_step` serializes all new flags to argv and inherits flow-level default `harness`/`model`/`effort` when `auto_sync` or `auto_fix_tests` is enabled.
  - `test_specs_mirror_cli_flags` passes for `cleanup`.
- [ ] Step 2: Run `uv run pytest tests/test_flows_cleanup_recovery.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -q` → verify failure.
- [ ] Step 3: Implement updates in `store_flows.py`, `cli_flow_util.py`, `cli_flow_steps.py`, `cli_flow_run.py`, and `web_args.py`.
- [ ] Step 4: Run `uv run pytest tests/test_flows_cleanup_recovery.py tests/test_webapp_data.py -q` → verify pass.
- [ ] Step 5: Commit: `git commit -m "[294] Add cleanup recovery options to flow steps and web args"`.

---

## Task 6: From-Scratch `CleanupDialog` Redesign & `ChainEditor` Updates

**Files:**
- Rewrite `web/src/components/CleanupDialog.tsx`
- Rewrite/Update `web/src/components/CleanupDialog.test.tsx`
- Modify `web/src/pages/Dashboard.tsx`, `web/src/components/ChainEditor.tsx`, `web/src/components/ChainEditor.test.tsx`

**Interfaces:**
- `CleanupMode = "remove" | "merge-only" | "deactivate" | "db-only"`
- `CleanupOptions` includes `mode`, `runTests`, `autoFixTests`, `autoSync`, `maxSyncRetries`, `maxFixRetries`, `testTimeout`, `ciTimeout`, `harness`, `model`, `effort`, `runMode`, plus existing teardown flags (`createProdTest`, `hardDelete`, `skipValidation`).

- [ ] Step 1: Write failing Vitest tests in `web/src/components/CleanupDialog.test.tsx` and `web/src/components/ChainEditor.test.tsx`:
  - Valid worktree renders 4 tabs (`Remove`, `Merge PR`, `Deactivate`, `DB only`); invalid worktree skips tabs and shows direct delete view.
  - `Recovery` panel is hidden by default and appears when `Auto-sync & retry` or `Auto-fix test failures & retry` is enabled.
  - Enabling `Auto-fix test failures & retry` auto-enables `Run whole repo tests`; unchecking `Run whole repo tests` disables `Auto-fix`.
  - `Details` accordion is collapsed by default and reveals the situation→outcome table when expanded.
  - Footer always renders exactly 2 buttons (`Cancel` + contextual primary CTA matching active tab & hard-delete state).
  - `ChainEditor` renders `Checks & recovery` + conditional `Recovery` fields for `cleanup` step (hidden for bulk).
- [ ] Step 2: Run `cd web && npx vitest run src/components/CleanupDialog.test.tsx src/components/ChainEditor.test.tsx` → verify failure.
- [ ] Step 3: Implement `CleanupDialog.tsx` from scratch (aligned with `web/DESIGN.md`), update `Dashboard.tsx` (`submitCleanup`), and update `ChainEditor.tsx`.
- [ ] Step 4: Run `cd web && npx vitest run && npm run build && npx eslint .` → verify all pass with zero warnings/errors.
- [ ] Step 5: Commit: `git commit -m "[294] Redesign CleanupDialog and add recovery options to ChainEditor"`.

---

## Task 7: Docs, Contracts, Changelog, Integration Test, and Full Gates

**Files:**
- Modify `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, `README.md`, `CHANGELOG.md`
- Add end-to-end integration test in `tests/test_cli_cleanup_recovery.py` (real `git init` repo + mocked `gh`/harness verifying: failing test → auto-fix commit → re-test pass → conflicted PR → auto-sync → merge → worktree removal).

- [ ] Step 1: Add the integration test and run `uv run pytest tests/test_cli_cleanup_recovery.py -q` → verify pass.
- [ ] Step 2: Update `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, `README.md`, and append one line to `CHANGELOG.md` under `## Unreleased`:
  `- Add auto-sync, auto-fix test failures, and redesigned cleanup dialog options. [294]`
  (Verify `git diff CHANGELOG.md` shows only `+` lines.)
- [ ] Step 3: Run full backend & web gates:
  - `uv run pytest -q`
  - `cd web && npm run build && npx vitest run && npx eslint .`
- [ ] Step 4: Review full diff via a sub-agent before finishing.
- [ ] Step 5: Commit: `git commit -m "[294] Document cleanup recovery options and add integration tests"`, push, and open PR `Closes #294`.

---

## Self-Review
- **Spec coverage:** Multi-ecosystem detection & diagnostics (Task 1), structured failure capture & missing `pre-release` hint (Task 2), recovery orchestrator & all guardrails (Task 3), CLI flags / `--dry-run` / `--force` / help catalog (Task 4), Flow & `web_args.py` parity (Task 5), from-scratch `CleanupDialog` redesign + `Dashboard` + `ChainEditor` (Task 6), docs / changelog / integration test / full gates (Task 7).
- **Consistency:** All flag names (`--auto-sync`, `--auto-fix-tests`, `--max-sync-retries`, `--max-fix-retries`, `--ci-timeout`, `--harness`, `--model`, `--effort`, `--acp`, `--run-mode`, `--env-file`, `--extra-prompt`) match across spec, CLI, Flow, `web_args.py`, and React UI.
- **No placeholders:** Every task has concrete file paths, interfaces, tests, commands, and commit messages.
