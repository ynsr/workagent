"""`flow` command: template CRUD + runs (Start → … → Release)."""
from __future__ import annotations

import json
from typing import Optional

import typer

from . import cli_flow_steps as _steps
from . import cli_flow_util as _futil
from . import store, worktrees
from . import store_flows as sf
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
from .errors import HarnessError

_COMP = _init_completions()
_complete_refs = _COMP["refs"]

flow_app = typer.Typer(help="Chain actions Start → … → Cleanup → Release.",
                       no_args_is_help=True)
app.add_typer(flow_app, name="flow")

template_app = typer.Typer(help="Manage flow templates.", no_args_is_help=True)
flow_app.add_typer(template_app, name="template")


# ── template CRUD (mirrors cli_action.py) ─────────────────────────────────


@template_app.command("add")
@_catch_harness_errors
def template_add(
    name: str = typer.Option(..., "--name", help="Display name."),
    label: Optional[str] = typer.Option(None, "--label", help="Unique key (default: normalized name)."),
    icon: Optional[str] = typer.Option(None, "--icon", help="MynaUI registry icon name (default: Zap)."),
    steps: Optional[str] = typer.Option(None, "--steps", help='JSON list of step dicts, e.g. \'[{"kind": "start"}, {"kind": "cleanup"}]\'.'),
    pre_execution: Optional[str] = typer.Option(None, "--pre-execution", help="Pre-flow shell script (cwd: worktree)."),
    post_execution: Optional[str] = typer.Option(None, "--post-execution", help="Post-flow shell script (cwd: worktree)."),
    protected: bool = typer.Option(False, "--protected/--no-protected", help="Management-table protected flag (UI hides edit/delete)."),
    sort_order: int = typer.Option(0, "--sort-order", help="Management-table ordering weight."),
    dedicated_top_bar: bool = typer.Option(False, "--dedicated-top-bar/--no-dedicated-top-bar", help="Show a dedicated top-bar button."),
    dedicated_overlay: bool = typer.Option(False, "--dedicated-overlay/--no-dedicated-overlay", help="Show a dedicated worktree-row overlay button."),
    category: str = typer.Option("worktree", "--category", help="Scope: worktree (Dashboard) or message (Messages page)."),
    run_immediately: bool = typer.Option(False, "--run-immediately/--no-run-immediately", help="Run buttons launch immediately (standard confirm); otherwise the run form opens first."),
    harness: Optional[str] = typer.Option(None, "--harness", help="Default coding harness for this template."),
    model: Optional[str] = typer.Option(None, "--model", help="Default model id for this template."),
    effort: Optional[str] = typer.Option(None, "--effort", help="Default effort level for this template."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for API/frontend parity; add prompts nothing so this is a no-op."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
 ) -> None:
    """Add a flow template (steps required — the wizard builds them)."""
    if steps is None:
        _fail("flow template must have at least one step — pass --steps JSON", EXIT_USAGE)
    row = store.create_template(
        name=name, label=label or "", icon=icon or "",
        steps=steps,
        pre_execution=pre_execution or "",
        post_execution=post_execution or "", protected=protected,
        sort_order=sort_order, dedicated_top_bar=dedicated_top_bar,
        dedicated_overlay=dedicated_overlay, category=category,
        run_immediately=run_immediately,
        default_harness=harness or "",
        default_model=model or "",
        default_effort=effort or "")
    _print_result({"added": row["label"], "id": row["id"],
                   "name": row["name"]}, json_output)


@template_app.command("list")
def template_list(
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    csv_output: bool = typer.Option(False, "--csv", help="Output as CSV (stdout; logs go to stderr)."),
) -> None:
    """List flow templates."""
    items = [{"id": r["id"], "label": r["label"], "name": r["name"],
              "icon": r.get("icon", "Zap"),
              "steps": len(r.get("steps") or []),
              "category": r.get("category", "worktree"),
              "run_immediately": r.get("run_immediately", False),
              "protected": r.get("protected", False),
              "sort_order": r.get("sort_order", 0),
              "dedicated_top_bar": r.get("dedicated_top_bar", False),
              "dedicated_overlay": r.get("dedicated_overlay", False),
              "updated": r["modified_at"]}
             for r in store.list_templates()]
    _print_rows(items, json_output, csv_output,
                ["id", "label", "name", "icon", "steps", "category", "run_immediately",
                 "protected", "sort_order", "dedicated_top_bar",
                 "dedicated_overlay", "updated"],
                "Flow templates", "(no flow templates)")


@template_app.command("show")
@_catch_harness_errors
def template_show(
    label: str = typer.Argument(..., help="Template label."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Show one flow template."""
    row = store.get_template(label)
    if row is None:
        _fail(f"unknown flow template: {label!r}", EXIT_USAGE)
    out = {**row, "steps": json.dumps(row.get("steps") or [])}
    _print_result(out, json_output)


@template_app.command("update")
@_catch_harness_errors
def template_update(
    label: str = typer.Argument(..., help="Template label."),
    name: Optional[str] = typer.Option(None, "--name", help="New display name."),
    icon: Optional[str] = typer.Option(None, "--icon", help="New MynaUI registry icon name."),
    steps: Optional[str] = typer.Option(None, "--steps", help="New JSON step list."),
    pre_execution: Optional[str] = typer.Option(None, "--pre-execution", help="New pre-flow shell script."),
    post_execution: Optional[str] = typer.Option(None, "--post-execution", help="New post-flow shell script."),
    protected: Optional[bool] = typer.Option(None, "--protected/--no-protected", help="Set/unset the protected flag."),
    sort_order: Optional[int] = typer.Option(None, "--sort-order", help="New ordering weight."),
    dedicated_top_bar: Optional[bool] = typer.Option(None, "--dedicated-top-bar/--no-dedicated-top-bar", help="Set/unset the dedicated top-bar button."),
    dedicated_overlay: Optional[bool] = typer.Option(None, "--dedicated-overlay/--no-dedicated-overlay", help="Set/unset the dedicated overlay button."),
    category: Optional[str] = typer.Option(None, "--category", help="New scope: worktree or message."),
    run_immediately: Optional[bool] = typer.Option(None, "--run-immediately/--no-run-immediately", help="Set/unset immediate runs."),
    harness: Optional[str] = typer.Option(None, "--harness", help="New default coding harness (empty string clears)."),
    model: Optional[str] = typer.Option(None, "--model", help="New default model id (empty string clears)."),
    effort: Optional[str] = typer.Option(None, "--effort", help="New default effort level (empty string clears)."),
    new_label: Optional[str] = typer.Option(None, "--new-label", help="Rename to a new label (^[a-z0-9_]+$; flows history retargeted)."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for API/frontend parity; update prompts nothing so this is a no-op."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Update a flow template (rename via --new-label; flows history retargeted)."""
    fields: dict = {}
    if name is not None:
        fields["name"] = name
    if icon is not None:
        fields["icon"] = icon
    if steps is not None:
        fields["steps"] = steps
    if pre_execution is not None:
        fields["pre_execution"] = pre_execution
    if post_execution is not None:
        fields["post_execution"] = post_execution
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
    if harness is not None:
        fields["default_harness"] = harness
    if model is not None:
        fields["default_model"] = model
    if effort is not None:
        fields["default_effort"] = effort
    if new_label is not None:
        fields["new_label"] = new_label
    if not fields:
        _fail("nothing to update — pass at least one field flag", EXIT_USAGE)
    row = store.update_template(label, **fields)
    _print_result({"updated": row["label"], "id": row["id"],
                   "name": row["name"]}, json_output)

@template_app.command("clone")
@_catch_harness_errors
def template_clone(
    src: str = typer.Argument(..., help="Source template label."),
    name: Optional[str] = typer.Option(None, "--name", help="Display name (default: '<src name> (copy)')."),
    label: Optional[str] = typer.Option(None, "--label", help="Unique key (default: normalized name)."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for API/frontend parity; clone prompts nothing so this is a no-op."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Duplicate a flow template (lineage recorded in parent_labels)."""
    row = store.get_template(src)
    if row is None:
        _fail(f"unknown flow template: {src!r}", EXIT_USAGE)
    new = store.create_template(
        name=name or f"{row['name']} (copy)", label=label or "",
        icon=row.get("icon", "Zap") or "Zap",
        steps=row.get("steps") or [],
        pre_execution=row.get("pre_execution") or "",
        post_execution=row.get("post_execution") or "",
        default_harness=row.get("default_harness") or "",
        default_model=row.get("default_model") or "",
        default_effort=row.get("default_effort") or "",
        parent_labels=[src])
    _print_result({"cloned": new["label"], "id": new["id"], "from": src}, json_output)


@template_app.command("compose")
@_catch_harness_errors
def template_compose(
    label: str = typer.Argument(..., help="New template label."),
    from_: str = typer.Option(..., "--from", help="Comma-separated source template labels in order."),
    name: Optional[str] = typer.Option(None, "--name", help="Display name (default: label)."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for API/frontend parity; compose prompts nothing so this is a no-op."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Combine templates into one flat chain (lineage recorded)."""
    srcs = [s.strip() for s in (from_ or "").split(",") if s.strip()]
    if not srcs:
        _fail("--from needs at least one template label", EXIT_USAGE)
    chains = []
    for s in srcs:
        row = store.get_template(s)
        if row is None:
            _fail(f"unknown flow template: {s!r}", EXIT_USAGE)
        chains.append((s, row.get("steps") or []))
    merged, parents = sf.compose_chains(chains)
    new = store.create_template(name=name or label, label=label, steps=merged, parent_labels=parents)
    _print_result({"composed": new["label"], "id": new["id"], "from": parents}, json_output)
@template_app.command("suggest-icon")
@_catch_harness_errors
def template_suggest_icon(
    name: Optional[str] = typer.Option(None, "--name", help="Template display name (context for the model)."),
    label: Optional[str] = typer.Option(None, "--label", help="Template label (context for the model)."),
    steps: Optional[str] = typer.Option(None, "--steps", help="JSON step list (context for the model)."),
    pre_execution: Optional[str] = typer.Option(None, "--pre-execution", help="Pre-flow script (context for the model)."),
    post_execution: Optional[str] = typer.Option(None, "--post-execution", help="Post-flow script (context for the model)."),
    used_icons: Optional[str] = typer.Option(None, "--used-icons", help="Comma-separated icons already taken (frontend passes the other rows' icons; the server store is the fallback)."),
    harness: Optional[str] = typer.Option(None, "--harness", help="Harness to ask (default: configured default)."),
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
                                 exclude_kind="flow")
    text = _si.run_suggest_icon(
        _si.suggest_prompt(kind="flow template", name=name or "",
                           label=label or "", prompt="",
                           steps=steps or "", pre=pre_execution or "",
                           post=post_execution or "", used=taken),
        harness=harness)
    icon = _si.parse_suggested_icon(text)
    _print_result({"icon": _si.validate_suggested_icon(icon)}, json_output)



@template_app.command("delete")
@_catch_harness_errors
def template_delete(
    label: str = typer.Argument(..., help="Template label."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompt."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Delete a flow template."""
    import sys
    if not yes and sys.stdin.isatty():
        eprint(f"delete flow template {label}? [y/N] ", end="")
        if (sys.stdin.readline() or "").strip().lower() not in ("y", "yes"):
            _fail("aborted", EXIT_USAGE)
    store.delete_template(label)
    _print_result({"deleted": label}, json_output)


# Seams dispatch each step to its runner in-process with merged flags.
# Success → {"status"}; preview/terminal → {"preview": True} (runner skipped).
def _resolve_ref(ref: str, *, target_repo: str = "") -> tuple[str, dict, dict | None]:
    """Resolve *ref* to (key, entry, parsed); exit 2 when unresolvable.

    When *target_repo* is provided and *ref* is not host-scoped, filter
    candidate links to *target_repo* before calling ``pick_worktree`` so
    sibling-repo worktrees for the same Jira issue don't abort with
    ``ambiguous ref`` (#324).
    """
    # Deleted rows included: resume after a cleanup soft-delete must still
    # find its key (release runs post-cleanup by design).
    links = store.load_links(include_deleted=True)
    if target_repo:
        from . import refs as _refs
        try:
            _parsed = _refs.parse_ref(ref)
        except HarnessError:
            _parsed = None
        if not (_parsed and _parsed.get("repo")):
            want_repo = _futil.resolve_repo_str(target_repo)
            links = {k: v for k, v in links.items()
                     if _futil.entry_matches_repo(v, target_repo, want_repo)}
    try:
        return worktrees.resolve_any(ref, links)
    except worktrees.NoLinkedState as e:
        from . import refs as _refs
        # `key@repo` suffixes (adopt_skipped_start_key's output) are real
        # link keys, not parseable refs — resolve the stripped base first
        # so matching_issue_keys finds bare/suffixed kin.
        base = ref
        try:
            base, _ = _refs.split_issue_key(ref)
        except Exception:
            base = ref
        if base != ref:
            try:
                return worktrees.resolve_any(base, links)
            except worktrees.NoLinkedState:
                pass
        try:
            parsed = _refs.parse_ref(ref)
        except HarnessError:
            _fail(str(e), EXIT_USAGE)
        return "", {}, parsed

def _merge_config(step: dict, overrides: dict) -> dict:
    return _futil.normalize_config({**(step.get("config") or {}), **overrides})


def _manual_step(kind: str, args: list[str]) -> dict:
    import shlex
    cmd = " ".join(shlex.quote(a) for a in [kind, *args] if a)
    return {"preview": True, "command": f"workagent {cmd}",
            "manual_kind": kind, "manual_args": [kind, *args]}


def _spawn_terminal_step(kind: str, args: list[str], cwd: str = "",
                         branch: str = "", harness: str = "") -> dict:
    """Terminal-mode step (delegates to cli_flow_steps; keeps this file small)."""
    return _futil.spawn_terminal_step(kind, args, cwd, branch, harness)

def _pick(config: dict, *names: str) -> dict:
    return _steps.pick(config, *names)


def _run_start_step(ref: str, key: str, config: dict,
                    json_output: bool) -> dict:
    """Start step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_start_step(ref, key, config, json_output,
                                 _spawn_terminal_step, _manual_step)


def _run_review_step(key: str, config: dict, fix_comments: bool,
                     json_output: bool) -> dict:
    """Review step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_review_step(key, config, fix_comments, json_output,
                                  _spawn_terminal_step, _manual_step)


def _run_sync_step(key: str, config: dict, json_output: bool) -> dict:
    """Sync step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_sync_step(key, config, json_output,
                                _spawn_terminal_step, _manual_step)


def _run_action_step(key: str, action_label: str, config: dict, json_output: bool) -> dict:
    """Custom-action step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_action_step(key, action_label, config, json_output,
                                  _spawn_terminal_step, _manual_step)


def _run_prodtest_plan_step(key: str, config: dict, json_output: bool) -> dict:
    """Prodtest-plan step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_prodtest_plan_step(key, config, json_output,
                                         _spawn_terminal_step, _manual_step)


def _run_fix_ci_step(key: str, config: dict, json_output: bool) -> dict:
    """Fix-CI step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_fix_ci_step(key, config, json_output,
                                  _spawn_terminal_step, _manual_step)


def _run_cleanup_step(key: str, config: dict, json_output: bool) -> dict:
    return _steps.run_cleanup_step(key, config, json_output,
                                   _spawn_terminal_step, _manual_step)


def _run_release_step(repo_snapshot: dict, config: dict, json_output: bool) -> dict:
    """Release step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_release_step(repo_snapshot, config, json_output,
                                    _spawn_terminal_step, _manual_step)


def _run_prodtest_run_step(repo_snapshot: dict, config: dict, json_output: bool) -> dict:
    """Prodtest-run step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_prodtest_run_step(repo_snapshot, config, json_output,
                                        _spawn_terminal_step, _manual_step)


def _run_rollback_step(repo_snapshot: dict, config: dict, json_output: bool) -> dict:
    """Rollback step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_rollback_step(repo_snapshot, config, json_output,
                                    _spawn_terminal_step, _manual_step)


def _run_install_step(repo_snapshot: dict, config: dict, json_output: bool) -> dict:
    """Install step (delegates to cli_flow_steps; keeps this file small)."""
    return _steps.run_install_step(repo_snapshot, config, json_output,
                                   _spawn_terminal_step, _manual_step)


def _run_repo_command(repo_name: str, phase: str, command: str, cwd: str) -> None:
    _steps.run_repo_command(repo_name, phase, command, cwd)


def _tag_flow_run(key: str, flow_id: int) -> None:
    """Best-effort: stamp flow_id onto the step's newest run."""
    _steps.tag_flow_run(key, flow_id)


@flow_app.command("schema")
def flow_schema(
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Print the JSON schema for flow `--steps`."""
    def _flags_map(specs: tuple[tuple[str, str, str], ...], extra: dict[str, str] | None = None) -> dict[str, str]:
        out = {k: typ for k, _, typ in specs}
        if extra:
            out.update(extra)
        return out

    harness_extra = {"use_flow_default": "bool (inherit flow harness/model/effort)"}
    config_by_kind = {
        "start": _flags_map(_futil.START_FLAGS, harness_extra),
        "review": _flags_map(_futil.REVIEW_FLAGS, harness_extra),
        "fix_comments": _flags_map(_futil.REVIEW_FLAGS, harness_extra),
        "sync": _flags_map(_futil.SYNC_FLAGS, harness_extra),
        "action": _flags_map(_futil.ACTION_FLAGS, harness_extra),
        "prodtest_plan": _flags_map(_futil.PRODTEST_PLAN_FLAGS, harness_extra),
        "fix_ci": {**_flags_map(_futil.FIX_CI_FLAGS, harness_extra)},
        "cleanup": {"merge_only": "bool (merge PR/MR without teardown)",
                    "run_tests": "bool (default true; run repo pre-release tests first)",
                    "auto_fix_tests": "bool (default true; auto-fix failing pre-release tests and retry)",
                    "auto_sync": "bool (default true; reactively sync and retry merge blockers)",
                    "test_timeout": "str (default 10m)"},
        "release": _flags_map(_futil.RELEASE_FLAGS),
        "prodtest_run": _flags_map(_futil.PRODTEST_RUN_FLAGS, harness_extra),
        "rollback": {
            "trigger": "enum(on_failure|always) [default on_failure]",
            "ref": "str [optional; falls back to last_release.old_tip]",
            **_flags_map(_futil.ROLLBACK_FLAGS),
        },
        "install": {
            **_flags_map(_futil.INSTALL_FLAGS),
            "skip_if_unconfigured": "bool (default false; skip cleanly when repo has no commands['install'])",
        },
    }
    payload = {
        "step_object": {
            "kind": f"enum({'|'.join(sf.STEP_KINDS)}) [required]",
            "execution_mode": f"enum({'|'.join(sf.EXECUTION_MODES)}) [optional; default 'parallel' for start, else 'sequential']",
            "action_label": "str [required when kind=='action']",
            "config": "object [optional; per-kind keys in config_by_kind]",
        },
        "kinds": list(sf.STEP_KINDS),
        "execution_modes": list(sf.EXECUTION_MODES),
        "sequential_only_kinds": list(sf.SEQUENTIAL_ONLY_STEPS),
        "harness_kinds": list(sf.HARNESS_STEP_KINDS),
        "ordering_rules": [
            "at least 1 step object",
            "'release' requires a prior 'cleanup' step and may only be followed by at most one 'prodtest_run' and/or trailing on_failure 'rollback' step",
            "'install' may appear at most once as the last step (after 'cleanup' or standalone on a repo) without requiring release_branch",
            "'review' followed later by 'cleanup' requires 'fix_comments' between them (or 'then_fix_comments' enabled on the review step)",
            "'start', 'action', 'prodtest_plan', and 'fix_ci' must come before 'cleanup'",
        ],
        "banned_config_keys": {
            "all_steps": list(sf._BANNED_STEP_FLAGS),
            "cleanup": list(sf._BANNED_CLEANUP_FLAGS),
        },
        "config_by_kind": config_by_kind,
        "field_discovery": {
            "template": "workagent flow template list --json (and workagent flow template show <label> --json for an existing step chain)",
            "repo": "workagent repo list --json",
            "related_repo": "workagent repo list --json",
            "action_label": "workagent action list --json",
            "harness": "workagent config show --json (default) & workagent doctor --json (availability; supported: agy, omp)",
            "model": "Discovered dynamically via the selected harness ACP session (or GET /api/harnesses when workagent serve is running); non-ACP harnesses pass --model through",
            "effort": "Discovered dynamically via the selected harness ACP session (or GET /api/harnesses when workagent serve is running); non-ACP harnesses pass --effort through",
        },
        "example": [
            {"kind": "start", "execution_mode": "parallel", "config": {"repo": "app-repo", "use_flow_default": True, "related_repo": ["shared-lib"]}},
            {"kind": "review", "execution_mode": "parallel", "config": {"model": "gemini-4-neon", "effort": "medium"}},
            {"kind": "fix_comments", "execution_mode": "parallel", "config": {"model": "gemini-4-hydrogen"}},
        ],
    }
    _print_result(payload, json_output)


# Run/list/show engine lives in cli_flow_run.py (500-line cap split).
from . import cli_flow_run as _run_mod  # noqa: F401  (registers flow run/list/show)
