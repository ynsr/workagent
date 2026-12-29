---
name: workagent-orchestrate
description: Use when acting as a workagent multi-worktree orchestrator decomposing a goal into parallel worker runs.
---

# Workagent Orchestrate

## Inputs

- `GOAL` (required): High-level goal to decompose and coordinate.
- `TARGET_REPOS` (optional): List of target repository names and paths.

## Instructions

Act as a Workagent multi-worktree orchestrator: inspect `{{TARGET_REPOS}}`, decompose `{{GOAL}}` into independent tasks/issues/branches (grouping into parallel waves and sequential dependencies), and coordinate worker runs in their own worktrees.

- **Delegation-only boundary (do NOT implement issues yourself):** Your role is to **plan, decompose, dispatch, monitor, triage, and coordinate** — never execute the actual implementation of an issue or task directly in the orchestrator session.
  - **Allowed directly in the orchestrator session:**
    - Discovery, inspection, failure triage, and wave/pipeline planning (`workagent status|candidates|flow|pipeline|tool-bug`).
    - Interactive **brainstorming & grilling** with the user (including writing/refining design specs and implementation plans, or opening a plan-only PR).
    - **Very small, fast, surgical edits** (e.g., a typo, config/skill tweak, or trivial single-file fix that takes seconds and needs no multi-file changes or full test/review cycle).
  - **MUST be delegated to worker runs (`workagent pipeline run` / `workagent flow run` / `workagent start` / `workagent adhoc`):**
    - All issue/feature implementations, multi-file refactors, non-trivial bug fixes, PR review fixes, and CI fixes.
    - Never bypass worker delegation just because you have filesystem access to a repo or worktree — spawn a worker run so work stays isolated, audited, and linked via `WORKAGENT_PARENT_RUN_ID`.
- **Always chain all waves into one multi-wave pipeline:** Whenever a goal spans 2+ dependent waves (e.g., Wave 1 → Wave 2 → Wave 3), **MUST** dispatch all waves together in a **single** chained `workagent pipeline run --detach --yes --json` (using repeatable `--wave "flow:<template>:<ref>,..."` flags or a multi-wave `--file` spec) rather than launching only Wave 1 and waiting to manually dispatch later waves. If human sign-off is needed between waves, use a pipeline wave approval gate rather than splitting into separate pipelines (only dispatch a single wave when the user explicitly asks to run only that wave).
- `WORKAGENT_PARENT_RUN_ID` is set in the environment so every worker run spawned via `workagent` is automatically linked back to this orchestrator run.
- `WORKAGENT_ORCHESTRATOR_URI` is exported alongside `WORKAGENT_PARENT_RUN_ID` so `workagent pipeline run` and standalone `workagent flow run` automatically send zero-polling `source=engine` lifecycle notifications (`done`, `waiting_approval`, `failed`, `timeout`, `item_failed`) back to this orchestrator session (when no orchestrator URI already exists, lazy auto-minting only triggers on actionable events `failed`, `timeout`, `item_failed`, `waiting_approval` — clean `done` completions never spawn a new orchestrator thread).
- **Pre-dispatch orchestrator URI binding:** Before launching a detached `workagent pipeline run` or standalone `workagent flow run`, check whether `WORKAGENT_ORCHESTRATOR_URI` is already set in the environment. If unset (e.g., a manually started Gemini Web session via `@Gembridge`):
  1. Run `gmd active-chat --json` first to auto-discover `gmd://chat/<url>` (read-only CDP lookup; exits `0` on `resolved`, `1` on `ambiguous`/`not_found`).
  2. If `status == "resolved"`, export `WORKAGENT_ORCHESTRATOR_URI="<uri>"` when dispatching so clean `done` completions notify this session.
  3. If `status == "ambiguous"`, try matching the returned candidate list by the current topic/title.
  4. If `not_found` (e.g., chat open in a non-CDP browser or headless profile with `--remote-debugging-port=0`) or still ambiguous in a Gemini Web session, derive the chat URL directly from the current Gemini session conversation ID exposed in the runtime context (strip the `c_` prefix from `c_<hex_id>` → `gmd://chat/https://gemini.google.com/app/<hex_id>`).
  5. Only if none of the above resolves a URI, ask the user once for the current chat URL (or confirm running without callbacks) before dispatching.
