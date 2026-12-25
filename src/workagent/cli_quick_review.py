"""CLI command: `workagent quick-review` — fast single-turn read-only review."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from . import quick_review as _qr
from .cli_core import EXIT_GENERAL, EXIT_USAGE, _catch_harness_errors, _fail, app


def _expand_file_args(raw_values: list[str] | None) -> list[Path]:
    paths: list[Path] = []
    for raw in raw_values or []:
        text = (raw or "").strip()
        if not text:
            continue
        p = Path(text)
        if "," in text and not p.exists():
            for part in text.split(","):
                item = part.strip()
                if item:
                    paths.append(Path(item))
        else:
            paths.append(p)
    return paths


def _print_human(result: dict) -> None:
    if result.get("dry_run"):
        print("dry_run: true")
        print(f"review_type: {result['review_type']}")
        print(f"harness: {result['harness']}")
        if result.get("model"):
            print(f"model: {result['model']}")
        if result.get("gmd_mode"):
            print(f"mode: {result['gmd_mode']}")
        print(f"bundle_bytes: {result['bundle_bytes']} (max {result['max_bytes']}, truncated={result['truncated']})")
        print(f"targets: {', '.join(result['targets'])}")
        print(f"command: {result['command_str']}")
        return

    print(
        f"verdict: {result['verdict']} "
        f"(type={result['review_type']}, harness={result['harness']}, "
        f"elapsed={result['elapsed_ms']}ms, bytes={result['bundle_bytes']})"
    )
    if result.get("summary"):
        print(f"summary: {result['summary']}")
    for section in ("contradictions", "blockers", "suggestions"):
        items = result.get(section) or []
        if not items:
            continue
        print(f"\n{section} ({len(items)}):")
        for item in items:
            if isinstance(item, dict):
                print(f"  - {json.dumps(item, ensure_ascii=False)}")
            else:
                print(f"  - {item}")


@app.command("quick-review")
@_catch_harness_errors
def quick_review_cmd(
    extra_files: Optional[list[str]] = typer.Argument(None, help="Additional target file paths."),
    review_type: Optional[str] = typer.Option(None, "--type", "-t", help="Review type: spec-plan or task (auto-inferred if omitted)."),
    files: Optional[list[str]] = typer.Option(None, "--files", "-f", help="Target file(s) to review (repeatable or comma-separated)."),
    diff: Optional[str] = typer.Option(None, "--diff", help="Git diff range for task review (e.g. HEAD~1..HEAD or staged)."),
    spec: Optional[list[str]] = typer.Option(None, "--spec", help="Optional spec/plan file(s) for task review (repeatable)."),
    task_section: Optional[str] = typer.Option(None, "--task-section", help="Optional Markdown heading to extract from --spec."),
    workdir: Optional[str] = typer.Option(None, "--workdir", help="Working directory for git diff (default: cwd)."),
    harness: Optional[str] = typer.Option(None, "--harness", help="Harness override (agy, omp, gmd)."),
    model: Optional[str] = typer.Option(None, "--model", help="Model override."),
    effort: Optional[str] = typer.Option(None, "--effort", help="Effort/thinking level override."),
    gmd_mode: Optional[str] = typer.Option(None, "--mode", help="gmd ask --mode override (default: chat; 'fast' aliases 'chat')."),
    timeout_s: Optional[int] = typer.Option(None, "--timeout", help="Timeout in seconds (default: 120)."),
    max_bytes: Optional[int] = typer.Option(None, "--max-bytes", help="Max bundled prompt bytes (default: 100000)."),
    fail_on_changes: bool = typer.Option(False, "--fail-on-changes", help="Exit 1 when verdict is changes_requested."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print resolved harness/command and bundle size without invoking."),
    json_output: bool = typer.Option(False, "--json", help="Output structured JSON to stdout."),
) -> None:
    """Fast, stateless, read-only single-turn review of spec+plan or task diff."""
    target_files = _expand_file_args(files) + _expand_file_args(extra_files)
    spec_files = _expand_file_args(spec)

    eff_type = (review_type or "").strip().lower()
    if not eff_type:
        eff_type = "task" if diff else "spec-plan"
    if eff_type not in _qr.VALID_REVIEW_TYPES:
        _fail(
            f"invalid --type {eff_type!r} (expected: {', '.join(_qr.VALID_REVIEW_TYPES)})",
            EXIT_USAGE,
        )

    if timeout_s is not None and timeout_s <= 0:
        _fail("--timeout must be a positive integer", EXIT_USAGE)
    if max_bytes is not None and max_bytes <= 0:
        _fail("--max-bytes must be a positive integer", EXIT_USAGE)

    if eff_type == "spec-plan" and not target_files:
        _fail("spec-plan review requires at least one file via --files or positional arguments", EXIT_USAGE)
    if eff_type == "task" and not diff and not target_files:
        _fail("task review requires --diff or at least one file via --files", EXIT_USAGE)

    result = _qr.run_quick_review(
        eff_type,
        files=target_files,
        diff_spec=diff,
        spec_files=spec_files,
        task_section=(task_section or "").strip(),
        workdir=workdir,
        harness=harness,
        model=model,
        effort=effort,
        gmd_mode=gmd_mode,
        timeout_s=timeout_s,
        max_bytes=max_bytes,
        dry_run=dry_run,
    )

    if json_output:
        print(json.dumps(result, indent=2))
    else:
        _print_human(result)

    if fail_on_changes and not dry_run and result.get("verdict") == "changes_requested":
        raise typer.Exit(EXIT_GENERAL)
