"""Tests for agent-grade rich --help / -h rendering and mode resolution."""
from __future__ import annotations

import re

import click
from click.testing import CliRunner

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