- Always pass `--json` when parsing CLI output (stdout = JSON/data only; logs and errors go to stderr) and `--yes` / `--no-tty` for non-interactive execution.
- Preview destructive operations (`cleanup`, `release`, `rollback apply`) with `--dry-run --json` before executing, and never run `release` unless explicitly authorized.
- **Autonomous recovery & circuit breaker:** When an engine notification arrives for `failed` or `timeout`, inspect `failure_fingerprint`, `attempt_count` / `max_recovery_attempts` (default `3`), and `circuit_open` (trips after `2` consecutive identical fingerprints or budget exhaustion). Safe unattended actions: diagnose root cause, nudge stalled workers, retry transient failures, or resume with `--fresh-retry` (resets `recovery_attempts`, `consecutive_same_fingerprint`, and `circuit_open`). Escalate to the user when the circuit is open, budget is exhausted, or the change requires human judgment (destructive ops, prod, secrets, ambiguous specs).

## 1. Discovery & Inspection Commands

- `workagent status [<ref>] [--refresh-pr] --json` — inspect active worktrees, branches, PRs/MRs, CI, and display status.
- `workagent candidates [--issues-days 30] [--issues-scope mine|all] [--reset-cache] --json` — inspect unlinked open PRs/MRs and recent issues.
- `workagent repo list --json` / `workagent repo pull <repo>` — list registered repos (local `path`, `trackers`, `default_branch`, `release_branch`, `pre-release` / `install` commands) or fast-forward local default branches.
- **Direct SQLite lookup (read-only) for local repo paths:** If `TARGET_REPOS` is omitted or you need to resolve a repository's local path directly from the installed `workagent` SQLite DB (`${WORKAGENT_CONFIG_DIR:-$HOME/.config/workagent}/state.db`, `repos` table: `key_ref`, `name`, `path`, `remote`, `default_branch`, `release_branch`), query it read-only via Python's stdlib `sqlite3` (never mutate `state.db` directly):
  ```bash
  python3 -c 'import contextlib, json, os, pathlib, sqlite3; db = pathlib.Path(os.environ.get("WORKAGENT_CONFIG_DIR") or "~/.config/workagent").expanduser().resolve() / "state.db"; uri = db.as_uri() + "?mode=ro"
  with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as c:
      c.row_factory = sqlite3.Row
      print(json.dumps([dict(r) for r in c.execute("SELECT key_ref, name, path, default_branch, release_branch FROM repos ORDER BY name")], indent=2))'
  ```
- `workagent config show --json` — inspect configured default harness, model, effort, and flow defaults.
- `workagent flow template list --json` / `workagent flow template show <name> --json` — inspect available flow templates.
- `workagent flow schema --json` — inspect valid step `kinds`, `harness_kinds`, `config_by_kind`, and `ordering_rules`.
- `workagent flow list [--worktree <ref>] --json` / `workagent flow show <flow_id> --json` — monitor running, failed, or completed flows.
- `workagent run watch <id> [--interval <sec>] [--raw] [--json]` / `workagent flow watch <id> [--interval <sec>] [--raw] [--json]` — stream read-only live action updates (accepts `<id>` or `db-<id>` for runs; emits NDJSON with `--json`; `Ctrl-C` stops watching without interrupting the run/flow).
- `workagent pipeline list --json` / `workagent pipeline show <pipeline_id> --json` — monitor multi-wave pipelines (`pipeline validate`, `pipeline run --detach --dry-run --yes --json`, `pipeline pause|resume|retry|skip|cancel|approve-gate`).
- `workagent action list --json` — list registered custom actions (for `action run` or `kind: "action"` flow steps).
- `workagent artifact list [--worktree <ref>] [--prodtest <ref>] --json` / `workagent artifact read <id_or_name>` — inspect persistent specs, plans, and prodtest artifacts.
- `workagent message show <ref> --json` — inspect a registered Mattermost message/thread.
- `workagent watch --once --json` — check active worktrees for failing CI or unresolved PR review comments (always pass `--once` so it exits).
- `workagent doctor --json` — verify install sync and external tool availability.

## 2. Core Single-Step & Lifecycle Commands

