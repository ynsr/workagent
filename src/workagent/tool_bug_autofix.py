"""Guarded auto-fix flow dispatch for filed tool bugs (#367)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from . import store, store_flows, store_tool_bugs
from .errors import HarnessError
from .tool_bug_registry import resolve_registered_repo_for_slug

DEFAULT_AUTO_FIX_STEPS: list[dict[str, Any]] = [
    {"kind": "start", "config": {}},
    {"kind": "review", "config": {"then_fix_comments": True}},
]

FORBIDDEN_AUTO_FIX_STEPS = frozenset({"release", "prodtest_run", "rollback", "cleanup"})


def validate_auto_fix_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate that auto-fix steps contain no releasing/destructive steps."""
    validated = store_flows.validate_template(steps, get_action=store.get_action)
    kinds = [str(step.get("kind") or "") for step in validated]
    if "release" in kinds:
        raise HarnessError(
            "auto-fix template cannot include a 'release' step (PR-only guardrail)",
            exit_code=2,
        )
    for kind in kinds:
        if kind in FORBIDDEN_AUTO_FIX_STEPS:
            raise HarnessError(
                f"auto-fix template cannot include {kind!r} step by default",
                exit_code=2,
            )
    return validated


def _is_allowlisted(tool_name: str, owner_repo: str, allowlist: list[str]) -> bool:
    if not allowlist:
        return True
    norm_tool = (tool_name or "").strip().lower()
    norm_repo = (owner_repo or "").strip().lower()
    for item in allowlist:
        token = str(item or "").strip().lower()
        if token.startswith("github:"):
            token = token[len("github:"):]
        if token and token in (norm_tool, norm_repo):
            return True
    return False


def _default_spawn(argv: list[str], env: dict[str, str]) -> int | None:
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    return proc.pid


def _resolve_auto_fix_steps(
    template_label: str, repo_name: str
) -> tuple[str, list[dict[str, Any]]]:
    tpl_label = (template_label or "").strip()
    if tpl_label and tpl_label != "_inline":
        tpl = store.get_template(tpl_label)
        if tpl is None:
            raise HarnessError(f"unknown auto-fix flow template: {tpl_label!r}", exit_code=2)
        raw_steps = list(tpl.get("steps") or [])
    else:
        tpl_label = "_inline"
        raw_steps = [
            {"kind": s["kind"], "config": dict(s.get("config") or {})}
            for s in DEFAULT_AUTO_FIX_STEPS
        ]
    steps = validate_auto_fix_steps(raw_steps)
    for step in steps:
        if step.get("kind") == "start":
            cfg = dict(step.get("config") or {})
            cfg.setdefault("repo", repo_name)
            step["config"] = cfg
    return tpl_label, steps


