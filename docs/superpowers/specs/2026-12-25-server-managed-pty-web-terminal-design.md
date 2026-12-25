# Server-Managed PTY and Embedded xterm.js Web UI Terminal (#373)

## Problem

Interactive `terminal`-mode flow steps (especially planning harness sessions) previously spawned a local OS GUI terminal emulator (`ptyxis`, `gnome-terminal`, `kitty`, `konsole`, macOS `open -a Terminal`). This fails on headless Linux servers or SSH tunnels where `$DISPLAY`/`$WAYLAND_DISPLAY` is absent, prevents remote users from interacting with running TUI sessions from the browser, and ties lifecycle visibility to OS terminal wrappers.

Building on #372's terminal completion sentinel and `workagent _terminal-wrap`, this change adds a server-managed PTY (`pty.openpty()`) in `workagent serve` streamed over WebSocket to an embedded `xterm.js` drawer in the Web UI.

## Design Decisions

Because interactive grilling was waived for unattended execution, the four deferred design questions were resolved as follows:

| Question | Decision | Rationale |
| --- | --- | --- |
| 1. Default terminal backend | Embedded Web PTY is the default when a flow is launched from `workagent serve` (`WORKAGENT_SERVE_URL` injected by `web_runs._spawn()`). Opt out to OS terminal via `WORKAGENT_TERMINAL_BACKEND=os`. Direct local CLI invocations (no `WORKAGENT_SERVE_URL`) keep OS terminal as default. | Eliminates `$DISPLAY`/`$WAYLAND_DISPLAY` dependence for web-launched flows while preserving existing local CLI ergonomics. |
| 2. Scrollback & persistence | 256 KiB bounded in-memory ring buffer per PTY session for instant WebSocket reconnect replay, plus append-only raw PTY log at `<config_dir>/runs/_pty/<pty_id>.log`. On `workagent service restart` / server shutdown, `PtyManager.shutdown()` sends `SIGTERM` to active PTY process groups so `#372`'s `_terminal-wrap` writes a clean `paused` sentinel (never false `failed` or zombie processes). | Fast reconnect without unbounded memory growth, durable audit log on disk, and truthful `paused` state across server restarts. |
| 3. Auth & WebSocket security | Enforce Host allowlist, Origin == Host, and `web_auth` session token check (cookie `workagent_session`, `Authorization: Bearer`, or `?token=`) on `/api/pty/sessions/{pty_id}/ws` and `/api/pty/*` HTTP endpoints. For local child `flow run` processes calling `POST /api/pty/sessions` when `web_auth` is enabled, accept an ephemeral per-server `X-Workagent-Internal-Token` header (`WORKAGENT_PTY_INTERNAL_TOKEN`). | Blocks cross-site WebSocket hijacking and unauthorized remote access while keeping local child spawns seamless when auth is enabled. |
| 4. Dependency audit | Add `@xterm/xterm` and `@xterm/addon-fit` to `web/package.json` and document both in `web/design/05-dependency-audit.md`. | Keeps the dependency audit accurate and scoped to UI/feature needs. |

## HTTP & WebSocket Protocol

- `GET /api/pty/sessions` → `{"sessions": [...]}`
- `GET /api/pty/sessions/{pty_id}` → session dict (`404` if missing)
- `POST /api/pty/sessions` → spawns a PTY session (`command`, optional `cwd`, `cols`, `rows`, `flow_id`, `step_index`, `run_id`, `worktree_ref`, `harness`, `sentinel_path`)
- `POST /api/pty/sessions/{pty_id}/resize` → updates PTY winsize (`cols` clamped `[20..500]`, `rows` clamped `[5..200]`) and sends `SIGWINCH`
- `POST /api/pty/sessions/{pty_id}/finish` → creates `<sentinel_path>.finish`, signals `SIGUSR1` (falling back to `SIGTERM`/`SIGKILL`) so `#372` records `state="ok", continue=True, reason="web_finish"`
- `POST /api/pty/sessions/{pty_id}/stop` → sends `SIGTERM` (escalating to `SIGKILL` after 3s) without `.finish` marker so `#372` records `state="paused"`
- `WS /api/pty/sessions/{pty_id}/ws`:
  - Rejects before `accept()` with close code `4403` (bad Host/Origin), `4401` (unauthorized), or `4404` (unknown session).
  - On connect: sends JSON `{"type": "ready", ...session}`, replays buffered scrollback as a binary frame, and sends `{"type": "exit", "exit_code": ..., "state": "exited"}` if already exited.
  - Client → Server: binary frames (raw PTY input) or JSON text (`{"type": "input", "data": "..."}`, `{"type": "resize", "cols": N, "rows": N}`, `{"type": "ping"}`).
  - Server → Client: binary frames (PTY output) or JSON text (`ready`, `exit`, `pong`).
  - Closing the WebSocket detaches the subscriber without stopping the PTY session.

## #372 Integration

- `flow_terminal.run_terminal_wrap()` traps `SIGUSR1` and checks for `<sentinel_path>.finish`. Either trigger terminates the inner child, removes the marker, writes `state="ok", continue=True, reason="web_finish"`, and runs the dead-parent fallback if needed.
- `flow_terminal.spawn_via_web_pty()` posts to `{WORKAGENT_SERVE_URL}/api/pty/sessions` with `X-Workagent-Internal-Token` and falls back to OS terminal only if graphical display is available (or macOS/Windows).

## Embedded Web UI (`xterm.js`)

- `PtyTerminalDrawer` renders a slide-over dialog with maximize toggle, connection/exit status indicator, **"Finish Planning & Continue Flow"** button, **"Stop Session"** button (with `useConfirm()`), and **Detach** (`X`, keeping the PTY alive).
- Theme tracks `useTheme().resolved` (`light` / `dark`) using semantic colors aligned with `web/DESIGN.md` and `web/src/index.css`.
- Accessible from the sidebar live-terminal indicator, `Flows` table/stepper, `Flow` detail dialog, and `RunDetail` header.