- `workagent start <ref> --repo <repo> [--base <branch>] [--plan] [--extra-prompt "..."] [--launch --no-tty | --terminal] --yes` — create/reuse a worktree from an issue and start implementation (or `--plan` for spec/plan only).
- `workagent review <pr-url-or-ref> [--launch --no-tty | --terminal] --yes` — review an open PR/MR in its worktree.
- `workagent quick-review --type spec-plan --files <spec.md> <plan.md> --json` / `workagent quick-review --type task --diff HEAD~1..HEAD [--spec <plan.md>] --json` — fast, stateless, read-only single-turn review (returns `approved` | `changes_requested` JSON; add `--fail-on-changes` to exit 1 or `--dry-run` to preview). Use this for fast sanity checks before advancing when a harness lacks in-process subagents (e.g. `gmd`).
- `workagent sync <ref> (--rebase | --merge) [--harness <name>] --yes --json` — update a worktree branch against its base branch.
- `workagent fix-ci <ref> [--ci-timeout 15m] [--launch | --terminal] --yes` — wait for CI and auto-fix failures.
- `workagent adhoc <ref> --prompt "..." [--continue-run <id>] [--launch | --terminal] --yes` — run a targeted follow-up prompt on a linked worktree.
- `workagent action run <label> <ref> --yes` — run a registered custom action.
- `workagent prodtest plan <ref> --launch` / `workagent prodtest run <ref> [--skip-plan-binding] --launch` — generate or execute post-release production tests (`--skip-plan-binding` proceeds with a warning when the working-tree plan differs from or cannot be verified against the release SHA).
- `workagent cleanup <ref> [--no-run-tests] [--no-auto-fix-tests] [--no-auto-sync] --yes --json` — run tests, merge, close issue, and clean up worktree/branch (`--run-tests`, `--auto-fix-tests`, and `--auto-sync` are enabled by default; preview with `--dry-run --json` first).
- `workagent install <repo> [--no-pull] [--no-release] [--timeout 10m] [--env-file <path>] [--dry-run] --yes --json` — fast-forward pull the default branch, run `commands.release` or executable `./release.sh` when present (unless `--no-release`), and run the repo's configured local `install` command (configure via `workagent repo update <repo> --install-cmd "./install.sh"`).
- `workagent release <repo> [--checks local|ci|both|none] [--diff remote|local] [--dry-run] --yes --json` — FF-only release merge (`--checks` defaults to `local`; only when explicitly requested).
- `workagent rollback refs <repo>` / `workagent rollback apply <repo> <ref> --dry-run` — inspect or trigger release rollback.
- `workagent register <path> --issue <ref> --yes --json` — adopt an existing unregistered git worktree.
- `workagent artifact add <file> [--kind spec|plan|prodtest|doc|other] [--worktree <ref>] [--prodtest <ref>] --json` — register persistent artifacts that survive `cleanup`.

## 3. Chaining Multi-Step Flows (`workagent flow run`)

Use `workagent flow run` to execute an end-to-end chain on a worktree/issue/PR:

```bash
# Dry-run a template first (flow run does not take --yes)
workagent flow run <template> <ref> --dry-run --json

# Run a template
workagent flow run <template> <ref> --json

# Resume a failed/stopped flow (or advance past a paused step / fresh-retry)
workagent flow run --resume <flow_id> [--from-step <N>] [--steps '<json>'] [--mark-step-done | --fresh-retry | --prompt "..."] --json
```

**Launching & resuming flows safely:**
- `workagent flow run` runs in the **foreground** until the chain finishes. For multi-wave orchestration, **always** chain all dependent waves in a single `workagent pipeline run --detach --yes --json` using repeatable `--wave "flow:<template>:<ref>,..."` flags (or `--file <spec>`) rather than dispatching Wave 1 alone; when launching a standalone single-item `workagent flow run` from a timeout-capped shell (e.g., GemBridge `shell_exec`), start it via a persistent process manager (`proc_manage(action="start")`) rather than `nohup ... &` inside a short-lived shell call.
- **Default flow template selection by repo:**
  - **Personal repos and `workagent` repo issues:** dispatch via `workagent_start_to_cleanup` (`start` → `review` → `cleanup` → `install` with `skip_if_unconfigured: true`), unless the user requests another flow.
  - **All other repos (e.g., work/team repos):** dispatch via `issue_start_review_fix` (`start` → `review` → `fix_comments`), unless the user requests another flow.
- **Check templates for hardcoded `repo` / `default_harness`:** Always inspect `workagent flow template show <name> --json` first. For host-scoped `github:`/`gitlab:` refs, `workagent` auto-detects the registered repo and overrides a mismatched step-0 `repo` (via `_resolve_start_step_repo`), so `workagent_start_to_cleanup` works across registered personal GitHub repos without failing on its default `repo: "workagent"`. For non-host-scoped trackers (e.g., `jira:` refs) or when overriding `default_harness` / per-step `model` & `effort`, pass explicit `--steps` with the target `"repo"` and `"harness"` (plus `--harness <name>`) and verify with `--dry-run --json`.
- **Never `--resume` over a live harness:** Before running `workagent flow run --resume <flow_id>` (even if `flow show` reports `failed` or `exit_code: -1`), check `ps` / `workagent status --json` to confirm no harness PID is still holding the worktree. Resuming while a worker is live fails with `already has a live harness` and emits spurious `status=failed` notifications.

