"""Agent-grade rich --help / -h engine (plain-text man-page vs compact TTY)."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from typing import Mapping

import click
import typer.core

COMPACT_TIP = "Tip: pass --help-full (or pipe) for full agent/man-page reference."

ALLOWED_SAFETY_TAGS = frozenset({
    "read-only",
    "mutates-local",
    "mutates-remote",
    "destructive",
    "invokes-harness",
    "idempotent",
})

_DIRECT_HELP_FLAGS = {
    "--help-full": "full",
    "--help-compact": "compact",
    "--help-json": "json",
}

_MODIFIER_FLAGS = {
    "--full": "full",
    "--compact": "compact",
    "--concise": "compact",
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
    extra_exit_codes: str = ""
    output_shape: str = ""
    input_shape: str = ""
    env_vars: str = ""


@dataclass(frozen=True)
class GroupMeta:
    summary: str
    workflow: str = ""
    extra_exit_codes: str = ""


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
    """Register the static help catalog used by full-mode renderers."""
    _CATALOG["workflows"] = workflows
    _CATALOG["panel_order"] = panel_order
    _CATALOG["contract_gotchas"] = contract_gotchas
    _CATALOG["group_meta"] = group_meta
    _CATALOG["help_meta"] = help_meta


def _ensure_catalog() -> None:
    if not _CATALOG["help_meta"]:
        try:
            from .cli_help_catalog import init_catalog
            init_catalog()
        except ImportError:
            pass


def preprocess_help_args(args: list[str]) -> tuple[list[str], str | None]:
    """Extract help-mode flags before bare `--`, rewriting --help-full/--help-compact."""
    head = args[: args.index("--")] if "--" in args else args
    has_help_intent = any(t in ("-h", "--help") or t in _DIRECT_HELP_FLAGS for t in head)

    cleaned: list[str] = []
    mode: str | None = None
    for idx, tok in enumerate(args):
        if tok == "--":
            cleaned.extend(args[idx:])
            break
        if tok in _DIRECT_HELP_FLAGS:
            mode = _DIRECT_HELP_FLAGS[tok]
            if "--help" not in cleaned and "-h" not in cleaned:
                cleaned.append("--help")
            continue
        if has_help_intent and tok in _MODIFIER_FLAGS:
            mode = _MODIFIER_FLAGS[tok]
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
    if explicit in {"full", "compact", "json"}:
        return explicit
    environ = env if env is not None else os.environ
    for var in ("WORKAGENT_HELP", "CLI_HELP_MODE"):
        val = (environ.get(var) or "").strip().lower()
        if val in {"full", "compact", "json"}:
            return val
    tty = sys.stdout.isatty() if is_tty is None else is_tty
    return "compact" if tty else "full"


def _store_mode(ctx: click.Context, mode: str | None) -> None:
    if mode is not None:
        ctx.find_root().meta["help_mode"] = mode


_GLOBAL_OPTION_NAMES = frozenset({
    "-h",
    "--help",
    "--help-full",
    "--help-compact",
    "--help-json",
    "--version",
    "-v",
    "--verbose",
    "-q",
    "--quiet",
})


def _is_group(cmd: object) -> bool:
    return isinstance(cmd, (click.Group, typer.core.TyperGroup))


def _is_argument(p: click.Parameter) -> bool:
    return getattr(p, "param_type_name", None) == "argument" or isinstance(p, click.Argument)


def _param_label(p: click.Parameter) -> str:
    if _is_argument(p):
        return f"<{p.name}>" if p.required else f"[{p.name}]"
    opts = "/".join(list(p.opts) + list(p.secondary_opts))
    if not getattr(p, "is_flag", False):
        type_name = getattr(getattr(p, "type", None), "name", "value")
        opts = f"{opts} <{type_name}>"
    return opts


def _render_command_block(name: str, meta: HelpMeta | None, fallback_help: str) -> list[str]:
    summary = meta.summary if meta else ((fallback_help.splitlines() or [""])[0])
    if not meta:
        return [f"  {name} — {summary}"]
    tags = ", ".join(meta.safety)
    lines = [f"  {name} [{tags}] — {summary}"]
    parts: list[str] = []
    if meta.required and meta.required != "none":
        parts.append(f"req: {meta.required}")
    if meta.key_flags and meta.key_flags != "none":
        parts.append(f"flags: {meta.key_flags}")
    if meta.constraints and meta.constraints != "none":
        parts.append(f"note: {meta.constraints}")
    if parts:
        lines.append(f"    {' | '.join(parts)}")
    if meta.examples:
        lines.append(f"    ex: {' ; '.join(meta.examples)}")
    return lines


def _collect_group_leaves(group: click.Group, ctx: click.Context, prefix: str) -> list[tuple[str, click.Command]]:
    out: list[tuple[str, click.Command]] = []
    for name in group.list_commands(ctx):
        sub = group.get_command(ctx, name)
        if sub is None or sub.hidden:
            continue
        full = f"{prefix} {name}".strip()
        sctx = click.Context(sub, info_name=name, parent=ctx)
        if _is_group(sub):
            out.extend(_collect_group_leaves(sub, sctx, full))
        else:
            out.append((full, sub))
    return out


def _render_group_stub(
    full_path: str,
    sub: click.Command,
    sctx: click.Context,
    prog: str,
    gmeta: GroupMeta | None,
) -> list[str]:
    prefix = f"{full_path} "
    leaves = [
        n[len(prefix) :] if n.startswith(prefix) else n
        for n, _ in _collect_group_leaves(sub, sctx, full_path)  # type: ignore[arg-type]
    ]
    summary = gmeta.summary if gmeta else ((sub.help or "").splitlines() or [""])[0]
    lines = [f"  {full_path} (group) — {summary}  (details: {prog} {full_path} --help-full)"]
    sub_line = f"    subs: {', '.join(leaves)}"
    if gmeta and gmeta.workflow:
        sub_line += f" | flow: {gmeta.workflow}"
    lines.append(sub_line)
    return lines


def format_root_full(group: click.Group, ctx: click.Context) -> str:
    _ensure_catalog()
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    group_meta: dict[str, GroupMeta] = _CATALOG["group_meta"]  # type: ignore[assignment]
    workflows: tuple[tuple[str, str], ...] = _CATALOG["workflows"]  # type: ignore[assignment]
    panel_order: tuple[str, ...] = _CATALOG["panel_order"]  # type: ignore[assignment]
    contract: tuple[tuple[str, str], ...] = _CATALOG["contract_gotchas"]  # type: ignore[assignment]

    prog = ctx.info_name or "workagent"
    out: list[str] = [
        f"NAME: {prog} — {((group.help or '').splitlines() or [''])[0]}",
        f"USAGE: {prog} [GLOBAL OPTIONS] COMMAND [ARGS]...  (global: --version, -v, -q, -h/--help, --help-full, --help-compact, --help-json)",
    ]
    if workflows:
        out.extend(["", "WORKFLOWS"])
        for idx, (title, chain) in enumerate(workflows, 1):
            out.append(f"  {idx}. {title}: {chain}")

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
            if _is_group(sub):
                gmeta = group_meta.get(name)
                sctx = click.Context(sub, info_name=name, parent=ctx)
                out.extend(_render_group_stub(name, sub, sctx, prog, gmeta))
            else:
                out.extend(_render_command_block(name, help_meta.get(name), sub.help or ""))
        out.append("")

    if contract:
        out.append("CONTRACT & GOTCHAS")
        for k, v in contract:
            out.append(f"  {k:<12} {v}")
    return "\n".join(out).rstrip() + "\n"


def format_group_full(group: click.Group, ctx: click.Context, path: str) -> str:
    _ensure_catalog()
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    group_meta: dict[str, GroupMeta] = _CATALOG["group_meta"]  # type: ignore[assignment]
    gmeta = group_meta.get(path)
    summary = gmeta.summary if gmeta else ((group.help or "").splitlines() or [""])[0]
    prog = ctx.find_root().info_name or "workagent"
    usage = f"USAGE: {ctx.command_path} SUBCOMMAND [ARGS]..."
    if gmeta and gmeta.workflow:
        usage += f" | WORKFLOW: {gmeta.workflow}"
    out = [
        f"NAME: {ctx.command_path} — {summary}",
        usage,
        "",
        "SUBCOMMANDS",
    ]
    for name in group.list_commands(ctx):
        sub = group.get_command(ctx, name)
        if sub is None or sub.hidden:
            continue
        full = f"{path} {name}".strip()
        if _is_group(sub):
            sctx = click.Context(sub, info_name=name, parent=ctx)
            out.extend(_render_group_stub(full, sub, sctx, prog, group_meta.get(full)))
        else:
            out.extend(_render_command_block(full, help_meta.get(full), sub.help or ""))
    if gmeta and gmeta.extra_exit_codes:
        out.extend(["", f"EXIT CODES: (see root; + {gmeta.extra_exit_codes})"])
    return "\n".join(out).rstrip() + "\n"


def format_leaf_full(cmd: click.Command, ctx: click.Context, path: str) -> str:
    _ensure_catalog()
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    meta = help_meta.get(path)
    summary = meta.summary if meta else ((cmd.help or "").splitlines() or [""])[0]
    arg_str = " ".join(_param_label(p) for p in cmd.params if _is_argument(p))
    usage_line = f"USAGE: {ctx.command_path} [OPTIONS]" + (f" {arg_str}" if arg_str else "")
    out = [
        f"NAME: {ctx.command_path} — {summary}",
        usage_line,
    ]
    if meta:
        tags = ", ".join(meta.safety)
        safety_line = f"SAFETY: [{tags}]"
        if meta.constraints and meta.constraints != "none":
            safety_line += f" | CONSTRAINTS: {meta.constraints}"
        out.append(safety_line)
        if meta.input_shape:
            input_lines = meta.input_shape.splitlines()
            out.append(f"INPUT: {input_lines[0]}")
            for cont in input_lines[1:]:
                out.append(f"  {cont}")
        if meta.output_shape:
            out.append(f"OUTPUT: {meta.output_shape}")
        if meta.env_vars:
            env_line = meta.env_vars if "precedence:" in meta.env_vars else f"{meta.env_vars} (precedence: flag > env > default)"
            out.append(f"ENV: {env_line}")
    args_list = [p for p in cmd.params if _is_argument(p)]
    opts_list = [
        p
        for p in cmd.params
        if not _is_argument(p)
        and not getattr(p, "hidden", False)
        and not (set(p.opts) | set(p.secondary_opts)) & _GLOBAL_OPTION_NAMES
    ]
    if args_list:
        out.extend(["", "ARGUMENTS"])
        for p in args_list:
            req = "required" if p.required else f"optional, default={p.default}"
            out.append(f"  {_param_label(p):<20} ({req}) {getattr(p, 'help', '') or ''}")
    if opts_list:
        out.extend(["", "OPTIONS"])
        for p in opts_list:
            req = "required" if p.required else (
                f"default={p.default}" if p.default is not None and p.default is not False else "optional"
            )
            out.append(f"  {_param_label(p):<30} [{req}] {getattr(p, 'help', '') or ''}")
    if meta and meta.examples:
        out.extend(["", f"EXAMPLES: {' ; '.join(meta.examples)}"])
    if meta and meta.extra_exit_codes:
        out.append(f"EXIT CODES: (see root; + {meta.extra_exit_codes})")
    return "\n".join(out).rstrip() + "\n"


def _leaf_params_json(cmd: click.Command) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    arguments: list[dict[str, object]] = []
    options: list[dict[str, object]] = []
    for p in cmd.params:
        if getattr(p, "hidden", False):
            continue
        if _is_argument(p):
            arguments.append({
                "name": p.name,
                "label": _param_label(p),
                "required": bool(p.required),
                "default": None if p.required else p.default,
                "help": getattr(p, "help", "") or "",
            })
        else:
            if (set(p.opts) | set(p.secondary_opts)) & _GLOBAL_OPTION_NAMES:
                continue
            options.append({
                "name": p.name,
                "flags": list(p.opts) + list(p.secondary_opts),
                "label": _param_label(p),
                "required": bool(p.required),
                "default": p.default,
                "help": getattr(p, "help", "") or "",
            })
    return arguments, options


def format_root_json(group: click.Group, ctx: click.Context) -> str:
    _ensure_catalog()
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    group_meta: dict[str, GroupMeta] = _CATALOG["group_meta"]  # type: ignore[assignment]
    workflows: tuple[tuple[str, str], ...] = _CATALOG["workflows"]  # type: ignore[assignment]
    contract: tuple[tuple[str, str], ...] = _CATALOG["contract_gotchas"]  # type: ignore[assignment]
    prog = ctx.info_name or "workagent"
    commands: list[dict[str, object]] = []
    for name in group.list_commands(ctx):
        sub = group.get_command(ctx, name)
        if sub is None or sub.hidden:
            continue
        if _is_group(sub):
            gmeta = group_meta.get(name)
            sctx = click.Context(sub, info_name=name, parent=ctx)
            leaves = [n.split(" ", 1)[1] if " " in n else n for n, _ in _collect_group_leaves(sub, sctx, name)]
            commands.append({
                "name": name,
                "kind": "group",
                "summary": gmeta.summary if gmeta else ((sub.help or "").splitlines() or [""])[0],
                "workflow": gmeta.workflow if gmeta else "",
                "subcommands": leaves,
            })
        else:
            meta = help_meta.get(name)
            commands.append({
                "name": name,
                "kind": "leaf",
                "panel": meta.panel if meta else "",
                "summary": meta.summary if meta else ((sub.help or "").splitlines() or [""])[0],
                "safety": list(meta.safety) if meta else [],
                "examples": list(meta.examples) if meta else [],
            })
    payload = {
        "name": prog,
        "usage": f"{prog} [GLOBAL OPTIONS] COMMAND [ARGS]...",
        "workflows": [{"title": t, "chain": c} for t, c in workflows],
        "commands": commands,
        "contract": {k.rstrip(":"): v for k, v in contract},
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def format_group_json(group: click.Group, ctx: click.Context, path: str) -> str:
    _ensure_catalog()
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    group_meta: dict[str, GroupMeta] = _CATALOG["group_meta"]  # type: ignore[assignment]
    gmeta = group_meta.get(path)
    subcommands: list[dict[str, object]] = []
    for name in group.list_commands(ctx):
        sub = group.get_command(ctx, name)
        if sub is None or sub.hidden:
            continue
        full = f"{path} {name}".strip()
        if _is_group(sub):
            sgmeta = group_meta.get(full)
            sctx = click.Context(sub, info_name=name, parent=ctx)
            prefix = f"{full} "
            leaves = [n[len(prefix) :] if n.startswith(prefix) else n for n, _ in _collect_group_leaves(sub, sctx, full)]
            subcommands.append({
                "name": full,
                "kind": "group",
                "summary": sgmeta.summary if sgmeta else ((sub.help or "").splitlines() or [""])[0],
                "workflow": sgmeta.workflow if sgmeta else "",
                "subcommands": leaves,
            })
        else:
            meta = help_meta.get(full)
            subcommands.append({
                "name": full,
                "kind": "leaf",
                "summary": meta.summary if meta else ((sub.help or "").splitlines() or [""])[0],
                "safety": list(meta.safety) if meta else [],
                "examples": list(meta.examples) if meta else [],
            })
    payload = {
        "name": ctx.command_path,
        "kind": "group",
        "summary": gmeta.summary if gmeta else ((group.help or "").splitlines() or [""])[0],
        "usage": f"{ctx.command_path} SUBCOMMAND [ARGS]...",
        "workflow": gmeta.workflow if gmeta else "",
        "subcommands": subcommands,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def format_leaf_json(cmd: click.Command, ctx: click.Context, path: str) -> str:
    _ensure_catalog()
    help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
    meta = help_meta.get(path)
    arg_str = " ".join(_param_label(p) for p in cmd.params if _is_argument(p))
    usage_line = f"{ctx.command_path} [OPTIONS]" + (f" {arg_str}" if arg_str else "")
    arguments, options = _leaf_params_json(cmd)
    payload = {
        "name": ctx.command_path,
        "kind": "leaf",
        "summary": meta.summary if meta else ((cmd.help or "").splitlines() or [""])[0],
        "usage": usage_line,
        "safety": list(meta.safety) if meta else [],
        "constraints": meta.constraints if (meta and meta.constraints and meta.constraints != "none") else "",
        "input": meta.input_shape if meta else "",
        "output": meta.output_shape if meta else "",
        "env": meta.env_vars if meta else "",
        "arguments": arguments,
        "options": options,
        "examples": list(meta.examples) if meta else [],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


class RichHelpCommand(typer.core.TyperCommand):
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        cleaned, mode = preprocess_help_args(list(args))
        _store_mode(ctx, mode)
        return super().parse_args(ctx, cleaned)

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        mode = resolve_help_mode(ctx)
        path = ctx.command_path.split(" ", 1)[1] if " " in ctx.command_path else ""
        if mode == "json":
            formatter.write(format_leaf_json(self, ctx, path))
            return
        if mode == "full":
            formatter.write(format_leaf_full(self, ctx, path))
            return
        super().format_help(ctx, formatter)
        formatter.write(f"\n{COMPACT_TIP}\n")


class RichHelpGroup(typer.core.TyperGroup):
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        cleaned, mode = preprocess_help_args(list(args))
        _store_mode(ctx, mode)
        if not cleaned and self.no_args_is_help and not ctx.resilient_parsing:
            click.echo(ctx.get_help(), color=ctx.color)
            ctx.exit(0)
        return super().parse_args(ctx, cleaned)

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        _ensure_catalog()
        cmd = super().get_command(ctx, cmd_name)
        if cmd is not None:
            parts = ctx.command_path.split(" ")[1:]
            upgrade_command_tree(cmd, tuple(parts + [cmd_name]))
        return cmd

    def list_commands(self, ctx: click.Context) -> list[str]:
        _ensure_catalog()
        names = super().list_commands(ctx)
        help_meta: dict[str, HelpMeta] = _CATALOG["help_meta"]  # type: ignore[assignment]
        if ctx.parent is None:
            for name in names:
                sub = super().get_command(ctx, name)
                meta = help_meta.get(name)
                if sub is not None and meta and getattr(sub, "rich_help_panel", None) is None:
                    sub.rich_help_panel = meta.panel
        return names

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        mode = resolve_help_mode(ctx)
        path = ctx.command_path.split(" ", 1)[1] if " " in ctx.command_path else ""
        if mode == "json":
            if not path:
                formatter.write(format_root_json(self, ctx))
            else:
                formatter.write(format_group_json(self, ctx, path))
            return
        if mode == "full":
            if not path:
                formatter.write(format_root_full(self, ctx))
            else:
                formatter.write(format_group_full(self, ctx, path))
            return
        super().format_help(ctx, formatter)
        formatter.write(f"\n{COMPACT_TIP}\n")


def upgrade_command_tree(cmd: click.Command, path: tuple[str, ...] = ()) -> None:
    """Recursively upgrade TyperGroup/TyperCommand nodes to RichHelp* with -h/--help."""
    _ensure_catalog()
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
    if _is_group(cmd):
        for name, sub in (cmd.commands or {}).items():
            upgrade_command_tree(sub, path + (name,))
