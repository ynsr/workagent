"""`flow run`/`list`/`show`: execution engine (split from cli_flow.py: 500-line cap)."""
from __future__ import annotations

import json
import shlex
import time
from pathlib import Path
from typing import Any, Optional

import typer

from . import cli_flow_util as _futil
from . import flow_lock as _flock
from . import store, worktrees
from . import store_flows as sf
from .notify_adapters import _compact_single_line
from .cli_core import (
    EXIT_GENERAL,
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _print_result,
    _print_rows,
    app,
    eprint,
)
from .cli_core import _init_completions as _init_comp2
from .errors import HarnessError

_COMP2 = _init_comp2()
_complete_refs = _COMP2["refs"]

from . import cli_flow as _flow
from .cli_flow import flow_app


def _canonical_lock_scope(raw: str) -> str:
    """Resolve a repo name or path into a canonical lock scope string."""
    scope = (raw or "").strip()
    if not scope or scope == "global":
        return "global"
    info = store.load_repos().get(scope)
    if isinstance(info, dict) and info.get("path"):
        scope = str(info["path"]).strip()
    if Path(scope).is_absolute() or "/" in scope or "\\" in scope:
        try:
            return str(Path(scope).resolve())
        except OSError:
            return scope
    return scope


def _seam(name: str):
    """Late-bound cli_flow helper: tests monkeypatch cli_flow._run_* seams."""
    return getattr(_flow, name)


def _manual_step(*a, **k):
    return _seam("_manual_step")(*a, **k)


def _merge_config(*a, **k):
    return _seam("_merge_config")(*a, **k)


def _resolve_ref(*a, **k):
    return _seam("_resolve_ref")(*a, **k)


def _run_action_step(*a, **k):
    return _seam("_run_action_step")(*a, **k)


def _run_cleanup_step(*a, **k):
    return _seam("_run_cleanup_step")(*a, **k)


def _run_release_step(*a, **k):
    return _seam("_run_release_step")(*a, **k)


def _run_prodtest_run_step(*a, **k):
    return _seam("_run_prodtest_run_step")(*a, **k)


def _run_rollback_step(*a, **k):
    return _seam("_run_rollback_step")(*a, **k)


def _run_install_step(*a, **k):
    return _seam("_run_install_step")(*a, **k)


def _run_repo_command(*a, **k):
    return _seam("_run_repo_command")(*a, **k)


def _run_review_step(*a, **k):
    return _seam("_run_review_step")(*a, **k)


def _run_fix_ci_step(*a, **k):
    return _seam("_run_fix_ci_step")(*a, **k)


def _run_prodtest_plan_step(*a, **k):
    return _seam("_run_prodtest_plan_step")(*a, **k)


def _run_start_step(*a, **k):
    return _seam("_run_start_step")(*a, **k)


def _run_sync_step(*a, **k):
    return _seam("_run_sync_step")(*a, **k)


def _tag_flow_run(*a, **k):
    return _seam("_tag_flow_run")(*a, **k)


def _invoke_resume_adhoc(refs: list[str], **kwargs) -> None:
    from . import cli_adhoc as _cli_adhoc, cli_flow_steps as _cfs
    _cfs._call(_cli_adhoc.adhoc.__wrapped__, refs, **kwargs)

STEP_BAR = "#" * 72


def _step_title(idx: int, kind: str, label: str = "") -> str:
    """Human-scannable banner separating one step's command from its output."""
    name = f"step {idx} ({kind}{f' {label}' if label else ''})"
    return f"\n{STEP_BAR}\n### {name}\n{STEP_BAR}"


def _flow_child_key(key: str, ref: str, entry: dict | None = None) -> str:
    """Best-effort worktree ref for a flow step's child run row.

    Pure function of already-loaded state: the live key only when the
    link entry is known (else "" → NULL-ref row, never a dangling FK).
    Callers must not add link queries here; ordering tests count them.
    """
    if key and entry:
        return key
    return ""


def _resume_start_step(flow: dict, total_steps: int) -> int:
    """First failed or paused step index for ``--resume``, or ``0`` if none."""
    if total_steps <= 0:
        return 0
    raw_results = list(flow.get("step_results") or [])
    step_idx = 0
    for r in raw_results:
        if r.get("kind") in ("pre_execution", "post_execution"):
            continue
        if r.get("status") in ("failed", "paused"):
            return min(step_idx, total_steps - 1)
        step_idx += 1
    if flow.get("status") in ("failed", "paused"):
        cur = int(flow.get("current_step") or 0)
        return max(0, min(cur, total_steps - 1))
    return 0


def _step_command_info(kind: str, flow_key: str,
                       action_label: str = "",
                       config: dict | None = None,
                       harness: str = "") -> tuple[str, list[str], str]:
    """Return (command, args, session_type) for a flow step run row.

    Includes the step's resolved CLI flags (``--harness``, ``--model``,
    ``--effort``, mode flags, and step-specific options from *config*) so
    sub-runs display and re-run with their full executed parameters.
    """
    from . import cli_flow_util as _futil

    cfg = dict(config or {})
    if harness and not cfg.get("harness"):
        cfg["harness"] = harness

    def _with_flags(
        base: list[str],
        flag_spec: tuple[tuple[str, str, str], ...],
        *,
        harness_step: bool = False,
    ) -> list[str]:
        out = list(base)
        extra = _futil.flag_argv(cfg, *flag_spec) if flag_spec else []
        out.extend(extra)
        if harness_step:
            if cfg.get("terminal"):
                if "--terminal" not in out:
                    out.append("--terminal")
            elif cfg.get("launch", True) and not any(
                cfg.get(k) for k in ("preview", "dry_run", "terminal")
            ):
                if "--launch" not in out:
                    out.append("--launch")
        return out

    if kind == "start":
        return "start", _with_flags([flow_key] if flow_key else [], _futil.START_FLAGS, harness_step=True), "start"
    if kind == "review":
        return "review", _with_flags([flow_key] if flow_key else [], _futil.REVIEW_FLAGS, harness_step=True), "review"
    if kind == "fix_comments":
        base = [flow_key, "--fix-comments"] if flow_key else ["--fix-comments"]
        return "review", _with_flags(base, _futil.REVIEW_FLAGS, harness_step=True), "fix_comments"
    if kind == "sync":
        return "sync", _with_flags([flow_key] if flow_key else [], _futil.SYNC_FLAGS, harness_step=False), "sync"
    if kind == "action":
        base = ["run", action_label] + ([flow_key] if flow_key else [])
        return "action", _with_flags(base, _futil.ACTION_FLAGS, harness_step=True), "custom_action"
    if kind == "prodtest_plan":
        base = ["plan", flow_key] if flow_key else ["plan"]
        return "prodtest", _with_flags(base, _futil.PRODTEST_PLAN_FLAGS, harness_step=True), "prodtest_plan"
    if kind == "fix_ci":
        return "fix-ci", _with_flags([flow_key] if flow_key else [], _futil.FIX_CI_FLAGS, harness_step=True), "fix_ci"
    if kind == "cleanup":
        return "cleanup", _with_flags([flow_key] if flow_key else [], _futil.CLEANUP_FLAGS, harness_step=False), "cleanup"
    if kind == "release":
        return "release", _with_flags([flow_key] if flow_key else [], _futil.RELEASE_FLAGS, harness_step=False), "release"
    if kind == "prodtest_run":
        base = ["run", "--repo", flow_key] if flow_key else ["run"]
        return "prodtest", _with_flags(base, _futil.PRODTEST_RUN_FLAGS, harness_step=False), "prodtest_run"
    if kind == "rollback":
        base = ["apply", flow_key] if flow_key else ["apply"]
        return "rollback", _with_flags(base, _futil.ROLLBACK_FLAGS, harness_step=False), "rollback"
    if kind == "install":
        return "install", _with_flags([flow_key] if flow_key else [], _futil.INSTALL_FLAGS, harness_step=False), "install"
    return f"flow step {kind}", ([kind, flow_key] if flow_key else [kind]), "flow"


def _begin_step_run(fid: int, flow_key: str, kind: str, banner: str, *,
                    parent_run_id: int | None = None,
                    step_index: int | None = None,
                    action_label: str = "",
                    cmd_target: str | None = None,
                    config: dict | None = None,
                    harness_name: str = "",
                    retry_of_run_id: int | None = None,
                    attempt_number: int = 1,
                    continued_from_run_id: int | None = None) -> int:
    """Create the step's run row at step start (0 = not begun).

    Best effort: returns 0 when no DB exists or the insert fails.
    """
    import os as _os
    from . import store_sqlite as _sq
    try:
        db = _sq.db_path()
        if not db.exists():
            return 0
        cfg = config if isinstance(config, dict) else {}
        eff_harness = str(harness_name or cfg.get("harness") or "").strip()
        cmd, args, stype = _step_command_info(
            kind,
            cmd_target if cmd_target is not None else flow_key,
            action_label,
            config=cfg,
            harness=eff_harness,
        )
        _pid = _os.getpid()
        return _sq.insert_run(db, cmd, args,
                              None, state="running",
                              worktree_ref=flow_key or None,
                              harness_name=eff_harness,
                              initiator_command=cmd,
                              session_type=stype,
                              metadata={"origin": "flow-step", "flow_id": fid,
                                        "step": kind,
                                        "action_label": action_label,
                                        "pid": _pid,
                                        "pid_ticks": store._proc_start_ticks(_pid)},
                              output=[banner], flow_id=fid,
                              parent_run_id=parent_run_id,
                              step_index=step_index,
                              model_id=str(cfg.get("model") or ""),
                              effort=str(cfg.get("effort") or ""),
                              retry_of_run_id=retry_of_run_id,
                              attempt_number=attempt_number,
                              continued_from_run_id=continued_from_run_id)
    except Exception:
        return 0


def _begin_hook_run(fid: int, flow_key: str, phase: str, cmd_str: str, *,
                    parent_run_id: int | None = None,
                    retry_of_run_id: int | None = None,
                    attempt_number: int = 1) -> int:
    """Create a child run row for a flow-level pre/post_execution hook."""
    import os as _os
    from . import store_sqlite as _sq
    try:
        db = _sq.db_path()
        if not db.exists():
            return 0
        heading = phase.replace("_", "-")
        banner = f"{STEP_BAR}\n### {heading}\n{STEP_BAR}\n$ {cmd_str}"
        _pid = _os.getpid()
        return _sq.insert_run(
            db, "flow", [phase, cmd_str], None, state="running",
            worktree_ref=flow_key or None,
            initiator_command="flow",
            session_type=f"flow_{phase}",
            metadata={"origin": "flow-hook", "flow_id": fid,
                      "phase": phase, "command": cmd_str,
                      "pid": _pid,
                      "pid_ticks": store._proc_start_ticks(_pid)},
            output=[banner], flow_id=fid,
            parent_run_id=parent_run_id,
            step_index=None,
            retry_of_run_id=retry_of_run_id,
            attempt_number=attempt_number,
        )
    except Exception:
        return 0


