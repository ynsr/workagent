# Implementation Plan: Automatic Flow Continuation After Terminal Steps (#372)

Spec: [`docs/superpowers/specs/2026-12-25-terminal-flow-auto-continuation-design.md`](../specs/2026-12-25-terminal-flow-auto-continuation-design.md)

## Steps

1. **Core engine (`src/workagent/flow_terminal.py`):** Sentinel atomic I/O, wrapper command builder, `run_terminal_wrap` (signals, TTY prompt, `--auto-continue`, optional `--tmux` detach resilience, dead-parent fallback), and `wait_for_terminal_step`.
2. **CLI shim & inline execution (`src/workagent/cli.py`, `src/workagent/cli_harness.py`):** Register hidden `_terminal-wrap` command, exempt it from harness-args splitting, and run `_run_harness(..., terminal=True)` inline when `WORKAGENT_IN_TERMINAL_WRAP=1`.
3. **Flow runner & store (`src/workagent/cli_flow_util.py`, `src/workagent/cli_flow_run.py`, `src/workagent/store_sqlite.py`):**
   - Wrap terminal steps inside `flow run` with `_terminal-wrap` + sentinel polling.
   - Add `--mark-step-done` flag (with `--resume`, mutually exclusive with `--from-step`, `--fresh-retry`, `--prompt`).
   - Protect live `terminal_wrapper_pid` steps in `reconcile_stale_flows`.
4. **Pipeline compatibility (`src/workagent/pipeline_engine.py`):** Map child `flow` exit code `2` with flow status `paused` to pipeline item status `paused`.
5. **Parity, help, docs & Web UI:** Update `web_args.py`, `cli_help_subcommands.py`, `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, `CHANGELOG.md`, `web/src/pages/Flows.tsx`, and `web/src/components/FlowStepper.tsx`.
6. **Tests & Verification:** Add `tests/test_flow_terminal.py`, update `tests/test_webapp_data.py`, `tests/test_cli_help.py`, and `web/src/pages/Flows.test.tsx`. Run full `uv run pytest -q` and `cd web && npm test && npm run typecheck && npm run lint && npm run build`.
