"""Pipeline hooks, approval gates, crash reconciliation, control primitives, and summary artifact."""
from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import pipeline_engine as pe
from . import pipeline_outputs as po
from . import pipeline_spec as ps
from . import store
from . import store_artifacts

collect_item_outputs = po.collect_item_outputs
extract_child_ids = po.extract_child_ids


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_wave_hooks(
    pipeline_id: str,
    wave: dict[str, Any],
    phase: str,
    repos: list[str],
    *,
    log_fh=None,
    runner: Callable[[str, str, Any], tuple[int, str]] | None = None,
    outputs_by_item: dict[str, dict[str, Any]] | None = None,
    item_meta: dict[str, dict[str, Any]] | None = None,
) -> tuple[bool, str]:
    """Execute ``pre_wave`` or ``post_wave`` hooks for a wave."""
    hooks = wave.get(phase) or []
    if not hooks:
        return True, ""
    store.update_pipeline_wave(
        pipeline_id, wave["wave_index"], hook_status="running", hook_phase=phase, hook_error=""
    )
    for hook in hooks:
        cmd = str(hook.get("cmd") or "").strip()
        if not cmd:
            continue
        if outputs_by_item is not None and "{{" in cmd:
            try:
                cmd = ps.render_template_string(
                    cmd, outputs_by_item, item_meta=item_meta, quote_fn=shlex.quote
                )
            except ps.PipelineSpecError as exc:
                return False, str(exc)
        explicit_repo = str(hook.get("repo") or "").strip()
        targets = [pe._repo_path_for(explicit_repo)] if explicit_repo else (repos or [os.getcwd()])
        for cwd in targets:
            if runner is not None:
                rc, err = runner(cmd, cwd, log_fh)
            else:
                proc = subprocess.run(
                    cmd,
                    shell=True,
                    cwd=cwd if cwd and os.path.isdir(cwd) else None,
                    capture_output=True,
                    text=True,
                )
                rc = proc.returncode
                err = (proc.stderr or proc.stdout or "").strip()[-500:]
                if log_fh is not None:
                    log_fh.write(f"[hook:{phase}] cwd={cwd} cmd={cmd} rc={rc}\n{err}\n")
                    log_fh.flush()
            if rc != 0:
                return False, err or f"hook exited with code {rc}"
    store.update_pipeline_wave(
        pipeline_id, wave["wave_index"], hook_status="done", hook_phase=phase, hook_error=""
    )
    return True, ""


