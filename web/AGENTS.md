---
trigger: glob
globs:
  - "web/**/*"
---

# Web scope — `web/`

Applies to `serve` backend passthrough, API contract, and `web/src/` frontend.

## Parity (enforced by `tests/test_webapp_data.py::test_specs_mirror_cli_flags`)
`src/workagent/web_args.py` `SPECS`/`BOOL_FLAGS`/`VAL_FLAGS` mirror real Typer flags — test introspects the app and fails on drift. Per feature same PR: CLI flag → `web_args.py` + `_validate_args` → `web/API_CONTRACT.md` → `web/FEATURE_INVENTORY.md` → frontend control → `tests/test_cli*.py` + `tests/test_webapp*.py`. Read-only/local commands (`status/cd/doctor/migrate/candidates/serve/service/completions`) not web-exposed.

## Serve (`src/workagent/webapp.py`, `web_runs.py`, `web_runs_routes.py`)
- `create_app` lazy-imports behind `web` extra; guards Host allowlist, JSON-only bodies, Origin==Host. Read endpoints reuse in-process CLI helpers (`/api/status|path|repos|links|doctor|issues|candidates`).
- Mutations spawn `sys.executable -m workagent` children with `command_argv`-shaped argv (`--yes` on confirm, `--force` on cleanup/register). Registry ≤100 runs, ≤10k lines each; 409 per target key (`review:<ref>`, `sync:<ref>`, `open:<ref>`, `message:<ref>`…). SSE with `Last-Event-ID` replay; cancel SIGTERM→SIGKILL. SPA catch-all serves `web/dist/`.
- `confirm:true→--yes`, `force:true→--force`. Error shape `{"error":{"code","message"}}`; exit→state `0 succeeded/1 failed/2 needs_input`.
- Service lifecycle CLI-only (skipped in web passthrough); `GET /api/service` read-only `{"installed","active","state"}` always 200.

## Candidates (`cli_candidates.py` + `/api/issues` + `/api/candidates`)
Two tables: unlinked open PR/MRs (minus already-linked URLs; per-repo CLI fail → stderr warning) and recent issues (jira `(reporter=currentUser() OR assignee=currentUser())` any status + gh author∪assignee deduped, last 90d default; `--issues-days 1..365 --issues-scope mine|all`, per-(window,scope) server cache; web warms initial variant, lazily broadens). `--json` stdout-only; `--csv` PR table only. Web GETs always 200. `refs.fetch_open_prs` raises (caller decides); `trackers.list_my_issues` never raises (appends warnings). glab issues intentionally omitted.

## Frontend (`web/src/`)
- Frontend calls API only. Stale-while-revalidate: render cached data + loading overlay (no layout shift, no blank block). Relative timestamps with exact-date tooltip; `$HOME/dev/worktrees/` prefix stripped in path cells.
- Design language: `web/DESIGN.md` + `web/design/` (AO-derived, dark-first). `tokens.css` reference-only; live theme `web/src/index.css`.
- Commands (in `web/`): `npm ci`, `npm run dev` (API→`127.0.0.1:3344`), `npm test` (`vitest run`, colocated `*.test.{ts,tsx}`), `npm run typecheck` (`tsc --noEmit`), `npm run lint` (`eslint .`), `npm run build` (`tsc -b && vite build` → `dist/`).
