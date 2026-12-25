"""`pipeline` command group: multi-wave pipeline orchestration CLI & template CRUD."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Optional

import typer

from . import flow_lock as _flock
from . import pipeline_controls as pc
from . import pipeline_engine as pe
from . import pipeline_preflight as pf
from . import pipeline_spec as ps
from . import store
from .cli_core import (
    EXIT_GENERAL,
    EXIT_OK,
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _print_result,
    _print_rows,
    app,
    eprint,
)

pipeline_app = typer.Typer(
    help="Orchestrate multi-wave pipelines of flows and actions.",
    no_args_is_help=True,
)
app.add_typer(pipeline_app, name="pipeline")

template_app = typer.Typer(help="Manage reusable pipeline templates.", no_args_is_help=True)
pipeline_app.add_typer(template_app, name="template")


def _load_raw_spec(
    *,
    file: Optional[str],
    template: Optional[str],
    wave: Optional[list[str]],
    name: Optional[str],
) -> tuple[dict, str]:
    sources = [bool(file), bool(template), bool(wave)]
    if sum(sources) != 1:
        _fail("pass exactly one of --file, --template, or --wave", EXIT_USAGE)
    try:
        if file:
            raw = ps.load_spec_from_file(file)
            if name:
                raw["name"] = name
            return raw, ""
        if template:
            tpl = store.get_pipeline_template(template)
            if tpl is None:
                _fail(f"unknown pipeline template: {template!r}", EXIT_USAGE)
            assert tpl is not None
            raw = dict(tpl["spec"])
            if name:
                raw["name"] = name
            return raw, template
        raw = ps.parse_wave_shorthand(wave or [], name=name or "cli-pipeline")
        return raw, ""
    except ps.PipelineSpecError as exc:
        _fail(str(exc), EXIT_USAGE)


def _persist_from_preflight(
    report: dict,
    *,
    raw_spec: dict,
    template_label: str = "",
    parent_run_id: int | None = None,
) -> dict:
    norm = report["normalized"]
    waves_rows = [
        {
            "wave_index": w["wave_index"],
            "name": w["name"],
            "on_failure": w.get("on_failure") or "",
            "approval_gate": w.get("approval_gate"),
            "pre_wave": w.get("pre_wave") or [],
            "post_wave": w.get("post_wave") or [],
        }
        for w in norm["waves"]
    ]
    items_rows = [
        {
            "item_id": item["id"],
            "wave_index": item["wave_index"],
            "kind": item["kind"],
            "ref": item["ref"],
            "canonical_target": item.get("canonical_target") or "",
            "repo_key": item.get("repo_key") or "",
            "spec": item,
        }
        for item in norm["items_by_id"].values()
    ]
    return store.create_pipeline(
        name=norm["name"],
        spec=raw_spec,
        waves=waves_rows,
        items=items_rows,
        edges=norm["edges"],
        template_label=template_label,
        on_failure=norm["on_failure"],
        max_concurrency=norm["max_concurrency"],
        max_per_repo=norm["max_per_repo"],
        parent_run_id=parent_run_id,
    )


def _read_parent_run_id() -> int | None:
    raw = (os.environ.get("WORKAGENT_PARENT_RUN_ID") or "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return None


@pipeline_app.command("validate")
@_catch_harness_errors
def pipeline_validate(
    file: Optional[str] = typer.Option(None, "--file", help="JSON/YAML pipeline spec path or '-' for stdin."),
    template: Optional[str] = typer.Option(None, "--template", help="Saved pipeline template label."),
    wave: Optional[list[str]] = typer.Option(None, "--wave", help="Repeatable wave shorthand (<flow|action>:<name>:<ref>,...)."),
    name: Optional[str] = typer.Option(None, "--name", help="Override pipeline name."),
    force: bool = typer.Option(False, "--force", help="Downgrade target collision errors to warnings."),
    skip_remote_check: bool = typer.Option(False, "--skip-remote-check", help="Skip remote issue/PR existence probes."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Validate a pipeline spec, DAG, refs, and target collisions without launching."""
    raw, _ = _load_raw_spec(file=file, template=template, wave=wave, name=name)
    report = pf.run_preflight(raw, force=force, skip_remote_check=skip_remote_check)
    out = {
        "ok": report["ok"],
        "collision": report["collision"],
        "errors": report["errors"],
        "warnings": report["warnings"],
        "waves": report["waves"],
    }
    _print_result(out, json_output)
    if not report["ok"]:
        raise typer.Exit(EXIT_USAGE)