def _latest_step_run_safe(fid: int, *, step_index: int | None = None,
                          session_type: str | None = None) -> dict | None:
    from . import store_sqlite as _sq
    try:
        db = _sq.db_path()
        if not db.exists():
            return None
        return _sq.latest_step_run(db, fid, step_index=step_index,
                                   session_type=session_type)
    except Exception:
        return None


def _infer_failure_phase(err: HarnessError, kind: str, rid: int) -> str:
    if getattr(err, "failure_phase", ""):
        return str(err.failure_phase)
    if kind in ("review", "fix_comments", "action", "prodtest_plan", "prodtest_run", "fix_ci", "start", "sync", "cleanup") and rid:
        try:
            from . import store_sqlite as _sq
            db = _sq.db_path()
            if db.exists():
                row = _sq.get_run(db, rid, include_deleted_worktrees=True)
                if row and (row.get("harness_name") or sf.has_resumable_session(row)):
                    return "harness"
        except Exception:
            pass
    return "deterministic"


def _step_result(kind: str, status: str, detail: str, child_rid: int | None) -> dict:
    """Build a step_results entry, attaching run_id when a child run row exists."""
    sr: dict = {"kind": kind, "status": status, "detail": detail}
    if child_rid:
        sr["run_id"] = f"db-{child_rid}"
    return sr


def _record_rollback_meta(rid: int, out: dict) -> None:
    """Persist rollback audit metadata onto a flow step's child run row."""
    if not rid or not isinstance(out, dict):
        return
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        if not db.exists():
            return
        keys = ("repo", "release_branch", "target_ref", "target_sha",
                "var_name", "raw", "pipeline_id", "pipeline_status", "web_url")
        patch = {k: out[k] for k in keys if k in out}
        if patch:
            _sq.set_run_metadata(db, rid, patch)
    except Exception:
        pass


def _finish_step_run(rid: int, exit_code: int, tail: list[str] | None = None,
                     state: str | None = None, failure_phase: str = "") -> None:
    """Finalize the step's run row (best effort, never raises).

    Non-zero exits normally mean failure, but a pause (exit 2) is a
    resumable hand-off to a human, not a failed step: callers pass
    ``state`` to record it as finished with that exit code. If the row
    was already finalized by `_run_harness()` with `WAITING_USER_RESPONSE`
    (state='finished', exit_code=2) or an existing failure, do not clobber
    it, but still backfill ``failure_phase`` when provided (#364). If an
    inner harness finished with exit_code=0 but the outer step
    subsequently failed (e.g. cleanup auto-fix/auto-sync succeeded and a
    later check or cancel failed the step), flip the row to failed and
    append the failure detail (#326).
    """
    if not rid:
        return
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        if not db.exists():
            return
        target_state = state or ("finished" if exit_code == 0 else "failed")
        existing = _sq.get_run(db, rid, include_deleted_worktrees=True)
        if existing is not None and existing.get("state") != "running":
            if failure_phase:
                _sq.set_run_failure_phase(db, rid, failure_phase)
            inner_zero_then_failed = (
                target_state == "failed"
                and existing.get("state") == "finished"
                and existing.get("exit_code") in (0, None)
            )
            if not inner_zero_then_failed:
                return
        if tail:
            _sq.update_run(db, rid, output=tail, append=True)
        _sq.finish_run(db, rid, target_state, exit_code=exit_code,
                       failure_phase=(failure_phase or None))
    except Exception:
        pass

_HARNESS_CASCADE_KEYS = ("harness", "model", "effort")


def _apply_cascade(steps: list[dict], cascade: dict, default_harness: str) -> None:
    """Apply top-level flow defaults/CLI overrides to each step's config.

    Steps set to Flow Default (``use_flow_default: True``, or legacy empty
    steps with no explicit harness/model/effort) inherit flow-level
    ``harness``, ``model``, and ``effort``. Steps with an explicit step-level
    selection (or ``use_flow_default: False``) keep their exact
    harness/model/effort untouched. Non-harness flags (``acp``, ``run_mode``)
    still cascade to every step.
    """
    if not cascade:
        return
    non_harness = {k: v for k, v in cascade.items()
                   if k not in _HARNESS_CASCADE_KEYS}
    for s in steps:
        cfg = s.setdefault("config", {})
        if sf.is_flow_default_step(cfg):
            if ("harness" in cascade
                    and str(cfg.get("harness") or "").strip() != str(cascade["harness"]).strip()):
                cfg.pop("model", None)
                cfg.pop("effort", None)
            cfg.update(cascade)
        elif non_harness:
            cfg.update(non_harness)


def _resolve_flow_notify_uri(
    notify_orchestrator: str | None,
    parent_run_id: int | None,
    fallback_parent_run_id: int | None = None,
) -> str:
    import os as _os

    uri = (notify_orchestrator or "").strip() or (_os.environ.get("WORKAGENT_ORCHESTRATOR_URI") or "").strip()
    if uri:
        return uri
    for rid in (parent_run_id, fallback_parent_run_id):
        if rid:
            try:
                from .orchestrator_uri import resolve_orchestrator_uri_from_run as _res_uri

                resolved = _res_uri(int(rid)) or ""
                if resolved:
                    return resolved
            except Exception:
                continue
    return ""


def _flow_notify_context(
    flow_row: dict | None,
    *,
    repo_entries: list[tuple[str, str]] | None = None,
    workspace: str = "",
) -> tuple[list[tuple[str, str]], str]:
    snap = (flow_row or {}).get("repo_snapshot")
    repo_name = str(snap.get("repo") or "").strip() if isinstance(snap, dict) else ""
    wt_ref = str((flow_row or {}).get("worktree_ref") or "").strip()
    ws = (workspace or "").strip()
    if wt_ref:
        try:
            link = store.load_links(include_deleted=True).get(wt_ref, {})
            if isinstance(link, dict):
                if not ws:
                    ws = str(link.get("worktree") or "").strip()
                if not repo_name:
                    repo_name = str(link.get("repo") or "").strip()
        except Exception:
            pass
    entries = repo_entries
    if entries is None:
        if repo_name:
            path = ""
            try:
                info = store.load_repos().get(repo_name, {})
                if isinstance(info, dict):
                    path = str(info.get("path") or "").strip()
            except Exception:
                path = ""
            entries = [(repo_name, path)]
            if not ws and path:
                ws = path
        else:
            entries = []
    return entries, ws


def _resolve_flow_pr_url(flow_row: dict | None) -> str:
    snap = (flow_row or {}).get("repo_snapshot")
    snap_repo = str(snap.get("repo") or "").strip() if isinstance(snap, dict) else ""
    wt_ref = str((flow_row or {}).get("worktree_ref") or "").strip()
    if wt_ref:
        link: dict = {}
        try:
            loaded = store.load_links(include_inactive=True, include_deleted=True).get(wt_ref, {})
            if isinstance(loaded, dict):
                link = loaded
        except Exception:
            link = {}
        pr_url = str(link.get("pr_url") or "").strip()
        if pr_url:
            return pr_url
        branch = str(link.get("branch") or "").strip()
        repo = str(link.get("repo") or snap_repo or "").strip()
        if branch:
            try:
                entry = store.lookup_pr_cache(branch, repo=repo)
                pr = entry.get("pr") if isinstance(entry, dict) else None
                if isinstance(pr, dict) and pr.get("url"):
                    return str(pr["url"]).strip()
            except Exception:
                pass
    if isinstance(snap, dict):
        last_rel = snap.get("last_release")
        if isinstance(last_rel, dict) and last_rel.get("mr_url"):
            return str(last_rel["mr_url"]).strip()
    return ""


def _resolve_flow_step_label(flow_row: dict | None, *, event: str) -> str:
    if not isinstance(flow_row, dict):
        return ""
    step_results = flow_row.get("step_results")
    cur_step = flow_row.get("current_step")
    if isinstance(step_results, list) and step_results:
        if event != "done":
            for idx in range(len(step_results) - 1, -1, -1):
                sr = step_results[idx]
                if isinstance(sr, dict) and str(sr.get("status") or "").lower() in ("failed", "error", "timeout"):
                    kind = str(sr.get("kind") or "").strip()
                    if kind:
                        return f"{kind} (step {idx})"
            if cur_step is not None:
                return f"step {cur_step}"
        if isinstance(step_results[-1], dict):
            kind = str(step_results[-1].get("kind") or "").strip()
            if kind:
                return kind
    if cur_step is not None:
        return f"step {cur_step}"
    return ""


def _build_flow_notify_summary(
    *,
    flow_id: int,
    event: str,
    worktree_ref: str = "",
    step: str = "",
    exit_code: int | None = None,
    error: str = "",
) -> str:
    prefix = f"flow #{flow_id}"
    if worktree_ref:
        prefix += f" ({worktree_ref})"
    if step:
        prefix += f" [{step}]"
    if event == "done":
        text = f"{prefix} done"
    else:
        suffix = f" (exit {int(exit_code)})" if exit_code is not None else ""
        first_err = _compact_single_line(error)
        text = f"{prefix} {event}{suffix}: {first_err}" if first_err else f"{prefix} {event}{suffix}"
    return _compact_single_line(text, max_len=200)


def _merge_flow_repo_snapshot(fid: int, flow: dict, updates: dict[str, Any]) -> dict:
    """Merge *updates* into the flow's existing repo_snapshot, preserving sibling keys."""
    cur_row = store.get_flow(fid, include_deleted_worktrees=True) or flow
    cur_snap = cur_row.get("repo_snapshot") if isinstance(cur_row, dict) else None
    merged = dict(cur_snap) if isinstance(cur_snap, dict) else {}
    merged.update(updates)
    store.update_flow(fid, repo_snapshot=merged)
    return store.get_flow(fid, include_deleted_worktrees=True) or {**flow, "repo_snapshot": merged}


