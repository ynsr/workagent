# Agent-Grade Rich `--help` / `-h` (Phase 1: `workagent`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement a TTY-aware, man-page-rich `--help` / `-h` system in `workagent` so AI agents can operate the CLI without a separate skill while humans retain concise interactive help.

**Architecture:** Pre-scan `args` in Click's `parse_args` (before Click's eager `--help` stops option parsing) to resolve `full` vs `compact` mode without injecting extra `click.Parameter` objects. `RichHelpGroup` and `RichHelpCommand` render either plain-text man-page blocks from a central metadata catalog (`cli_help_catalog.py`) or standard Typer/Rich compact help with a one-line tip footer.

**Tech Stack:** Python >=3.10, Typer, Click, Rich, pytest.

**Spec:** [`docs/superpowers/specs/2026-12-03-agent-rich-help-design.md`](../specs/2026-12-03-agent-rich-help-design.md)

## Global Constraints

- Keep every new/rewritten source file ≤500 lines (`cli_help.py` and `cli_help_catalog.py` split cleanly; if `cli_help_catalog.py` approaches 500 lines, split leaf subcommand metadata into `cli_help_subcommands.py`).
- `full` mode emits pure plain text: zero ANSI escape sequences (`\x1b[...m`) and zero Rich box-drawing characters (`╭╰│├└`).
- Mode precedence: explicit flag (`--help-full`, `--help-compact`, `--help --compact`, `--help --concise`, `-h --compact`, `-h --concise`, `--help --full`, `-h --full`) > env var (`WORKAGENT_HELP`, fallback `CLI_HELP_MODE`) > TTY (`sys.stdout.isatty()` → `compact`; non-TTY → `full`).
- Do not inject extra `click.Parameter` entries into commands (`tests/test_webapp_data.py::test_specs_mirror_cli_flags` must pass unmodified).
- Sanitized examples only: never commit real company domains, internal Jira keys, private repo names, hostnames, or secrets.
- Hidden internal commands (`watch-and-exec`, `_run-supervised`) remain excluded from help output.

## Review Focus

- Bare `--` harness forwarding: `workagent start PROJ-123 -- --help-compact` must NOT intercept `--help-compact` after `--` (pinned in Task 1).
- Invalid env var value: `WORKAGENT_HELP=bogus` must fall back cleanly to `CLI_HELP_MODE` / TTY detection without crashing (pinned in Task 1).
- No-args invocation (`workagent` with `no_args_is_help=True`): must respect TTY/env mode (`full` when non-TTY, `compact` + tip when TTY) (pinned in Task 3).
- Nested group & leaf help (`workagent flow template -h`, `workagent message action run --help-full`): every nested level must support `-h`, `--help-full`, `--help-compact`, and `--help --compact` (pinned in Task 3).
- Drift guard: adding a new visible CLI command without a `HelpMeta` entry must fail `tests/test_cli_help.py::test_all_visible_commands_have_help_meta` (pinned in Task 3).

---

### Task 1: Core Help Engine (`src/workagent/cli_help.py`)

**Files:**
- Create: `src/workagent/cli_help.py`
- Create: `tests/test_cli_help.py`

**Interfaces:**
- Produces:
  - `HelpMeta(summary: str, panel: str, safety: tuple[str, ...], required: str = "none", key_flags: str = "none", constraints: str = "none", examples: tuple[str, ...] = ())`
  - `GroupMeta(summary: str, workflow: str = "")`
  - `preprocess_help_args(args: list[str]) -> tuple[list[str], str | None]`
  - `resolve_help_mode(ctx: click.Context, env: Mapping[str, str] | None = None, is_tty: bool | None = None) -> str`
  - `RichHelpCommand(typer.core.TyperCommand)`
  - `RichHelpGroup(typer.core.TyperGroup)`
  - `upgrade_command_tree(cmd: click.Command, path: tuple[str, ...] = ()) -> None`
  - `register_help_catalog(workflows, panel_order, contract_gotchas, group_meta, help_meta) -> None`

- [ ] **Step 1: Write the failing unit tests for argument pre-scanning, mode resolution, and plain-text rendering**