def trigger_auto_fix(
    bug_id: str,
    *,
    template: str | None = None,
    dry_run: bool = False,
    spawn_fn: Callable[[list[str], dict[str, str]], int | None] | None = None,
    db: Path | None = None,
) -> dict[str, Any]:
    """Launch a guarded, non-recursive, PR-only auto-fix flow for *bug_id*.

    Returns a dict with ``tool_bug``, ``launched`` (bool), ``status`` (auto_fix_status),
    ``flow_id`` (int | None), and optional ``reason``.
    """
    bug = store_tool_bugs.get_tool_bug(bug_id, db=db)
    if bug is None:
        raise HarnessError(f"unknown tool bug id: {bug_id!r}", exit_code=2)

    def _reject(status: str, reason: str, *, flow_id: int | None = None) -> dict[str, Any]:
        result_bug = bug
        if not dry_run:
            kwargs: dict[str, Any] = {
                "auto_fix_requested": True,
                "auto_fix_status": status,
                "auto_fix_error": reason,
            }
            if flow_id is not None:
                kwargs["auto_fix_flow_id"] = flow_id
            result_bug = store_tool_bugs.update_tool_bug(bug_id, db=db, **kwargs) or bug
        return {
            "tool_bug": result_bug,
            "launched": False,
            "status": status,
            "flow_id": flow_id,
            "reason": reason,
        }

    rec_origin = store_tool_bugs.is_auto_fix_origin(
        flow_id=bug.get("source_flow_id"),
        run_id=bug.get("source_run_id"),
        db=db,
    )
    if rec_origin:
        return _reject("blocked_recursion", f"blocked recursive auto-fix originated by {rec_origin}")

    issue_ref = str(bug.get("issue_ref") or "").strip()
    target_repo = str(bug.get("target_repo") or "").strip()
    if not issue_ref or not target_repo:
        return _reject(
            "failed",
            "cannot launch auto-fix without a resolved GitHub issue_ref and target_repo",
        )

    cfg = store.tool_bug_config()
    allowlist = list(cfg.get("auto_fix_allowlist") or [])
    if not _is_allowlisted(bug["tool_name"], target_repo, allowlist):
        return _reject(
            "skipped_not_allowed",
            f"{bug['tool_name']} ({target_repo}) is not in tool_bug.auto_fix_allowlist",
        )

    reg_repo = resolve_registered_repo_for_slug(target_repo)
    if reg_repo is None:
        return _reject(
            "skipped_not_allowed",
            f"repository {target_repo} is not registered locally in workagent",
        )

    dup = store_tool_bugs.find_active_auto_fix_for_issue(issue_ref, db=db)
    if dup is not None:
        return _reject(
            "skipped_duplicate",
            f"active auto-fix {dup['kind']} already exists for {issue_ref}",
            flow_id=dup.get("flow_id"),
        )

    max_conc = int(cfg.get("max_concurrent_auto_fix", 2))
    active_count = store_tool_bugs.count_active_auto_fix_flows(db=db)
    if active_count >= max_conc:
        return _reject(
            "skipped_concurrency",
            f"concurrent auto-fix cap reached ({active_count}/{max_conc})",
        )

    chosen_tpl = template if template is not None else str(cfg.get("auto_fix_template") or "")
    try:
        tpl_label, steps = _resolve_auto_fix_steps(chosen_tpl, str(reg_repo["name"]))
    except HarnessError as exc:
        return _reject("failed", str(exc))

    if dry_run:
        return {
            "tool_bug": bug,
            "launched": False,
            "status": "dry_run",
            "flow_id": None,
            "template_label": tpl_label,
            "steps": steps,
            "repo": reg_repo["name"],
            "reason": "dry-run: auto-fix flow would be launched",
        }

    from . import store_sqlite as sq

    target_db = db if db is not None else sq.db_path()
    flow = store_flows.create_flow(
        target_db,
        template_label=tpl_label,
        worktree_ref="",
        repo_snapshot={"launch_ref": issue_ref, "repo": reg_repo["name"]},
        effective_steps=steps,
        origin=store_tool_bugs.AUTO_FIX_ORIGIN,
        source_bug_id=bug_id,
    )
    flow_id = int(flow["id"])
    argv = [sys.executable, "-m", "workagent", "flow", "run", "--resume", str(flow_id)]
    env = dict(os.environ)
    env["WORKAGENT_AUTO_FIX_BUG_ID"] = bug_id
    launcher = spawn_fn or _default_spawn
    try:
        launcher(argv, env)
    except Exception as exc:
        store_flows.update_flow(target_db, flow_id, status="failed")
        updated = store_tool_bugs.update_tool_bug(
            bug_id,
            auto_fix_requested=True,
            auto_fix_status="failed",
            auto_fix_flow_id=flow_id,
            auto_fix_error=f"failed to spawn auto-fix flow: {exc}",
            db=db,
        ) or bug
        return {
            "tool_bug": updated,
            "launched": False,
            "status": "failed",
            "flow_id": flow_id,
            "reason": str(exc),
        }

    updated = store_tool_bugs.update_tool_bug(
        bug_id,
        auto_fix_requested=True,
        auto_fix_status="launched",
        auto_fix_flow_id=flow_id,
        auto_fix_error="",
        db=db,
    ) or bug
    return {
        "tool_bug": updated,
        "launched": True,
        "status": "launched",
        "flow_id": flow_id,
    }
