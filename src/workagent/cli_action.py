"""`action` command: custom-action CRUD + per-worktree harness execution.

Registered on the shared `cli_core.app`; cli.py imports this module
for its side effect.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

import typer

from . import store, worktrees
from .cli_core import (
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _init_completions,
    _print_result,
    _print_rows,
    app,
    eprint,
)
from .cli_harness import _guard_harness, _run_harness, append_extra_prompt
from .errors import HarnessError

_COMP = _init_completions()
_complete_refs = _COMP["refs"]

action_app = typer.Typer(help="Manage and run custom actions.", no_args_is_help=True)
app.add_typer(action_app, name="action")


def _db():
    from . import store_sqlite as _sq
    return _sq.db_path()


def extract_append_prompt(stdout: str) -> str:
    """Extract pre-exec append_prompt from stdout (last JSON line wins).

    Scans stdout lines from last to first; the first line that parses as
    a JSON dict with a string ``append_prompt`` value wins. Returns the
    stripped string, or "" when no such line exists. Pure function, no I/O.
    """
    if not isinstance(stdout, str) or not stdout:
        return ""
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            val = obj.get("append_prompt")
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def build_action_prompt(action: dict, entry: dict, key: str,
                        links: dict) -> str:
    """Action prompt + worktree-paths block (target first, then children)."""
    base = (action.get("prompt") or "").strip()
    paths = [str(entry.get("worktree", ""))]
    children = sorted(
        str(v.get("worktree", ""))
        for k, v in links.items()
        if isinstance(v, dict) and k != key
        and (v.get("parent_key_ref", "") or "") == key
        and v.get("worktree"))
    for c in children:
        if c not in paths:
            paths.append(c)
    paths = [p for p in paths if p]
    block = "Related worktrees:\n" + "\n".join(f"- {p}" for p in paths)
    return f"{base}\n\n{block}" if base else block


def _resolve_mode(action: dict, launch: bool, terminal: bool,
                  acp: bool = False, run_mode: str | None = None) -> str:
    """CLI flags win, then default_options.run_mode, then preview."""
    if sum(bool(x) for x in (launch, terminal, acp)) > 1:
        _fail("--launch, --terminal, and --acp are mutually exclusive", EXIT_USAGE)
    explicit = (run_mode or "").strip().lower() if isinstance(run_mode, str) else ""
    if explicit:
        if explicit not in ("preview", "headless", "acp", "terminal"):
            _fail(f"unknown run_mode {run_mode!r}", EXIT_USAGE)
        return explicit
    if acp:
        return "acp"
    if launch:
        return "headless"
    if terminal:
        return "terminal"
    mode = ((action.get("default_options") or {}).get("run_mode") or "preview")
    if mode not in ("preview", "headless", "acp", "terminal"):
        _fail(f"unknown run_mode {mode!r} in default_options", EXIT_USAGE)
    return mode


@action_app.command("add")
@_catch_harness_errors
def action_add(
    name: str = typer.Option(..., "--name", help="Display name."),
    label: Optional[str] = typer.Option(None, "--label", help="Unique key (default: normalized name)."),
    icon: Optional[str] = typer.Option(None, "--icon", help="MynaUI registry icon name (default: Zap)."),
    prompt: Optional[str] = typer.Option(None, "--prompt", help="Agent prompt."),
    pre_execution: Optional[str] = typer.Option(None, "--pre-execution", help="Pre-harness shell script (cwd: worktree)."),
    post_execution: Optional[str] = typer.Option(None, "--post-execution", help="Post-harness shell script (cwd: worktree)."),
    default_options: Optional[str] = typer.Option(None, "--default-options", help='JSON execution config ({"run_mode": ...}).'),
    protected: bool = typer.Option(False, "--protected/--no-protected", help="Management-table protected flag (UI hides edit/delete)."),
    sort_order: int = typer.Option(0, "--sort-order", help="Management-table ordering weight."),
    dedicated_top_bar: bool = typer.Option(False, "--dedicated-top-bar/--no-dedicated-top-bar", help="Show a dedicated top-bar button."),
    dedicated_overlay: bool = typer.Option(False, "--dedicated-overlay/--no-dedicated-overlay", help="Show a dedicated worktree-row overlay button."),
    category: str = typer.Option("worktree", "--category", help="Scope: worktree (Dashboard) or message (Messages page)."),
    run_immediately: bool = typer.Option(False, "--run-immediately/--no-run-immediately", help="Run buttons launch immediately (standard confirm); otherwise the run form opens first."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for API/frontend parity; add prompts nothing so this is a no-op."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Add a custom action.

    Example:
      workagent action add --name "Generate Post PRD" --prompt "Write it."
    """
    row = store.create_action(
        name=name, label=label or "", icon=icon or "",
        prompt=prompt or "", pre_execution=pre_execution or "",
        post_execution=post_execution or "",
        default_options=default_options or "", protected=protected,
        sort_order=sort_order, dedicated_top_bar=dedicated_top_bar,
        dedicated_overlay=dedicated_overlay, category=category,
        run_immediately=run_immediately)
    _print_result({"added": row["label"], "id": row["id"],
                   "name": row["name"]}, json_output)