@pipeline_app.command("run")
@_catch_harness_errors
def pipeline_run(
    file: Optional[str] = typer.Option(None, "--file", help="JSON/YAML pipeline spec path or '-' for stdin."),
    template: Optional[str] = typer.Option(None, "--template", help="Saved pipeline template label."),
    wave: Optional[list[str]] = typer.Option(None, "--wave", help="Repeatable wave shorthand."),
    name: Optional[str] = typer.Option(None, "--name", help="Override pipeline name."),
    on_failure: Optional[str] = typer.Option(None, "--on-failure", help="Override on_failure: continue-independent|fail-fast."),
    max_concurrency: Optional[int] = typer.Option(None, "--max-concurrency", help="Override global concurrency cap."),
    max_per_repo: Optional[int] = typer.Option(None, "--max-per-repo", help="Override per-repo concurrency cap."),
    detach: bool = typer.Option(False, "--detach", help="Return immediately after spawning detached coordinator."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Run pre-flight checks and print plan without launching."),
    force: bool = typer.Option(False, "--force", help="Override intra-wave and cross-pipeline target collisions."),
    skip_remote_check: bool = typer.Option(False, "--skip-remote-check", help="Skip remote issue/PR existence probes."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompts."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Validate and launch a multi-wave pipeline."""
    raw, tpl_label = _load_raw_spec(file=file, template=template, wave=wave, name=name)
    if on_failure is not None:
        raw["on_failure"] = on_failure
    if max_concurrency is not None:
        raw["max_concurrency"] = max_concurrency
    if max_per_repo is not None:
        raw["max_per_repo"] = max_per_repo

    report = pf.run_preflight(raw, force=force, skip_remote_check=skip_remote_check)
    for w in report["warnings"]:
        eprint(f"warning: {w}")
    if not report["ok"]:
        for e in report["errors"]:
            eprint(f"error: {e}")
        _print_result(
            {"ok": False, "collision": report["collision"], "errors": report["errors"], "warnings": report["warnings"]},
            json_output,
        )
        raise typer.Exit(EXIT_USAGE)

    if dry_run:
        _print_result(
            {"ok": True, "dry_run": True, "warnings": report["warnings"], "waves": report["waves"]},
            json_output,
        )
        return

    parent_run_id = _read_parent_run_id()
    p = _persist_from_preflight(report, raw_spec=raw, template_label=tpl_label, parent_run_id=parent_run_id)
    pid = p["id"]
    coord_pid = pe.spawn_coordinator(pid)
    if detach:
        _print_result(
            {
                "pipeline_id": pid,
                "status": "running",
                "coordinator_pid": coord_pid,
                "parent_run_id": parent_run_id,
            },
            json_output,
        )
        return

    while True:
        cur = store.get_pipeline(pid)
        if cur is None:
            _fail(f"pipeline {pid} disappeared", EXIT_GENERAL)
        st = cur["status"]
        if st == "done":
            _print_result(cur, json_output)
            raise typer.Exit(EXIT_OK)
        if st in ("paused", "waiting_approval"):
            _print_result(cur, json_output)
            raise typer.Exit(EXIT_USAGE)
        if st in ("failed", "cancelled"):
            _print_result(cur, json_output)
            raise typer.Exit(EXIT_GENERAL)
        time.sleep(0.25)


@pipeline_app.command("list")
def pipeline_list(
    status: Optional[str] = typer.Option(None, "--status", help="Filter by pipeline status."),
    limit: int = typer.Option(50, "--limit", help="Maximum rows to return."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    csv_output: bool = typer.Option(False, "--csv", help="Output as CSV (stdout; logs go to stderr)."),
) -> None:
    """List persisted pipelines."""
    rows = [
        {
            "id": p["id"],
            "name": p["name"],
            "status": p["status"],
            "on_failure": p["on_failure"],
            "parent_run_id": p.get("parent_run_id") or "",
            "summary_artifact_id": p.get("summary_artifact_id") or "",
            "updated_at": p["updated_at"],
        }
        for p in store.list_pipelines(status=status, limit=limit)
    ]
    _print_rows(
        rows,
        json_output,
        csv_output,
        ["id", "name", "status", "on_failure", "parent_run_id", "summary_artifact_id", "updated_at"],
        "Pipelines",
        "(no pipelines)",
    )


@pipeline_app.command("show")
@_catch_harness_errors
def pipeline_show(
    pipeline_id: str = typer.Argument(..., help="Pipeline id (pipe_...)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Show full pipeline details (waves, items, edges, outputs)."""
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        _fail(f"unknown pipeline: {pipeline_id}", EXIT_USAGE)
    _print_result(detail, json_output)


@pipeline_app.command("pause")
@_catch_harness_errors
def pipeline_pause(
    pipeline_id: str = typer.Argument(..., help="Pipeline id."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Gracefully pause a running pipeline after in-flight items finish."""
    try:
        out = pc.pause_pipeline(pipeline_id)
    except (store.PipelineNotFoundError, store.PipelineConflictError) as exc:
        _fail(str(exc), EXIT_USAGE)
    _print_result(out, json_output)


@pipeline_app.command("resume")
@_catch_harness_errors
def pipeline_resume(
    pipeline_id: str = typer.Argument(..., help="Pipeline id."),
    detach: bool = typer.Option(True, "--detach/--no-detach", help="Run resumed coordinator detached."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Reconcile and resume a paused or failed pipeline."""
    try:
        out = pc.resume_pipeline(pipeline_id, spawn=True)
    except (store.PipelineNotFoundError, store.PipelineConflictError) as exc:
        _fail(str(exc), EXIT_USAGE)
    _print_result(out, json_output)


@pipeline_app.command("retry")
@_catch_harness_errors
def pipeline_retry(
    pipeline_id: str = typer.Argument(..., help="Pipeline id."),
    item: Optional[str] = typer.Option(None, "--item", help="Retry a specific item id."),
    fresh_retry: bool = typer.Option(False, "--fresh-retry", help="Force #364 fresh retried step run."),
    prompt: str = typer.Option("", "--prompt", help="Follow-up prompt for resumed harness session."),
    detach: bool = typer.Option(True, "--detach/--no-detach", help="Run retried coordinator detached."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Retry failed/paused items (delegating flow retries to #364)."""
    try:
        out = pc.retry_pipeline(
            pipeline_id,
            item_id=item,
            fresh_retry=fresh_retry,
            prompt=prompt,
            spawn=True,
        )
    except (store.PipelineNotFoundError, store.PipelineConflictError, store.PipelineValidationError) as exc:
        _fail(str(exc), EXIT_USAGE)
    _print_result(out, json_output)


@pipeline_app.command("skip")
@_catch_harness_errors
def pipeline_skip(
    pipeline_id: str = typer.Argument(..., help="Pipeline id."),
    item: str = typer.Option(..., "--item", help="Item id to skip."),
    reason: str = typer.Option("", "--reason", help="Optional skip reason."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Skip a pending, failed, or paused item so downstream waves can proceed."""
    try:
        out = pc.skip_pipeline_item(pipeline_id, item, reason=reason)
    except (store.PipelineNotFoundError, store.PipelineConflictError) as exc:
        _fail(str(exc), EXIT_USAGE)
    _print_result(out, json_output)


@pipeline_app.command("cancel")
@_catch_harness_errors
def pipeline_cancel(
    pipeline_id: str = typer.Argument(..., help="Pipeline id."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompt."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Cancel an active pipeline and tear down active child process trees."""
    if not yes and sys.stdin.isatty():
        eprint(f"cancel pipeline {pipeline_id}? [y/N] ", end="")
        if (sys.stdin.readline() or "").strip().lower() not in ("y", "yes"):
            _fail("aborted", EXIT_USAGE)
    try:
        out = pc.cancel_pipeline(pipeline_id)
    except store.PipelineNotFoundError as exc:
        _fail(str(exc), EXIT_USAGE)
    _print_result(out, json_output)


@pipeline_app.command("approve-gate")
@_catch_harness_errors
def pipeline_approve_gate(
    pipeline_id: str = typer.Argument(..., help="Pipeline id."),
    detach: bool = typer.Option(True, "--detach/--no-detach", help="Run resumed coordinator detached."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Approve the pending manual gate and resume execution."""
    try:
        out = pc.approve_pipeline_gate(pipeline_id, spawn=True)
    except (store.PipelineNotFoundError, store.PipelineConflictError) as exc:
        _fail(str(exc), EXIT_USAGE)
    _print_result(out, json_output)


@pipeline_app.command("delete")
@_catch_harness_errors
def pipeline_delete(
    pipeline_id: str = typer.Argument(..., help="Terminal pipeline id to delete."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompt."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Delete a terminal pipeline record (done/failed/cancelled only)."""
    if not yes and not sys.stdin.isatty():
        _fail("non-interactive delete requires --yes", EXIT_USAGE)
    if not yes and sys.stdin.isatty():
        eprint(f"delete pipeline {pipeline_id}? [y/N] ", end="")
        if (sys.stdin.readline() or "").strip().lower() not in ("y", "yes"):
            _fail("aborted", EXIT_USAGE)
    try:
        deleted = store.delete_pipeline(pipeline_id)
    except store.PipelineConflictError as exc:
        _fail(str(exc), EXIT_USAGE)
    if not deleted:
        _fail(f"unknown pipeline: {pipeline_id}", EXIT_USAGE)
    _print_result({"deleted": pipeline_id}, json_output)


@pipeline_app.command("_exec", hidden=True)
def pipeline_exec_hidden(pipeline_id: str = typer.Argument(...)) -> None:
    """Internal detached coordinator entrypoint."""
    status = pe.run_coordinator(pipeline_id)
    if status == "done":
        raise typer.Exit(EXIT_OK)
    if status in ("paused", "waiting_approval"):
        raise typer.Exit(EXIT_USAGE)
    raise typer.Exit(EXIT_GENERAL)


@pipeline_app.command("_run-seq", hidden=True, context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def pipeline_run_seq_hidden(
    ctx: typer.Context,
    scope: str = typer.Argument(...),
) -> None:
    """Internal child wrapper that acquires SequentialStepLock without blocking coordinator."""
    argv = [a for a in ctx.args if a != "--"]
    if not argv:
        raise typer.Exit(EXIT_USAGE)
    lock = _flock.SequentialStepLock()
    lock.acquire(scope)
    try:
        proc = subprocess.run(argv)
        raise typer.Exit(proc.returncode)
    finally:
        lock.release()


# ── pipeline template CRUD ───────────────────────────────────────────────


@template_app.command("add")
@_catch_harness_errors
def template_add(
    name: str = typer.Option(..., "--name", help="Display name."),
    file: str = typer.Option(..., "--file", help="JSON/YAML pipeline spec path or '-' for stdin."),
    label: Optional[str] = typer.Option(None, "--label", help="Unique template label."),
    description: str = typer.Option("", "--description", help="Template description."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Save a reusable pipeline template."""
    try:
        raw = ps.load_spec_from_file(file)
        ps.normalize_and_validate_spec(raw)
        tpl = store.create_pipeline_template(
            name=name, spec=raw, label=label or "", description=description
        )
    except (ps.PipelineSpecError, store.PipelineError) as exc:
        _fail(str(exc), EXIT_USAGE)
    _print_result(tpl, json_output)


@template_app.command("list")
def template_list(
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    csv_output: bool = typer.Option(False, "--csv", help="Output as CSV (stdout; logs go to stderr)."),
) -> None:
    """List saved pipeline templates."""
    items = [
        {
            "id": t["id"],
            "label": t["label"],
            "name": t["name"],
            "description": t["description"],
            "modified_at": t["modified_at"],
        }
        for t in store.list_pipeline_templates()
    ]
    _print_rows(
        items,
        json_output,
        csv_output,
        ["id", "label", "name", "description", "modified_at"],
        "Pipeline templates",
        "(no pipeline templates)",
    )


@template_app.command("show")
@_catch_harness_errors
def template_show(
    label: str = typer.Argument(..., help="Template label."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Show a saved pipeline template."""
    tpl = store.get_pipeline_template(label)
    if tpl is None:
        _fail(f"unknown pipeline template: {label!r}", EXIT_USAGE)
    _print_result(tpl, json_output)


@template_app.command("update")
@_catch_harness_errors
def template_update(
    label: str = typer.Argument(..., help="Existing template label."),
    name: Optional[str] = typer.Option(None, "--name", help="New display name."),
    description: Optional[str] = typer.Option(None, "--description", help="New description."),
    file: Optional[str] = typer.Option(None, "--file", help="Replacement JSON/YAML spec path or '-'."),
    new_label: Optional[str] = typer.Option(None, "--new-label", help="Rename template label."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Update a saved pipeline template."""
    try:
        spec = None
        if file is not None:
            spec = ps.load_spec_from_file(file)
            ps.normalize_and_validate_spec(spec)
        tpl = store.update_pipeline_template(
            label, name=name, description=description, spec=spec, new_label=new_label
        )
    except (ps.PipelineSpecError, store.PipelineError) as exc:
        _fail(str(exc), EXIT_USAGE)
    _print_result(tpl, json_output)


@template_app.command("delete")
@_catch_harness_errors
def template_delete(
    label: str = typer.Argument(..., help="Template label."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompt."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Delete a saved pipeline template."""
    if not yes and not sys.stdin.isatty():
        _fail("non-interactive delete requires --yes", EXIT_USAGE)
    deleted = store.delete_pipeline_template(label)
    if not deleted:
        _fail(f"unknown pipeline template: {label!r}", EXIT_USAGE)
    _print_result({"deleted": label}, json_output)
