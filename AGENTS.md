# Repository Guidelines

## Project Overview
`workagent` sits above `gitsmith`: parse issue/PR ref → create/reuse worktree → record issue↔PR↔worktree link → exec AI harness (`agy-guard` default, `omp`) with issue summary. Commands: `start`/`review`/`sync`/`cleanup`/`release`/`repo`/`link`/`status`/`candidates`/`flow`/`action`/`serve`.

## Routing — read before editing here
- Backend (`src/workagent/**`: tracker/repo, status/CI, Jira transitions, flows, completion) → [`src/workagent/AGENTS.md`](src/workagent/AGENTS.md) (glob-scoped; also linked as `.agents/rules/backend.md`)
- Web/serve/frontend (`web/**`: parity gate, serve passthrough, candidates, frontend) → [`web/AGENTS.md`](web/AGENTS.md) (glob-scoped; also linked as `.agents/rules/web.md`)

## Architecture & Data Flow
CLI owns logic; web (`serve`) reuses in-process helpers and spawns `python -m workagent` children. No logic in frontend.
Chain: `refs.parse_ref` → `repos.resolve_repo` (`--repo` or origin-remote → tracker) → `gitsmith` branch `feat/<KEY>--<slug>` + worktree → `store.record_link` → prompt build → `backend.get_harness().command_argv` → preview|headless (`--launch`)|terminal (`--terminal`)|ACP (`--acp`) → transcript `runs/<harness>/<branch>/<action>/<id>.jsonl` → `runs` row `running→finished/failed/preview` → `status`/`candidates` cells via SWR → web `Registry` row `db-<id>` survives restart.
Flows wrap steps as child runs (`flow_id`/`parent_run_id`/`step_index`). Release ends squash-merge via MR auto-merge ff-only.

Key modules (`src/workagent/`):
| Area | Files |
|---|---|
| Entry/shared | `__main__.py`→`cli.main`, `cli.py` (Typer root), `cli_core.py` (`app`, `EXIT_OK=0/GENERAL=1/USAGE=2`, Rich vs `--json/--csv`), `errors.py` (`HarnessError`, `run_cmd`) |
| Core actions | `cli_start.py`, `cli_review.py`, `cli_sync.py`, `cli_cleanup*.py`, `cli_release.py` + `repos_release.py`/`release_*.py`, `cli_flow*.py`/`flow_*.py`, `cli_action.py` |
| Resolve | `refs.py` (`parse_ref`/`normalize_pr_url`/`fetch_*`), `refs_ci.py`/`refs_reviews.py`, `repos.py`, `trackers.py`, `worktrees.py`, `gitsmith.py`, `pick.py` |
| Harness | `backend.py` (`HARNESSES{agy,omp}`, `run_blocking_cmd`, `exec_tty`, `VERDICT_SUFFIX`), `acp_harness.py`/`agy_harness.py`, `cli_harness.py`, `sync.py` |
| Store | `store.py` facade, `store_sqlite.py` (`state.db` WAL, `~50 migrate_*`), `store_links.py`/`store_trackers.py`/`store_flows.py`/`store_custom_actions.py`/`store_messages.py`/`store_timeline.py` |
| Web | `webapp.py` (`create_app`, guard middleware, SSE/CDC), `web_args.py` (`SPECS`/`VAL_FLAGS`), `web_runs.py` (`Registry`), `web_runs_routes.py`, `run_store.py`, `cdc.py`, `swr.py`, `scheduler.py`, `watcher.py` |

State: `~/.config/workagent/` (`WORKAGENT_CONFIG_DIR` override): `config.json` + `state.db` (WAL, `busy_timeout=30000`) + `runs/` transcripts + `runs/_web/` live runs. Tables: `trackers`, `repos`, `tracker_repos`, `worktrees` (`UNIQUE(repo_key,branch)`), `pr_cache`/`issue_cache`/`release_diff_cache`, `runs`, `custom_actions`, `flow_templates`/`flows`, `messages`, `schedules`.