Create `tests/test_cli_help.py`:

```python
"""Tests for agent-grade rich --help / -h rendering and mode resolution."""
from __future__ import annotations

import re
from click.testing import CliRunner

from workagent.cli_help import (
    GroupMeta,
    HelpMeta,
    preprocess_help_args,
    register_help_catalog,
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


def test_preprocess_help_args_stops_at_bare_double_dash():
    args, mode = preprocess_help_args(["start", "PROJ-123", "--", "--help-compact", "--concise"])
    assert args == ["start", "PROJ-123", "--", "--help-compact", "--concise"]
    assert mode is None


def test_resolve_help_mode_precedence():
    import click

    ctx = click.Context(click.Command("workagent"))
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "compact"}, is_tty=False) == "compact"
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "bogus", "CLI_HELP_MODE": "compact"}, is_tty=False) == "compact"
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "bogus"}, is_tty=False) == "full"
    assert resolve_help_mode(ctx, env={}, is_tty=True) == "compact"
    ctx.meta["help_mode"] = "full"
    assert resolve_help_mode(ctx, env={"WORKAGENT_HELP": "compact"}, is_tty=True) == "full"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli_help.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'workagent.cli_help'`

- [ ] **Step 3: Write `src/workagent/cli_help.py`**

Implement `HelpMeta`, `GroupMeta`, `preprocess_help_args`, `resolve_help_mode`, plain-text formatters (`format_root_full`, `format_group_full`, `format_leaf_full`), `RichHelpCommand`, `RichHelpGroup`, `upgrade_command_tree`, and `register_help_catalog`:

