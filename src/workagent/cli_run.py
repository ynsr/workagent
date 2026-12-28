"""`workagent run` — read-only inspection and live action watching for runs."""
from __future__ import annotations

import json
import time
from typing import Callable

import typer

from .action_stream import DEFAULT_POLL_INTERVAL_S, format_action_cli_line
from .cli_core import EXIT_USAGE, _catch_harness_errors, _fail, app, eprint

run_app = typer.Typer(help="Inspect and watch agent runs.", no_args_is_help=True)
app.add_typer(run_app, name="run")


def parse_run_id_arg(raw: str) -> int:
    """Parse ``123`` or ``db-123`` into an integer SQLite run id."""
    s = str(raw or "").strip()
    if s.startswith("db-"):
        s = s[3:]
    if not s.isdigit() or int(s) <= 0:
        _fail(f"invalid run id: {raw!r} (expected positive integer or db-<id>)", EXIT_USAGE)
    return int(s)


def _emit_event_row(
    ev: dict,
    *,
    json_output: bool,
    include_raw: bool,
    prefix: str = "",
) -> None:
    kind = str(ev.get("kind") or "log")
    payload = str(ev.get("payload") or "")
    if kind == "action":
        try:
            obj = json.loads(payload)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            if json_output:
                print(json.dumps(obj, ensure_ascii=False), flush=True)
            else:
                eprint(format_action_cli_line(obj, prefix=prefix))
            return
    if include_raw:
        if json_output:
            print(
                json.dumps(
                    {
                        "seq": int(ev.get("id") or 0),
                        "kind": kind,
                        "stream": str(ev.get("stream") or "stdout"),
                        "text": payload,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
        elif payload:
            eprint(f"{prefix}{payload}" if prefix else payload)


def watch_run_events(
    run_id: int,
    *,
    poll_interval: float = DEFAULT_POLL_INTERVAL_S,
    json_output: bool = False,
    include_raw: bool = False,
    step_prefix_fn: Callable[[int | None], str] | None = None,
) -> None:
    """Tail ``run_events`` for *run_id* read-only until the run finishes or Ctrl-C."""
    from . import store_sqlite as _sq

    db = _sq.db_path()
    if not db.exists():
        _fail(f"unknown run id: {run_id!r}", EXIT_USAGE)
    row = _sq.get_run(db, run_id, include_deleted_worktrees=True)
    if row is None:
        _fail(f"unknown run id: {run_id!r}", EXIT_USAGE)

    interval = max(0.05, float(poll_interval or DEFAULT_POLL_INTERVAL_S))
    after_id = 0

    def _drain() -> None:
        nonlocal after_id
        while True:
            evs = _sq.list_run_events(db, run_id, after_id=after_id, limit=500)
            for ev in evs:
                after_id = int(ev["id"])
                pref = step_prefix_fn(ev.get("step_run_id")) if step_prefix_fn else ""
                _emit_event_row(ev, json_output=json_output, include_raw=include_raw, prefix=pref)
            if len(evs) < 500:
                break

    try:
        while True:
            _drain()
            cur = _sq.get_run(db, run_id, include_deleted_worktrees=True)
            state = str((cur or {}).get("state") or "")
            if state != "running":
                _drain()
                if not json_output:
                    ec = (cur or {}).get("exit_code")
                    ec_part = f" (exit {ec})" if ec is not None else ""
                    eprint(f"run db-{run_id}: {state or 'finished'}{ec_part}")
                return
            time.sleep(interval)
    except KeyboardInterrupt:
        if not json_output:
            eprint("watch: stopped.")
        raise typer.Exit(130)


@run_app.command("watch")
@_catch_harness_errors
def run_watch(
    run_id: str = typer.Argument(..., help="Run id (e.g. 42 or db-42)."),
    interval: float = typer.Option(
        DEFAULT_POLL_INTERVAL_S,
        "--interval",
        help="Polling interval in seconds.",
    ),
    raw: bool = typer.Option(
        False,
        "--raw",
        help="Also print raw log/command lines in addition to action updates.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Stream normalized action events as NDJSON on stdout.",
    ),
) -> None:
    """Stream read-only live action updates for a run without touching its TTY."""
    rid = parse_run_id_arg(run_id)
    watch_run_events(
        rid,
        poll_interval=interval,
        json_output=json_output,
        include_raw=raw,
    )
