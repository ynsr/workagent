"""`workagent artifact` — persistent, versioned artifact registry CLI."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from . import store
from .cli_core import (
    EXIT_GENERAL,
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _print_result,
    app,
    eprint,
)
from .store_artifacts import (
    ArtifactAmbiguousError,
    ArtifactNotFoundError,
    ArtifactTooLargeError,
    ArtifactValidationError,
)

artifact_app = typer.Typer(
    help="Register, list, read, update, and delete persistent task artifacts."
)
app.add_typer(artifact_app, name="artifact")


def _resolve_worktree_ref(explicit: Optional[str]) -> str:
    if explicit is not None and explicit.strip():
        return explicit.strip()
    env_ref = (os.environ.get("WORKAGENT_WORKTREE_REF") or "").strip()
    if env_ref:
        return env_ref
    return store.detect_worktree_ref()


def _resolve_prodtest_ref(explicit: Optional[str]) -> str:
    if explicit is not None and explicit.strip():
        return explicit.strip()
    return (os.environ.get("WORKAGENT_PRODTEST_REF") or "").strip()


def _read_input_bytes(file_arg: str, name: Optional[str], *, require_name_for_stdin: bool) -> tuple[bytes, Optional[str]]:
    if file_arg == "-":
        if require_name_for_stdin and not (name or "").strip():
            _fail("reading from stdin ('-') requires --name", EXIT_USAGE)
        raw = sys.stdin.buffer.read(store.MAX_ARTIFACT_BYTES + 1)
        if len(raw) > store.MAX_ARTIFACT_BYTES:
            _fail(
                f"artifact exceeds maximum size of {store.MAX_ARTIFACT_BYTES} bytes (10 MiB)",
                EXIT_USAGE,
            )
        return raw, (name.strip() if name else None)
    path = Path(file_arg).expanduser()
    if not path.is_file():
        _fail(f"file not found: {file_arg}", EXIT_GENERAL)
    size = path.stat().st_size
    if size > store.MAX_ARTIFACT_BYTES:
        _fail(
            f"artifact size {size} bytes exceeds limit of {store.MAX_ARTIFACT_BYTES} bytes (10 MiB)",
            EXIT_USAGE,
        )
    return path.read_bytes(), (name.strip() if name else path.name)


def _fmt_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes}B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f}K"
    return f"{size_bytes / (1024 * 1024):.1f}M"


def _handle_artifact_error(exc: Exception) -> None:
    if isinstance(exc, (ArtifactTooLargeError, ArtifactValidationError)):
        _fail(str(exc), EXIT_USAGE)
    if isinstance(exc, ArtifactAmbiguousError):
        eprint(str(exc))
        for m in exc.matches:
            eprint(f"  {m['id']}  {m['filename']}  wt={m['worktree_ref'] or '-'}  pt={m['prodtest_ref'] or '-'}")
        raise typer.Exit(EXIT_USAGE)
    if isinstance(exc, ArtifactNotFoundError):
        _fail(str(exc), EXIT_GENERAL)
    raise exc


@artifact_app.command("add")
@_catch_harness_errors
def artifact_add(
    file: str = typer.Argument(..., help="Local file path to snapshot, or '-' to read stdin."),
    name: Optional[str] = typer.Option(None, "--name", help="Override stored filename (required for stdin '-')."),
    kind: Optional[str] = typer.Option(None, "--kind", help="Artifact kind: spec|plan|prodtest|doc|other."),
    worktree: Optional[str] = typer.Option(None, "--worktree", help="Worktree ref (default: env or cwd auto-detect)."),
    prodtest: Optional[str] = typer.Option(None, "--prodtest", help="Prodtest ref (default: WORKAGENT_PRODTEST_REF)."),
    note: str = typer.Option("", "--note", help="Optional version note."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON on stdout."),
) -> None:
    """Register a new persistent artifact snapshot (version 1)."""
    data, resolved_name = _read_input_bytes(file, name, require_name_for_stdin=True)
    wt_ref = _resolve_worktree_ref(worktree)
    pt_ref = _resolve_prodtest_ref(prodtest)
    try:
        art = store.add_artifact(
            resolved_name or "",
            data,
            kind=kind,
            worktree_ref=wt_ref,
            prodtest_ref=pt_ref,
            note=note,
        )
    except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError, ArtifactAmbiguousError) as exc:
        _handle_artifact_error(exc)
    if json_output:
        _print_result({"artifact": art}, True)
    else:
        print(art["id"])


@artifact_app.command("list")
@_catch_harness_errors
def artifact_list(
    worktree: Optional[str] = typer.Option(None, "--worktree", help="Filter by worktree ref."),
    prodtest: Optional[str] = typer.Option(None, "--prodtest", help="Filter by prodtest ref."),
    kind: Optional[str] = typer.Option(None, "--kind", help="Filter by kind: spec|plan|prodtest|doc|other."),
    name: Optional[str] = typer.Option(None, "--name", help="Filter by case-insensitive substring or glob."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON on stdout."),
) -> None:
    """List registered artifacts."""
    try:
        rows = store.list_artifacts(
            worktree_ref=(worktree or "").strip(),
            prodtest_ref=(prodtest or "").strip(),
            kind=(kind or "").strip(),
            name_pattern=(name or "").strip(),
        )
    except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError, ArtifactAmbiguousError) as exc:
        _handle_artifact_error(exc)
    if json_output:
        _print_result({"artifacts": rows}, True)
        return
    table = Table(show_header=True, header_style="bold")
    for col in ("ID", "KIND", "FILENAME", "VER", "SIZE", "WORKTREE", "PRODTEST", "UPDATED"):
        table.add_column(col)
    for r in rows:
        table.add_row(
            r["id"],
            r["kind"],
            escape(r["filename"]),
            f"v{r['current_version']}",
            _fmt_size(int(r["size_bytes"])),
            escape(r["worktree_ref"] or "—"),
            escape(r["prodtest_ref"] or "—"),
            r["updated_at"],
        )
    Console().print(table)


@artifact_app.command("read")
@_catch_harness_errors
def artifact_read(
    id_or_name: str = typer.Argument(..., help="Artifact ID (art_<8hex>) or exact filename."),
    version: Optional[int] = typer.Option(None, "--version", help="Snapshot version number (default: latest)."),
    worktree: Optional[str] = typer.Option(None, "--worktree", help="Scope filename lookup by worktree ref."),
    prodtest: Optional[str] = typer.Option(None, "--prodtest", help="Scope filename lookup by prodtest ref."),
    output: Optional[str] = typer.Option(None, "--output", help="Write raw bytes to a file path instead of stdout."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON metadata + content on stdout."),
) -> None:
    """Read an artifact snapshot (latest by default, or --version N)."""
    wt_scope = (worktree or "").strip()
    pt_scope = (prodtest or "").strip()
    if not store.is_artifact_id(id_or_name) and not wt_scope and not pt_scope:
        wt_scope = _resolve_worktree_ref(None)
        pt_scope = _resolve_prodtest_ref(None)
    try:
        art = store.resolve_artifact(id_or_name, worktree_ref=wt_scope, prodtest_ref=pt_scope)
        art, ver, raw = store.read_artifact_content(art["id"], version=version)
        versions = store.list_artifact_versions(art["id"])
    except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError, ArtifactAmbiguousError) as exc:
        _handle_artifact_error(exc)
    if output:
        out_path = Path(output).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(raw)
        if json_output:
            _print_result({"artifact": art, "version": ver, "output": str(out_path)}, True)
        else:
            print(str(out_path))
        return
    if json_output:
        try:
            text_content: Optional[str] = raw.decode("utf-8")
            b64_content: Optional[str] = None
        except UnicodeDecodeError:
            text_content = None
            b64_content = base64.b64encode(raw).decode("ascii")
        _print_result(
            {
                "artifact": art,
                "version": ver,
                "versions": versions,
                "content": text_content,
                "content_base64": b64_content,
            },
            True,
        )
        return
    sys.stdout.buffer.write(raw)
    sys.stdout.buffer.flush()


@artifact_app.command("update")
@_catch_harness_errors
def artifact_update(
    art_id: str = typer.Argument(..., help="Artifact ID (art_<8hex>)."),
    file: str = typer.Argument(..., help="Local file path for new snapshot, or '-' for stdin."),
    name: Optional[str] = typer.Option(None, "--name", help="Optionally update stored filename."),
    kind: Optional[str] = typer.Option(None, "--kind", help="Optionally update kind."),
    worktree: Optional[str] = typer.Option(None, "--worktree", help="Optionally update worktree ref."),
    prodtest: Optional[str] = typer.Option(None, "--prodtest", help="Optionally update prodtest ref."),
    note: str = typer.Option("", "--note", help="Optional version note."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON on stdout."),
) -> None:
    """Append a new snapshot version to an existing artifact."""
    data, resolved_name = _read_input_bytes(file, name, require_name_for_stdin=False)
    try:
        art, ver = store.update_artifact(
            art_id,
            data,
            filename=resolved_name if name is not None else None,
            kind=kind,
            worktree_ref=worktree,
            prodtest_ref=prodtest,
            note=note,
        )
    except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError, ArtifactAmbiguousError) as exc:
        _handle_artifact_error(exc)
    if json_output:
        _print_result({"artifact": art, "version": ver}, True)
    else:
        print(f"{art['id']} v{ver['version']}")


@artifact_app.command("delete")
@_catch_harness_errors
def artifact_delete(
    art_id: str = typer.Argument(..., help="Artifact ID (art_<8hex>)."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompt (required non-interactively)."),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON on stdout."),
) -> None:
    """Delete an artifact and all of its snapshot versions."""
    if not yes:
        if not sys.stdin.isatty():
            _fail("refusing to delete without --yes in non-interactive mode", EXIT_USAGE)
        if not typer.confirm(f"Delete artifact {art_id} and all versions?"):
            raise typer.Exit(EXIT_USAGE)
    try:
        deleted = store.delete_artifact(art_id)
    except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError, ArtifactAmbiguousError) as exc:
        _handle_artifact_error(exc)
    if not deleted:
        _fail(f"artifact not found: {art_id}", EXIT_GENERAL)
    if json_output:
        _print_result({"deleted": art_id}, True)
    else:
        print(f"deleted {art_id}")