```python
"""Agent-grade rich --help / -h engine (plain-text man-page vs compact TTY)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Mapping

import click
import typer.core

COMPACT_TIP = "Tip: pass --help-full (or pipe) for full agent/man-page reference."

_MODE_FLAGS = {
    "--help-full": ("--help", "full"),
    "--help-compact": ("--help", "compact"),
    "--full": (None, "full"),
    "--compact": (None, "compact"),
    "--concise": (None, "compact"),
}


@dataclass(frozen=True)
class HelpMeta:
    summary: str
    panel: str
    safety: tuple[str, ...]
    required: str = "none"
    key_flags: str = "none"
    constraints: str = "none"
    examples: tuple[str, ...] = ()


@dataclass(frozen=True)
class GroupMeta:
    summary: str
    workflow: str = ""


_CATALOG: dict[str, object] = {
    "workflows": (),
    "panel_order": (),
    "contract_gotchas": (),
    "group_meta": {},
    "help_meta": {},
}


def register_help_catalog(
    workflows: tuple[tuple[str, str], ...],
    panel_order: tuple[str, ...],
    contract_gotchas: tuple[tuple[str, str], ...],
    group_meta: dict[str, GroupMeta],
    help_meta: dict[str, HelpMeta],
) -> None:
    _CATALOG["workflows"] = workflows
    _CATALOG["panel_order"] = panel_order
    _CATALOG["contract_gotchas"] = contract_gotchas
    _CATALOG["group_meta"] = group_meta
    _CATALOG["help_meta"] = help_meta


def preprocess_help_args(args: list[str]) -> tuple[list[str], str | None]:
    """Extract help-mode flags before bare `--`, rewriting --help-full/--help-compact."""
    cleaned: list[str] = []
    mode: str | None = None
    for idx, tok in enumerate(args):
        if tok == "--":
            cleaned.extend(args[idx:])
            break
        if tok in _MODE_FLAGS:
            replacement, flag_mode = _MODE_FLAGS[tok]
            mode = flag_mode
            if replacement is not None and replacement not in cleaned:
                cleaned.append(replacement)
            continue
        cleaned.append(tok)
    return cleaned, mode


def resolve_help_mode(
    ctx: click.Context,
    env: Mapping[str, str] | None = None,
    is_tty: bool | None = None,
) -> str:
    """Precedence: explicit flag > WORKAGENT_HELP > CLI_HELP_MODE > TTY auto-detect."""
    root = ctx.find_root()
    explicit = root.meta.get("help_mode")
    if explicit in {"full", "compact"}:
        return explicit
    environ = env if env is not None else os.environ
    for var in ("WORKAGENT_HELP", "CLI_HELP_MODE"):
        val = (environ.get(var) or "").strip().lower()
        if val in {"full", "compact"}:
            return val
    tty = sys.stdout.isatty() if is_tty is None else is_tty
    return "compact" if tty else "full"


def _store_mode(ctx: click.Context, mode: str | None) -> None:
    if mode is not None:
        ctx.find_root().meta["help_mode"] = mode


def _param_label(p: click.Parameter) -> str:
    if isinstance(p, click.Argument):
        return f"<{p.name}>" if p.required else f"[{p.name}]"
    opts = "/".join(list(p.opts) + list(p.secondary_opts))
    if not p.is_flag:
        type_name = getattr(p.type, "name", "value")
        opts = f"{opts} <{type_name}>"
    return opts


def _render_command_block(name: str, meta: HelpMeta | None, fallback_help: str) -> list[str]:
    summary = meta.summary if meta else (fallback_help.splitlines()[0] if fallback_help else "")
    lines = [f"  {name}"]
    lines.append(f"    Summary:     {summary}")
    if meta:
        lines.append(f"    Safety:      {' '.join(f'[{s}]' for s in meta.safety)}")
        lines.append(f"    Required:    {meta.required}")
        lines.append(f"    Key flags:   {meta.key_flags}")
        lines.append(f"    Constraints: {meta.constraints}")
        if meta.examples:
            lines.append("    Examples:")
            for ex in meta.examples:
                lines.append(f"      {ex}")
    return lines


def _collect_group_leaves(group: click.Group, ctx: click.Context, prefix: str) -> list[tuple[str, click.Command]]:
    out: list[tuple[str, click.Command]] = []
    for name in group.list_commands(ctx):
        sub = group.get_command(ctx, name)
        if sub is None or sub.hidden:
            continue
        full = f"{prefix} {name}".strip()
        sctx = click.Context(sub, info_name=name, parent=ctx)
        if isinstance(sub, click.Group):
            out.extend(_collect_group_leaves(sub, sctx, full))
        else:
            out.append((full, sub))
    return out


def format_root_full(group: click.Group, ctx: click.Context) -> str:
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    group_meta: dict[str, GroupMeta] = _CATALOG["group_meta"]  # type: ignore[assignment]
    workflows: tuple[tuple[str, str], ...] = _CATALOG["workflows"]  # type: ignore[assignment]
    panel_order: tuple[str, ...] = _CATALOG["panel_order"]  # type: ignore[assignment]
    contract: tuple[tuple[str, str], ...] = _CATALOG["contract_gotchas"]  # type: ignore[assignment]

    out: list[str] = [
        "NAME",
        f"  {ctx.info_name or 'workagent'} — {(group.help or '').splitlines()[0]}",
        "",
        "USAGE",
        f"  {ctx.info_name or 'workagent'} [GLOBAL OPTIONS] COMMAND [ARGS]...",
        "  Global options: --version, -v/--verbose, -q/--quiet, -h/--help, --help-full, --help-compact",
    ]
    if workflows:
        out.extend(["", "WORKFLOWS (COMMON USER STORIES)"])
        for idx, (title, chain) in enumerate(workflows, 1):
            out.append(f"  {idx}. {title}:")
            out.append(f"     {chain}")

    by_panel: dict[str, list[tuple[str, click.Command]]] = {p: [] for p in panel_order}
    other: list[tuple[str, click.Command]] = []
    for name in group.list_commands(ctx):
        sub = group.get_command(ctx, name)
        if sub is None or sub.hidden:
            continue
        meta = help_meta.get(name)
        panel = meta.panel if meta else ""
        if panel in by_panel:
            by_panel[panel].append((name, sub))
        else:
            other.append((name, sub))

    out.extend(["", "COMMANDS"])
    for panel in [*panel_order, *(["Other"] if other else [])]:
        items = by_panel.get(panel, other if panel == "Other" else [])
        if not items:
            continue
        out.append(f"  [{panel}]")
        for name, sub in items:
            if isinstance(sub, click.Group):
                gmeta = group_meta.get(name)
                sctx = click.Context(sub, info_name=name, parent=ctx)
                leaves = [n for n, _ in _collect_group_leaves(sub, sctx, name)]
                summary = gmeta.summary if gmeta else (sub.help or "").splitlines()[0]
                out.append(f"  {name} (group)")
                out.append(f"    Summary:     {summary}")
                out.append(f"    Subcommands: {', '.join(leaves)}")
                if gmeta and gmeta.workflow:
                    out.append(f"    Workflow:    {gmeta.workflow}")
                out.append(f"    Details:     {ctx.info_name or 'workagent'} {name} --help-full")
            else:
                out.extend(_render_command_block(name, help_meta.get(name), sub.help or ""))
            out.append("")

    if contract:
        out.extend(["CONTRACT & GOTCHAS"])
        for k, v in contract:
            out.append(f"  {k:<12} {v}")
    return "\n".join(out).rstrip() + "\n"


def format_group_full(group: click.Group, ctx: click.Context, path: str) -> str:
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    group_meta: dict[str, GroupMeta] = _CATALOG["group_meta"]  # type: ignore[assignment]
    gmeta = group_meta.get(path)
    summary = gmeta.summary if gmeta else (group.help or "").splitlines()[0]
    out = [
        "NAME",
        f"  {ctx.command_path} — {summary}",
        "",
        "USAGE",
        f"  {ctx.command_path} SUBCOMMAND [ARGS]...",
    ]
    if gmeta and gmeta.workflow:
        out.extend(["", "WORKFLOW", f"  {gmeta.workflow}"])
    out.extend(["", "SUBCOMMANDS"])
    for full, sub in _collect_group_leaves(group, ctx, path):
        out.extend(_render_command_block(full, help_meta.get(full), sub.help or ""))
        out.append("")
    out.extend([
        "EXIT CODES",
        "  0=ok | 1=error | 2=usage / needs human input | 130=interrupted",
    ])
    return "\n".join(out).rstrip() + "\n"


def format_leaf_full(cmd: click.Command, ctx: click.Context, path: str) -> str:
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    meta = help_meta.get(path)
    summary = meta.summary if meta else (cmd.help or "").splitlines()[0]
    out = [
        "NAME",
        f"  {ctx.command_path} — {summary}",
        "",
        "USAGE",
        f"  {ctx.command_path} [OPTIONS]" + (
            " " + " ".join(_param_label(p) for p in cmd.params if isinstance(p, click.Argument))
            if any(isinstance(p, click.Argument) for p in cmd.params) else ""
        ),
    ]
    if meta:
        out.extend([
            "",
            f"SAFETY:      {' '.join(f'[{s}]' for s in meta.safety)}",
            f"CONSTRAINTS: {meta.constraints}",
        ])
    args_list = [p for p in cmd.params if isinstance(p, click.Argument)]
    opts_list = [p for p in cmd.params if not isinstance(p, click.Argument)]
    if args_list:
        out.extend(["", "ARGUMENTS"])
        for p in args_list:
            req = "required" if p.required else f"optional, default={p.default}"
            out.append(f"  {_param_label(p):<20} ({req}) {getattr(p, 'help', '') or ''}")
    if opts_list:
        out.extend(["", "OPTIONS"])
        for p in opts_list:
            req = "required" if p.required else (
                f"default={p.default}" if p.default not in (None, False) else "optional"
            )
            out.append(f"  {_param_label(p):<30} [{req}] {getattr(p, 'help', '') or ''}")
    if meta and meta.examples:
        out.extend(["", "EXAMPLES"])
        for ex in meta.examples:
            out.append(f"  {ex}")
    out.extend([
        "",
        "EXIT CODES",
        "  0=ok | 1=error | 2=usage / WAITING_USER_RESPONSE | 130=interrupted",
    ])
    return "\n".join(out).rstrip() + "\n"


class RichHelpCommand(typer.core.TyperCommand):
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        cleaned, mode = preprocess_help_args(list(args))
        _store_mode(ctx, mode)
        return super().parse_args(ctx, cleaned)

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        if resolve_help_mode(ctx) == "full":
            path = ctx.command_path.split(" ", 1)[1] if " " in ctx.command_path else ""
            formatter.write(format_leaf_full(self, ctx, path))
            return
        super().format_help(ctx, formatter)
        formatter.write(f"\n{COMPACT_TIP}\n")


class RichHelpGroup(typer.core.TyperGroup):
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        cleaned, mode = preprocess_help_args(list(args))
        _store_mode(ctx, mode)
        return super().parse_args(ctx, cleaned)

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        if resolve_help_mode(ctx) == "full":
            path = ctx.command_path.split(" ", 1)[1] if " " in ctx.command_path else ""
            if not path:
                formatter.write(format_root_full(self, ctx))
            else:
                formatter.write(format_group_full(self, ctx, path))
            return
        super().format_help(ctx, formatter)
        formatter.write(f"\n{COMPACT_TIP}\n")


def upgrade_command_tree(cmd: click.Command, path: tuple[str, ...] = ()) -> None:
    """Recursively upgrade all TyperGroup/TyperCommand nodes to RichHelp* with -h/--help."""
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    if isinstance(cmd, typer.core.TyperGroup) and not isinstance(cmd, RichHelpGroup):
        cmd.__class__ = RichHelpGroup
    elif isinstance(cmd, typer.core.TyperCommand) and not isinstance(cmd, RichHelpCommand):
        cmd.__class__ = RichHelpCommand
    cs = dict(cmd.context_settings or {})
    cs["help_option_names"] = ["-h", "--help"]
    cmd.context_settings = cs
    if path:
        meta = help_meta.get(" ".join(path))
        if meta and getattr(cmd, "rich_help_panel", None) is None and len(path) == 1:
            cmd.rich_help_panel = meta.panel
    if isinstance(cmd, click.Group):
        for name, sub in (cmd.commands or {}).items():
            upgrade_command_tree(sub, path + (name,))
```

