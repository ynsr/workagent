"""`workagent tool-bug` CLI commands (#367)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from . import store_tool_bugs
from .cli_core import (
    EXIT_GENERAL,
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _print_result,
    _print_rows,
    app,
    eprint,
)
from .tool_bug_autofix import trigger_auto_fix
from .tool_bug_service import report_tool_bug

tool_bug_app = typer.Typer(
    name="tool-bug",
    help="Report, inspect, and auto-fix detected tool bugs.",
)
app.add_typer(tool_bug_app, name="tool-bug")

_MAX_LOG_FILE_BYTES = 65_536


def _read_tail_text(path: Path, max_bytes: int = _MAX_LOG_FILE_BYTES) -> str:
    size = path.stat().st_size
    truncated = size > max_bytes
    with path.open("rb") as fh:
        if truncated:
            fh.seek(size - max_bytes)
        data = fh.read(max_bytes)
    text = data.decode("utf-8", errors="replace")
    return f"[... truncated ...]\n{text}" if truncated else text


@tool_bug_app.command("report")
@_catch_harness_errors
def tool_bug_report(
    tool: str = typer.Option(..., "--tool", help="Tool name (e.g. workagent, gitsmith)."),
    title: str = typer.Option(..., "--title", help="Short issue title."),
    fingerprint: str = typer.Option(..., "--fingerprint", help="Stable key <tool>:<component>:<err>."),
    root_cause: str = typer.Option(..., "--root-cause", help="Root-cause analysis."),
    command: str = typer.Option("", "--command", help="Failing command invocation."),
    exit_code: Optional[int] = typer.Option(None, "--exit-code", help="Process exit code."),
    expected: str = typer.Option("", "--expected", help="Expected behavior."),
    actual: str = typer.Option("", "--actual", help="Actual behavior."),
    workaround: str = typer.Option("", "--workaround", help="Known workaround."),
    log_file: Optional[str] = typer.Option(None, "--log-file", help="Path to log excerpt file."),
    log_excerpt: str = typer.Option("", "--log-excerpt", help="Inline log excerpt."),
    category: str = typer.Option("tool_bug", "--category", help="tool_bug|target_repo_error|transient_external."),
    confidence: str = typer.Option("high", "--confidence", help="high|medium|low."),
    pipeline_id: str = typer.Option("", "--pipeline-id", help="Originating pipeline id."),
    wave_index: Optional[int] = typer.Option(None, "--wave-index", help="Originating wave index."),
    item_id: str = typer.Option("", "--item-id", help="Originating pipeline item id."),
    flow_id: Optional[int] = typer.Option(None, "--flow-id", help="Originating flow id."),
    run_id: Optional[int] = typer.Option(None, "--run-id", help="Originating run id."),
    issue_url: str = typer.Option("", "--issue-url", help="Already-filed GitHub issue URL."),
    auto_fix: Optional[bool] = typer.Option(None, "--auto-fix/--no-auto-fix", help="Override auto-fix opt-in."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without mutating GitHub."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON on stdout."),
) -> None:
    """Validate, mask, deduplicate, file, and optionally auto-fix a tool bug."""
    excerpt = log_excerpt
    if log_file:
        p = Path(log_file).expanduser()
        if not p.is_file():
            _fail(f"log file not found: {log_file}", EXIT_USAGE)
        excerpt = _read_tail_text(p)
    res = report_tool_bug(
        tool_name=tool,
        title=title,
        fingerprint=fingerprint,
        root_cause=root_cause,
        command=command,
        exit_code=exit_code,
        expected=expected,
        actual=actual,
        workaround=workaround,
        log_excerpt=excerpt,
        category=category,
        confidence=confidence,
        pipeline_id=pipeline_id,
        wave_index=wave_index,
        pipeline_item_id=item_id,
        source_flow_id=flow_id,
        source_run_id=run_id,
        issue_url=issue_url,
        auto_fix=auto_fix,
        dry_run=dry_run,
    )
    if res.get("blocked_recursion"):
        _print_result(res, json_output)
        if not json_output:
            eprint(res.get("message") or "blocked recursive tool-bug report")
        raise typer.Exit(EXIT_USAGE)
    _print_result(res, json_output)
    if res.get("action") == "failed":
        raise typer.Exit(EXIT_GENERAL)


@tool_bug_app.command("list")
@_catch_harness_errors
def tool_bug_list(
    pipeline_id: Optional[str] = typer.Option(None, "--pipeline-id", help="Filter by pipeline id."),
    tool: Optional[str] = typer.Option(None, "--tool", help="Filter by tool name."),
    status: Optional[str] = typer.Option(None, "--status", help="Filter by status."),
    limit: int = typer.Option(50, "--limit", help="Maximum rows to return."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON on stdout."),
) -> None:
    """List recorded tool-bug reports."""
    rows = store_tool_bugs.list_tool_bugs(
        pipeline_id=pipeline_id,
        tool_name=tool,
        status=status,
        limit=limit,
    )
    if json_output:
        _print_result({"tool_bugs": rows, "count": len(rows)}, True)
        return
    table_rows = [
        {
            "id": r["id"],
            "tool": r["tool_name"],
            "status": r["status"],
            "issue": r["issue_ref"] or r["issue_url"] or "—",
            "auto_fix": (
                f"{r['auto_fix_status']} (#{r['auto_fix_flow_id']})"
                if r.get("auto_fix_flow_id")
                else (r["auto_fix_status"] or "—")
            ),
            "title": r["title"],
        }
        for r in rows
    ]
    _print_rows(
        table_rows,
        ["id", "tool", "status", "issue", "auto_fix", "title"],
        title="Tool Bugs",
    )


@tool_bug_app.command("show")
@_catch_harness_errors
def tool_bug_show(
    bug_id: str = typer.Argument(..., help="Tool bug id (e.g. bug_abc123def456)."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON on stdout."),
) -> None:
    """Show a single tool-bug report."""
    bug = store_tool_bugs.get_tool_bug(bug_id)
    if bug is None:
        _fail(f"unknown tool bug id: {bug_id!r}", EXIT_USAGE)
    _print_result({"tool_bug": bug} if json_output else bug, json_output)


@tool_bug_app.command("auto-fix")
@_catch_harness_errors
def tool_bug_auto_fix(
    bug_id: str = typer.Argument(..., help="Tool bug id to auto-fix."),
    template: Optional[str] = typer.Option(None, "--template", help="Optional non-releasing flow template label."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview guardrail checks without launching."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON on stdout."),
) -> None:
    """Trigger a guarded, non-recursive, PR-only auto-fix flow for a tool bug."""
    res = trigger_auto_fix(bug_id, template=template, dry_run=dry_run)
    _print_result(res, json_output)
    if res.get("status") == "blocked_recursion":
        raise typer.Exit(EXIT_USAGE)
    if res.get("status") == "failed":
        raise typer.Exit(EXIT_GENERAL)
