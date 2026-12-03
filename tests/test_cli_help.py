"""Tests for agent-grade rich --help / -h rendering and mode resolution."""
from __future__ import annotations

import re

import click
from typer.testing import CliRunner

from workagent.cli_help import (
    ALLOWED_SAFETY_TAGS,
    preprocess_help_args,
    resolve_help_mode,
)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
BOX_RE = re.compile(r"[╭╰│├└]")


def test_preprocess_help_args_variants():
    assert preprocess_help_args(["--help-full"]) == (["--help"], "full")
    assert preprocess_help_args(["--help-compact"]) == (["--help"], "compact")
    assert preprocess_help_args(["--help", "--compact"]) == (["--help"], "compact")
    assert preprocess_help_args(["-h", "--concise"]) == (["-h"], "compact")
    assert preprocess_help_args(["--help", "--full"]) == (["--help"], "full")
    assert preprocess_help_args(["start", "PROJ-123"]) == (["start", "PROJ-123"], None)
    # Without -h/--help, --compact/--full are left untouched for the subcommand.
    assert preprocess_help_args(["status", "--compact"]) == (["status", "--compact"], None)


def test_preprocess_help_args_stops_at_bare_double_dash():
    args, mode = preprocess_help_args(["start", "PROJ-123", "--", "--help-compact", "--concise"])
    assert args == ["start", "PROJ-123", "--", "--help-compact", "--concise"]
    assert mode is None


def test_resolve_help_mode_precedence():
    ctx = click.Context(click.Command("workagent"))
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "compact"}, is_tty=False) == "compact"
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "bogus", "CLI_HELP_MODE": "compact"}, is_tty=False) == "compact"
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "bogus"}, is_tty=False) == "full"
    assert resolve_help_mode(ctx, env={}, is_tty=True) == "compact"
    ctx.meta["help_mode"] = "full"
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "compact"}, is_tty=True) == "full"


def test_allowed_safety_tags_closed_vocabulary():
    assert ALLOWED_SAFETY_TAGS == frozenset({
        "read-only",
        "mutates-local",
        "mutates-remote",
        "destructive",
        "invokes-harness",
    })


def test_leaf_help_displays_default_zero():
    from workagent.cli_help import format_leaf_full

    cmd = click.Command("demo", params=[click.Option(["--limit"], default=0, type=int, help="Max rows.")])
    ctx = click.Context(cmd, info_name="demo")
    out = format_leaf_full(cmd, ctx, "demo")
    assert "[default=0]" in out


def test_catalog_entries_have_required_fields_and_are_sanitized():
    from workagent.cli_help_catalog import GROUP_META, HELP_META, WORKFLOWS, init_catalog

    init_catalog()
    assert len(WORKFLOWS) >= 7
    assert len(GROUP_META) >= 12
    for path, meta in HELP_META.items():
        assert meta.summary.strip(), f"{path} missing summary"
        assert meta.safety, f"{path} missing safety tags"
        invalid = set(meta.safety) - ALLOWED_SAFETY_TAGS
        assert not invalid, f"{path} invalid safety tags: {invalid}"
        assert meta.examples, f"{path} missing examples"
        for ex in meta.examples:
            assert "workagent " in ex, f"{path} example should show workagent invocation: {ex}"


def _walk_visible_paths():
    import typer.main
    from workagent.cli import app

    root = typer.main.get_command(app)
    paths: list[list[str]] = [[]]

    def _walk(cmd, prefix):
        if not isinstance(cmd, click.Group):
            return
        for name, sub in (cmd.commands or {}).items():
            if sub.hidden:
                continue
            p = [*prefix, name]
            paths.append(p)
            _walk(sub, p)

    _walk(root, [])
    return paths


def test_every_visible_command_supports_all_help_variants():
    from workagent.cli import app

    runner = CliRunner()
    for path in _walk_visible_paths():
        for suffix in (["-h"], ["--help"], ["--help-full"], ["--help-compact"], ["--help", "--compact"], ["-h", "--full"]):
            res = runner.invoke(app, [*path, *suffix])
            assert res.exit_code == 0, f"{path} {suffix} exited {res.exit_code}: {res.output}"
            if suffix in (["--help-full"], ["-h", "--full"]):
                assert not ANSI_RE.search(res.output), f"ANSI in full help for {path}"
                assert not BOX_RE.search(res.output), f"Box chars in full help for {path}"


def test_strict_format_root_group_and_leaf():
    from workagent.cli import app

    runner = CliRunner()

    root_res = runner.invoke(app, ["--help-full"])
    assert root_res.exit_code == 0
    root_markers = ["NAME", "USAGE", "WORKFLOWS (COMMON USER STORIES)", "COMMANDS", "CONTRACT & GOTCHAS", "Exit codes:"]
    positions = [root_res.output.index(m) for m in root_markers]
    assert positions == sorted(positions), "Root sections out of order"
    for field in ("Summary:", "Safety:", "Required:", "Key flags:", "Constraints:", "Examples:"):
        assert field in root_res.output
    assert "watch-and-exec" not in root_res.output
    assert "_run-supervised" not in root_res.output

    group_res = runner.invoke(app, ["flow", "template", "-h", "--full"])
    assert group_res.exit_code == 0
    group_markers = ["NAME", "USAGE", "SUBCOMMANDS", "EXIT CODES"]
    gpos = [group_res.output.index(m) for m in group_markers]
    assert gpos == sorted(gpos), "Group sections out of order"

    leaf_res = runner.invoke(app, ["start", "--help-full"])
    assert leaf_res.exit_code == 0
    leaf_markers = ["NAME\n", "\nUSAGE\n", "\nSAFETY:", "\nCONSTRAINTS:", "\nARGUMENTS\n", "\nOPTIONS\n", "\nEXAMPLES\n", "\nEXIT CODES\n"]
    lpos = [leaf_res.output.index(m) for m in leaf_markers]
    assert lpos == sorted(lpos), "Leaf sections out of order"


def test_compact_help_includes_tip_and_no_args_respects_mode():
    from workagent.cli import app

    runner = CliRunner()
    compact = runner.invoke(app, ["--help-compact"])
    assert compact.exit_code == 0
    assert "Tip: pass --help-full" in compact.output

    no_args_full = runner.invoke(app, [], env={"WORKAGENT_HELP": "full"})
    assert no_args_full.exit_code in (0, 2)
    assert "WORKFLOWS (COMMON USER STORIES)" in no_args_full.output

    no_args_compact = runner.invoke(app, [], env={"WORKAGENT_HELP": "compact"})
    assert no_args_compact.exit_code in (0, 2)
    assert "Tip: pass --help-full" in no_args_compact.output


def test_all_visible_commands_have_help_meta():
    import typer.main
    from workagent.cli import app
    from workagent.cli_help_catalog import HELP_META

    root = typer.main.get_command(app)
    missing = []

    def _walk(cmd, prefix):
        if not isinstance(cmd, click.Group):
            return
        for name, sub in (cmd.commands or {}).items():
            if sub.hidden:
                continue
            p = [*prefix, name]
            if isinstance(sub, click.Group):
                _walk(sub, p)
            else:
                key = " ".join(p)
                if key not in HELP_META:
                    missing.append(key)

    _walk(root, [])
    assert not missing, f"Commands missing HelpMeta: {missing}"