def _maybe_emit_flow_notification(
    flow_id: int,
    *,
    event: str,
    notify_uri: str | None = None,
    notify_on: str | None = None,
    error: str = "",
    timeout_kind: str = "",
    run_id: int | None = None,
    step: str = "",
    exit_code: int | None = None,
    url: str = "",
    summary: str = "",
    repo_entries: list[tuple[str, str]] | None = None,
    workspace: str = "",
) -> dict | None:
    """Emit a standalone flow lifecycle notification unless suppressed by a parent pipeline."""
    import os as _os

    if (_os.environ.get("WORKAGENT_PIPELINE_ID") or "").strip():
        return None
    try:
        from . import notify_service as _ns

        if notify_on and notify_on.strip():
            enabled = {t.strip() for t in notify_on.split(",") if t.strip()}
        else:
            enabled = set(_ns.DEFAULT_NOTIFY_ON)
        if event not in enabled:
            return None

        _flow_row = None
        try:
            _flow_row = store.get_flow(int(flow_id), include_deleted_worktrees=True)
        except Exception:
            _flow_row = None

        existing_uri = (notify_uri or "").strip()
        if not existing_uri and isinstance(_flow_row, dict):
            _snap = _flow_row.get("repo_snapshot")
            if isinstance(_snap, dict):
                existing_uri = str(_snap.get("notify_orchestrator_uri") or "").strip()

        resolved_repos, resolved_workspace = _flow_notify_context(
            _flow_row,
            repo_entries=repo_entries,
            workspace=workspace,
        )

        def _persist(new_uri: str) -> None:
            _cur_row = store.get_flow(int(flow_id), include_deleted_worktrees=True)
            _snap = dict((_cur_row or {}).get("repo_snapshot") or {})
            _snap["notify_orchestrator_uri"] = new_uri
            store.update_flow(int(flow_id), repo_snapshot=_snap)

        uri = _ns.resolve_or_auto_mint_orchestrator_uri(
            existing_uri=existing_uri,
            parent_run_id=int(run_id) if run_id else None,
            flow_id=int(flow_id),
            event=event,
            enabled_events=enabled,
            scope=f"flow-{int(flow_id)}",
            repo_entries=resolved_repos,
            workspace=resolved_workspace,
            persist_fn=_persist,
        )
        if not uri:
            return None
        wt_ref = str((_flow_row or {}).get("worktree_ref") or "").strip()
        eff_step = (step or "").strip() or _resolve_flow_step_label(_flow_row, event=event)
        eff_url = (url or "").strip() or _resolve_flow_pr_url(_flow_row)
        eff_summary = (summary or "").strip() or _build_flow_notify_summary(
            flow_id=int(flow_id),
            event=event,
            worktree_ref=wt_ref,
            step=eff_step,
            exit_code=exit_code,
            error=error,
        )
        msg, payload = _ns.build_engine_notification_payload(
            event=event,
            flow_id=int(flow_id),
            run_id=int(run_id) if run_id else None,
            worktree_ref=wt_ref,
            step=eff_step,
            exit_code=exit_code,
            url=eff_url,
            timeout_kind=timeout_kind,
            error=error,
            summary=eff_summary,
        )
        return _ns.dispatch_notification_async(
            uri=uri,
            event=event,
            message=msg,
            metadata=payload,
            source="engine",
            flow_id=int(flow_id),
            run_id=int(run_id) if run_id else None,
        )
    except Exception:
        return None


