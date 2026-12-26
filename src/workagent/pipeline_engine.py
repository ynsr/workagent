"""Detached coordinator engine for multi-wave pipelines."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import notify_service as ns
from . import pipeline_outputs as po
from . import pipeline_spec as ps
from . import pipeline_watchdog as pw
from . import store

SEQUENTIAL_ACTIONS = frozenset({"sync", "cleanup", "release"})
HARNESS_ACTIONS = frozenset({"start", "review", "fix-comments", "prodtest", "action", "fix-ci"})
HEARTBEAT_INTERVAL_SECONDS = 5.0

pipelines_dir = po.pipelines_dir
pipeline_log_path = po.pipeline_log_path
upstream_snapshot_path = po.upstream_snapshot_path
item_stdout_path = po.item_stdout_path
item_stderr_path = po.item_stderr_path


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _heartbeat_stale_seconds() -> float:
    raw = os.environ.get("WORKAGENT_PIPELINE_HEARTBEAT_STALE_SECONDS", "30").strip()
    try:
        return max(1.0, float(raw))
    except ValueError:
        return 30.0


def _default_pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _repo_path_for(repo_key: str) -> str:
    if not repo_key:
        return ""
    try:
        reg = store.load_repos()
        info = reg.get(repo_key)
        if isinstance(info, dict) and info.get("path"):
            return str(info["path"])
    except Exception:
        pass
    p = Path(repo_key).expanduser()
    return str(p.resolve()) if p.is_dir() else repo_key


def _pipeline_notify_context(
    detail: dict[str, Any],
    item: dict[str, Any] | None = None,
) -> tuple[list[tuple[str, str]], str]:
    keys: set[str] = set()
    for it in detail.get("items") or []:
        if isinstance(it, dict):
            rk = str(it.get("repo_key") or "").strip()
            if rk:
                keys.add(rk)
    if isinstance(item, dict):
        rk = str(item.get("repo_key") or "").strip()
        if rk:
            keys.add(rk)
    repo_entries = [(rk, _repo_path_for(rk)) for rk in sorted(keys)]
    workspace = ""
    if isinstance(item, dict):
        wt_ref = str(item.get("worktree_ref") or "").strip()
        if wt_ref:
            try:
                link = store.load_links(include_deleted=True).get(wt_ref, {})
                if isinstance(link, dict):
                    workspace = str(link.get("worktree") or "").strip()
            except Exception:
                workspace = ""
        if not workspace:
            item_rk = str(item.get("repo_key") or "").strip()
            if item_rk:
                workspace = _repo_path_for(item_rk)
    if not workspace and repo_entries:
        workspace = repo_entries[0][1]
    return repo_entries, workspace


def _emit_pipeline_notification(detail: dict[str, Any], **kwargs: Any) -> dict[str, Any] | None:
    repo_entries, workspace = _pipeline_notify_context(detail, item=kwargs.get("item"))
    return ns.emit_pipeline_notification(
        detail,
        repo_entries=repo_entries,
        workspace=workspace,
        **kwargs,
    )


def spawn_coordinator(pipeline_id: str) -> int:
    """Spawn a detached ``workagent pipeline _exec <id>`` coordinator subprocess."""
    log_path = pipeline_log_path(pipeline_id)
    log_fh = open(log_path, "a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", "workagent", "pipeline", "_exec", pipeline_id],
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        log_fh.close()
    store.update_pipeline(
        pipeline_id,
        status="running",
        coordinator_pid=proc.pid,
        heartbeat_at=_now_iso(),
        started_at=_now_iso(),
    )
    return int(proc.pid)


def build_item_command(
    item: dict[str, Any],
    *,
    rendered_ref: str,
    rendered_extra_prompt: str = "",
    rendered_args: list[str] | None = None,
    retry_fresh: bool = False,
    retry_prompt: str = "",
    repo_scope: str = "",
) -> list[str]:
    """Build the child CLI argv for a ``flow`` or bare ``action`` pipeline item."""
    spec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
    kind = str(item.get("kind") or "")
    extra_args = list(rendered_args or [])

    if kind == "flow":
        flow_id = item.get("flow_id")
        if flow_id:
            cmd = [sys.executable, "-m", "workagent", "flow", "run", "--resume", str(flow_id)]
            if retry_fresh:
                cmd.append("--fresh-retry")
            elif retry_prompt:
                cmd.extend(["--prompt", retry_prompt])
            cmd.append("--json")
            return cmd
        tpl = str(spec.get("template") or "").strip()
        steps = spec.get("steps")
        cmd = [sys.executable, "-m", "workagent", "flow", "run"]
        if tpl:
            cmd.extend([tpl, rendered_ref])
        else:
            cmd.extend(["_inline", rendered_ref, "--steps", json.dumps(steps or [])])
        if spec.get("harness"):
            cmd.extend(["--harness", str(spec["harness"])])
        if spec.get("model"):
            cmd.extend(["--model", str(spec["model"])])
        if spec.get("effort"):
            cmd.extend(["--effort", str(spec["effort"])])
        if spec.get("run_mode"):
            cmd.extend(["--run-mode", str(spec["run_mode"])])
        cmd.extend(extra_args)
        cmd.append("--json")
        return cmd

    action = str(spec.get("action") or "").strip()
    base = [sys.executable, "-m", "workagent", action]
    if action == "action" and extra_args:
        base.append(extra_args.pop(0))
    base.append(rendered_ref)
    if spec.get("harness"):
        base.extend(["--harness", str(spec["harness"])])
    if spec.get("model"):
        base.extend(["--model", str(spec["model"])])
    if spec.get("effort"):
        base.extend(["--effort", str(spec["effort"])])
    if spec.get("run_mode"):
        base.extend(["--run-mode", str(spec["run_mode"])])
    if rendered_extra_prompt and action in HARNESS_ACTIONS:
        base.extend(["--extra-prompt", rendered_extra_prompt])
    base.extend(extra_args)
    base.append("--json")

    # Never block the coordinator loop on flock: wrap sequential actions in child helper.
    if action in SEQUENTIAL_ACTIONS:
        scope = repo_scope or str(item.get("repo_key") or "global")
        return [sys.executable, "-m", "workagent", "pipeline", "_run-seq", scope, "--", *base]
    return base


def _default_spawner(item: dict[str, Any], cmd: list[str], env: dict[str, str], log_fh) -> Any:
    pipeline_id = str(item.get("pipeline_id") or env.get("WORKAGENT_PIPELINE_ID") or "")
    item_id = str(item.get("item_id") or env.get("WORKAGENT_PIPELINE_ITEM_ID") or "")
    out_path = item_stdout_path(pipeline_id, item_id) if pipeline_id and item_id else None
    err_path = item_stderr_path(pipeline_id, item_id) if pipeline_id and item_id else None
    out_fh = log_fh
    err_fh = log_fh
    try:
        if out_path is not None:
            out_fh = open(out_path, "w", encoding="utf-8")
        if err_path is not None:
            err_fh = open(err_path, "w", encoding="utf-8")
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=out_fh,
            stderr=err_fh,
            env=env,
            start_new_session=True,
        )
    finally:
        if out_fh is not log_fh:
            out_fh.close()
        if err_fh is not log_fh:
            err_fh.close()
    if out_path is not None:
        proc._stdout_path = out_path  # type: ignore[attr-defined]
    if err_path is not None:
        proc._stderr_path = err_path  # type: ignore[attr-defined]
    return proc


def _upstream_deps_for(detail: dict[str, Any]) -> dict[str, list[str]]:
    deps: dict[str, list[str]] = {i["item_id"]: [] for i in detail["items"]}
    for edge in detail.get("edges") or []:
        dst = edge["to"]
        src = edge["from"]
        if dst in deps and src not in deps[dst]:
            deps[dst].append(src)
    return deps


def _item_env(
    detail: dict[str, Any],
    item: dict[str, Any],
    dep_ids: list[str],
    outputs_by_item: dict[str, dict[str, Any]],
    rendered_extra_prompt: str,
) -> dict[str, str]:
    env = dict(os.environ)
    env["WORKAGENT_PIPELINE_ID"] = detail["id"]
    env["WORKAGENT_PIPELINE_WAVE"] = str(item["wave_index"])
    env["WORKAGENT_PIPELINE_ITEM_ID"] = item["item_id"]
    if detail.get("parent_run_id") is not None:
        env["WORKAGENT_PARENT_RUN_ID"] = str(detail["parent_run_id"])
    if detail.get("notify_orchestrator_uri"):
        env["WORKAGENT_ORCHESTRATOR_URI"] = str(detail["notify_orchestrator_uri"])
    spec = item.get("spec") if isinstance(item.get("spec"), dict) else {}
    if spec.get("inject_upstream_context", True):
        snap_path = upstream_snapshot_path(detail["id"], item["item_id"])
        snap_data = {d: outputs_by_item.get(d, {}) for d in dep_ids}
        snap_path.write_text(json.dumps(snap_data, indent=2, sort_keys=True), encoding="utf-8")
        env["WORKAGENT_PIPELINE_UPSTREAM_JSON"] = str(snap_path)
    if rendered_extra_prompt and item.get("kind") == "flow":
        env["WORKAGENT_PIPELINE_EXTRA_PROMPT"] = rendered_extra_prompt
    return env


def run_coordinator(
    pipeline_id: str,
    *,
    spawner: Callable[[dict[str, Any], list[str], dict[str, str], Any], Any] | None = None,
    hook_runner: Callable[[str, str, Any], tuple[int, str]] | None = None,
    poll_interval: float = 0.05,
) -> str:
    """Execute a pipeline wave-by-wave until terminal, paused, or waiting_approval."""
    from . import pipeline_controls as pc

    detail = store.get_pipeline(pipeline_id)
    if detail is None:
        raise store.PipelineNotFoundError(f"unknown pipeline: {pipeline_id}")
    if detail["status"] in store.PIPELINE_TERMINAL_STATUSES:
        return detail["status"]

    spawn_fn = spawner or _default_spawner
    store.update_pipeline(
        pipeline_id,
        status="running",
        coordinator_pid=os.getpid(),
        heartbeat_at=_now_iso(),
        started_at=detail.get("started_at") or _now_iso(),
    )

    log_fh = open(pipeline_log_path(pipeline_id), "a", encoding="utf-8")
    last_hb = time.monotonic()
    active_procs: dict[str, Any] = {}
    active_repo: dict[str, str] = {}
    active_started: dict[str, float] = {}
    active_activity: dict[str, float] = {}
    wave_started: dict[int, float] = {}

    try:
        while True:
            detail = store.get_pipeline(pipeline_id)
            if detail is None:
                return "cancelled"

            if time.monotonic() - last_hb >= HEARTBEAT_INTERVAL_SECONDS:
                store.update_pipeline(pipeline_id, heartbeat_at=_now_iso())
                last_hb = time.monotonic()

            ctrl = detail.get("control_state") or ""
            if ctrl == "cancelling":
                pc.terminate_active_procs(active_procs)
                for iid in list(active_procs):
                    store.update_pipeline_item(pipeline_id, iid, status="cancelled", finished_at=_now_iso())
                active_procs.clear()
                active_repo.clear()
                for it in detail["items"]:
                    if it["status"] in ("pending", "paused"):
                        store.update_pipeline_item(pipeline_id, it["item_id"], status="cancelled", finished_at=_now_iso())
                for w in detail["waves"]:
                    if w["status"] not in ("done", "failed"):
                        store.update_pipeline_wave(pipeline_id, w["wave_index"], status="cancelled", finished_at=_now_iso())
                store.update_pipeline(pipeline_id, status="cancelled", control_state="", finished_at=_now_iso())
                pc.emit_summary_artifact(pipeline_id)
                return "cancelled"

            # Poll active child processes and evaluate item/wave watchdogs
            now_epoch = time.time()
            spec_waves = list((detail.get("spec") or {}).get("waves") or [])
            max_rec_cfg = int(detail.get("max_recovery_attempts") if detail.get("max_recovery_attempts") is not None else 3)

            def _wave_spec_for(w_idx: int, w_row: dict[str, Any] | None) -> dict[str, Any]:
                if 0 <= w_idx < len(spec_waves) and isinstance(spec_waves[w_idx], dict):
                    return {**(w_row or {}), **spec_waves[w_idx]}
                return w_row or {}

            cur_wave_obj = next((w for w in (detail.get("waves") or []) if w["status"] not in ("done",)), None)
            if cur_wave_obj is not None and cur_wave_obj["status"] == "running":
                w_idx = cur_wave_obj["wave_index"]
                w_start = wave_started.setdefault(w_idx, now_epoch)
                w_to = pw.resolve_timeout_settings(wave_spec=_wave_spec_for(w_idx, cur_wave_obj), pipeline_cfg=detail)
                w_hit = pw.evaluate_wave_timeout(started_epoch=w_start, now_epoch=now_epoch, wave_timeout_s=w_to["wave_timeout_s"])
                if w_hit is not None:
                    kind, elapsed, limit_s = w_hit
                    err = f"wave {w_idx} wall-clock timeout ({elapsed:.0f}s >= {limit_s}s)"
                    timed_item = None
                    for iid, proc in list(active_procs.items()):
                        pw.terminate_process_group(proc)
                        cur_it = next((x for x in detail["items"] if x["item_id"] == iid), None)
                        if cur_it is not None:
                            rec = ns.record_item_failure_state(
                                pipeline_id, cur_it, err, timeout_kind=kind,
                                max_recovery_attempts=max_rec_cfg,
                                extra_updates={"status": "failed", "error": err, "finished_at": _now_iso()},
                            )
                            timed_item = {**cur_it, **rec}
                    active_procs.clear()
                    active_repo.clear()
                    active_started.clear()
                    active_activity.clear()
                    store.update_pipeline_wave(pipeline_id, w_idx, status="failed", finished_at=_now_iso())
                    store.update_pipeline(pipeline_id, status="failed", error=err, finished_at=_now_iso())
                    pc.emit_summary_artifact(pipeline_id)
                    _emit_pipeline_notification(detail, event="timeout", wave_index=w_idx, wave_name=cur_wave_obj.get("name", ""), item=timed_item, error=err, timeout_kind=kind)
                    return "failed"

            for iid, proc in list(active_procs.items()):
                rc = proc.poll()
                if rc is None:
                    cur_item = next((x for x in detail["items"] if x["item_id"] == iid), None)
                    if cur_item is not None:
                        w_obj = next((w for w in (detail.get("waves") or []) if w["wave_index"] == cur_item["wave_index"]), None)
                        to_cfg = pw.resolve_timeout_settings(
                            item_spec=cur_item.get("spec"),
                            wave_spec=_wave_spec_for(cur_item["wave_index"], w_obj),
                            pipeline_cfg=detail,
                        )
                        started_ep = active_started.get(iid, now_epoch)
                        sp = getattr(proc, "_stdout_path", None)
                        ep = getattr(proc, "_stderr_path", None)
                        act_paths = [Path(p) for p in (sp, ep) if p is not None]
                        idle_limit_s = to_cfg["idle_timeout_s"]
                        if idle_limit_s > 0:
                            act_ep = max(active_activity.get(iid, started_ep), started_ep)
                            if now_epoch - act_ep >= idle_limit_s:
                                act_ep = pw.latest_activity_epoch(act_paths, floor_epoch=act_ep)
                                if now_epoch - act_ep >= idle_limit_s:
                                    act_ep = pw.probe_item_activity_epoch(
                                        act_paths,
                                        floor_epoch=act_ep,
                                        flow_id=cur_item.get("flow_id"),
                                        run_id=cur_item.get("run_id"),
                                    )
                            active_activity[iid] = act_ep
                        else:
                            act_ep = started_ep
                        hit = pw.evaluate_item_timeout(
                            started_epoch=started_ep, activity_epoch=act_ep, now_epoch=now_epoch,
                            step_timeout_s=to_cfg["step_timeout_s"], idle_timeout_s=idle_limit_s,
                        )
                        if hit is not None:
                            kind, elapsed, limit_s = hit
                            pw.terminate_process_group(proc)
                            for label, p_log in (("stdout", sp), ("stderr", ep)):
                                if p_log is not None and Path(p_log).is_file():
                                    try:
                                        cap = Path(p_log).read_text(encoding="utf-8", errors="replace")
                                        if cap:
                                            log_fh.write(f"[item:{iid}:{label}]\n{cap}\n")
                                            log_fh.flush()
                                    except OSError:
                                        pass
                            active_procs.pop(iid, None)
                            active_repo.pop(iid, None)
                            active_started.pop(iid, None)
                            active_activity.pop(iid, None)
                            err = f"{kind} timeout ({elapsed:.0f}s >= {limit_s}s)"
                            rec = ns.record_item_failure_state(
                                pipeline_id, cur_item, err, timeout_kind=kind,
                                max_recovery_attempts=max_rec_cfg,
                                extra_updates={"status": "failed", "error": err, "finished_at": _now_iso()},
                            )
                            _emit_pipeline_notification(detail, event="item_failed", wave_index=cur_item["wave_index"], item={**cur_item, **rec}, error=err, timeout_kind=kind)
                    continue
                active_procs.pop(iid, None)
                active_repo.pop(iid, None)
                active_started.pop(iid, None)
                active_activity.pop(iid, None)
                cur_item = next((x for x in detail["items"] if x["item_id"] == iid), None)
                if cur_item is None:
                    continue
                now = _now_iso()
                stdout_path = getattr(proc, "_stdout_path", None)
                if stdout_path is not None and Path(stdout_path).is_file():
                    try:
                        captured = Path(stdout_path).read_text(encoding="utf-8", errors="replace")
                        if captured:
                            log_fh.write(f"[item:{iid}:stdout]\n{captured}\n")
                            log_fh.flush()
                    except OSError:
                        pass
                stderr_path = getattr(proc, "_stderr_path", None)
                if stderr_path is not None and Path(stderr_path).is_file():
                    try:
                        captured_err = Path(stderr_path).read_text(encoding="utf-8", errors="replace")
                        if captured_err:
                            log_fh.write(f"[item:{iid}:stderr]\n{captured_err}\n")
                            log_fh.flush()
                    except OSError:
                        pass
                flow_id, run_id = pc.extract_child_ids(
                    Path(stdout_path) if stdout_path is not None else None,
                    str(cur_item.get("kind") or ""),
                )
                id_updates: dict[str, Any] = {}
                if flow_id is not None:
                    id_updates["flow_id"] = flow_id
                if run_id is not None:
                    id_updates["run_id"] = run_id
                merged_item = {**cur_item, **id_updates}
                if rc == 0:
                    outs = pc.collect_item_outputs({**merged_item, "status": "done"})
                    store.update_pipeline_item(
                        pipeline_id,
                        iid,
                        status="done",
                        outputs_json=outs,
                        finished_at=now,
                        error="",
                        timeout_kind="",
                        **id_updates,
                    )
                elif rc == 2 and str(cur_item.get("kind") or "") == "flow" and flow_id is not None and (
                    (store.get_flow(flow_id, include_deleted_worktrees=True) or {}).get("status") == "paused"
                ):
                    outs = pc.collect_item_outputs({**merged_item, "status": "paused"})
                    store.update_pipeline_item(
                        pipeline_id,
                        iid,
                        status="paused",
                        outputs_json=outs,
                        finished_at=now,
                        error="",
                        timeout_kind="",
                        **id_updates,
                    )
                else:
                    outs = pc.collect_item_outputs({**merged_item, "status": "failed"})
                    err = f"exit code {rc}"
                    rec = ns.record_item_failure_state(
                        pipeline_id, merged_item, err, timeout_kind="",
                        max_recovery_attempts=max_rec_cfg,
                        extra_updates={"status": "failed", "outputs_json": outs, "finished_at": now, "error": err, **id_updates},
                    )
                    _emit_pipeline_notification(detail, event="item_failed", wave_index=cur_item["wave_index"], item={**merged_item, **rec}, error=err)

            detail = store.get_pipeline(pipeline_id)
            assert detail is not None
            items_by_id = {i["item_id"]: i for i in detail["items"]}
            outputs_by_item = {i["item_id"]: i["outputs"] for i in detail["items"]}
            item_meta = {i["item_id"]: (i.get("spec") or {}) for i in detail["items"]}
            deps_map = _upstream_deps_for(detail)

            if ctrl == "pausing":
                if not active_procs:
                    store.update_pipeline(pipeline_id, status="paused", control_state="")
                    return "paused"
                if poll_interval > 0:
                    time.sleep(poll_interval)
                continue

            waves = detail.get("waves") or []
            if not waves:
                store.update_pipeline(pipeline_id, status="done", finished_at=_now_iso())
                pc.emit_summary_artifact(pipeline_id)
                _emit_pipeline_notification(detail, event="done")
                return "done"

            # Find first non-done wave
            cur_wave = next((w for w in waves if w["status"] not in ("done",)), None)
            if cur_wave is None:
                store.update_pipeline(pipeline_id, status="done", finished_at=_now_iso())
                pc.emit_summary_artifact(pipeline_id)
                _emit_pipeline_notification(detail, event="done")
                return "done"

            wi = cur_wave["wave_index"]
            wave_items = [i for i in detail["items"] if i["wave_index"] == wi]
            wave_on_fail = cur_wave.get("on_failure") or detail.get("on_failure") or "continue-independent"

            # Gate check before starting a pending/waiting wave
            if cur_wave["status"] in ("pending", "waiting_approval"):
                gate = cur_wave.get("approval_gate")
                if gate and not (cur_wave.get("approved_at") or ""):
                    store.update_pipeline_wave(pipeline_id, wi, status="waiting_approval")
                    store.update_pipeline(
                        pipeline_id,
                        status="waiting_approval",
                        waiting_gate_wave=wi,
                    )
                    _emit_pipeline_notification(detail, event="waiting_approval", wave_index=wi, wave_name=cur_wave.get("name", ""))
                    return "waiting_approval"

                # Run pre_wave hooks once before launching items
                if cur_wave.get("pre_wave") and cur_wave.get("hook_status") != "done":
                    repos = sorted({_repo_path_for(i.get("repo_key") or "") for i in wave_items if i.get("repo_key")})
                    ok, err = pc.run_wave_hooks(
                        pipeline_id, cur_wave, "pre_wave", repos, log_fh=log_fh, runner=hook_runner,
                        outputs_by_item=outputs_by_item, item_meta=item_meta,
                    )
                    if not ok:
                        store.update_pipeline_wave(pipeline_id, wi, status="failed", hook_status="failed", hook_phase="pre_wave", hook_error=err)
                        store.update_pipeline(pipeline_id, status="failed", error=f"wave {wi} pre_wave hook failed: {err}", finished_at=_now_iso())
                        pc.emit_summary_artifact(pipeline_id)
                        _emit_pipeline_notification(detail, event="failed", wave_index=wi, wave_name=cur_wave.get("name", ""), error=f"pre_wave hook failed: {err}")
                        return "failed"
                store.update_pipeline_wave(pipeline_id, wi, status="running", started_at=cur_wave.get("started_at") or _now_iso(), hook_status="", hook_phase="", hook_error="")
                wave_started.setdefault(wi, time.time())

            # Fail-fast check
            any_failed = any(i["status"] == "failed" for i in wave_items)
            if any_failed and wave_on_fail == "fail-fast" and active_procs:
                pc.terminate_active_procs(active_procs)
                for iid in list(active_procs):
                    store.update_pipeline_item(pipeline_id, iid, status="cancelled", finished_at=_now_iso())
                active_procs.clear()
                active_repo.clear()
                active_started.clear()
                active_activity.clear()

            # Launch ready pending items within concurrency caps
            max_global = int(detail.get("max_concurrency", 4))
            max_repo = int(detail.get("max_per_repo", 2))
            if not (any_failed and wave_on_fail == "fail-fast"):
                for item in wave_items:
                    if item["status"] != "pending" or item["item_id"] in active_procs:
                        continue
                    if max_global > 0 and len(active_procs) >= max_global:
                        break
                    rkey = str(item.get("repo_key") or "")
                    if max_repo > 0 and rkey and sum(1 for r in active_repo.values() if r == rkey) >= max_repo:
                        continue
                    dep_ids = deps_map.get(item["item_id"], [])
                    if not all(items_by_id.get(d, {}).get("status") in ("done", "skipped") for d in dep_ids):
                        continue
                    try:
                        rendered_ref = ps.render_template_string(item["ref"], outputs_by_item, item_meta=item_meta)
                        spec = item.get("spec") or {}
                        rendered_extra = ps.render_template_string(
                            str(spec.get("extra_prompt") or ""), outputs_by_item, item_meta=item_meta
                        )
                        if spec.get("inject_upstream_context", True) and dep_ids:
                            ctx = ps.format_upstream_context(dep_ids, outputs_by_item)
                            if ctx:
                                rendered_extra = f"{rendered_extra}\n\n{ctx}".strip() if rendered_extra else ctx
                        rendered_args = [
                            ps.render_template_string(str(a), outputs_by_item, item_meta=item_meta)
                            for a in (spec.get("args") or [])
                        ]
                    except ps.PipelineSpecError as exc:
                        ns.record_item_failure_state(
                            pipeline_id, item, str(exc), timeout_kind="",
                            max_recovery_attempts=max_rec_cfg,
                            extra_updates={"status": "failed", "error": str(exc), "finished_at": _now_iso()},
                        )
                        continue

                    cmd = build_item_command(
                        item,
                        rendered_ref=rendered_ref,
                        rendered_extra_prompt=rendered_extra,
                        rendered_args=rendered_args,
                        retry_fresh=bool(item.get("retry_fresh")),
                        retry_prompt=str(item.get("retry_prompt") or ""),
                        repo_scope=_repo_path_for(rkey),
                    )
                    env = _item_env(detail, item, dep_ids, outputs_by_item, rendered_extra)
                    if str(item.get("kind") or "") != "flow" and item.get("run_id") is not None:
                        store.update_pipeline_item(pipeline_id, item["item_id"], run_id=None)
                    spawn_started = time.time()
                    proc = spawn_fn(item, cmd, env, log_fh)
                    active_procs[item["item_id"]] = proc
                    active_repo[item["item_id"]] = rkey
                    active_started[item["item_id"]] = spawn_started
                    active_activity[item["item_id"]] = spawn_started
                    store.update_pipeline_item(
                        pipeline_id,
                        item["item_id"],
                        status="running",
                        attempt_number=int(item.get("attempt_number") or 0) + 1,
                        child_pid=getattr(proc, "pid", None),
                        retry_fresh=0,
                        retry_prompt="",
                        started_at=_now_iso(),
                        error="",
                    )

            # Re-evaluate wave completion when nothing is running in this wave
            if not active_procs:
                refreshed = store.get_pipeline(pipeline_id)
                assert refreshed is not None
                w_items = [i for i in refreshed["items"] if i["wave_index"] == wi]
                if any(i["status"] == "failed" for i in w_items):
                    failed_it = (
                        next((i for i in w_items if i["status"] == "failed" and i.get("timeout_kind")), None)
                        or next((i for i in w_items if i["status"] == "failed"), None)
                    )
                    tk = str(failed_it.get("timeout_kind") or "") if failed_it else ""
                    ev = "timeout" if tk else "failed"
                    err_msg = str(failed_it.get("error") or f"wave {wi} has failed items") if failed_it else f"wave {wi} has failed items"
                    store.update_pipeline_wave(pipeline_id, wi, status="failed", finished_at=_now_iso())
                    store.update_pipeline(pipeline_id, status="failed", error=f"wave {wi} has failed items", finished_at=_now_iso())
                    pc.emit_summary_artifact(pipeline_id)
                    _emit_pipeline_notification(refreshed, event=ev, wave_index=wi, wave_name=cur_wave.get("name", ""), item=failed_it, error=err_msg, timeout_kind=tk)
                    return "failed"
                if all(i["status"] in ("done", "skipped") for i in w_items):
                    if cur_wave.get("post_wave"):
                        repos = sorted({_repo_path_for(i.get("repo_key") or "") for i in w_items if i.get("repo_key")})
                        refreshed_outputs = {i["item_id"]: i["outputs"] for i in refreshed["items"]}
                        ok, err = pc.run_wave_hooks(
                            pipeline_id, cur_wave, "post_wave", repos, log_fh=log_fh, runner=hook_runner,
                            outputs_by_item=refreshed_outputs, item_meta=item_meta,
                        )
                        if not ok:
                            store.update_pipeline_wave(pipeline_id, wi, status="failed", hook_status="failed", hook_phase="post_wave", hook_error=err)
                            store.update_pipeline(pipeline_id, status="failed", error=f"wave {wi} post_wave hook failed: {err}", finished_at=_now_iso())
                            pc.emit_summary_artifact(pipeline_id)
                            _emit_pipeline_notification(refreshed, event="failed", wave_index=wi, wave_name=cur_wave.get("name", ""), error=f"post_wave hook failed: {err}")
                            return "failed"
                    store.update_pipeline_wave(pipeline_id, wi, status="done", finished_at=_now_iso())
                    _emit_pipeline_notification(refreshed, event="wave_done", wave_index=wi, wave_name=cur_wave.get("name", ""))
                    continue
                if any(i["status"] == "paused" for i in w_items):
                    store.update_pipeline(pipeline_id, status="paused", control_state="")
                    return "paused"
                store.update_pipeline_wave(pipeline_id, wi, status="failed", finished_at=_now_iso())
                store.update_pipeline(pipeline_id, status="failed", error=f"wave {wi} has no runnable items", finished_at=_now_iso())
                pc.emit_summary_artifact(pipeline_id)
                _emit_pipeline_notification(refreshed, event="failed", wave_index=wi, wave_name=cur_wave.get("name", ""), error=f"wave {wi} has no runnable items")
                return "failed"

            if poll_interval > 0:
                time.sleep(poll_interval)
    finally:
        log_fh.close()


def __getattr__(name: str):
    """Re-export control functions from pipeline_controls for callers/tests."""
    from . import pipeline_controls as pc

    if hasattr(pc, name):
        return getattr(pc, name)
    raise AttributeError(name)
