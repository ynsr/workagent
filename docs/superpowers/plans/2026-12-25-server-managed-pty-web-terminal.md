# Implementation Plan: Server-Managed PTY & Embedded xterm.js Web UI Terminal (#373)

1. **Spec & plan docs** — Add design spec and implementation plan under `docs/superpowers/`.
2. **Backend PTY manager (`src/workagent/web_pty.py`)** — Implement `PtySession` and `PtyManager` with `pty.openpty()`, `TIOCSWINSZ`, 256 KiB ring buffer, append-only `<config_dir>/runs/_pty/<pty_id>.log`, subscriber fan-out, `finish()`/`stop()`/`shutdown()`, and eviction (`MAX_PTY_SESSIONS = 50`).
3. **#372 wrapper integration (`src/workagent/flow_terminal.py`, `src/workagent/cli_flow_util.py`)** — Trap `SIGUSR1` and check `<sentinel_path>.finish` in `run_terminal_wrap()`; add `spawn_via_web_pty()` and route `spawn_terminal_step()` to Web PTY when `WORKAGENT_SERVE_URL` is set (unless `WORKAGENT_TERMINAL_BACKEND=os`).
4. **HTTP/WS routes & server wiring (`src/workagent/web_pty_routes.py`, `src/workagent/web_runs.py`, `src/workagent/webapp.py`)** — Register `/api/pty/sessions*` HTTP + WS routes with Host/Origin/auth/internal-token checks; inject `WORKAGENT_SERVE_URL` and `WORKAGENT_PTY_INTERNAL_TOKEN` into child runs; shut down active PTYs cleanly on server exit.
5. **Frontend dependencies & theme (`web/`)** — Install `@xterm/xterm` and `@xterm/addon-fit`, update `web/design/05-dependency-audit.md`, enable `ws: true` in `web/vite.config.ts`, and create `web/src/lib/ptyTheme.ts`.
6. **Frontend API, drawer & entry points (`web/src/`)** — Add PTY API methods/hooks, `PtyDrawerProvider`, `PtyTerminalDrawer`, and wire buttons into `AppLayout`, `Flows`, `FlowStepper`, and `RunDetail`.
7. **Tests, docs & changelog** — Add `tests/test_web_pty.py` and `web/src/components/PtyTerminalDrawer.test.tsx`; update `web/API_CONTRACT.md` and `CHANGELOG.md`.
8. **Verify, review & PR** — Run `uv run pytest -q`, `cd web && npm test && npm run typecheck && npm run lint && npm run build`, review full diff via subagent, commit `[373] ...`, push branch, and open PR.
