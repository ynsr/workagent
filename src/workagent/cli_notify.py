"""`notify` CLI command: shared multi-harness orchestrator/worker notification primitive."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import typer

from . import notify_adapters as adapters
from . import notify_service as ns
from . import store
from .cli_core import (
    EXIT_GENERAL,
    EXIT_OK,
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _print_result,
    app,
    eprint,
)
from .orchestrator_uri import (
    OrchestratorUriError,
    parse_orchestrator_uri,
    resolve_orchestrator_uri_from_run,
)


def _read_optional_int_env(name: str, *, allow_zero: bool = False) -> int | None:
    raw = (os.environ.get(name) or "").strip()
    if raw.isdigit():
        val = int(raw)
        if val > 0 or (allow_zero and val == 0):
            return val
    return None


def _resolve_target_uri(pos_uri: str | None, opt_uri: str | None) -> str:
    candidate = (pos_uri or opt_uri or "").strip()
    if candidate:
        return candidate
    env_uri = (os.environ.get("WORKAGENT_ORCHESTRATOR_URI") or "").strip()
    if env_uri:
        return env_uri
    parent_rid = _read_optional_int_env("WORKAGENT_PARENT_RUN_ID")
    if parent_rid is not None:
        resolved = resolve_orchestrator_uri_from_run(parent_rid)
        if resolved:
            return resolved
    return ""


def _resolve_message(message: str | None, file_path: str | None) -> str:
    if message is not None:
        return message
    if file_path:
        if file_path == "-":
            return sys.stdin.read()
        p = Path(file_path)
        if not p.is_file():
            _fail(f"message file not found: {file_path}", EXIT_USAGE)
        return p.read_text(encoding="utf-8")
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def _default_source() -> str:
    for var in ("WORKAGENT_PIPELINE_ID", "WORKAGENT_PARENT_RUN_ID", "WORKAGENT_RUN_ID"):
        if (os.environ.get(var) or "").strip():
            return "worker"
    return "manual"


@app.command("notify")
@_catch_harness_errors
def notify(
    uri_arg: Optional[str] = typer.Argument(None, metavar="URI", help="Target orchestrator/worker URI (omp://, agy://, gmd://, or Gemini chat URL)."),
    uri: Optional[str] = typer.Option(None, "--uri", help="Target orchestrator/worker URI (alternative to positional URI)."),
    message: Optional[str] = typer.Option(None, "--message", "-m", help="Notification message text."),
    file: Optional[str] = typer.Option(None, "--file", "-f", help="Read notification message text from file."),
    source: Optional[str] = typer.Option(None, "--source", help="Notification source: engine|worker|manual."),
    event: Optional[str] = typer.Option(None, "--event", help="Event label (default: worker_escalation or manual)."),
    pipeline_id: Optional[str] = typer.Option(None, "--pipeline-id", help="Associated pipeline ID."),
    wave: Optional[int] = typer.Option(None, "--wave", help="Associated wave index."),
    item_id: Optional[str] = typer.Option(None, "--item-id", help="Associated pipeline item ID."),
    flow_id: Optional[int] = typer.Option(None, "--flow-id", help="Associated flow ID."),
    run_id: Optional[int] = typer.Option(None, "--run-id", help="Associated run ID."),
    status: Optional[str] = typer.Option(None, "--status", help="Optional terminal status metadata (done|failed|blocked)."),
    summary: Optional[str] = typer.Option(None, "--summary", help="Optional short summary line."),
    url: Optional[str] = typer.Option(None, "--url", help="Optional PR/issue/worker URL."),
    timeout: Optional[str] = typer.Option(None, "--timeout", help="Per-attempt delivery timeout (e.g. 120s, 2m)."),
    detach: bool = typer.Option(False, "--detach", help="Enqueue and deliver asynchronously in background."),
    force: bool = typer.Option(False, "--force", help="Bypass worker rate limits."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate URI, command, and rate limit without sending."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Send a notification to an AI orchestrator or worker harness session."""
    raw_uri = _resolve_target_uri(uri_arg, uri)
    if not raw_uri:
        _fail("target URI required (pass URI, --uri, or set WORKAGENT_ORCHESTRATOR_URI)", EXIT_USAGE)
    try:
        parsed = parse_orchestrator_uri(raw_uri)
    except OrchestratorUriError as exc:
        _fail(str(exc), EXIT_USAGE)

    body = _resolve_message(message, file).strip()
    if not body:
        _fail("message body required (pass --message, --file, or pipe via stdin)", EXIT_USAGE)

    eff_source = (source or _default_source()).strip().lower()
    if eff_source not in ("engine", "worker", "manual"):
        _fail(f"invalid --source {eff_source!r}: use engine, worker, or manual", EXIT_USAGE)
    eff_event = (event or ("worker_escalation" if eff_source == "worker" else "manual")).strip()

    eff_pipeline_id = (pipeline_id or os.environ.get("WORKAGENT_PIPELINE_ID") or "").strip()
    eff_wave = wave if wave is not None else _read_optional_int_env("WORKAGENT_PIPELINE_WAVE", allow_zero=True)
    eff_item_id = (item_id or os.environ.get("WORKAGENT_PIPELINE_ITEM_ID") or "").strip()
    eff_flow_id = flow_id if flow_id is not None else _read_optional_int_env("WORKAGENT_FLOW_ID")
    eff_run_id = run_id if run_id is not None else _read_optional_int_env("WORKAGENT_RUN_ID")

    timeout_s = 120.0
    if timeout:
        from .pipeline_watchdog import parse_duration_seconds

        try:
            parsed_timeout = parse_duration_seconds(timeout)
        except ValueError as exc:
            _fail(str(exc), EXIT_USAGE)
        if parsed_timeout <= 0:
            _fail("delivery --timeout must be > 0", EXIT_USAGE)
        timeout_s = float(parsed_timeout)

    if eff_source == "worker" and not force:
        allowed, reason = ns.check_worker_rate_limit(
            parsed.canonical,
            pipeline_id=eff_pipeline_id,
            flow_id=eff_flow_id,
            run_id=eff_run_id,
        )
        if not allowed:
            if not dry_run:
                store.create_notification(
                    source=eff_source,
                    event=eff_event,
                    uri=parsed.canonical,
                    harness=parsed.scheme,
                    pipeline_id=eff_pipeline_id,
                    wave_index=eff_wave,
                    item_id=eff_item_id,
                    flow_id=eff_flow_id,
                    run_id=eff_run_id,
                    status="rate_limited",
                    payload={"message": body, "reason": reason},
                )
            _fail(reason, EXIT_USAGE)

    meta: dict[str, object] = {}
    if status:
        meta["status"] = status
    if summary:
        meta["summary"] = summary
    if url:
        meta["url"] = url
    if eff_pipeline_id:
        meta["pipeline_id"] = eff_pipeline_id
    if eff_item_id:
        meta["item_id"] = eff_item_id
    if eff_flow_id is not None:
        meta["flow_id"] = eff_flow_id
    if eff_run_id is not None:
        meta["run_id"] = eff_run_id
    meta["event"] = eff_event

    if dry_run:
        adapter = adapters.get_notify_adapter(parsed.scheme)
        argv, stdin_text = adapter.build_command(parsed, body, metadata=meta)
        _print_result(
            {
                "ok": True,
                "dry_run": True,
                "uri": parsed.canonical,
                "harness": parsed.scheme,
                "source": eff_source,
                "event": eff_event,
                "argv": argv,
                "stdin_chars": len(stdin_text or ""),
            },
            json_output,
        )
        return

    row = store.create_notification(
        source=eff_source,
        event=eff_event,
        uri=parsed.canonical,
        harness=parsed.scheme,
        pipeline_id=eff_pipeline_id,
        wave_index=eff_wave,
        item_id=eff_item_id,
        flow_id=eff_flow_id,
        run_id=eff_run_id,
        status="pending",
        payload={"message": body, **meta},
    )
    nid = int(row["id"])

    if detach:
        cmd = [sys.executable, "-m", "workagent", "_notify-deliver", str(nid), "--timeout", str(int(timeout_s))]
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        _print_result(
            {"notification_id": nid, "status": "pending", "uri": parsed.canonical, "harness": parsed.scheme},
            json_output,
        )
        return

    result = ns.deliver_notification(nid, body, metadata=meta, timeout_s=timeout_s)
    _print_result(result, json_output)
    if result.get("status") != "sent":
        eprint(f"error: {result.get('error') or 'notification delivery failed'}")
        raise typer.Exit(EXIT_GENERAL)
    raise typer.Exit(EXIT_OK)


@app.command("_notify-deliver", hidden=True)
def _notify_deliver(
    notification_id: int = typer.Argument(...),
    timeout: float = typer.Option(120.0, "--timeout"),
) -> None:
    """Internal detached delivery worker for ``workagent notify --detach``."""
    row = store.get_notification(notification_id)
    if row is None:
        raise typer.Exit(EXIT_GENERAL)
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    body = str(payload.get("message") or "")
    meta = {k: v for k, v in payload.items() if k != "message"}
    res = ns.deliver_notification(notification_id, body, metadata=meta, timeout_s=float(timeout))
    raise typer.Exit(EXIT_OK if res.get("status") == "sent" else EXIT_GENERAL)
