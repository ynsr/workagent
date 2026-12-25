"""Tests for agent-grade rich --help / -h rendering and mode resolution."""
from __future__ import annotations

import json
import re

import click
import typer.core
import typer.main
from typer.testing import CliRunner

from workagent.cli_help import (
    ALLOWED_SAFETY_TAGS,
    preprocess_help_args,
    resolve_help_mode,
)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
BOX_RE = re.compile(r"[╭╰│├└]")


def test_preprocess_help_args_variants():
    assert preprocess_help_args(["--help-compact"]) == (["--help"], "compact")
    assert preprocess_help_args(["-hc"]) == (["--help"], "compact")
    assert preprocess_help_args(["--help-json"]) == (["--help"], "json")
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
    assert resolve_help_mode(ctx, env={}, is_tty=True) == "full"
    ctx.meta["help_mode"] = "compact"
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "full"}, is_tty=False) == "compact"


def test_allowed_safety_tags_closed_vocabulary():
    assert ALLOWED_SAFETY_TAGS == frozenset({
        "read-only",
        "mutates-local",
        "mutates-remote",
        "destructive",
        "invokes-harness",
        "idempotent",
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
        assert not ("read-only" in meta.safety and "idempotent" in meta.safety), (
            f"{path} cannot be both read-only and idempotent"
        )
        assert meta.examples, f"{path} missing examples"
        for ex in meta.examples:
            assert "workagent " in ex, f"{path} example should show workagent invocation: {ex}"


def _is_group(cmd: object) -> bool:
    return isinstance(cmd, (click.Group, typer.core.TyperGroup))


def _walk_visible_paths():
    from workagent.cli import app

    root = typer.main.get_command(app)
    paths: list[tuple[list[str], bool]] = [([], True)]

    def _walk(cmd, prefix):
        if not _is_group(cmd):
            return
        for name, sub in (cmd.commands or {}).items():
            if sub.hidden:
                continue
            p = [*prefix, name]
            is_grp = _is_group(sub)
            paths.append((p, is_grp))
            if is_grp:
                _walk(sub, p)

    _walk(root, [])
    return paths


def test_every_visible_command_supports_all_help_variants():
    from workagent.cli import app

    runner = CliRunner()
    paths = _walk_visible_paths()
    assert len(paths) > 40, f"Expected full recursive tree, got {len(paths)}"
    for path, _ in paths:
        for suffix in (["-h"], ["--help"], ["--help-compact"], ["-hc"], ["--help", "--compact"], ["-h", "--full"]):
            res = runner.invoke(app, [*path, *suffix])
            assert res.exit_code == 0, f"{path} {suffix} exited {res.exit_code}: {res.output}"
            if suffix in (["-h"], ["--help"], ["-h", "--full"]):
                assert not ANSI_RE.search(res.output), f"ANSI in full help for {path}"
                assert not BOX_RE.search(res.output), f"Box chars in full help for {path}"


def test_strict_format_root_group_and_leaf():
    from workagent.cli import app

    runner = CliRunner()

    root_res = runner.invoke(app, ["--help"])
    assert root_res.exit_code == 0
    assert len(root_res.output.splitlines()) <= 120
    root_markers = ["NAME:", "USAGE:", "WORKFLOWS", "COMMANDS", "CONTRACT & GOTCHAS", "Exit codes:"]
    positions = [root_res.output.index(m) for m in root_markers]
    assert positions == sorted(positions), "Root sections out of order"
    for field in ("req:", "flags:", "note:", "ex:", "(group) —", "subs:"):
        assert field in root_res.output
    assert "watch-and-exec" not in root_res.output
    assert "_run-supervised" not in root_res.output
    assert "_terminal-wrap" not in root_res.output

    flow_res = runner.invoke(app, ["flow", "--help"])
    assert flow_res.exit_code == 0
    assert "flow template (group) —" in flow_res.output
    assert "subs:" in flow_res.output
    assert "  flow template add [" not in flow_res.output
    assert "EXIT CODES:" not in flow_res.output

    group_res = runner.invoke(app, ["flow", "template", "-h"])
    assert group_res.exit_code == 0
    group_markers = ["NAME:", "USAGE:", "SUBCOMMANDS"]
    gpos = [group_res.output.index(m) for m in group_markers]
    assert gpos == sorted(gpos), "Group sections out of order"
    assert "EXIT CODES:" not in group_res.output

    leaf_res = runner.invoke(app, ["start", "--help"])
    assert leaf_res.exit_code == 0
    leaf_markers = ["NAME:", "\nUSAGE:", "\nSAFETY:", "CONSTRAINTS:", "\nARGUMENTS\n", "\nOPTIONS\n", "\nEXAMPLES:"]
    lpos = [leaf_res.output.index(m) for m in leaf_markers]
    assert lpos == sorted(lpos), "Leaf sections out of order"
    assert "EXIT CODES:" not in leaf_res.output


def test_leaf_help_dedups_constraints_global_options_and_exit_codes(monkeypatch):
    from workagent.cli_help import HelpMeta, format_leaf_full

    cmd = click.Command(
        "demo",
        params=[
            click.Option(["-h", "--help"], is_flag=True, help="Show help."),
            click.Option(["--version"], is_flag=True, help="Show version."),
            click.Option(["-v", "--verbose"], is_flag=True, help="Verbose."),
            click.Option(["-q", "--quiet"], is_flag=True, help="Quiet."),
            click.Option(["--limit"], default=10, type=int, help="Max rows."),
        ],
    )
    ctx = click.Context(cmd, info_name="demo")
    monkeypatch.setitem(
        __import__("workagent.cli_help", fromlist=["_CATALOG"])._CATALOG["help_meta"],
        "demo",
        HelpMeta(summary="Demo cmd.", panel="Core", safety=("read-only",), constraints="none"),
    )
    out = format_leaf_full(cmd, ctx, "demo")
    assert "CONSTRAINTS:" not in out
    assert "EXIT CODES:" not in out
    assert "--limit" in out
    for gflag in ("--help", "--version", "--verbose", "--quiet"):
        assert gflag not in out

    monkeypatch.setitem(
        __import__("workagent.cli_help", fromlist=["_CATALOG"])._CATALOG["help_meta"],
        "demo",
        HelpMeta(summary="Demo cmd.", panel="Core", safety=("read-only",), extra_exit_codes="3=custom"),
    )
    out_extra = format_leaf_full(cmd, ctx, "demo")
    assert "EXIT CODES: (see root; + 3=custom)" in out_extra


def test_recursive_tree_help_strict_and_deduped():
    from workagent.cli import app
    from workagent.cli_help_catalog import GROUP_META, HELP_META, init_catalog

    init_catalog()
    runner = CliRunner()
    paths = _walk_visible_paths()
    seen_keys = {" ".join(p) for p, _ in paths if p}
    for expected in (
        "flow",
        "flow template",
        "flow template add",
        "message",
        "message action",
        "message action run",
        "message flow",
        "message flow run",
        "repo",
        "action",
        "tracker",
        "link",
        "schedule",
        "service",
        "prodtest",
        "backup",
        "config",
        "completions",
    ):
        assert expected in seen_keys, f"Missing expected node {expected}"

    forbidden_opt_re = re.compile(
        r"^\s+(?:-h\b|--help\b|-hc\b|--help-compact\b|--help-json\b|--version\b|-v\b|--verbose\b|-q\b|--quiet\b)",
        re.MULTILINE,
    )
    root_res = runner.invoke(app, ["--help"])
    assert root_res.exit_code == 0
    assert len(root_res.output.splitlines()) <= 120
    assert len(root_res.output) <= 12000

    readonly_data_leaves = {
        "status",
        "candidates",
        "cd",
        "doctor",
        "repo list",
        "flow list",
        "flow show",
        "flow schema",
        "flow template list",
        "flow template show",
        "action list",
        "action show",
        "tracker list",
        "link list",
        "message list",
        "message show",
        "schedule list",
        "prodtest list",
        "prodtest status",
        "service status",
        "service logs",
        "config show",
        "completions show",
    }

    for path, is_grp in paths:
        if not path:
            continue
        key = " ".join(path)
        res = runner.invoke(app, [*path, "--help"])
        assert res.exit_code == 0, f"{key} failed: {res.output}"
        assert not ANSI_RE.search(res.output), f"ANSI in {key}"
        assert not BOX_RE.search(res.output), f"Box chars in {key}"
        assert res.output.startswith(f"NAME: workagent {key} — "), f"Bad NAME in {key}: {res.output[:100]}"
        assert f"\nUSAGE: workagent {key} " in res.output, f"Bad USAGE in {key}"
        assert "EXIT CODES:" not in res.output, f"Duplicated EXIT CODES in {key}"
        if is_grp:
            assert len(res.output.splitlines()) <= 80, f"Group {key} exceeds 80 lines"
            assert len(res.output) <= 6500, f"Group {key} exceeds 6500 chars"
            assert key in GROUP_META, f"Missing GroupMeta for {key}"
            assert "\nSUBCOMMANDS\n" in res.output, f"Missing SUBCOMMANDS in {key}"
        else:
            assert len(res.output.splitlines()) <= 55, f"Leaf {key} exceeds 55 lines"
            assert len(res.output) <= 4500, f"Leaf {key} exceeds 4500 chars"
            assert key in HELP_META, f"Missing HelpMeta for {key}"
            assert "\nSAFETY: [" in res.output, f"Missing SAFETY in {key}"
            if key in readonly_data_leaves:
                assert "\nOUTPUT: " in res.output, f"Missing OUTPUT: on read-only data leaf {key}"
            if key in {"start", "status", "config show"}:
                assert "\nENV: " in res.output and "(precedence: flag > env > default)" in res.output
            if "\nOPTIONS\n" in res.output:
                opts_section = res.output.split("\nOPTIONS\n", 1)[1]
                assert not forbidden_opt_re.search(opts_section), f"Global option leaked into OPTIONS for {key}:\n{opts_section}"


def test_help_json_across_root_groups_and_leaves():
    from workagent.cli import app

    runner = CliRunner()
    for path, is_grp in _walk_visible_paths():
        res = runner.invoke(app, [*path, "--help-json"])
        assert res.exit_code == 0, f"{path} --help-json exited {res.exit_code}: {res.output}"
        assert not ANSI_RE.search(res.output), f"ANSI in --help-json for {path}"
        data = json.loads(res.output)
        if not path:
            assert {"name", "usage", "workflows", "commands", "contract"} <= set(data.keys())
        elif is_grp:
            assert data["kind"] == "group"
            assert {"name", "kind", "summary", "usage", "workflow", "subcommands"} <= set(data.keys())
        else:
            assert data["kind"] == "leaf"
            assert {
                "name",
                "kind",
                "summary",
                "usage",
                "safety",
                "constraints",
                "output",
                "env",
                "arguments",
                "options",
                "examples",
            } <= set(data.keys())


def test_compact_help_includes_tip_and_no_args_respects_mode():
    from workagent.cli import app

    runner = CliRunner()
    for flag in ("--help-compact", "-hc"):
        compact = runner.invoke(app, [flag])
        assert compact.exit_code == 0
        assert "Tip: pass --help" in compact.output

    no_args_full = runner.invoke(app, [], env={"WORKAGENT_HELP": "full"})
    assert no_args_full.exit_code in (0, 2)
    assert "WORKFLOWS" in no_args_full.output

    no_args_compact = runner.invoke(app, [], env={"WORKAGENT_HELP": "compact"})
    assert no_args_compact.exit_code in (0, 2)
    assert "Tip: pass --help" in no_args_compact.output


def test_all_visible_commands_have_help_meta():
    from workagent.cli import app
    from workagent.cli_help_catalog import GROUP_META, HELP_META

    missing_leaves = []
    missing_groups = []
    for path, is_grp in _walk_visible_paths():
        if not path:
            continue
        key = " ".join(path)
        if is_grp:
            if key not in GROUP_META:
                missing_groups.append(key)
        elif key not in HELP_META:
            missing_leaves.append(key)

    assert not missing_groups, f"Groups missing GroupMeta: {missing_groups}"
    assert not missing_leaves, f"Commands missing HelpMeta: {missing_leaves}"


def test_one_block_per_command_no_merged_or_omitted():
    from workagent.cli import app

    runner = CliRunner()
    root = typer.main.get_command(app)
    merged_re = re.compile(r"^  (?:\S+ )*[\w-]+ / [\w-]+", re.MULTILINE)

    def _collect_leaves(grp: click.Command, pfx: list[str], fallback_name: str) -> list[str]:
        gctx = click.Context(grp, info_name=pfx[-1] if pfx else fallback_name)
        leaves: list[str] = []
        for cname in grp.list_commands(gctx):  # type: ignore[attr-defined]
            csub = grp.get_command(gctx, cname)  # type: ignore[attr-defined]
            if csub is None or getattr(csub, "hidden", False):
                continue
            if _is_group(csub):
                leaves.extend(_collect_leaves(csub, [*pfx, cname], cname))
            else:
                leaves.append(" ".join([*pfx, cname]))
        return leaves

    def _check_group(cmd: click.Command, path: list[str]) -> None:
        ctx = click.Context(cmd, info_name=path[-1] if path else "workagent")
        children = [
            name
            for name in cmd.list_commands(ctx)  # type: ignore[attr-defined]
            if (sub := cmd.get_command(ctx, name)) is not None and not getattr(sub, "hidden", False)  # type: ignore[attr-defined]
        ]
        res = runner.invoke(app, [*path, "--help"])
        assert res.exit_code == 0, f"{path} failed: {res.output}"
        if not path:
            section = res.output.split("\nCOMMANDS\n", 1)[1].split("\nCONTRACT & GOTCHAS\n", 1)[0]
        else:
            section = res.output.split("\nSUBCOMMANDS\n", 1)[1]

        merged = merged_re.findall(section)
        assert not merged, f"Merged command entries in {path or ['<root>']}: {merged}"

        for name in children:
            sub = cmd.get_command(ctx, name)  # type: ignore[attr-defined]
            assert sub is not None
            entry_re = re.compile(rf"^  (?:\S+ )*{re.escape(name)} [\[(—]", re.MULTILINE)
            assert entry_re.search(section), f"Missing own block for '{name}' in {path or ['<root>']}"
            if _is_group(sub):
                full = " ".join([*path, name])
                stub_m = re.search(rf"^  {re.escape(full)} \(group\) — .*\n    subs: ([^\n|]+)", section, re.MULTILINE)
                assert stub_m, f"Missing group stub for '{full}' in {path or ['<root>']}"
                listed_subs = [s.strip() for s in stub_m.group(1).split(",")]
                assert listed_subs == _collect_leaves(sub, [], name), f"subs mismatch for {full}"
                _check_group(sub, [*path, name])

    _check_group(root, [])


def test_flow_schema_and_input_help_and_valid_examples():
    import shlex
    from workagent.cli import app
    from workagent.cli_help_catalog import HELP_META
    from workagent.store_flows import STEP_KINDS, validate_template

    runner = CliRunner()
    for cmd_path in (["flow", "run"], ["flow", "template", "add"], ["flow", "template", "update"]):
        res = runner.invoke(app, [*cmd_path, "--help"])
        assert res.exit_code == 0, res.output
        assert "\nINPUT: " in res.output, f"Missing INPUT: in {' '.join(cmd_path)}"
        assert len(res.output.splitlines()) <= 55
        assert len(res.output) <= 4500

    schema_res = runner.invoke(app, ["flow", "schema", "--json"])
    assert schema_res.exit_code == 0, schema_res.output
    schema = json.loads(schema_res.output)
    assert set(schema["kinds"]) == set(STEP_KINDS)
    assert set(schema["config_by_kind"].keys()) == set(STEP_KINDS)
    assert {"template", "repo", "related_repo", "action_label", "harness", "model", "effort"} <= set(schema["field_discovery"].keys())
    validated = validate_template(schema["example"])
    assert len(validated) == len(schema["example"])

    for key in ("flow run", "flow template add"):
        for ex in HELP_META[key].examples:
            tokens = shlex.split(ex)
            if "--steps" in tokens:
                idx = tokens.index("--steps")
                steps_raw = tokens[idx + 1]
                parsed = json.loads(steps_raw)
                assert validate_template(parsed), f"Invalid --steps example in {key}: {ex}"