@action_app.command("list")
def action_list(
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    csv_output: bool = typer.Option(False, "--csv", help="Output as CSV (stdout; logs go to stderr)."),
) -> None:
    """List custom actions."""
    items = [{"id": r["id"], "label": r["label"], "name": r["name"],
              "icon": r["icon"], "category": r.get("category", "worktree"),
              "run_immediately": r.get("run_immediately", False),
              "mode": (r.get("default_options") or {}).get("run_mode", "preview"),
              "protected": r.get("protected", False),
              "sort_order": r.get("sort_order", 0),
              "dedicated_top_bar": r.get("dedicated_top_bar", False),
              "dedicated_overlay": r.get("dedicated_overlay", False),
              "updated": r["modified_at"]}
             for r in store.list_actions()]
    _print_rows(items, json_output, csv_output,
                ["id", "label", "name", "icon", "category", "run_immediately",
                 "mode", "protected", "sort_order", "dedicated_top_bar",
                 "dedicated_overlay", "updated"],
                "Custom actions", "(no custom actions)")


@action_app.command("show")
@_catch_harness_errors
def action_show(
    label: str = typer.Argument(..., help="Action label."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Show one custom action."""
    row = store.get_action(label)
    if row is None:
        _fail(f"unknown action label: {label!r}", EXIT_USAGE)
    out = {**row, "default_options": json.dumps(row.get("default_options") or {})}
    _print_result(out, json_output)


@action_app.command("update")
@_catch_harness_errors
def action_update(
    label: str = typer.Argument(..., help="Action label."),
    name: Optional[str] = typer.Option(None, "--name", help="New display name."),
    icon: Optional[str] = typer.Option(None, "--icon", help="New MynaUI registry icon name."),
    prompt: Optional[str] = typer.Option(None, "--prompt", help="New agent prompt."),
    pre_execution: Optional[str] = typer.Option(None, "--pre-execution", help="New pre-harness shell script."),
    post_execution: Optional[str] = typer.Option(None, "--post-execution", help="New post-harness shell script."),
    default_options: Optional[str] = typer.Option(None, "--default-options", help='New JSON execution config ({"run_mode": ...}).'),
    protected: Optional[bool] = typer.Option(None, "--protected/--no-protected", help="Set/unset the protected flag."),
    sort_order: Optional[int] = typer.Option(None, "--sort-order", help="New ordering weight."),
    dedicated_top_bar: Optional[bool] = typer.Option(None, "--dedicated-top-bar/--no-dedicated-top-bar", help="Set/unset the dedicated top-bar button."),
    dedicated_overlay: Optional[bool] = typer.Option(None, "--dedicated-overlay/--no-dedicated-overlay", help="Set/unset the dedicated overlay button."),
    category: Optional[str] = typer.Option(None, "--category", help="New scope: worktree or message."),
    run_immediately: Optional[bool] = typer.Option(None, "--run-immediately/--no-run-immediately", help="Set/unset immediate runs."),
    new_label: Optional[str] = typer.Option(None, "--new-label", help="Rename to a new label (^[a-z0-9_]+$; flow steps referencing it are rewritten)."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for API/frontend parity; update prompts nothing so this is a no-op."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Update a custom action (rename via --new-label; flow steps cascade)."""
    fields: dict = {}
    if name is not None:
        fields["name"] = name
    if icon is not None:
        fields["icon"] = icon
    if prompt is not None:
        fields["prompt"] = prompt
    if pre_execution is not None:
        fields["pre_execution"] = pre_execution
    if post_execution is not None:
        fields["post_execution"] = post_execution
    if default_options is not None:
        fields["default_options"] = default_options
    if protected is not None:
        fields["protected"] = protected
    if sort_order is not None:
        fields["sort_order"] = sort_order
    if dedicated_top_bar is not None:
        fields["dedicated_top_bar"] = dedicated_top_bar
    if dedicated_overlay is not None:
        fields["dedicated_overlay"] = dedicated_overlay
    if category is not None:
        fields["category"] = category
    if run_immediately is not None:
        fields["run_immediately"] = run_immediately
    if new_label is not None:
        fields["new_label"] = new_label
    if not fields:
        _fail("nothing to update — pass at least one field flag", EXIT_USAGE)
    row = store.update_action(label, **fields)
    _print_result({"updated": row["label"], "id": row["id"],
                   "name": row["name"]}, json_output)
@action_app.command("suggest-icon")
@_catch_harness_errors
def action_suggest_icon(
    name: Optional[str] = typer.Option(None, "--name", help="Action display name (context for the model)."),
    label: Optional[str] = typer.Option(None, "--label", help="Action label (context for the model)."),
    prompt: Optional[str] = typer.Option(None, "--prompt", help="Action prompt (context for the model)."),
    pre_execution: Optional[str] = typer.Option(None, "--pre-execution", help="Pre-harness script (context for the model)."),
    post_execution: Optional[str] = typer.Option(None, "--post-execution", help="Post-harness script (context for the model)."),
    used_icons: Optional[str] = typer.Option(None, "--used-icons", help="Comma-separated icons already taken (frontend passes the other rows' icons; the server store is the fallback)."),
    harness: Optional[str] = typer.Option(None, "--harness", help="Harness to ask (default: configured)."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for API/frontend parity; suggest prompts nothing so this is a no-op."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Ask the AI harness for one MynaUI registry icon name (issues #62, #84, #308).

    Runs ONE bare judge-style session (cheap model, no tools/skills/context)
    in a temp dir — nothing is mutated. Prints {"icon": ...} on stdout.
    The prompt lists every supported MynaUI registry icon plus the icons
    already used by other actions/templates (explicit --used-icons unioned
    with the store-collected fallback) so the model avoids duplicates.
    """
    from . import suggest_icon as _si
    explicit = [t.strip() for t in (used_icons or "").split(",") if t.strip()]
    taken = _si.union_used_icons(explicit,
                                 exclude_label=label or "",
                                 exclude_kind="action")
    text = _si.run_suggest_icon(
        _si.suggest_prompt(kind="custom action", name=name or "",
                           label=label or "", prompt=prompt or "",
                           steps="", pre=pre_execution or "",
                           post=post_execution or "", used=taken),
        harness=harness)
    icon = _si.parse_suggested_icon(text)
    _print_result({"icon": _si.validate_suggested_icon(icon)}, json_output)



@action_app.command("delete")
@_catch_harness_errors
def action_delete(
    label: str = typer.Argument(..., help="Action label."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompt."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Delete a custom action."""
    import sys
    if not yes and sys.stdin.isatty():
        eprint(f"delete action {label}? [y/N] ", end="")
        if (sys.stdin.readline() or "").strip().lower() not in ("y", "yes"):
            _fail("aborted", EXIT_USAGE)
    store.delete_action(label)
    _print_result({"deleted": label}, json_output)


@action_app.command("run")
@_catch_harness_errors
def action_run(
    label: str = typer.Argument(..., help="Action label."),
    ref: str = typer.Argument(..., autocompletion=_complete_refs, help="Worktree ref key/branch/path."),
    launch: bool = typer.Option(False, "--launch", help="Run headless (default: preview)."),
    terminal: bool = typer.Option(False, "--terminal", help="Run in OS terminal (XOR --launch)."),
    harness: Optional[str] = typer.Option(None, "--harness", help="Harness to run (default: configured or action default)."),
    acp: bool = typer.Option(False, "--acp", help="Run this step via ACP stdio (JSON-RPC) instead of CLI argv."),
    run_mode: Optional[str] = typer.Option(None, "--run-mode", help="Run mode: preview|headless|acp|terminal (default: derived from --launch/--terminal/--acp)."),
    model: Optional[str] = typer.Option(None, "--model", help="Model id (ACP-discovered; non-ACP harnesses pass --model through when supported)."),
    effort: Optional[str] = typer.Option(None, "--effort", help="Effort level (ACP-discovered; non-ACP harnesses pass --effort through when supported)."),
    extra_prompt: Optional[str] = typer.Option(None, "--extra-prompt", help="Extra instructions appended to the prompt."),
    env_file: Optional[str] = typer.Option(None, "--env-file", help="Shell script sourced before commands."),
    session_file: Optional[str] = typer.Option(None, "--session-file", help="Transcript .jsonl path."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print plan without acting."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompts."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    no_auto_register: bool = typer.Option(False, "--no-auto-register", help="Do not auto-register a worktree when ref is an unlinked PR/MR."),
) -> None:
    """Run a custom action against one linked worktree.

    Example:
      workagent action run generate_post_prd jira:IPG-932 --launch
    """
    action = store.get_action(label)
    if action is None:
        _fail(f"unknown action label: {label!r}", EXIT_USAGE)
    if not (action.get("prompt") or "").strip() \
            and not (action.get("pre_execution") or "").strip():
        _fail(f"action {label!r} has neither prompt nor pre_execution",
              EXIT_USAGE)
    links = store.load_links()
    try:
        key, entry, parsed = worktrees.resolve_any(ref, links)
    except worktrees.NoLinkedState as e:
        _fail(str(e), EXIT_USAGE)
    did_auto_register = False
    if not key:
        if parsed is not None and parsed.get("kind") in ("pr", "mr") and not no_auto_register:
            from . import cli_review as _cr
            if dry_run:
                _, preview = _cr.auto_register_pr_worktree(ref, parsed, yes=yes, dry_run=True)
                _print_result({"label": label, "ref": ref, "dry_run": True,
                               "auto_register": preview}, json_output)
                return
            key, entry = _cr.auto_register_pr_worktree(ref, parsed, yes=yes)
            did_auto_register = True
        else:
            _fail(f"no linked state for {ref}", EXIT_USAGE)
    if (entry.get("active", 1) == 0):
        _fail(f"{key}: deactivated — skipping", EXIT_USAGE)
    wt = str(entry.get("worktree", ""))
    if not worktrees.is_valid_worktree(wt):
        _fail(f"{key}: invalid worktree {wt}", EXIT_USAGE)
    mode = _resolve_mode(action, launch, terminal, acp=acp, run_mode=run_mode)
    no_tty = mode in ("headless", "acp")
    use_launch = mode == "headless"
    use_acp = mode == "acp"
    use_terminal = mode == "terminal"
    harness_name = harness or (action.get("default_options") or {}).get("harness") or None
    if dry_run:
        _print_result({"label": label, "key": key, "worktree": wt,
                       "mode": mode,
                       "has_prompt": bool((action.get("prompt") or "").strip()),
                       "has_pre": bool((action.get("pre_execution") or "").strip()),
                       "has_post": bool((action.get("post_execution") or "").strip())},
                      json_output)
        return
    import sys as _sys
    if not yes and not did_auto_register and not no_tty and _sys.stdin.isatty():
        eprint(f"run action {label} on {key} ({wt})? [y/N] ", end="")
        if (_sys.stdin.readline() or "").strip().lower() not in ("y", "yes"):
            _fail("aborted", EXIT_USAGE)
    pre = (action.get("pre_execution") or "").strip()
    pre_stdout = ""
    if pre:
        from . import release_gates as _gates
        pre_env = {"WORKAGENT_PREVIEW": "1"} if mode == "preview" else None
        try:
            pre_stdout = _gates.run_repo_command(label, "pre-execution", pre, wt, 600,
                                    env_file, pre_env) or ""
        except _gates.SkippedGate as e:
            _print_result({"label": label, "key": key, "skipped": e.reason},
                          json_output)
            from . import cli_harness as _h
            _h.record_headless_attempt(
                key, "action",
                [label, key] if mode == "preview" else [label, key] + (["--acp"] if mode == "acp" else ["--launch"]),
                f"harness command: skipped: {e.reason}",
                exit_code=10 if mode != "preview" else 0,
                harness_name=harness_name or "",
                metadata={"action": label, "mode": mode})
            return {"label": label, "key": key, "skipped": e.reason}
        except HarnessError as e:
            eprint(f"{key}: pre-execution failed: {e} — skipping harness")
            _print_result({"label": label, "key": key, "skipped": "pre-execution failed"},
                          json_output)
            from . import cli_harness as _h
            _h.record_headless_attempt(
                key, "action",
                [label, key] if mode == "preview" else [label, key] + (["--acp"] if mode == "acp" else ["--launch"]),
                f"harness command: pre-execution failed: {e}",
                exit_code=1, harness_name=harness_name or "",
                metadata={"action": label, "mode": mode})
            if os.environ.get("WORKAGENT_FLOW_ID"):
                raise HarnessError(str(e), exit_code=e.exit_code or 1,
                                   failure_phase="pre_execution") from e
            return
    if not (action.get("prompt") or "").strip():
        eprint(f"{key}: prompt empty — scripts only, no harness session")
        result = {"label": label, "key": key, "skipped": "empty prompt"}
        from . import cli_harness as _h
        _h.record_headless_attempt(
            key, "action",
            [label, key] if mode == "preview" else [label, key] + (["--acp"] if mode == "acp" else ["--launch"]),
            "harness command: skipped: empty prompt",
            exit_code=0 if mode == "preview" else 10,
            harness_name=harness_name or "",
            metadata={"action": label, "mode": mode})
    else:
        if mode in ("headless", "acp"):
            _guard_harness(key, wt)
        harness_name = harness_name or store.default_harness()
        prompt = build_action_prompt(action, entry, key, links)
        appended = extract_append_prompt(pre_stdout)
        if appended:
            prompt = append_extra_prompt(prompt, appended)
        if extra_prompt and extra_prompt.strip():
            prompt = append_extra_prompt(prompt, extra_prompt)
        result = _run_harness(harness_name, prompt, wt, str(entry.get("repo", wt)),
                     no_tty, use_launch, {"command": "action"}, json_output, run_key=key,
                     session_file=session_file if isinstance(session_file, str) else None,
                     terminal=use_terminal, env_file=env_file,
                     acp=use_acp, run_mode=run_mode, model=model, effort=effort)
        if mode in ("preview", "terminal"):
            # Preview/terminal never run post (which gates on harness
            # success): preview prints no command side effects and terminal
            # detaches instantly with nothing to gate on.
            if mode == "preview" and (action.get("post_execution") or "").strip():
                eprint(f"{key}: preview — post-execution runs after a real launch only")
            return
    post = (action.get("post_execution") or "").strip()
    if post:
        from . import release_gates as _gates
        try:
            _gates.run_repo_command(label, "post-execution", post, wt, 600,
                                    env_file)
        except _gates.SkippedGate as e:
            _print_result({**result, "skipped": e.reason}, json_output)
            return {**result, "skipped": e.reason}
        except HarnessError as e:
            eprint(f"{key}: post-execution failed: {e}")
            _print_result({**result, "post_failed": str(e)}, json_output)
            if os.environ.get("WORKAGENT_FLOW_ID"):
                raise HarnessError(str(e), exit_code=e.exit_code or 1,
                                   failure_phase="post_execution") from e
            import sys as _sys2
            _sys2.exit(1)