## Key Directories
- `src/workagent/`: all backend (~60 modules, `cli_*.py` per command).
- `tests/`: `test_<module>.py` mirrors source; `cli_helpers.py`/`webapp_helpers.py` shared fixtures (not collected).
- `web/src/`: Vite React TS frontend; colocated `*.test.{ts,tsx}`; build → `web/dist/` (served by `serve` catch-all).
- `docs/superpowers/plans/`+`specs/`: per-feature design history; check before touching area.
- `docs/caches.md`: cache architecture audit; `web/API_CONTRACT.md`: HTTP/SSE ground truth; `web/FEATURE_INVENTORY.md`: per-command matrix.

## Development Commands
```bash
uv run pytest -v                          # all backend
uv run pytest tests/test_cli_start.py -q  # single file
uv run pytest tests/test_webapp_data.py::test_specs_mirror_cli_flags -v
cd web && npm run build  # all web commands (ci/dev/test/lint/build) → `web/AGENTS.md`
workagent --help | doctor | serve --host 127.0.0.1 --port 3344
./install.sh [--online|--production] && workagent --version
```

## Code Conventions & Common Patterns
- stdout = data only; all logs/progress → stderr. Human-first Rich tables; `--json`/`--csv` opt-in. Exit `0` ok, `1` error, `2` needs-human/usage.
- Non-interactive default: confirm only on TTY; `--yes`/`--force` act, `--dry-run` previews.
- Sync-first CLI; concurrency via threads only (`web_runs` tailer, `watcher`/`scheduler`/`cdc` loops). Web `asyncio` wraps blocking core.
- No DI container: `backend.get_harness(name)`, `store_sqlite.db_path()`, late imports to avoid cycles, `WORKAGENT_*` env for TTLs/timeouts.
- Errors: `HarnessError(msg, exit_code)`; verdict `WAITING_USER_RESPONSE→2`, `JOB_DONE/INTENTIONALLY_UNCOMMITTED→0` else `1`. `KeyboardInterrupt→130`.
- Per-worktree harness lock + terminal-PID lock (green=in-app, blue=terminal dot).

## Important Files
- Entry: `src/workagent/__main__.py`, `src/workagent/cli.py`, `src/workagent/cli_core.py`.
- Config: `pyproject.toml` (`requires-python>=3.10`, `pytest testpaths=["tests"]`), `uv.lock`, `web/package.json`, `web/vite.config.ts`, `web/tsconfig.app.json`.
- Docs: `README.md` (usage), `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, `docs/caches.md`, `CHANGELOG.md` (one bullet per change: `- <imperative> [<issue|no-issue>]` under `## Unreleased`).

## Runtime/Tooling Preferences
- Python `>=3.10` via `uv` (`uv tool install --from "$DIR[web]"`, `pipx` fallback); no ruff/mypy configured.
- Web `npm` only (`npm ci`, `npm run build`); no bun/pnpm. `typescript ~5.9.2`, `vite ^7`, `react ^18`, `vitest ^3`, `eslint ^9`. TS `strict`, `noUnusedLocals/Params`, `@/*→src/*`.
- `serve` default binds `0.0.0.0:3344` (web extra; detail → `web/AGENTS.md`). Systemd unit: `workagent service install|status|logs|uninstall --yes`.

## Testing & QA
- Backend: `pytest`. Frontend: `vitest run` + jsdom + Testing Library. No coverage threshold, no CI workflow in repo.
- Isolation mandatory: `tests/conftest.py` autouse redirects `WORKAGENT_CONFIG_DIR` + `ANTIGRAVITY_HOME` to `tmp_path`, mocks `gh`/`glab`/`jira` (`FileNotFoundError` unless `--allow-network`). Never touch real `~/.config/workagent/`. Use `isolated_config`/`tmp_path`, real `git init` via `_init_repo`.
- Naming: backend `tests/test_<module>.py` mirrors `src/workagent/<module>.py`; frontend tests colocated `web/src/**/*.test.{ts,tsx}`.
- Gates: `uv run pytest -q` + `cd web && npm run build` (+ `npx eslint .` for web). Web-only changes still need full `pytest`.