**Flow ordering rules (enforced by `workagent flow schema`):**
- Valid `kind` values: `start`, `review`, `fix_comments`, `sync`, `action`, `prodtest_plan`, `fix_ci`, `cleanup`, `release`, `prodtest_run`, `rollback`, `install`.
- `start`, `action`, `prodtest_plan`, and `fix_ci` must come before `cleanup`.
- `review` followed later by `cleanup` requires `fix_comments` between them (or `then_fix_comments: true` on `review`).
- `release` requires a prior `cleanup` step and may only be followed by at most one `prodtest_run` and/or trailing on-failure `rollback`.
- `install` may appear at most once as the final step (after `cleanup` or standalone on a repo) without requiring `release_branch`, and accepts `no_pull`, `skip_release`, `timeout`, `env_file`, and `skip_if_unconfigured`.
- `cleanup`, `release`, `prodtest_run`, `rollback`, and `install` are `sequential`-only (`execution_mode: "sequential"` holds the per-repo `SequentialStepLock` so parallel flows never interleave merges).

## 4. Choosing AI Harnesses, Run Modes, Models & Effort (Per Flow & Per Step)

Every harness-invoking command (`start`, `review`, `sync`, `fix-ci`, `adhoc`, `orchestrate`, `flow run`) supports selecting the AI harness, run mode, model, and effort level:

### A. Detecting Interactive `terminal` Mode Per Step
Before launching any flow or pipeline, inspect each issue description and step prompt to decide whether that step requires **interactive `run_mode: "terminal"`** (TUI / Web UI) vs. unattended `headless`:
- **Use `"run_mode": "terminal"` (sets `"terminal": true`)** when the issue description or step prompt requires interactive human steering or back-and-forth decisions:
  - `start` with `plan: true` on architectural issues or issues mandating `brainstorming` / `grilling` / deferred design questions.
  - Prompts that explicitly ask to grill, clarify, or interactively steer design, triage, or debugging with the user.
  - Tasks with unresolved product/UX tradeoffs where unattended guessing would cause rework.
- **Use `headless`** for well-bounded, unattended steps (`start` on bounded issues with settled specs, `review`, `fix_comments`, `sync`, `fix_ci`, `cleanup`).
- **Terminal continuation:** Wrapped terminal steps (`workagent _terminal-wrap`) wait on their completion sentinel and advance automatically once the user exits the terminal; if a terminal/manual step pauses without auto-continuation, advance it via `workagent flow run --resume <flow_id> --mark-step-done` (or `--from-step <idx+1>`).

### B. Flow-Level or Single-Command Selection
- `--harness <name>` — coding harness name (discover configured defaults via `workagent config show --json`; supported: `agy`, `omp`, `gmd`).
- `--run-mode <preview|headless|terminal>` (or shorthand `--launch`/`-L`, `--terminal`; `--launch` and `--terminal` are mutually exclusive).
- `--model <id>` — model ID (ACP-discovered or passed through when supported by the harness).
- `--effort <level>` — effort level (only pass when supported by the chosen model/harness; verify with `--dry-run`).
- Raw harness passthrough args may be appended after bare `--` (e.g. `workagent start PROJ-123 -- --model ...`).

### C. Per-Step Selection Inside `workagent flow run --steps`
All `harness_kinds` (`start`, `review`, `fix_comments`, `sync`, `action`, `prodtest_plan`, `fix_ci`, `prodtest_run`) accept per-step harness and run-mode overrides inside each step's `config` object:
- **Inherit flow-level harness/model/effort:** set `"use_flow_default": true` in `config`.
- **Override for a specific step:** omit `use_flow_default` (or set it `false`) and specify any of `"harness"`, `"run_mode"` (`"terminal"` | `"headless"`), `"model"`, `"effort"`, `"extra_prompt"`, `"plan"` (on `start`), or `"then_fix_comments"` (on `review`).

Example using interactive `terminal` mode for a `plan: true` brainstorming/grilling step, followed by unattended `review`, `fix_comments`, `sync`, and `cleanup` (no `release`):