- [ ] **Step 4: Run unit tests to verify they pass**

Run: `uv run pytest tests/test_cli_help.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit Task 1**

```bash
git add src/workagent/cli_help.py tests/test_cli_help.py
git commit -m "[no-issue] Add core agent-grade rich help engine (cli_help)"
```

---

### Task 2: Complete Command Catalog (`src/workagent/cli_help_catalog.py`)

**Files:**
- Create: `src/workagent/cli_help_catalog.py` (and `src/workagent/cli_help_subcommands.py` if total lines would exceed 500)
- Modify: `tests/test_cli_help.py`

**Interfaces:**
- Consumes: `HelpMeta`, `GroupMeta`, `register_help_catalog` from `workagent.cli_help`
- Produces: `WORKFLOWS`, `PANEL_ORDER`, `CONTRACT_GOTCHAS`, `GROUP_META`, `HELP_META`, `init_catalog() -> None`

- [ ] **Step 1: Write the failing catalog quality test in `tests/test_cli_help.py`**

Append to `tests/test_cli_help.py`:

```python
def test_catalog_entries_have_required_fields_and_are_sanitized():
    from workagent.cli_help_catalog import GROUP_META, HELP_META, WORKFLOWS, init_catalog

    init_catalog()
    assert len(WORKFLOWS) >= 7
    assert len(GROUP_META) >= 12
    for path, meta in HELP_META.items():
        assert meta.summary.strip(), f"{path} missing summary"
        assert meta.safety, f"{path} missing safety tags"
        assert meta.examples, f"{path} missing examples"
        for ex in meta.examples:
            assert "workagent " in ex, f"{path} example should show workagent invocation: {ex}"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli_help.py::test_catalog_entries_have_required_fields_and_are_sanitized -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'workagent.cli_help_catalog'`

- [ ] **Step 3: Write `src/workagent/cli_help_catalog.py` (and `cli_help_subcommands.py` if >450 lines)**

Populate:
- `WORKFLOWS`: the 7 canonical user-story chains from the spec (`Issue to Release`, `Automated Flow`, `Adopt Existing Worktree`, `Watch & Fix CI / Review Comments`, `Post-Release Prodtest`, `First-Time Repo & Tracker Setup`, `Chat Message Triage`).
- `PANEL_ORDER`: `("Core Lifecycle", "Inspection & Navigation", "Automation & Flows", "Configuration & Admin")`.
- `CONTRACT_GOTCHAS`: Output, Inputs, Precedence, Harness, Safety, Exit codes.
- `GROUP_META`: entries for `"message"`, `"message action"`, `"message flow"`, `"schedule"`, `"repo"`, `"tracker"`, `"link"`, `"service"`, `"action"`, `"prodtest"`, `"flow"`, `"flow template"`, `"backup"`, `"config"`, `"completions"`.
- `HELP_META`: entries for every visible top-level command (`start`, `review`, `watch`, `cleanup`, `orchestrate`, `release`, `status`, `candidates`, `cd`, `open`, `register`, `sync`, `adhoc`, `doctor`, `migrate`, `serve`) and every visible leaf subcommand under all 15 groups, each with sanitized examples (`PROJ-123`, `my-service`, `OWNER/REPO#22`, `devbox.local`), accurate `safety`, `required`, `key_flags`, and `constraints`.
- `init_catalog()` calling `register_help_catalog(...)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_cli_help.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit Task 2**

```bash
git add src/workagent/cli_help_catalog.py tests/test_cli_help.py
# include src/workagent/cli_help_subcommands.py if created
git commit -m "[no-issue] Add structured help catalog for all workagent commands"
```

---

### Task 3: Wire `RichHelpGroup` into `workagent`, Fix Missing Docstrings, and Run Full CLI Tree Tests

**Files:**
- Modify: `src/workagent/cli_core.py:19-35`
- Modify: `src/workagent/cli.py:362-386`
- Modify: `src/workagent/cli_sync.py:34-65`
- Modify: `src/workagent/cli_message.py:65-75`
- Modify: `src/workagent/cli_manage.py:426-445`
- Modify: `tests/test_cli_help.py`

**Interfaces:**
- Consumes: `RichHelpGroup`, `upgrade_command_tree` from `workagent.cli_help`, `init_catalog` from `workagent.cli_help_catalog`

- [ ] **Step 1: Write the failing CLI tree integration tests in `tests/test_cli_help.py`**

Append to `tests/test_cli_help.py`:

```python
def _walk_visible_paths():
    import click
    import typer.main
    from workagent.cli import app

    root = typer.main.get_command(app)
    paths = [[]]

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