@flow_app.command("run")
@_catch_harness_errors
def flow_run(
    template: Optional[str] = typer.Argument(None, help="Flow template label (required unless --resume is passed)."),
    ref: Optional[str] = typer.Argument(None, autocompletion=_complete_refs, help="Issue ref or worktree key/branch/path (required unless --resume is passed)."),
    resume_id: Optional[int] = typer.Option(None, "--resume", help="Resume an existing flow by ID (template and ref default to the stored flow row)."),
    from_step: Optional[int] = typer.Option(None, "--from-step", help="0-indexed step to start from with --resume (preserves steps < N, clears >= N)."),
    steps_override: Optional[str] = typer.Option(None, "--steps", help="Full launch-time step chain as JSON (replaces the template chain for this run, or updates effective_steps on --resume)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print the resolved chain without executing."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    harness: Optional[str] = typer.Option(None, "--harness", help="Coding harness name (e.g. agy; default: configured default)."),
    run_mode: Optional[str] = typer.Option(None, "--run-mode", help="Run mode: preview|headless|terminal (default: derived from --launch/--terminal; Web AI harnesses default to headless)."),
    model: Optional[str] = typer.Option(None, "--model", help="Model id (ACP-discovered; non-ACP harnesses pass --model through when supported)."),
    effort: Optional[str] = typer.Option(None, "--effort", help="Effort level (ACP-discovered; non-ACP harnesses pass --effort through when supported)."),
    no_auto_register: bool = typer.Option(False, "--no-auto-register", help="Do not auto-register a worktree when ref is an unlinked PR/MR."),
    prompt: Optional[str] = typer.Option(None, "--prompt", help="Follow-up prompt for interactive harness-session resume (requires --resume; conflicts with --fresh-retry)."),
    fresh_retry: bool = typer.Option(False, "--fresh-retry", help="Force a fresh retry attempt instead of resuming the previous harness session (requires --resume)."),
    mark_step_done: bool = typer.Option(False, "--mark-step-done", help="Mark the current paused step done and continue from the next step (requires --resume)."),
    notify_orchestrator: Optional[str] = typer.Option(None, "--notify-orchestrator", help="Orchestrator URI for standalone flow notifications (suppressed inside pipelines)."),
    notify_on: Optional[str] = typer.Option(None, "--notify-on", help="Comma-separated events for standalone flow notifications."),
    step_timeout: Optional[str] = typer.Option(None, "--step-timeout", help="Optional step wall-clock watchdog timeout (e.g. 60m, 0 to disable)."),
) -> None:
    """Run a flow template against an issue ref or worktree."""
    # Direct Python callers (e.g. cli_message) may omit Typer Option defaults.
    notify_orchestrator = notify_orchestrator if isinstance(notify_orchestrator, str) else None
    notify_on = notify_on if isinstance(notify_on, str) else None
    step_timeout = step_timeout if isinstance(step_timeout, str) else None
    mark_step_done = bool(mark_step_done) if isinstance(mark_step_done, bool) else False
    if notify_orchestrator and notify_orchestrator.strip():
        from .orchestrator_uri import OrchestratorUriError as _UriErr, parse_orchestrator_uri as _parse_uri

        try:
            notify_orchestrator = _parse_uri(notify_orchestrator).canonical
        except _UriErr as _exc:
            _fail(f"invalid --notify-orchestrator {notify_orchestrator!r}: {_exc}", EXIT_USAGE)
    if notify_on and notify_on.strip():
        from .notify_service import VALID_NOTIFY_EVENTS as _VALID_NOTIFY_EVENTS

        _notify_tokens = [t.strip() for t in notify_on.split(",") if t.strip()]
        _bad_events = [t for t in _notify_tokens if t not in _VALID_NOTIFY_EVENTS]
        if not _notify_tokens:
            _fail("invalid --notify-on: must specify at least one event", EXIT_USAGE)
        if _bad_events:
            _fail(f"invalid --notify-on event(s): {', '.join(_bad_events)}", EXIT_USAGE)
    _step_timeout_s: int | None = None
    if step_timeout:
        from .pipeline_watchdog import parse_duration_seconds as _parse_dur

        try:
            _step_timeout_s = _parse_dur(step_timeout)
        except ValueError as _exc:
            _fail(f"invalid --step-timeout {step_timeout!r}: {_exc}", EXIT_USAGE)
    if harness:
        from . import backend
        backend.get_harness(harness)
    if from_step is not None and resume_id is None:
        _fail("--from-step requires --resume <flow_id>", EXIT_USAGE)
    if prompt is not None and resume_id is None:
        _fail("--prompt requires --resume <flow_id>", EXIT_USAGE)
    if fresh_retry and resume_id is None:
        _fail("--fresh-retry requires --resume <flow_id>", EXIT_USAGE)
    if prompt is not None and fresh_retry:
        _fail("--prompt cannot be combined with --fresh-retry", EXIT_USAGE)
    if mark_step_done and resume_id is None:
        _fail("--mark-step-done requires --resume <flow_id>", EXIT_USAGE)
    if mark_step_done and from_step is not None:
        _fail("--mark-step-done cannot be combined with --from-step", EXIT_USAGE)
    if mark_step_done and fresh_retry:
        _fail("--mark-step-done cannot be combined with --fresh-retry", EXIT_USAGE)
    if mark_step_done and prompt is not None:
        _fail("--mark-step-done cannot be combined with --prompt", EXIT_USAGE)
    flow: dict | None = None
    flow_is_resumed = False
    if resume_id is not None:
        flow = store.get_flow(resume_id, include_deleted_worktrees=True)
        if flow is None:
            _fail(f"unknown flow id: {resume_id!r}", EXIT_USAGE)
        assert flow is not None
        flow_is_resumed = True
        if not template:
            template = str(flow.get("template_label") or "")
        if not ref:
            snap = flow.get("repo_snapshot") or {}
            ref = str(flow.get("worktree_ref") or (snap.get("launch_ref") if isinstance(snap, dict) else "") or "")
        if not ref:
            _fail(f"flow {resume_id} has no stored worktree or launch ref — pass <ref>", EXIT_USAGE)
    elif not template or not ref:
        _fail("flow run requires <template> <ref> (or pass --resume <flow_id>)", EXIT_USAGE)
    assert template is not None and ref is not None
    tpl = store.get_template(template)
    if tpl is None and template == "_inline" and (
        steps_override or (flow is not None and flow.get("effective_steps"))
    ):
        tpl = {"label": "_inline", "name": "Inline", "steps": [], "pre_execution": "", "post_execution": ""}
    if tpl is None:
        _fail(f"unknown flow template: {template!r}", EXIT_USAGE)
    assert tpl is not None
    if steps_override:
        try:
            base = json.loads(steps_override)
        except json.JSONDecodeError as e:
            _fail(f"--steps is not valid JSON: {e}", EXIT_USAGE)
    elif flow is not None and flow.get("effective_steps"):
        base = flow["effective_steps"]
    else:
        base = tpl.get("steps") or []
    try:
        steps = sf.validate_template(base, get_action=store.get_action)
    except HarnessError as e:
        _fail(f"--steps invalid: {e}", EXIT_USAGE)
    merged_steps = [{**s, "config": dict(s.get("config") or {})} for s in steps]
    _default_harness = store.default_harness()
    tpl_harness = str(tpl.get("default_harness") or "").strip() or None
    tpl_model = str(tpl.get("default_model") or "").strip() or None
    tpl_effort = str(tpl.get("default_effort") or "").strip() or None
    eff_harness = harness or tpl_harness
    if harness and ((tpl_harness and harness != tpl_harness)
                    or (not tpl_harness and harness != _default_harness)):
        tpl_model = None
        tpl_effort = None
    eff_model = model if model is not None else tpl_model
    eff_effort = effort if effort is not None else tpl_effort
    if isinstance(run_mode, str) and run_mode.strip():
        _rm = run_mode.strip().lower()
        if _rm not in ("preview", "headless", "terminal"):
            _fail(f"bad --run-mode {run_mode!r}: use preview, headless, or terminal", EXIT_USAGE)
        run_mode = _rm
    _cascade = {"harness": eff_harness,
                "run_mode": run_mode, "model": eff_model, "effort": eff_effort}
    _cascade = {k: v for k, v in _cascade.items()
                if v is not None and v is not False}
    _apply_cascade(merged_steps, _cascade, eff_harness or _default_harness)
    for s in merged_steps:
        s["config"] = _futil.normalize_config(s.get("config") or {})
    # Fail fast on per-run overrides (before any flow row exists): banned
    # shortcut/cleanup flags rejected via the shared keys+values scanner.
    for step in merged_steps:
        hit = _futil.has_banned(step.get("config") or {}, sf._BANNED_STEP_FLAGS)
        if hit:
            _fail(f"{hit!r} is rejected inside flows — use an explicit "
                  f"'fix_comments' step", EXIT_USAGE)
        if step["kind"] == "cleanup":
            hit = _futil.has_banned(step.get("config") or {}, sf._BANNED_CLEANUP_FLAGS)
            if hit:
                _fail(f"{hit!r} is rejected in cleanup steps — fixed to squash + soft-delete",
                      EXIT_USAGE)
    try:
        merged_steps = sf.validate_template(merged_steps, get_action=store.get_action)
    except HarnessError as e:
        _fail(f"--steps invalid: {e}", EXIT_USAGE)
    orig_flow_status = str(flow.get("status") or "") if flow is not None else ""
    post_exec_only_resume = False
    deferred_pre_resume = False
    deferred_pre_all_done = False
    if flow_is_resumed and from_step is None and flow is not None:
        _raw_sr = list(flow.get("step_results") or [])
        _non_hook_sr = [
            r for r in _raw_sr
            if r.get("kind") not in ("pre_execution", "post_execution")
        ]
        _all_steps_done = (
            len(_non_hook_sr) == len(merged_steps)
            and all(r.get("status") in ("ok", "done", "skipped") for r in _non_hook_sr)
        )
        if (
            _raw_sr
            and isinstance(_raw_sr[-1], dict)
            and _raw_sr[-1].get("kind") == "pre_execution"
            and _raw_sr[-1].get("status") == "failed"
        ):
            deferred_pre_resume = True
            deferred_pre_all_done = _all_steps_done
        elif (
            _raw_sr
            and isinstance(_raw_sr[-1], dict)
            and _raw_sr[-1].get("kind") == "post_execution"
            and _raw_sr[-1].get("status") == "failed"
        ):
            if _all_steps_done:
                post_exec_only_resume = True
    mark_done_idx: int | None = None
    if mark_step_done and flow is not None:
        if orig_flow_status != "paused":
            _fail(
                f"--mark-step-done requires a paused flow (flow {resume_id} is {orig_flow_status!r})",
                EXIT_USAGE,
            )
        mark_done_idx = _resume_start_step(flow, len(merged_steps))
        start_idx = mark_done_idx + 1
    elif from_step is not None:
        if from_step < 0 or from_step >= len(merged_steps):
            _fail(f"--from-step {from_step} out of range (0..{len(merged_steps) - 1})", EXIT_USAGE)
        start_idx = from_step
    elif post_exec_only_resume or deferred_pre_all_done:
        start_idx = len(merged_steps)
    elif flow is not None:
        start_idx = _resume_start_step(flow, len(merged_steps))
    else:
        start_idx = 0
    if dry_run:
        payload: dict = {"template": tpl["label"], "ref": ref,
                         "chain": merged_steps}
        if resume_id is not None:
            payload["resume"] = resume_id
            payload["from_step"] = start_idx
        _print_result(payload, json_output)
        return
    first_start = next((s for s in merged_steps if s["kind"] == "start"), None)
    start_repo_raw = str(((first_start or {}).get("config") or {}).get("repo", "") or "").strip()
    try:
        key, entry, parsed = (_resolve_ref(ref, target_repo=start_repo_raw)
                              if start_repo_raw else _resolve_ref(ref))
    except TypeError:
        key, entry, parsed = _resolve_ref(ref)
    except (typer.Exit, SystemExit):
        if merged_steps and merged_steps[0].get("kind") in ("rollback", "install"):
            key, entry, parsed = "", {}, None
        else:
            raise
    if key and start_repo_raw and not (parsed and parsed.get("repo")):
        if not _futil.entry_matches_repo(entry or {}, start_repo_raw):
            # ref matched an existing worktree in a different repo (e.g.
            # Jira issue IPG-1163 already linked to projectx while launching
            # a start step with --repo ap-ipg). Clear it so flow_run and its
            # run rows don't hijack the unrelated repo's worktree (#324).
            key, entry = "", {}
    if not key and parsed is not None and parsed.get("kind") in ("pr", "mr"):
        if no_auto_register:
            _fail(f"no linked state for {ref}", EXIT_USAGE)
        from . import cli_review as _cr
        key, entry = _cr.auto_register_pr_worktree(ref, parsed, yes=True)
    if (
        not key
        and not any(s["kind"] == "start" for s in merged_steps)
        and not (merged_steps and merged_steps[0].get("kind") in ("rollback", "install"))
    ):
        _fail(f"no linked worktree for {ref}", EXIT_USAGE)
    if flow is None:
        snap: dict = {"launch_ref": ref}
        # Templates without a start step (e.g. cleanup_release) never hit
        # the start-step backfill below — seed repo info from the resolved
        # link up front so the release step finds it (deleted row included:
        # resume after cleanup soft-delete still needs the repo name).
        link = entry or store.load_links(include_deleted=True).get(key, {})
        repo = str((link or {}).get("repo", "") or "")
        if not repo and merged_steps and merged_steps[0].get("kind") in ("rollback", "install"):
            first_kind = merged_steps[0].get("kind")
            registry = store.load_repos()
            if ref in registry:
                repo = ref
            else:
                for rname, rinfo in registry.items():
                    try:
                        if Path(str(rinfo.get("path") or "")).resolve() == Path(ref).resolve():
                            repo = rname
                            break
                    except OSError:
                        continue
            if not repo:
                _fail(f"{first_kind} flow target {ref!r} is not a registered repo or linked worktree", EXIT_USAGE)
        if repo:
            info = store.load_repos().get(repo, {})
            snap = {"repo": repo, "launch_ref": ref, "default_branch": str(
                info.get("default_branch", "") or ""),
                "release_branch": str(info.get("release_branch", "") or "")}
        flow = store.create_flow(template_label=tpl["label"], worktree_ref=key,
                                 repo_snapshot=snap,
                                 effective_steps=merged_steps)
    fid = flow["id"]
    if not (flow.get("repo_snapshot") or {}).get("repo"):
        # Pre-fix rows (flow 26) carry {'launch_ref'} only — repair on
        # resume from the deleted-aware link row instead of failing.
        link = entry or store.load_links(include_deleted=True).get(key, {})
        repo = str((link or {}).get("repo", "") or "")
        if repo:
            info = store.load_repos().get(repo, {})
            flow = _merge_flow_repo_snapshot(
                fid,
                flow,
                {
                    "repo": repo,
                    "launch_ref": ref,
                    "default_branch": str(info.get("default_branch", "") or ""),
                    "release_branch": str(info.get("release_branch", "") or ""),
                },
            )
    import contextlib as _contextlib
    import os as _os
    import signal as _signal
    import sys as _sys
    from .cli_harness import _ADOPT_RUN_ID
    from .run_events_writer import STEP_MARKER_PREFIX as _STEP_MARKER, tee_stdio_to_db as _tee_stdio
    _flow_terminal = False
    _flow_paused = False
    _notify_emitted = False
    _flow_started = False
    _deferred_service_restart = False
    wt_path = ""
    _last_step_error = ""
    _last_step_is_timeout = False
    _prev_step_timeout_env = _os.environ.get("WORKAGENT_FLOW_STEP_TIMEOUT_S")
    _set_step_timeout_env = False
    _prev_auto_fix_bug_env = _os.environ.get("WORKAGENT_AUTO_FIX_BUG_ID")
    _set_auto_fix_bug_env = False
    if (flow or {}).get("origin") == "auto_fix_tool_bug" and (flow or {}).get("source_bug_id"):
        _os.environ["WORKAGENT_AUTO_FIX_BUG_ID"] = str(flow["source_bug_id"])
        _set_auto_fix_bug_env = True
    _flow_parent_rid: int | None = None
    _env_parent_rid: int | None = None
    _standalone_top_rid: int | None = None
    _standalone_db = None
    _top_exit_code: int = 0
    _top_state: str = "finished"
    _tee_stack = _contextlib.ExitStack()
    _prev_sigterm = None

    def _on_sigterm(_signum, _frame):
        raise SystemExit(128 + _signal.SIGTERM)

    try:
        _prev_sigterm = _signal.signal(_signal.SIGTERM, _on_sigterm)
    except (ValueError, OSError):
        _prev_sigterm = None

    current = start_idx
    raw_results = list(flow.get("step_results") or [])
    # Preserve results strictly before current to keep step_results aligned 1:1
    # with effective_steps; mark any bypassed failed/paused step as skipped (#317, #328).
    non_hook = [
        r for r in raw_results
        if r.get("kind") not in ("pre_execution", "post_execution")
    ]
    results = [
        {**r, "status": "skipped"} if r.get("status") in ("failed", "paused") else r
        for r in non_hook[:current]
    ]
    if mark_done_idx is not None and mark_done_idx < len(merged_steps):
        if mark_done_idx < len(results):
            _prev_r = dict(results[mark_done_idx])
            _prev_r["status"] = "ok"
            _prev_r["detail"] = "marked done (--mark-step-done)"
            results[mark_done_idx] = _prev_r
        else:
            while len(results) < mark_done_idx:
                results.append({
                    "kind": merged_steps[len(results)]["kind"],
                    "status": "skipped",
                    "detail": "skipped (--mark-step-done)",
                })
            results.append({
                "kind": merged_steps[mark_done_idx]["kind"],
                "status": "ok",
                "detail": "marked done (--mark-step-done)",
            })
        try:
            _prev_md = _latest_step_run_safe(fid, step_index=mark_done_idx)
            if _prev_md and _prev_md.get("id"):
                from . import store_sqlite as _sq_md
                _db_md = _sq_md.db_path()
                if _db_md.exists():
                    _sq_md.finish_run(_db_md, int(_prev_md["id"]), "finished", exit_code=0)
        except Exception:
            pass
    for i in range(len(results), current):
        results.append({
            "kind": merged_steps[i]["kind"],
            "status": "skipped",
            "detail": "skipped (--from-step)",
        })
    try:
        if _step_timeout_s is not None:
            if _step_timeout_s > 0:
                _os.environ["WORKAGENT_FLOW_STEP_TIMEOUT_S"] = str(_step_timeout_s)
            else:
                _os.environ.pop("WORKAGENT_FLOW_STEP_TIMEOUT_S", None)
            _set_step_timeout_env = True
        update_fields: dict = {"status": "running"}
        if flow_is_resumed and any(s["kind"] == "start" for s in merged_steps[:current]):
            key, adopted = _futil.adopt_skipped_start_key(_resolve_ref, ref, key)
            if adopted:
                entry = adopted
            if key and (adopted or key != (flow.get("worktree_ref") or "")):
                update_fields["worktree_ref"] = key
            try:
                _futil.backfill_terminal_transcripts(fid, key, ref)
            except Exception:
                pass
        elif flow_is_resumed and key and key != (flow.get("worktree_ref") or ""):
            update_fields["worktree_ref"] = key
        if flow_is_resumed or results != raw_results or current != int(flow.get("current_step") or 0):
            update_fields["current_step"] = current
            update_fields["step_results"] = results
        if flow_is_resumed and steps_override:
            update_fields["effective_steps"] = merged_steps
        store.update_flow(fid, **update_fields)
        _flow_started = True
        _explicit_run_id: int | None = None
        _raw_run_id = (_os.environ.get("WORKAGENT_RUN_ID") or "").strip()
        if _raw_run_id:
            try:
                _v = int(_raw_run_id)
                if _v > 0:
                    _explicit_run_id = _v
            except ValueError:
                pass
        _raw_parent_id = (_os.environ.get("WORKAGENT_PARENT_RUN_ID") or "").strip()
        if _raw_parent_id:
            try:
                _pv = int(_raw_parent_id)
                if _pv > 0:
                    _env_parent_rid = _pv
            except ValueError:
                pass
        if _explicit_run_id is not None:
            _flow_parent_rid = _explicit_run_id
            try:
                from . import store_sqlite as _sq
                _db = _sq.db_path()
                if _db.exists():
                    with _sq.connect(_db) as _conn:
                        _conn.execute("UPDATE runs SET flow_id = ? WHERE id = ?", (fid, _explicit_run_id))
                        if key:
                            _conn.execute(
                                "UPDATE runs SET worktree_ref = ? "
                                "WHERE id = ? AND (worktree_ref IS NULL OR worktree_ref = '') "
                                "AND EXISTS (SELECT 1 FROM worktrees WHERE ref_key = ?)",
                                (key, _explicit_run_id, key),
                            )
            except Exception:
                pass
        else:
            try:
                from . import store_sqlite as _sq
                _db = _sq.db_path()
                if _db.exists():
                    _top_args = ["run", tpl["label"]] + ([ref] if ref else [])
                    _pid = _os.getpid()
                    _standalone_top_rid = _sq.insert_run(
                        _db, "flow", _top_args, None,
                        worktree_ref=key or None,
                        initiator_command="flow",
                        session_type="flow",
                        metadata={"origin": "cli-flow", "flow_id": fid,
                                  "template": tpl["label"],
                                  "pid": _pid,
                                  "pid_ticks": store._proc_start_ticks(_pid)},
                        state="running",
                        output=[f"$ workagent flow {shlex.join(_top_args)}".strip()],
                        flow_id=fid,
                    )
                    _flow_parent_rid = _standalone_top_rid
                    _standalone_db = _db
            except Exception:
                _standalone_top_rid = None
        _eager_run_id: int | None = _standalone_top_rid or _explicit_run_id
        store.link_active_pipeline_item(flow_id=int(fid), run_id=_eager_run_id, only_if_unset=True)
        if _standalone_top_rid and _standalone_db is not None:
            _tee_stack.enter_context(_tee_stdio(_standalone_db, _standalone_top_rid))
        def _run_flow_hook(phase: str, cmd_str: str, wt_dir: str) -> None:
            nonlocal _flow_terminal
            heading = phase.replace("_", "-")
            prev_hook = _latest_step_run_safe(fid, session_type=f"flow_{phase}")
            hook_retry_of = int(prev_hook["id"]) if prev_hook else None
            hook_attempt = (int(prev_hook.get("attempt_number") or 1) + 1) if prev_hook else 1
            hook_key = _flow_child_key(key, ref, entry)
            hook_rid = _begin_hook_run(
                fid, hook_key, phase, cmd_str,
                parent_run_id=_flow_parent_rid,
                retry_of_run_id=hook_retry_of,
                attempt_number=hook_attempt,
            )
            if hook_rid:
                print(f"{_STEP_MARKER}{hook_rid}", file=_sys.stderr, flush=True)
            try:
                eprint(f"{STEP_BAR}\n### {heading}\n{STEP_BAR}\n$ {cmd_str}")
                _run_repo_command(tpl["label"], heading, cmd_str, wt_dir)
                eprint(f"--- {heading} ok (exit 0)\n{STEP_BAR}")
                _finish_step_run(hook_rid, 0, [f"--- {heading} ok (exit 0)\n{STEP_BAR}"])
            except HarnessError as e:
                _finish_step_run(hook_rid, e.exit_code, [f"{heading} failed: {e}"],
                                 failure_phase=phase)
                store.update_flow(fid, status="failed",
                                  step_results=results + [_step_result(phase, "failed", str(e), hook_rid)])
                _flow_terminal = True
                _fail(f"{heading} failed: {e}", EXIT_GENERAL)
            finally:
                if hook_rid:
                    print(_STEP_MARKER, file=_sys.stderr, flush=True)

        pre = (tpl.get("pre_execution") or "").strip()
        wt_path = str((entry or {}).get("worktree", "") or "")
        if pre and (current == 0 or deferred_pre_resume):
            pre_wt = wt_path or (
                str(((store.load_links().get(key, {}) or {}).get("worktree", "")) or "")
                if key else ""
            )
            if key and pre_wt:
                wt_path = pre_wt
                _run_flow_hook("pre_execution", pre, pre_wt)
            # No worktree yet for issue flows: skip pre until step 0 lands
        with _flock.SequentialStepLock() as seq_lock:
            for idx in range(current, len(merged_steps)):
                step = merged_steps[idx]
                kind = step["kind"]
                exec_mode = str(step.get("execution_mode") or sf.default_execution_mode(kind)).lower()
                if exec_mode == "parallel":
                    seq_lock.release()
                else:
                    _lock_scope = _canonical_lock_scope(
                        str((flow.get("repo_snapshot") or {}).get("repo", "") or "")
                        or str((entry or {}).get("repo", "") or "")
                        or "global"
                    )
                    seq_lock.acquire(
                        _lock_scope,
                        on_wait=lambda sc: eprint(
                            f"waiting for sequential execution lock ({sc})…"),
                        on_acquired=lambda sc: eprint(
                            f"acquired sequential execution lock ({sc})"),
                    )
                config = step.get("config") or {}
                step_harness = str(config.get("harness") or "") or store.default_harness()
                label = str(step.get("action_label") or "")
                child_key = _flow_child_key(key, ref, entry)
                banner = _step_title(idx, kind, label)
                retry_of_rid: int | None = None
                continued_from_rid: int | None = None
                attempt_num = 1
                resume_session_mode = False
                if flow_is_resumed and idx >= start_idx:
                    prev_run = _latest_step_run_safe(fid, step_index=idx)
                    if prev_run is not None:
                        prev_phase = str(prev_run.get("failure_phase") or "")
                        prev_resumable = sf.has_resumable_session(prev_run)
                        if (
                            idx == start_idx
                            and from_step is None
                            and not fresh_retry
                            and kind not in sf.COMPOSITE_STEP_KINDS
                            and prev_resumable
                            and (
                                (orig_flow_status == "failed" and prev_phase == "harness")
                                or (orig_flow_status == "paused" and prev_phase in ("", "harness"))
                            )
                        ):
                            resume_session_mode = True
                            continued_from_rid = int(prev_run["id"])
                            attempt_num = int(prev_run.get("attempt_number") or 1)
                        else:
                            retry_of_rid = int(prev_run["id"])
                            attempt_num = int(prev_run.get("attempt_number") or 1) + 1
                _step_cmd_target = (
                    str((flow.get("repo_snapshot") or {}).get("repo") or "")
                    if kind in ("rollback", "install")
                    else (
                        str((flow.get("repo_snapshot") or {}).get("repo") or "")
                        or (child_key or key or ref)
                    ) if kind == "prodtest_run"
                    else (child_key or key or ref)
                )
                child_rid = _begin_step_run(
                    fid, child_key, kind, banner,
                    parent_run_id=_flow_parent_rid,
                    step_index=idx,
                    action_label=label,
                    cmd_target=_step_cmd_target,
                    config=config,
                    harness_name=step_harness if kind in (
                        "start", "review", "fix_comments", "sync", "action",
                        "prodtest_plan", "fix_ci", "cleanup", "release", "prodtest_run",
                    ) else "",
                    retry_of_run_id=retry_of_rid,
                    attempt_number=attempt_num,
                    continued_from_run_id=continued_from_rid,
                )
                if child_rid:
                    print(f"{_STEP_MARKER}{child_rid}", file=_sys.stderr, flush=True)
                eprint(banner)
                _prev_flow_env = _os.environ.get("WORKAGENT_FLOW_ID")
                _prev_parent_env = _os.environ.get("WORKAGENT_PARENT_RUN_ID")
                _prev_step_env = _os.environ.get("WORKAGENT_STEP_INDEX")
                _prev_step_rid_env = _os.environ.get("WORKAGENT_STEP_RUN_ID")
                _prev_auto_cont_env = _os.environ.get("WORKAGENT_STEP_AUTO_CONTINUE")
                _prev_tmux_env = _os.environ.get("WORKAGENT_STEP_TMUX")
                _prev_next_kind_env = _os.environ.get("WORKAGENT_STEP_NEXT_KIND")
                _prev_total_steps_env = _os.environ.get("WORKAGENT_FLOW_TOTAL_STEPS")
                _prev_flow_key_env = _os.environ.get("WORKAGENT_FLOW_KEY")
                _prev_flow_ref_env = _os.environ.get("WORKAGENT_FLOW_REF")
                _step_parent_id = _flow_parent_rid or child_rid
                _os.environ["WORKAGENT_FLOW_ID"] = str(fid)
                if _step_parent_id:
                    _os.environ["WORKAGENT_PARENT_RUN_ID"] = str(_step_parent_id)
                _os.environ["WORKAGENT_STEP_INDEX"] = str(idx)
                if child_rid:
                    _os.environ["WORKAGENT_STEP_RUN_ID"] = str(child_rid)
                _os.environ["WORKAGENT_STEP_AUTO_CONTINUE"] = "1" if config.get("auto_continue") else "0"
                _os.environ["WORKAGENT_STEP_TMUX"] = "1" if config.get("tmux") else "0"
                _os.environ["WORKAGENT_STEP_NEXT_KIND"] = (
                    str(merged_steps[idx + 1].get("kind") or "")
                    if idx + 1 < len(merged_steps) else ""
                )
                _os.environ["WORKAGENT_FLOW_TOTAL_STEPS"] = str(len(merged_steps))
                _os.environ["WORKAGENT_FLOW_KEY"] = str(key or "")
                _os.environ["WORKAGENT_FLOW_REF"] = str(ref or "")
                _adopt_token = _ADOPT_RUN_ID.set(child_rid or None)
                _step_finished = False
                _deferred_pre_wt = ""
                try:
                    if resume_session_mode and continued_from_rid is not None:
                        _resume_prompt = (
                            prompt
                            if prompt is not None
                            else "Continue from the previous step failure and complete the task."
                        )
                        try:
                            _invoke_resume_adhoc(
                                [key or ref],
                                prompt=_resume_prompt,
                                continue_run=continued_from_rid,
                                follow_up=True,
                                harness=step_harness,
                                run_mode=str(config.get("run_mode") or "headless"),
                                model=config.get("model"),
                                effort=config.get("effort"),
                                yes=True,
                            )
                        except typer.Exit as _re:
                            _rc = int(getattr(_re, "exit_code", 1) or 0)
                            if _rc == 2:
                                outcome = {"preview": True, "command": f"flow run --resume {fid}", "exit_code": 2}
                            elif _rc == 0:
                                outcome = {"status": "ok"}
                            else:
                                raise HarnessError(f"{kind} resume exited {_rc}",
                                                   exit_code=_rc, failure_phase="harness")
                        except HarnessError as _he:
                            if _he.exit_code == 2:
                                outcome = {"preview": True, "command": f"flow run --resume {fid}", "exit_code": 2}
                            else:
                                raise HarnessError(
                                    str(_he),
                                    exit_code=_he.exit_code,
                                    failure_phase=_he.failure_phase or "harness",
                                )
                        else:
                            outcome = {"status": "ok"}
                        if outcome.get("status") == "ok":
                            if kind == "action" and label:
                                _act = store.get_action(label)
                                _act_post = str((_act or {}).get("post_execution") or "").strip()
                                _act_wt = wt_path or str(((store.load_links().get(key, {}) or {}).get("worktree", "")) or "")
                                if _act_post and _act_wt:
                                    from . import release_gates as _rg
                                    try:
                                        _rg.run_repo_command(label, "post-execution", _act_post, _act_wt)
                                    except HarnessError as _pe:
                                        raise HarnessError(
                                            str(_pe),
                                            exit_code=_pe.exit_code,
                                            failure_phase="post_execution",
                                        ) from None
                            elif kind in ("review", "fix_comments") and key:
                                _rev_link = store.load_links().get(key)
                                _rev_wt = wt_path or str(((_rev_link or {}).get("worktree", "")) or "")
                                if _rev_link and _rev_wt:
                                    try:
                                        from . import cli_review as _cr
                                        _cr._mark_reviewed(key, _rev_wt)
                                    except Exception:
                                        pass
                    elif kind == "start":
                        _had_wt_before_start = bool(wt_path)
                        outcome = _run_start_step(ref, key, config, json_output)
                        if not outcome.get("preview"):
                            new_key = str(outcome.get("key") or key or "")
                            if new_key and new_key != key:
                                key = new_key
                                store.update_flow(fid, worktree_ref=key)
                                if _flow_parent_rid:
                                    try:
                                        from . import store_sqlite as _sq
                                        _sq.adopt_run(_sq.db_path(), _flow_parent_rid,
                                                      worktree_ref=key)
                                    except Exception:
                                        pass
                                links = store.load_links()
                                entry = links.get(key, entry)
                                wt_path = str((entry or {}).get("worktree", "")
                                              or wt_path)
                            if key and not (flow.get("repo_snapshot") or {}).get("repo"):
                                repo = str((entry or {}).get("repo", "") or "")
                                if repo:
                                    info = store.load_repos().get(repo, {})
                                    flow = _merge_flow_repo_snapshot(
                                        fid,
                                        flow,
                                        {
                                            "repo": repo,
                                            "launch_ref": ref,
                                            "default_branch": str(info.get("default_branch", "") or ""),
                                            "release_branch": str(info.get("release_branch", "") or ""),
                                        },
                                    )
                            if pre and not _had_wt_before_start:
                                wt = wt_path or str((store.load_links().get(key, {}) or {}
                                                     ).get("worktree", "") or "")
                                if wt:  # deferred pre: worktree exists after step 0
                                    wt_path = wt
                                    _deferred_pre_wt = wt
                    elif kind in ("review", "fix_comments"):
                        outcome = _run_review_step(key, config, kind == "fix_comments", json_output)
                    elif kind == "sync":
                        outcome = _run_sync_step(key, config, json_output)
                    elif kind == "action":
                        outcome = _run_action_step(key, str(step.get("action_label", "")), config, json_output)
                    elif kind == "prodtest_plan":
                        outcome = _run_prodtest_plan_step(key, config, json_output)
                    elif kind == "fix_ci":
                        outcome = _run_fix_ci_step(key, config, json_output)
                    elif kind == "cleanup":
                        outcome = _run_cleanup_step(key, config, json_output)
                    elif kind == "release":
                        snap = (store.get_flow(fid, include_deleted_worktrees=True) or {}).get("repo_snapshot") or {}
                        outcome = _run_release_step(snap, config, json_output)
                        if isinstance(outcome, dict) and outcome.get("pinned_sha"):
                            updated_snap = {
                                **(snap if isinstance(snap, dict) else {}),
                                "last_release": {
                                    "pinned_sha": str(outcome.get("pinned_sha") or ""),
                                    "old_tip": str(outcome.get("old_tip") or ""),
                                    "mr_url": str(outcome.get("mr_url") or ""),
                                    "released_issues": list(outcome.get("released_issues") or []),
                                },
                            }
                            store.update_flow(fid, repo_snapshot=updated_snap)
                    elif kind == "prodtest_run":
                        snap = (store.get_flow(fid, include_deleted_worktrees=True) or {}).get("repo_snapshot") or {}
                        outcome = _run_prodtest_run_step(snap, config, json_output)
                    elif kind == "rollback":
                        rb_trigger = str((config or {}).get("trigger") or "on_failure")
                        if rb_trigger == "on_failure":
                            outcome = {"status": "skipped", "detail": "preceding step succeeded"}
                        else:
                            snap = (store.get_flow(fid, include_deleted_worktrees=True) or {}).get("repo_snapshot") or {}
                            outcome = _run_rollback_step(snap, config, json_output)
                            if not outcome.get("skipped"):
                                _record_rollback_meta(child_rid, outcome)
                    elif kind == "install":
                        snap = (store.get_flow(fid, include_deleted_worktrees=True) or {}).get("repo_snapshot") or {}
                        outcome = _run_install_step(snap, config, json_output)
                        if isinstance(outcome, dict) and outcome.get("deferred_service_restart"):
                            _deferred_service_restart = True
                    else:  # pragma: no cover — validate_template guards kinds
                        raise HarnessError(f"unknown step kind {kind!r}",
                                           exit_code=2)
                except HarnessError as e:
                    _step_finished = True
                    msg = f"{kind} step failed: {e}"
                    eprint(msg)
                    _fphase = _infer_failure_phase(e, kind, child_rid)
                    _finish_step_run(child_rid, e.exit_code, [msg],
                                     failure_phase=_fphase)
                    results.append(_step_result(kind, "failed", str(e), child_rid))
                    store.update_flow(fid, status="failed", current_step=idx,
                                      step_results=results)
                    if (
                        kind in ("release", "prodtest_run")
                        and idx + 1 < len(merged_steps)
                        and str(merged_steps[idx + 1].get("kind") or "") == "rollback"
                        and str((merged_steps[idx + 1].get("config") or {}).get("trigger") or "on_failure") == "on_failure"
                    ):
                        rb_idx = idx + 1
                        rb_cfg = dict(merged_steps[rb_idx].get("config") or {})
                        snap = (store.get_flow(fid, include_deleted_worktrees=True) or {}).get("repo_snapshot") or {}
                        rb_repo = str(snap.get("repo") or "")
                        rb_rid = _begin_step_run(
                            fid, "", "rollback", _step_title(rb_idx, "rollback"),
                            parent_run_id=_flow_parent_rid, step_index=rb_idx,
                            cmd_target=rb_repo,
                            config=rb_cfg,
                        )
                        if rb_rid:
                            print(f"{_STEP_MARKER}{rb_rid}", file=_sys.stderr, flush=True)
                        _prev_rb_step_rid = _os.environ.get("WORKAGENT_STEP_RUN_ID")
                        if rb_rid:
                            _os.environ["WORKAGENT_STEP_RUN_ID"] = str(rb_rid)
                        rb_finished = False
                        try:
                            rb_out = _run_rollback_step(snap, rb_cfg, json_output)
                            if rb_out.get("skipped"):
                                _finish_step_run(rb_rid, 0, [f"rollback step skipped: {rb_out['skipped']}"])
                                results.append(_step_result("rollback", "skipped", str(rb_out["skipped"]), rb_rid))
                            else:
                                _record_rollback_meta(rb_rid, rb_out)
                                detail = str(rb_out.get("web_url") or rb_out.get("pipeline_id") or rb_out.get("status") or "ok")
                                _finish_step_run(rb_rid, 0, [f"rollback step ok: {detail}"])
                                results.append(_step_result("rollback", "ok", detail, rb_rid))
                            rb_finished = True
                        except HarnessError as rb_err:
                            rb_finished = True
                            rb_msg = f"rollback step failed: {rb_err}"
                            eprint(rb_msg)
                            _finish_step_run(rb_rid, rb_err.exit_code, [rb_msg])
                            results.append(_step_result("rollback", "failed", str(rb_err), rb_rid))
                        except BaseException as rb_exc:
                            if not rb_finished:
                                rb_finished = True
                                rb_msg = f"rollback step aborted: {type(rb_exc).__name__}: {rb_exc}"
                                _finish_step_run(rb_rid, 1, [rb_msg])
                                results.append(_step_result("rollback", "failed", rb_msg, rb_rid))
                            raise
                        finally:
                            if _prev_rb_step_rid is None:
                                _os.environ.pop("WORKAGENT_STEP_RUN_ID", None)
                            else:
                                _os.environ["WORKAGENT_STEP_RUN_ID"] = _prev_rb_step_rid
                            if rb_rid:
                                print(_STEP_MARKER, file=_sys.stderr, flush=True)
                        store.update_flow(fid, status="failed", current_step=rb_idx,
                                          step_results=results)
                    from .errors import HarnessTimeout as _HarnessTimeout

                    _last_step_error = str(e)
                    _last_step_is_timeout = isinstance(e, _HarnessTimeout) or "timed out" in _last_step_error.lower()
                    _flow_terminal = True
                    raise typer.Exit(e.exit_code)
                except BaseException as exc:
                    if not _step_finished:
                        _step_finished = True
                        raw_code = getattr(exc, "exit_code", getattr(exc, "code", 1))
                        code = int(raw_code) if isinstance(raw_code, int) else 1
                        if code == 0:
                            _finish_step_run(child_rid, 0, [])
                            results.append(_step_result(kind, "done", "", child_rid))
                            store.update_flow(fid, status="done", current_step=idx + 1,
                                              step_results=results)
                            _flow_terminal = True
                        else:
                            if isinstance(exc, (typer.Exit, SystemExit)):
                                detail = f"{kind} step failed (exit {code})"
                            elif str(exc):
                                detail = f"{kind} step failed: {type(exc).__name__}: {exc}"
                            else:
                                detail = f"{kind} step aborted: {type(exc).__name__}"
                            _finish_step_run(child_rid, code, [detail])
                            results.append(_step_result(kind, "failed", detail, child_rid))
                            store.update_flow(fid, status="failed", current_step=idx,
                                              step_results=results)
                            _flow_terminal = True
                    raise
                finally:
                    if child_rid:
                        print(_STEP_MARKER, file=_sys.stderr, flush=True)
                    _ADOPT_RUN_ID.reset(_adopt_token)
                    if _prev_flow_env is None:
                        _os.environ.pop("WORKAGENT_FLOW_ID", None)
                    else:
                        _os.environ["WORKAGENT_FLOW_ID"] = _prev_flow_env
                    if _prev_parent_env is None:
                        _os.environ.pop("WORKAGENT_PARENT_RUN_ID", None)
                    else:
                        _os.environ["WORKAGENT_PARENT_RUN_ID"] = _prev_parent_env
                    if _prev_step_env is None:
                        _os.environ.pop("WORKAGENT_STEP_INDEX", None)
                    else:
                        _os.environ["WORKAGENT_STEP_INDEX"] = _prev_step_env
                    if _prev_step_rid_env is None:
                        _os.environ.pop("WORKAGENT_STEP_RUN_ID", None)
                    else:
                        _os.environ["WORKAGENT_STEP_RUN_ID"] = _prev_step_rid_env
                    for _ek, _ev in (
                        ("WORKAGENT_STEP_AUTO_CONTINUE", _prev_auto_cont_env),
                        ("WORKAGENT_STEP_TMUX", _prev_tmux_env),
                        ("WORKAGENT_STEP_NEXT_KIND", _prev_next_kind_env),
                        ("WORKAGENT_FLOW_TOTAL_STEPS", _prev_total_steps_env),
                        ("WORKAGENT_FLOW_KEY", _prev_flow_key_env),
                        ("WORKAGENT_FLOW_REF", _prev_flow_ref_env),
                    ):
                        if _ev is None:
                            _os.environ.pop(_ek, None)
                        else:
                            _os.environ[_ek] = _ev
                if outcome.get("status") == "skipped":
                    _finish_step_run(child_rid, 0,
                                     [f"{kind} step skipped: {outcome.get('detail', '')}"])
                    results.append(_step_result(
                        kind, "skipped", str(outcome.get("detail", "")), child_rid))
                    store.update_flow(fid, current_step=idx + 1,
                                      step_results=results)
                    continue
                if outcome.get("skipped"):
                    _finish_step_run(child_rid, 0,
                                     [f"{kind} step skipped: {outcome['skipped']}"])
                    results.append(_step_result(
                        kind, "skipped", str(outcome["skipped"]), child_rid))
                    store.update_flow(fid, current_step=idx + 1,
                                      step_results=results)
                    continue
                if outcome.get("terminal_wrapped") and outcome.get("sentinel_path"):
                    from . import flow_terminal as _ft
                    eprint(
                        f"terminal opened for step {idx} ({kind}) — "
                        "waiting for interactive session to finish…"
                    )
                    term_res = _ft.wait_for_terminal_step(Path(str(outcome["sentinel_path"])))
                    if term_res.get("state") == "ok" and term_res.get("continue"):
                        if kind == "start":
                            _had_wt_before = bool(wt_path)
                            new_key, adopted = _futil.adopt_skipped_start_key(_resolve_ref, ref, key)
                            if adopted:
                                entry = adopted
                            if new_key and new_key != key:
                                key = new_key
                                store.update_flow(fid, worktree_ref=key)
                                if _flow_parent_rid:
                                    try:
                                        from . import store_sqlite as _sq
                                        _sq.adopt_run(_sq.db_path(), _flow_parent_rid,
                                                      worktree_ref=key)
                                    except Exception:
                                        pass
                                wt_path = str((entry or {}).get("worktree", "") or wt_path)
                            if key and not (flow.get("repo_snapshot") or {}).get("repo"):
                                repo = str((entry or {}).get("repo", "") or "")
                                if repo:
                                    info = store.load_repos().get(repo, {})
                                    flow = _merge_flow_repo_snapshot(
                                        fid,
                                        flow,
                                        {
                                            "repo": repo,
                                            "launch_ref": ref,
                                            "default_branch": str(info.get("default_branch", "") or ""),
                                            "release_branch": str(info.get("release_branch", "") or ""),
                                        },
                                    )
                            if pre and not _had_wt_before:
                                wt = wt_path or str(
                                    (store.load_links().get(key, {}) or {}).get("worktree", "") or ""
                                )
                                if wt:
                                    wt_path = wt
                                    _deferred_pre_wt = wt
                        try:
                            _futil.backfill_terminal_transcripts(fid, key, ref)
                        except Exception:
                            pass
                        outcome = {"status": "ok"}
                    else:
                        outcome = {
                            **outcome,
                            "preview": True,
                            "exit_code": 2,
                            "pause_reason": str(term_res.get("reason") or ""),
                            "tmux_session": str(term_res.get("tmux_session") or ""),
                        }
                if outcome.get("preview"):
                    detail = str(outcome.get("command", ""))
                    if outcome.get("terminal_pid") is not None:
                        detail = f"{detail} [terminal pid {outcome.get('terminal_pid')}]"
                    elif outcome.get("terminal_error"):
                        detail = f"{detail} [terminal spawn failed: {outcome.get('terminal_error')}]"
                    if outcome.get("pause_reason"):
                        detail = f"{detail} [{outcome.get('pause_reason')}]"
                    if outcome.get("tmux_session"):
                        detail = f"{detail} [tmux attach -t {outcome.get('tmux_session')}]"
                    # A pause is resumable, not a failure: keep the step's run row
                    # 'finished' with exit 2 (the pause signal) so the Runs page
                    # does not render a hand-off as a failed step.
                    _finish_step_run(child_rid, 2, [f"paused: {detail}"],
                                     state="finished")
                    results.append(_step_result(kind, "paused", detail, child_rid))
                    store.update_flow(fid, status="paused", current_step=idx,
                                      step_results=results)
                    _flow_terminal = True
                    _flow_paused = True
                    cmd = outcome.get("command") or f"flow run {tpl['label']} {ref}"
                    try:
                        _futil.persist_terminal_pause(
                            key or ref, str(outcome.get("manual_kind") or kind),
                            list(outcome.get("manual_args") or [kind]),
                            f"harness command: {cmd}", fid,
                            terminal_pid=outcome.get("terminal_pid"),
                            scope=str(outcome.get("session_scope", "") or ""),
                            scope_dir=str(outcome.get("session_dir", "") or ""),
                            harness_name=step_harness)
                    except Exception:
                        pass
                    if outcome.get("tmux_session"):
                        eprint(
                            f"paused after step {idx} ({kind}) — tmux session still running; "
                            f"re-attach with 'tmux attach -t {outcome.get('tmux_session')}', "
                            f"or resume with 'workagent flow run --resume {fid}' "
                            f"(or 'workagent flow run --resume {fid} --mark-step-done' to advance)."
                        )
                    elif outcome.get("terminal_pid") is not None:
                        eprint(
                            f"paused after step {idx} ({kind}) — terminal opened "
                            f"(pid {outcome.get('terminal_pid')}): finish there, then re-run "
                            f"'workagent flow run --resume {fid}' to resume "
                            f"(or '--mark-step-done' to advance):\n{cmd}"
                        )
                    else:
                        eprint(
                            f"paused after step {idx} ({kind}) — preview/terminal "
                            f"needs a human:\n{cmd}\n"
                            f"re-run with 'workagent flow run --resume {fid}' to resume "
                            f"(or '--mark-step-done' to advance)."
                        )
                    _print_result({"flow": fid, "status": "paused",
                                   "step": idx, "kind": kind}, json_output)
                    _top_exit_code = 2
                    _top_state = "finished"
                    if outcome.get("exit_code") == 2:
                        raise typer.Exit(2)
                    return
                results.append(_step_result(
                    kind, "ok", str(outcome.get("status", "")), child_rid))
                _finish_step_run(child_rid, 0, [f"{kind} step ok"])
                store.update_flow(fid, current_step=idx + 1,
                                  step_results=results)
                _tag_flow_run(key, fid)
                if _deferred_pre_wt:
                    _run_flow_hook("pre_execution", pre, _deferred_pre_wt)
        post = (tpl.get("post_execution") or "").strip()
        if post:
            snap_wt = wt_path or str(((store.load_links().get(key, {})
                                               or {}).get("worktree", "")) or "")
            if snap_wt:
                _run_flow_hook("post_execution", post, snap_wt)
        store.update_flow(fid, status="done", step_results=results)
        _flow_terminal = True
        _notify_emitted = True
        _maybe_emit_flow_notification(
            fid,
            event="done",
            notify_uri=_resolve_flow_notify_uri(notify_orchestrator, _flow_parent_rid, _env_parent_rid),
            notify_on=notify_on,
            run_id=_flow_parent_rid,
            exit_code=0,
            workspace=wt_path,
        )
        _print_result({"flow": fid, "status": "done",
                       "steps": len(merged_steps)}, json_output)
    except typer.Exit as _te:
        _top_exit_code = int(getattr(_te, "exit_code", 1) or 0)
        _top_state = "finished" if (_top_exit_code == 0 or _flow_paused) else "failed"
        if _flow_started and _top_exit_code != 0 and not _flow_paused:
            if not _flow_terminal:
                try:
                    store.update_flow(fid, status="failed")
                except Exception:
                    pass
            if not _notify_emitted:
                _notify_emitted = True
                _maybe_emit_flow_notification(
                    fid,
                    event="timeout" if _last_step_is_timeout else "failed",
                    notify_uri=_resolve_flow_notify_uri(notify_orchestrator, _flow_parent_rid, _env_parent_rid),
                    notify_on=notify_on,
                    error=_last_step_error or f"flow exited with code {_top_exit_code}",
                    timeout_kind="wall" if _last_step_is_timeout else "",
                    run_id=_flow_parent_rid,
                    exit_code=_top_exit_code,
                    workspace=wt_path,
                )
        raise
    except HarnessError as _he:
        _top_exit_code = int(getattr(_he, "exit_code", 1) or 1)
        _top_state = "finished" if (_top_exit_code == 0 or _flow_paused) else "failed"
        if _flow_started and _top_exit_code != 0 and not _flow_paused:
            if not _flow_terminal:
                try:
                    store.update_flow(fid, status="failed")
                except Exception:
                    pass
            if not _notify_emitted:
                _notify_emitted = True
                from .errors import HarnessTimeout as _HarnessTimeout

                _is_to = isinstance(_he, _HarnessTimeout) or "timed out" in str(_he).lower()
                _maybe_emit_flow_notification(
                    fid, event="timeout" if _is_to else "failed",
                    notify_uri=_resolve_flow_notify_uri(notify_orchestrator, _flow_parent_rid, _env_parent_rid),
                    notify_on=notify_on, error=str(_he),
                    timeout_kind="wall" if _is_to else "",
                    run_id=_flow_parent_rid,
                    exit_code=_top_exit_code,
                    workspace=wt_path,
                )
        raise
    except BaseException as _be:
        _raw = getattr(_be, "code", 1)
        _top_exit_code = int(_raw) if isinstance(_raw, int) else 1
        _top_state = "finished" if (_top_exit_code == 0 or _flow_paused) else "failed"
        if _flow_started and _top_exit_code != 0 and not _flow_paused:
            if not _flow_terminal:
                try:
                    store.update_flow(fid, status="failed")
                except Exception:
                    pass
            if not _notify_emitted:
                _notify_emitted = True
                _maybe_emit_flow_notification(
                    fid, event="failed",
                    notify_uri=_resolve_flow_notify_uri(notify_orchestrator, _flow_parent_rid, _env_parent_rid),
                    notify_on=notify_on, error=f"{type(_be).__name__}: {_be}",
                    run_id=_flow_parent_rid,
                    exit_code=_top_exit_code,
                    workspace=wt_path,
                )
        raise
    finally:
        if _set_step_timeout_env:
            if _prev_step_timeout_env is None:
                _os.environ.pop("WORKAGENT_FLOW_STEP_TIMEOUT_S", None)
            else:
                _os.environ["WORKAGENT_FLOW_STEP_TIMEOUT_S"] = _prev_step_timeout_env
        if _set_auto_fix_bug_env:
            if _prev_auto_fix_bug_env is None:
                _os.environ.pop("WORKAGENT_AUTO_FIX_BUG_ID", None)
            else:
                _os.environ["WORKAGENT_AUTO_FIX_BUG_ID"] = _prev_auto_fix_bug_env
        if _prev_sigterm is not None:
            try:
                _signal.signal(_signal.SIGTERM, _prev_sigterm)
            except (ValueError, OSError):
                pass
        _tee_stack.close()
        if _standalone_top_rid:
            try:
                from . import store_sqlite as _sq
                _db = _sq.db_path()
                if _db.exists():
                    _sq.finish_run(_db, _standalone_top_rid, _top_state,
                                   exit_code=_top_exit_code)
            except Exception:
                pass
        if _deferred_service_restart:
            from . import cli_install as _cli_install
            _cli_install._schedule_deferred_service_restart()


@flow_app.command("list")
def flow_list(
    worktree: Optional[str] = typer.Option(None, "--worktree", help="Scope to one worktree ref."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    csv_output: bool = typer.Option(False, "--csv", help="Output as CSV (stdout; logs go to stderr)."),
) -> None:
    """List flow runs."""
    try:
        from . import store_sqlite as _sq
        _sq.reconcile_stale_flows(_sq.db_path())
    except Exception:
        pass
    items = [{"id": f["id"], "template": f["template_label"],
              "worktree": f.get("worktree_ref", ""),
              "status": f["status"],
              "step": f.get("current_step", 0),
              "updated": f.get("modified_at", "")}
             for f in store.list_flows(worktree=worktree or "")]
    _print_rows(items, json_output, csv_output,
                ["id", "template", "worktree", "status", "step", "updated"],
                "Flows", "(no flows)")


@flow_app.command("show")
@_catch_harness_errors
def flow_show(
    flow_id: int = typer.Argument(..., help="Flow id."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Show one flow run (steps + per-step results + repo snapshot)."""
    try:
        from . import store_sqlite as _sq
        _sq.reconcile_stale_flows(_sq.db_path())
    except Exception:
        pass
    flow = store.get_flow(flow_id, include_deleted_worktrees=True)
    if flow is None:
        _fail(f"unknown flow id: {flow_id!r}", EXIT_USAGE)
    assert flow is not None
    from . import store_sqlite as _sq
    flow = sf.enrich_flows_with_runs(_sq.db_path(), [flow])[0]
    tpl = store.get_template(flow["template_label"])
    eff = flow.get("effective_steps") or (tpl or {}).get("steps") or []
    out = {**flow,
           "steps": json.dumps(eff),
           "effective_steps": json.dumps(flow.get("effective_steps") or []),
           "step_results": json.dumps(flow.get("step_results") or []),
           "repo_snapshot": json.dumps(flow.get("repo_snapshot") or {}),
           "step_attempts": flow.get("step_attempts") or {},
           "step_run_ids": flow.get("step_run_ids") or {},
           "recovery": flow.get("recovery")}
    _print_result(out, json_output)


@flow_app.command("watch")
@_catch_harness_errors
def flow_watch(
    flow_id: int = typer.Argument(..., help="Flow id."),
    interval: float = typer.Option(
        0.5,
        "--interval",
        help="Polling interval in seconds.",
    ),
    raw: bool = typer.Option(
        False,
        "--raw",
        help="Also print raw log/command lines in addition to action updates.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Stream normalized action events as NDJSON on stdout.",
    ),
) -> None:
    """Stream read-only live action updates for a flow run."""
    from . import store_sqlite as _sq
    from .cli_run import _emit_event_row

    flow = store.get_flow(flow_id, include_deleted_worktrees=True)
    if flow is None:
        _fail(f"unknown flow id: {flow_id!r}", EXIT_USAGE)
    db = _sq.db_path()
    poll = max(0.05, float(interval or 0.5))
    after_ids: dict[int, int] = {}

    def _resolve_watched_runs(cur_flow: dict) -> tuple[list[int], dict[int, int]]:
        enriched = sf.enrich_flows_with_runs(db, [cur_flow])[0]
        step_map: dict[int, int] = {}
        run_ids: list[int] = []

        def _parse_rid(val: object) -> int | None:
            s = str(val or "").strip()
            if s.startswith("db-"):
                s = s[3:]
            try:
                n = int(s)
                return n if n > 0 else None
            except (TypeError, ValueError):
                return None

        parent_rid = _parse_rid(enriched.get("run_id"))
        if parent_rid:
            run_ids.append(parent_rid)
        raw_smap = enriched.get("step_run_ids") or {}
        if isinstance(raw_smap, dict):
            for k, v in raw_smap.items():
                try:
                    idx = int(k)
                except (TypeError, ValueError):
                    continue
                rid = _parse_rid(v)
                if rid is None:
                    continue
                step_map[rid] = idx
                if not parent_rid and rid not in run_ids:
                    run_ids.append(rid)
        step_results = cur_flow.get("step_results")
        if isinstance(step_results, list):
            for idx, sr in enumerate(step_results):
                if not isinstance(sr, dict):
                    continue
                rid = _parse_rid(sr.get("run_id"))
                if rid is None:
                    continue
                step_map.setdefault(rid, idx)
                if not parent_rid and rid not in run_ids:
                    run_ids.append(rid)
        return run_ids, step_map

    def _drain(cur_flow: dict) -> None:
        run_ids, step_map = _resolve_watched_runs(cur_flow)
        for rid in run_ids:
            last_id = after_ids.get(rid, 0)
            while True:
                evs = _sq.list_run_events(db, rid, after_id=last_id, limit=500)
                for ev in evs:
                    last_id = int(ev["id"])
                    srid = ev.get("step_run_id") or rid
                    pref = f"[step {step_map[int(srid)]}] " if srid and int(srid) in step_map else ""
                    _emit_event_row(ev, json_output=json_output, include_raw=raw, prefix=pref)
                after_ids[rid] = last_id
                if len(evs) < 500:
                    break

    try:
        while True:
            cur_flow = store.get_flow(flow_id, include_deleted_worktrees=True)
            if cur_flow is None:
                return
            _drain(cur_flow)
            status = str(cur_flow.get("status") or "")
            if status != "running":
                if not json_output:
                    eprint(f"flow {flow_id}: {status or 'finished'}")
                return
            time.sleep(poll)
    except KeyboardInterrupt:
        if not json_output:
            eprint("watch: stopped.")
        raise typer.Exit(130)
