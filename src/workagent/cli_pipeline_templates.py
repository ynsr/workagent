"""`pipeline template` subcommand group: reusable pipeline template CRUD."""
from __future__ import annotations

import sys
from typing import Optional

import typer

from . import pipeline_spec as ps
from . import store
from .cli_core import (
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _print_result,
    _print_rows,
    eprint,
)

template_app = typer.Typer(help="Manage reusable pipeline templates.", no_args_is_help=True)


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
    if not yes and sys.stdin.isatty():
        eprint(f"delete pipeline template {label}? [y/N] ", end="")
        if (sys.stdin.readline() or "").strip().lower() not in ("y", "yes"):
            _fail("aborted", EXIT_USAGE)
    deleted = store.delete_pipeline_template(label)
    if not deleted:
        _fail(f"unknown pipeline template: {label!r}", EXIT_USAGE)
    _print_result({"deleted": label}, json_output)
