# Automatic Flow Continuation After Interactive Terminal-Mode Steps (#372)

## Problem

Interactive `terminal`-mode flow steps (used when a user steers a planning or coding TUI directly in an OS terminal window) previously could not continue the parent flow automatically after the interactive session finished:

1. `spawn_terminal_step()` detached the OS terminal emulator (`start_new_session=True`, stdio redirected to `DEVNULL`) and returned `{"preview": True, "terminal_pid": tpid}`, causing `flow run` to immediately mark the flow `paused` at `current_step = idx` and exit with code `2`.
2. Single-instance GUI terminal emulators (`ptyxis`, `gnome-terminal`, `kitty`, `konsole`, macOS `open -a Terminal`) hand off to a server daemon and exit immediately, so `terminal_pid` does not identify the real inner harness process.
3. Closing the terminal window (`SIGHUP`) vs. cleanly exiting the TUI (`exit 0`) could not be distinguished, and `flow run --resume <fid>` without `--from-step <idx+1>` re-targeted step `idx`.

## Design Decisions

Because interactive grilling was waived for unattended execution, the four deferred design questions were resolved as follows:

| Question | Decision | Rationale |
| --- | --- | --- |
| 1. Post-exit continuation UX | On clean exit (`0`) when `idx + 1 < total_steps` and stdin is a TTY, prompt inline: `Continue flow #<fid> to step <idx+1> (<next_kind>)? [Y/n] ` (Enter/`y`/`yes` continues; `n`/`no`/interrupt pauses). Auto-continue without prompting when `auto_continue: true` / `WORKAGENT_TERMINAL_AUTO_CONTINUE=1`, when stdin is non-TTY, or on the final step. | Gives users a quick safety gate after interactive planning while keeping unattended/headless tests and final steps seamless. |
| 2. Who drives continuation | Hybrid **sentinel-first + dead-parent fallback**: `flow run` stays alive polling a sentinel JSON file written by `workagent _terminal-wrap`. If the parent `flow run` PID is alive when the wrapper finishes cleanly, the parent wakes up, backfills transcripts, adopts `start` worktree keys, marks step `idx` `ok`, and advances to `idx + 1`. If the parent PID is dead, `_terminal-wrap` performs the backfill, marks step `idx` `ok`, and spawns detached `workagent flow run --resume <fid> --from-step <idx+1>`. | Keeps `workagent pipeline` (#365) and `workagent serve` runs seamlessly live without orphan processes, while still surviving parent restarts or crashes. |
| 3. Resume UX on `paused` terminal step | Add `workagent flow run --resume <fid> --mark-step-done` (marks the paused step `ok`, backfills transcripts, adopts `start` key if needed, and runs from `idx + 1` or finishes `done` if last step). Expose **Mark step done & continue** alongside **Resume session**/**Resume** in `Flows.tsx` and `FlowStepper.tsx`. | Eliminates ambiguity when a user manually finished a paused terminal step vs. wants to re-open/resume it. |
| 4. `tmux` integration | Opt-in in Phase 1 via step config `tmux: true` or env `WORKAGENT_TERMINAL_TMUX=1` (forwarded as `--tmux`). Runs the inner command in named session `wa-flow-<fid>-step-<idx>` with an exit-code sidecar `<sentinel>.rc`. Window close (`SIGHUP`) detaches without killing the harness, records `state="paused", reason="tmux_detached"`, and prints `tmux attach -t <session>`. | Delivers crash/close resilience without forcing `tmux` onto users who don't want nested multiplexing; falls back cleanly with a warning when `tmux` is missing. |

## Architecture

1. **Sentinel file:** `<config_dir>/runs/_terminal/flow-<fid>-step-<idx>-<token>.json`, written atomically (temp file + `os.replace`).
   - Running: `{"state": "running", "flow_id": ..., "step_index": ..., "run_id": ..., "wrapper_pid": ..., "wrapper_ticks": ..., "child_pid": ..., "started_at": ..., "tmux_session": ...}`
   - Clean exit (continue): `{"state": "ok", "continue": true, "exit_code": 0, ...}`
   - Paused (signal / non-zero / declined / tmux detach): `{"state": "paused", "continue": false, "exit_code": ..., "signal": ..., "reason": ..., "tmux_session": ...}`
2. **Hidden wrapper shim (`workagent _terminal-wrap`):**
   - Exempt from `--` harness-arg splitting in `cli.main()` alongside `watch-and-exec`.
   - Sets `WORKAGENT_IN_TERMINAL_WRAP=1` so `cli_harness._run_harness(..., terminal=True)` executes the harness inline inside the current terminal instead of spawning a second OS terminal window.
   - Traps `SIGHUP`, `SIGINT`, and `SIGTERM`, forwards `SIGTERM` to the inner child process (unless detached under `tmux`), and always records `paused` on signals or non-zero exit codes.
   - Records `terminal_wrapper_pid`, `terminal_wrapper_ticks`, `terminal_mode: "interactive"`, and `terminal_sentinel` on the step run's `metadata` so `reconcile_stale_flows` never falsely fails a live interactive terminal step.
3. **Parent waiting & dead-wrapper detection (`flow_terminal.wait_for_terminal_step`):**
   - Polls the sentinel (configurable via `WORKAGENT_TERMINAL_POLL_S` and `WORKAGENT_TERMINAL_STARTUP_GRACE_S`).
   - If `wrapper_pid` appears and subsequently exits without writing a terminal sentinel (e.g. `SIGKILL`), returns `{"state": "paused", "continue": false, "reason": "wrapper_exited_unexpectedly"}`.
   - If no `wrapper_pid` appears within the startup grace window, returns `{"state": "paused", "continue": false, "reason": "terminal_startup_timeout"}`.
4. **Pipeline compatibility (`pipeline_engine.py`):**
   - When a child `flow` item exits with `rc == 2` and its `flow_id` row is `paused`, mark the pipeline item `paused` (not `failed`) so the wave/pipeline pauses cleanly instead of failing.

## Non-Goals / Future Work

- Forcing `tmux` on by default for all terminal steps.
- Streaming live TUI PTY frames into the Web UI (web UI shows live `running` state and recovery buttons once paused/done).
