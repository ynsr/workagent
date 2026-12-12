# fix_ci Flow Step and Cleanup `--run-tests` Implementation Plan

> Spec: `docs/superpowers/specs/2026-12-12-fix-ci-step-and-cleanup-tests-design.md`. Issue: #265.
> Approach A: dedicated `workagent fix-ci <ref>` CLI + shared `src/workagent/fix_ci.py` + reuse of `release_gates.run_repo_command`.

**Goal:** (1) New predefined flow step `fix_ci` using the same prompt as the "Fix CI" button. (2) `--run-tests` flag on `cleanup` (CLI, dialog, flow step) that runs `repos.commands["pre-release"]` before cleanup.

**Architecture:** `fix_ci.py` holds prompt building (Python port of `buildFixCiPrompt`), CI wait/decision logic, and harness launch. `cli_fix_ci.py` exposes it as a command. Flow step runner shells out to the command like other steps. Cleanup gains a pre-step that calls `run_repo_command(repo, "pre-release", ...)`.

## Global Constraints
- Tests offline; mock `gh`/`glab`, subprocess, harness. TDD: failing test first.
- Exit codes stay within documented set. `--run-tests` with missing `pre-release` command → exit 2 (fail closed).
- `--run-tests` rejected with `--merged`/`--released` bulk ops (exit 2).
- `fix_ci` is a harness step: add to `STEP_KINDS`, `HARNESS_STEP_KINDS`; sequential-only like other harness steps.
- Update `cli_help_catalog.py` metadata; `scripts/verify-cli` and `make check` must pass. Files ≤~500 lines.
- Watcher `auto_fix_ci` is untouched.
- Commit format `[265] imperative summary`. Never commit to main.

## Review Focus (edge cases)
1. CI in progress at step start: poll until `--ci-timeout` (default `15m`); on timeout → fail step (exit 1) with clear message.
2. CI green / no CI configured / no PR: step returns `status: skipped` (exit 0), harness not launched.
3. Python prompt must match TS `buildFixCiPrompt` byte-for-byte (tail 50 lines, fence selection, header text) — golden test.
4. `--run-tests` with missing/empty `pre-release` command: exit 2 before any destructive action; test failure aborts cleanup (no worktree removal, no merge).
5. `cleanup --merge-only --run-tests`: tests run before merge; flow `cleanup` step with `run_tests` option flows through `flag_argv`; bulk flags reject it.

---

## Task 1: Python prompt builder (`fix_ci.py`)

**Files:** Create `src/workagent/fix_ci.py`, `tests/test_fix_ci_prompt.py`.
**Interfaces:** `CI_LOG_TAIL_LINES = 50`; `build_fix_ci_prompt(failing_checks: list[dict], fallback_ci_url: str = "") -> str` (port of `web/src/lib/fixCiPrompt.ts`; reuse `refs_ci._tail_log_lines`).

- [ ] Step 1: Write failing golden test comparing output to strings produced by `buildFixCiPrompt` for (a) one check with log, (b) check without log (uses link/fallback URL), (c) log containing triple backticks (longer fence).
- [ ] Step 2: `uv run pytest tests/test_fix_ci_prompt.py -q` → fails (module missing).
- [ ] Step 3: Implement by transliterating the TS function line by line (same header `"Investigate and fix the failing CI checks..."`, same `markdown_fence`).
- [ ] Step 4: Run test → passes.
- [ ] Step 5: `git add -A && git commit -m "[265] Add Python fix-ci prompt builder"`.

## Task 2: CI wait/decision logic

**Files:** Modify `src/workagent/fix_ci.py`; create `tests/test_fix_ci_decide.py`.
**Interfaces:** `@dataclass FixCiDecision(action: Literal["run","skip","timeout"], reason: str, checks: list[dict])`; `decide(ref_ctx, ci_timeout_s: int, poll_s: int = 30, fetch=refs_ci.fetch_ci_details, sleep=time.sleep, now=time.monotonic) -> FixCiDecision`.

- [ ] Step 1: Failing tests (injected `fetch/sleep/now`): no PR → skip; all passing → skip; no checks → skip; failing → run with failing checks (logs populated via `populate_failing_check_logs`); pending then failing → run after one poll; pending past timeout → timeout.
- [ ] Step 2: Run → fail.
- [ ] Step 3: Implement loop: fetch details; if any pending → sleep/poll until deadline; else decide on failures.
- [ ] Step 4: Run → pass.
- [ ] Step 5: Commit `[265] Add fix-ci CI wait and decision logic`.

## Task 3: `workagent fix-ci` command

**Files:** Create `src/workagent/cli_fix_ci.py`, `tests/test_cli_fix_ci.py`; modify `src/workagent/cli.py` (register), `src/workagent/cli_help_catalog.py`.
**Interfaces:** `workagent fix-ci <ref> [--ci-timeout 15m] [--harness ...] [--model ...] [--terminal/--no-terminal] [--json]` (same common options as `action`/`review`, see `cli_adhoc.py`). Output JSON `{"status": "ok"|"skipped", "reason": ...}`.

- [ ] Step 1: Failing CLI tests (typer `CliRunner`, `decide` and harness launcher monkeypatched): skip → exit 0 with `skipped`; run → harness launched once with built prompt; timeout → exit 1; bad `--ci-timeout` → exit 2.
- [ ] Step 2: Run → fail.
- [ ] Step 3: Implement command mirroring `cli_adhoc.py` harness launch pattern; parse duration with the existing duration parser used by other flow flags.
- [ ] Step 4: Run tests + `uv run python scripts/verify-cli` (help budgets).
- [ ] Step 5: Commit `[265] Add fix-ci command`.