def terminate_active_procs(
    active_procs: dict[str, Any],
    *,
    grace_seconds: float | None = None,
    kill_fn: Callable[[int, int], None] | None = None,
) -> None:
    """Terminate active child process groups via SIGTERM -> grace -> SIGKILL."""
    if grace_seconds is None:
        try:
            from .web_runs import CANCEL_GRACE
            grace_seconds = float(CANCEL_GRACE)
        except Exception:
            grace_seconds = 10.0
    killer = kill_fn or (lambda pid, sig: os.killpg(pid, sig))
    pids = [int(getattr(p, "pid", 0) or 0) for p in active_procs.values()]
    pids = [p for p in pids if p > 0]
    for pid in pids:
        try:
            killer(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + max(0.0, grace_seconds)
    while time.monotonic() < deadline:
        if not any(p.poll() is None for p in active_procs.values()):
            return
        time.sleep(0.05)
    for pid in pids:
        try:
            killer(pid, signal.SIGKILL)
        except OSError:
            pass


def reconcile_pipelines(
    *,
    stale_seconds: float | None = None,
    pid_alive: Callable[[int | None], bool] | None = None,
) -> dict[str, list[str]]:
    """Reconcile stale/crashed running pipelines without losing child flow/output state."""
    stale_s = stale_seconds if stale_seconds is not None else pe._heartbeat_stale_seconds()
    is_alive = pid_alive or pe._default_pid_alive
    reconciled: list[str] = []
    skipped: list[str] = []

    for p in store.find_stale_running_pipelines(stale_seconds=stale_s):
        pid = p["id"]
        if is_alive(p.get("coordinator_pid")):
            skipped.append(pid)
            continue
        detail = store.get_pipeline(pid)
        if detail is None:
            continue
        for item in detail["items"]:
            if item["status"] != "running":
                continue
            flow_id = item.get("flow_id")
            if flow_id:
                try:
                    fl = store.get_flow(int(flow_id))
                except Exception:
                    fl = None
                if isinstance(fl, dict):
                    f_status = str(fl.get("status") or "")
                    if f_status == "done":
                        outs = pe.collect_item_outputs({**item, "status": "done"})
                        store.update_pipeline_item(
                            pid, item["item_id"], status="done", outputs_json=outs, finished_at=_now_iso()
                        )
                        continue
                    if f_status in ("failed", "paused"):
                        store.update_pipeline_item(
                            pid, item["item_id"], status=f_status, error=f"flow {flow_id} {f_status}"
                        )
                        continue
            if is_alive(item.get("child_pid")):
                continue
            store.update_pipeline_item(
                pid,
                item["item_id"],
                status="failed",
                error="coordinator_crash",
                finished_at=_now_iso(),
            )
        store.update_pipeline(pid, status="paused", control_state="", coordinator_pid=None)
        reconciled.append(pid)
    return {"reconciled": reconciled, "skipped": skipped}


def pause_pipeline(pipeline_id: str) -> dict[str, Any]:
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    if detail["status"] != "running":
        raise store.PipelineConflictError(
            f"cannot pause pipeline {pipeline_id} in status {detail['status']!r}"
        )
    return store.update_pipeline(pipeline_id, control_state="pausing")  # type: ignore[return-value]


def resume_pipeline(pipeline_id: str, *, spawn: bool = True) -> dict[str, Any]:
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    if detail["status"] in store.PIPELINE_TERMINAL_STATUSES and detail["status"] != "failed":
        raise store.PipelineConflictError(
            f"cannot resume pipeline {pipeline_id} in status {detail['status']!r}"
        )
    if detail["status"] == "waiting_approval":
        raise store.PipelineConflictError(
            f"pipeline {pipeline_id} is waiting_approval; use approve-gate"
        )
    reconcile_pipelines()
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    if detail["status"] in ("running", "pausing"):
        raise store.PipelineConflictError(
            f"cannot resume pipeline {pipeline_id} while status is {detail['status']!r}"
        )
    done_waves = {w["wave_index"] for w in (detail.get("waves") or []) if w["status"] == "done"}
    for it in detail.get("items") or []:
        if it["status"] == "paused" and it["wave_index"] not in done_waves:
            store.update_pipeline_item(
                pipeline_id, it["item_id"], status="pending", error="", finished_at=""
            )
    for w in detail.get("waves") or []:
        if w.get("hook_status") == "failed":
            store.update_pipeline_wave(
                pipeline_id, w["wave_index"], status="pending", hook_status="", hook_phase="", hook_error=""
            )
    store.update_pipeline(
        pipeline_id, status="pending", control_state="", error="", summary_artifact_id="", finished_at=""
    )
    if spawn:
        pe.spawn_coordinator(pipeline_id)
    return store.get_pipeline(pipeline_id)  # type: ignore[return-value]


def retry_pipeline(
    pipeline_id: str,
    *,
    item_id: str | None = None,
    fresh_retry: bool = False,
    prompt: str = "",
    spawn: bool = True,
) -> dict[str, Any]:
    if fresh_retry and (prompt or "").strip():
        raise store.PipelineValidationError("--fresh-retry and --prompt cannot be used together")
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    reconcile_pipelines()
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    if detail["status"] in ("running", "pausing", "done", "waiting_approval"):
        raise store.PipelineConflictError(
            f"cannot retry pipeline {pipeline_id} while status is {detail['status']!r}"
        )

    targets = []
    if item_id:
        it = next((i for i in detail["items"] if i["item_id"] == item_id), None)
        if it is None:
            raise store.PipelineNotFoundError(f"unknown item {item_id!r} in pipeline {pipeline_id}")
        targets = [it]
    else:
        targets = [i for i in detail["items"] if i["status"] in ("failed", "paused")]

    for it in targets:
        extra: dict[str, Any] = {}
        if fresh_retry:
            extra["recovery_attempts"] = 0
            extra["consecutive_same_fingerprint"] = 0
            extra["circuit_open"] = 0
        store.update_pipeline_item(
            pipeline_id,
            it["item_id"],
            status="pending",
            retry_fresh=int(bool(fresh_retry)),
            retry_prompt=prompt or "",
            error="",
            finished_at="",
            **extra,
        )
        store.update_pipeline_wave(pipeline_id, it["wave_index"], status="pending")
    for w in detail.get("waves") or []:
        if w.get("hook_status") == "failed":
            store.update_pipeline_wave(
                pipeline_id, w["wave_index"], status="pending", hook_status="", hook_phase="", hook_error=""
            )
    store.update_pipeline(
        pipeline_id, status="pending", control_state="", error="", summary_artifact_id="", finished_at=""
    )
    if spawn:
        pe.spawn_coordinator(pipeline_id)
    return store.get_pipeline(pipeline_id)  # type: ignore[return-value]


def skip_pipeline_item(pipeline_id: str, item_id: str, *, reason: str = "") -> dict[str, Any]:
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    it = next((i for i in detail["items"] if i["item_id"] == item_id), None)
    if it is None:
        raise store.PipelineNotFoundError(f"unknown item {item_id!r} in pipeline {pipeline_id}")
    if it["status"] not in ("pending", "failed", "paused"):
        raise store.PipelineConflictError(
            f"cannot skip item {item_id!r} in status {it['status']!r}"
        )
    outs = {**(it.get("outputs") or {}), "status": "skipped"}
    store.update_pipeline_item(
        pipeline_id,
        item_id,
        status="skipped",
        skip_reason=reason or "",
        outputs_json=outs,
        finished_at=_now_iso(),
    )
    return store.get_pipeline(pipeline_id)  # type: ignore[return-value]


def cancel_pipeline(
    pipeline_id: str,
    *,
    kill_fn: Callable[[int, int], None] | None = None,
    pid_alive: Callable[[int | None], bool] | None = None,
    grace_seconds: float | None = None,
) -> dict[str, Any]:
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    if detail["status"] in store.PIPELINE_TERMINAL_STATUSES:
        return detail
    killer = kill_fn or (lambda pid, sig: os.killpg(pid, sig))
    is_alive = pid_alive or pe._default_pid_alive
    if grace_seconds is None:
        if kill_fn is not None and pid_alive is None:
            grace_seconds = 0.0
        else:
            try:
                from .web_runs import CANCEL_GRACE
                grace_seconds = float(CANCEL_GRACE)
            except Exception:
                grace_seconds = 10.0

    store.update_pipeline(pipeline_id, control_state="cancelling")
    target_pids: list[int] = []
    for it in detail["items"]:
        cpid = it.get("child_pid")
        if it["status"] == "running" and cpid:
            target_pids.append(int(cpid))
            try:
                killer(int(cpid), signal.SIGTERM)
            except OSError:
                pass
        if it["status"] in ("pending", "running", "paused"):
            store.update_pipeline_item(
                pipeline_id, it["item_id"], status="cancelled", finished_at=_now_iso()
            )
    coord_pid = detail.get("coordinator_pid")
    if coord_pid:
        target_pids.append(int(coord_pid))
        try:
            killer(int(coord_pid), signal.SIGTERM)
        except OSError:
            pass

    if target_pids:
        deadline = time.monotonic() + max(0.0, grace_seconds)
        while time.monotonic() < deadline:
            if not any(is_alive(p) for p in target_pids):
                break
            time.sleep(0.05)
        for p in target_pids:
            if is_alive(p):
                try:
                    killer(p, signal.SIGKILL)
                except OSError:
                    pass

    for w in detail.get("waves") or []:
        if w["status"] not in ("done", "failed"):
            store.update_pipeline_wave(pipeline_id, w["wave_index"], status="cancelled", finished_at=_now_iso())
    store.update_pipeline(
        pipeline_id, status="cancelled", control_state="", finished_at=_now_iso()
    )
    emit_summary_artifact(pipeline_id)
    return store.get_pipeline(pipeline_id)  # type: ignore[return-value]


def approve_pipeline_gate(pipeline_id: str, *, spawn: bool = True) -> dict[str, Any]:
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    if detail["status"] != "waiting_approval":
        raise store.PipelineConflictError(
            f"pipeline {pipeline_id} is not waiting_approval (status={detail['status']})"
        )
    wi = detail.get("waiting_gate_wave")
    if wi is not None:
        store.update_pipeline_wave(pipeline_id, int(wi), approved_at=_now_iso(), status="pending")
    store.update_pipeline(pipeline_id, status="pending", waiting_gate_wave=None)
    if spawn:
        pe.spawn_coordinator(pipeline_id)
    return store.get_pipeline(pipeline_id)  # type: ignore[return-value]


def emit_summary_artifact(pipeline_id: str) -> str:
    """Emit a compact Markdown summary artifact for a pipeline and save its ID."""
    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    existing_aid = detail.get("summary_artifact_id")
    if existing_aid:
        return str(existing_aid)
    merged_prs = 0
    total_retries = 0
    artifact_ids: list[str] = []
    rows: list[str] = []
    for it in detail["items"]:
        outs = it.get("outputs") or {}
        if outs.get("merged_sha"):
            merged_prs += 1
        attempts = int(it.get("attempt_number") or 0)
        if attempts > 1:
            total_retries += attempts - 1
        for aid in outs.get("artifact_ids") or []:
            if aid not in artifact_ids:
                artifact_ids.append(str(aid))
        note = it.get("error") or it.get("skip_reason") or ""
        rows.append(
            f"| {it['wave_index']} | `{it['item_id']}` | {it['kind']} | `{it['ref']}` | "
            f"{it['status']} | {attempts} | {outs.get('pr_url') or ''} | "
            f"{outs.get('merged_sha') or ''} | {note} |"
        )
    lines = [
        f"# Pipeline Summary: {detail['name']} (`{pipeline_id}`)",
        "",
        f"- **Status:** `{detail['status']}`",
        f"- **Started:** `{detail.get('started_at') or ''}`",
        f"- **Finished:** `{detail.get('finished_at') or ''}`",
        f"- **Merged PRs:** {merged_prs}",
        f"- **Total retries:** {total_retries}",
        f"- **Produced artifacts:** {', '.join(artifact_ids) if artifact_ids else 'none'}",
        "",
        "| Wave | Item | Kind | Ref | Status | Attempts | PR | Merged SHA | Note |",
        "|---|---|---|---|---|---:|---|---|---|",
        *rows,
        "",
    ]
    md = "\n".join(lines)
    art = store_artifacts.add_artifact(
        filename=f"pipeline-{pipeline_id}-summary.md",
        data=md.encode("utf-8"),
        kind="doc",
        note=f"Pipeline summary ({detail['status']})",
    )
    store.update_pipeline(pipeline_id, summary_artifact_id=art["id"])
    return str(art["id"])