def test_root_full_help_has_workflows_contract_and_no_hidden_cmds():
    from workagent.cli import app

    runner = CliRunner()
    res = runner.invoke(app, ["--help-full"])
    assert res.exit_code == 0
    for marker in ("WORKFLOWS (COMMON USER STORIES)", "COMMANDS", "CONTRACT & GOTCHAS", "Exit codes"):
        assert marker in res.output
    assert "watch-and-exec" not in res.output
    assert "_run-supervised" not in res.output


def test_compact_help_includes_tip_and_no_args_respects_mode():
    from workagent.cli import app

    runner = CliRunner()
    compact = runner.invoke(app, ["--help-compact"])
    assert compact.exit_code == 0
    assert "Tip: pass --help-full" in compact.output

    no_args_full = runner.invoke(app, [], env={"WORKAGENT_HELP": "full"})
    assert no_args_full.exit_code == 0
    assert "WORKFLOWS (COMMON USER STORIES)" in no_args_full.output


def test_all_visible_commands_have_help_meta():
    import click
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_cli_help.py -v`
Expected: FAIL (`--help-full` rejected by Click as unknown option, `WORKFLOWS` missing, etc.)

- [ ] **Step 3: Wire `RichHelpGroup` + `init_catalog()` + `upgrade_command_tree()` and fix the 3 docstrings**

1. In `src/workagent/cli_core.py`: set `cls=RichHelpGroup` on `app = typer.Typer(...)`.
2. In `src/workagent/cli.py`: right after all subcommand modules are imported (before `main()`), call `init_catalog()` and `upgrade_command_tree(typer.main.get_command(app))` — wait: `typer.main.get_command(app)` builds a fresh Click object each time unless cached, so hook `RichHelpGroup` onto `app` AND wrap `typer.main.get_command` or upgrade inside `RichHelpGroup.__init__` / `get_command` / `list_commands` so **every** `CliRunner().invoke(app, ...)` and `main()` automatically sees `RichHelpGroup`/`RichHelpCommand` on all sub-groups and leaf commands without needing to mutate a throwaway `get_command(app)` instance!
   Specifically, in `RichHelpGroup.get_command(self, ctx, cmd_name)`:
   ```python
   def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
       cmd = super().get_command(ctx, cmd_name)
       if cmd is not None:
           path = tuple(ctx.command_path.split(" ")[1:] + [cmd_name])
           upgrade_command_tree(cmd, path)
       return cmd
   ```
   And in `RichHelpGroup.list_commands(self, ctx)`: ensure `init_catalog()` has run and apply `rich_help_panel` on direct children before returning.
   And in `RichHelpGroup.__init__` / `main()`: ensure `init_catalog()` is called on import of `cli.py`.
3. Fix the 3 docstrings:
   - `src/workagent/cli_sync.py`: move `from . import cli as _cli` *below* the docstring of `sync_cmd`.
   - `src/workagent/cli_manage.py`: move `from . import cli as _cli` *below* the docstring of `link_list`.
   - `src/workagent/cli_message.py`: add docstring `"""List registered chat messages."""` to `message_list`.

- [ ] **Step 4: Run tests and parity gate**

Run: `uv run pytest tests/test_cli_help.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v`
Expected: PASS (all tests in `test_cli_help.py` and `test_specs_mirror_cli_flags` pass).

Run full suite: `uv run pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit Task 3**