## AI Rules Architecture
- `.agents/rules/` is a flat directory of relative symlinks pointing to nested `AGENTS.md` files as single sources of truth (no duplicated rule content).
- Nested `AGENTS.md` files include `trigger: glob` and `globs:` YAML frontmatter so Antigravity scopes them automatically when symlinked — do not remove this frontmatter.
- Every nested `AGENTS.md` (except root index and `vendored/`) needs a matching `.agents/rules/` symlink, `trigger: glob` + `globs:` frontmatter, and ≤12,000 chars per file including root — enforced by `tests/test_ai_rules.py`.
- **Post-merge `workagent` skill sync check:** After any `workagent` issue/PR is merged, verify whether its CLI, flow, or workflow changes require updating `docs/skills/workagent-orchestrate/SKILL.md` (local) and the Gemini web `workagent-orchestrate` skill, and sync both whenever they drift.

## Orchestrator Agent Default Rule
- Any AI harness session that can file issues or spawn follow-up worktrees, flows, or pipelines (bug triage, verification, post-release checks, multi-step follow-up) MUST run as an Orchestrator agent by default: set `result["propagate_parent_run_id"] = True`, `session_metadata["orchestrator_agent"] = True`, and apply `prompts.ensure_orchestrator_prompt(prompt, harness_name)`.
- Current default-orchestrator entry points: `orchestrate`, all Messages-page harness sessions (`custom-prompt`, `verify-jira`, `draft-reply`, `resume`, `message action run`, `message flow run`), and `prodtest run` (standalone, release-scoped `--repo`, and `prodtest_run` flow step).
- When adding or reviewing any new AI harness command, action, or flow step, evaluate whether it can spawn issues, flows, or pipelines; if so, enable orchestrator mode by default and ensure child runs do not backfill `worktree_ref` onto the parent run (`store_sqlite.insert_run`).

## CLI Help Contract
- `-h` / `--help` prints the plain-text agent-friendly `full` man-page at every depth (root, group, nested group, leaf); `-hc` / `--help-compact` (or `--help --compact`) prints the user-friendly `compact` help. `--help-json` emits structured JSON from the same catalog (exit 0, zero ANSI). Override default mode with `WORKAGENT_HELP=full|compact|json`.
- Strict `full` section order: root (`NAME:` + `USAGE:` → `WORKFLOWS` → `COMMANDS` → `CONTRACT & GOTCHAS`), group (`NAME:` + `USAGE:` → `SUBCOMMANDS`), leaf (`NAME:` + `USAGE:` → `SAFETY:` → `INPUT:` (JSON/YAML/DSL inputs + discovery) → `OUTPUT:` (read/list/status leaves) → `ENV:` (command-specific env vars) → `ARGUMENTS`/`OPTIONS` → `EXAMPLES:`).
- Root dedup: direct child groups render as 2-line stubs (`<full> (group) — ...` + `subs: ... | flow: ...`), never flattened; omit `EXIT CODES:` on groups/leaves unless `extra_exit_codes` is set; omit `| CONSTRAINTS:` when empty/`none`; filter `-h/--help`, `-hc/--help-compact`, `--help-json`, `--version`, `-v/--verbose`, `-q/--quiet` from leaf `OPTIONS`.
- Budgets: root `<=120` lines / `<=12000` chars; group `<=80` lines / `<=6500` chars; leaf `<=55` lines / `<=4500` chars.
- One block per command: every direct subcommand gets its own entry in root COMMANDS / group SUBCOMMANDS, generated from the command tree/metadata (never merged as `a / b`, never omitted).
- Dense per-command format (2–3 lines): `<cmd> [<safety>] — <summary>`, `req: ... | flags: ... | note: ...` (omitting `none`), `ex: ... ; ...`. Closed safety tags: `read-only`, `mutates-local`, `mutates-remote`, `destructive`, `invokes-harness`, `idempotent` (`read-only` and `idempotent` are mutually exclusive). Zero ANSI or box-drawing chars.
- Any change adding/modifying commands, flags, workflows, or constraints MUST update `src/workagent/cli_help_catalog.py` / `cli_help_subcommands*.py` (sanitized examples only) and pass `tests/test_cli_help.py`.