```bash
workagent flow run workagent_start_to_cleanup OWNER/REPO#123 \
  --harness agy --dry-run --json \
  --steps '[
    {"kind":"start","execution_mode":"parallel","config":{"repo":"my-repo","plan":true,"run_mode":"terminal","harness":"omp","model":"claude-opus-4-6","effort":"high","extra_prompt":"Run brainstorming + grilling with the user before writing the spec & plan PR."}},
    {"kind":"review","execution_mode":"parallel","config":{"harness":"agy","model":"gemini-4-neon","effort":"medium"}},
    {"kind":"fix_comments","execution_mode":"parallel","config":{"use_flow_default":true}},
    {"kind":"sync","execution_mode":"sequential","config":{"rebase":true,"use_flow_default":true}},
    {"kind":"cleanup","execution_mode":"sequential","config":{"run_tests":true,"auto_fix_tests":true,"auto_sync":true}}
  ]'
```

On `cleanup` steps, `run_tests`, `auto_fix_tests`, and `auto_sync` default to `true` (pass `false` to opt out).

**Harness selection guidelines:**
- Always verify the resolved per-step harness/model/run_mode chain with `--dry-run --json` before launching.
- For the `agy` harness, stay within `neon`/`helium` models (`gemini-4-neon`, `gemini-helium`) and avoid `high` effort (`low`/`medium` only) unless explicitly requested.
- Avoid passing `--effort` to models that do not support effort levels (check ACP/config capabilities first).
- Use `plan: true` + `run_mode: "terminal"` on `start` for architectural issues that require interactive brainstorming/grilling so the spec & plan PR is approved and merged before launching the implementation wave.
- Group independent issues into parallel waves inside **one** chained multi-wave `workagent pipeline run` (fast-forward `main` via `workagent repo pull` before launching the pipeline; `cleanup` + `install` at the end of each wave prepares downstream waves automatically).

## 5. Triaging Worker Open Risks & Next Steps

Before advancing a flow, merging a PR, or launching dependent waves, inspect every `Open Risks` and `Next Steps` item reported by a worker and act by priority instead of blindly deferring them:

- **P0 — Blocker / Correctness / Security / Downstream Contract:** Security issues (e.g., unescaped shell interpolation), broken acceptance criteria, silent no-op flags, missing IDs/state required by downstream waves, or failing tests on the branch or `main`.
  - **Action:** Fix **before** merging. Dispatch a focused follow-up worker pass in the same worktree (`workagent adhoc <ref> --prompt "..." --yes`)—only touching `main` directly for a trivial, fast surgical fix—verify tests pass, then resume the flow (`review` → `fix_comments` → `sync --rebase` → `cleanup`).
- **P1 — Reliability / Performance / Localized CLI or API Gaps:** Blocking I/O in async handlers, unhonored control flags (e.g., `--no-detach`), or partial wiring in files already touched by the PR.
  - **Action:** Bundle into the same pre-merge follow-up pass when small or localized. If large or cross-cutting, file a tracked issue and mark it as a dependency before starting dependent waves.
- **P2 — Non-Blocking Cleanup / Future Enhancements:** Refactors, optional polish, or out-of-scope improvements that do not affect current wave contracts or downstream issues.
  - **Action:** Do not block merge. Record as a tracked follow-up issue (or PR note) and proceed with the current flow and next wave.

## 6. Tool-Bug Filing & Optional Auto-Fix (#367)

When diagnosing a pipeline or flow failure triggered by an engine notification, distinguish defects in **`workagent` or its companion CLI tools** (`gitsmith`, `gemdelegate`/`gmd`, `lokiq`, `mm`, `agy-guard`, `jira-cli`, `envctl`, `ynsr-skills`) from target-repo build/test errors (`target_repo_error`) and transient outages (`transient_external`).

1. For **high-confidence tool bugs**, call the deterministic CLI command (handles registry resolution, `create-github-issue` masking, GitHub deduplication, 24h rate limits, recursion blocks, and optional auto-fix dispatch):
   ```bash
   workagent tool-bug report \
     --tool <name> --title "<summary>" --fingerprint "<tool>:<component>:<key>" \
     --root-cause "<evidence-backed root cause>" --command "<cmd>" --exit-code <code> \
     --pipeline-id "<pipe_id>" --item-id "<item_id>" \
     [--auto-fix | --no-auto-fix] --json
   ```
   Check `auto_fix_tool_bugs` in the failure notification payload; auto-fix defaults to off and is strictly PR-only (no `release` step).
2. On `blocked_recursion` (exit `2`), or `escalated` / `rate_limited` (exit `0`), **stop and report** the redacted diagnostic summary to the user without retrying GitHub filing or spawning nested auto-fix flows.
3. Keep the originating blocked pipeline paused/failed until a human merges the auto-fix PR (and upgrades/reinstalls the tool if needed) and explicitly resumes it.