```bash
git add src/workagent/cli_core.py src/workagent/cli.py src/workagent/cli_help.py src/workagent/cli_sync.py src/workagent/cli_message.py src/workagent/cli_manage.py tests/test_cli_help.py
git commit -m "[no-issue] Wire agent-grade rich help into workagent CLI"
```

---

### Task 4: Root `AGENTS.md`, Docs, Changelog, and Live CLI Verification

**Files:**
- Modify: `AGENTS.md`
- Modify: `README.md`
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Add `## CLI Help Contract` to root `AGENTS.md`**

Document the strict `--help` format (section order, per-command fields, closed safety tags, TTY-aware full/compact modes) and the rule that any CLI command/flag/workflow change MUST update `cli_help_catalog.py` (and `cli_help_subcommands.py` if present) and pass `tests/test_cli_help.py`. Verify `uv run pytest tests/test_ai_rules.py -v` passes (keeps root `AGENTS.md` ≤12,000 chars).

- [ ] **Step 2: Document `-h`/`--help`, `--help-full`, `--help-compact`, and `WORKAGENT_HELP` in `README.md`**

Add a concise subsection under `## Usage` in `README.md` explaining TTY-aware help (`--help-full`, `--help-compact`, `--help --compact`, `WORKAGENT_HELP=full|compact`).

- [ ] **Step 2: Append one bullet to `CHANGELOG.md` under `## Unreleased`**

Append `- Add TTY-aware agent-grade --help/-h with --help-full and --help-compact modes [no-issue]` under `## Unreleased`. Verify `git diff CHANGELOG.md` has only `+` lines and zero `-` lines.

- [ ] **Step 3: Live CLI & full test verification**

Run:
- `uv run pytest -q`
- `uv run workagent --help-full | head -n 45`
- `uv run workagent --help-compact`
- `uv run workagent start --help-full`
- `uv run workagent flow --help-full`

- [ ] **Step 4: Commit Task 4**

```bash
git add README.md CHANGELOG.md
git commit -m "[no-issue] Document rich/compact help modes in README and CHANGELOG"
```