## Task 4: Cleanup `--run-tests` (CLI)

**Files:** Modify `src/workagent/cli_cleanup.py`, `src/workagent/cli_cleanup_merge.py` (if merge-only path needs it), `tests/test_cli_cleanup_run_tests.py` (new), `cli_help_catalog.py`.
**Interfaces:** `--run-tests` bool; helper `_run_repo_tests(repo_name, worktree_path, timeout_s)` calling `release_gates.run_repo_command(repo, "pre-release", cmd, cwd, timeout_s)`.

- [ ] Step 1: Failing tests (invalid inputs first): `--run-tests` + `--merged` → exit 2; `--run-tests` + `--released` → exit 2; repo lacks `pre-release` → exit 2 and no cleanup performed; test command fails → non-zero exit, worktree/merge untouched; success → cleanup proceeds; also under `--merge-only` tests run before merge.
- [ ] Step 2: Run → fail.
- [ ] Step 3: Implement validation at option parsing, run tests before `_merge_only_one`/`_cleanup_one` mutations, log command start/end (no env contents).
- [ ] Step 4: Run tests → pass.
- [ ] Step 5: Commit `[265] Add cleanup --run-tests flag`.

## Task 5: Flow step registration (backend)

**Files:** Modify `src/workagent/store_flows.py`, `src/workagent/cli_flow_util.py`, `src/workagent/cli_flow_steps.py`, `src/workagent/cli_flow_run.py`; tests `tests/test_flows_fix_ci.py`.
**Interfaces:** `STEP_KINDS += ("fix_ci",)`, `HARNESS_STEP_KINDS += ("fix_ci",)`; `FIX_CI_FLAGS` tuple (common harness flags + `ci_timeout`); `run_fix_ci_step(...)` invokes `workagent fix-ci` and maps JSON `status: skipped` to `{"status": "skipped"}`; add `fix_ci` to `TERMINAL_CAPABLE` and `_SESSION_TYPE` (`"fix_ci"`); `_BANNED_CLEANUP_FLAGS` extended for bulk-op rejection of `run_tests` where applicable; cleanup step accepts `run_tests` → `--run-tests`.

- [ ] Step 1: Failing tests: `validate_template` accepts `fix_ci` with common options and rejects unknown option; cleanup step accepts `run_tests` bool; dispatch of `fix_ci` builds expected argv; skipped outcome advances (existing logic at `cli_flow_run.py:754-761`).
- [ ] Step 2: Run → fail.
- [ ] Step 3: Implement per interfaces.
- [ ] Step 4: `uv run pytest tests -q -k "flow"` → pass.
- [ ] Step 5: Commit `[265] Register fix_ci flow step and cleanup run_tests option`.

## Task 6: Web arg specs

**Files:** Modify `src/workagent/web_args.py` (SPECS/BOOL_FLAGS/VAL_FLAGS for `fix-ci` and cleanup `--run-tests`); test in existing web_args tests.

- [ ] Step 1: Failing test: spec accepts `--run-tests`, `--ci-timeout`; rejects unknown flags.
- [ ] Step 2: Run → fail. Step 3: Implement. Step 4: Run → pass.
- [ ] Step 5: Commit `[265] Allow fix-ci and run-tests in web args`.

## Task 7: Web UI

**Files:** Modify `web/src/components/ChainEditor.tsx` (`STEP_KINDS`, `validateChain`, `StepConfigForm`: fix_ci common options + ci timeout; cleanup "Run repo tests" checkbox, hidden/disabled for bulk), `web/src/components/FlowStepper.tsx` (`KIND_LABELS.fix_ci = "Fix CI"`), `web/src/components/CleanupDialog.tsx` (checkbox "Run repo tests (pre-release)"; included in `onClose` payload), `web/src/pages/Dashboard.tsx` (`submitCleanup` passes `--run-tests`); matching vitest files.

- [ ] Step 1: Failing vitest tests: ChainEditor lists Fix CI and serializes options; CleanupDialog checkbox changes payload; FlowStepper label.
- [ ] Step 2: `cd web && npx vitest run` → fail.
- [ ] Step 3: Implement. Step 4: vitest + `npx tsc --noEmit` → pass.
- [ ] Step 5: Commit `[265] Add Fix CI step and run-tests checkbox to web UI`.

## Task 8: Docs, changelog, full check

**Files:** Modify docs listing flow steps and cleanup flags (grep `fix_comments` in `docs/` and README), `CHANGELOG.md` (append-only line: `Added a Fix CI flow step and an option to run repo tests during cleanup. [265]`).

- [ ] Step 1: Update docs; append changelog line (diff must show only `+`).
- [ ] Step 2: `make check` and web tests → all green.
- [ ] Step 3: Add integration test running a two-step flow (`fix_ci` skipped → `cleanup --run-tests`) with mocked subprocesses.
- [ ] Step 4: Review full diff via sub-agent.
- [ ] Step 5: Commit `[265] Document fix_ci step and cleanup run-tests`, push, open PR `Closes #265`.

## Self-review
Spec coverage: approach A (T1–3), CI wait/skip/single-pass (T2–3), reuse `pre-release` + fail closed + bulk rejection (T4–5), dialog + flow step (T5, T7). No placeholders remain.
