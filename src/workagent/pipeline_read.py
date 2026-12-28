"""Read-only enrichment helpers for pipeline list and detail REST responses."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from . import store_flows
from . import store_sqlite as sq


def _ensure_db(db: Path | None = None) -> Path:
    path = db if db is not None else sq.db_path()
    sq.init_db(path)
    return path


def _connect_rows(path: Path) -> sqlite3.Connection:
    conn = sq.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _extract_conversation_id(raw_meta: Any) -> str:
    if not raw_meta or not isinstance(raw_meta, str):
        return ""
    try:
        parsed = json.loads(raw_meta)
    except (ValueError, TypeError):
        return ""
    if not isinstance(parsed, dict):
        return ""
    return str(parsed.get("conversation_id") or "")


def enrich_pipeline_list(
    pipelines: list[dict[str, Any]], *, db: Path | None = None
) -> list[dict[str, Any]]:
    """Attach wave/item aggregate counts and sorted distinct repo keys to pipeline summaries."""
    if not pipelines:
        return []
    pids = [str(p["id"]) for p in pipelines]
    placeholders = ",".join("?" for _ in pids)
    wave_counts: dict[str, list[int]] = {pid: [0, 0] for pid in pids}
    item_counts: dict[str, list[int]] = {pid: [0, 0, 0, 0] for pid in pids}
    repos_by_pid: dict[str, set[str]] = {pid: set() for pid in pids}

    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        for row in conn.execute(
            f"SELECT pipeline_id, status FROM pipeline_waves WHERE pipeline_id IN ({placeholders})",
            pids,
        ):
            pid = str(row["pipeline_id"])
            bucket = wave_counts.get(pid)
            if bucket is None:
                continue
            bucket[0] += 1
            if row["status"] == "done":
                bucket[1] += 1

        for row in conn.execute(
            f"SELECT pipeline_id, status, repo_key FROM pipeline_items WHERE pipeline_id IN ({placeholders})",
            pids,
        ):
            pid = str(row["pipeline_id"])
            bucket = item_counts.get(pid)
            if bucket is None:
                continue
            bucket[0] += 1
            st = row["status"]
            if st == "done":
                bucket[1] += 1
            elif st == "failed":
                bucket[2] += 1
            elif st == "running":
                bucket[3] += 1
            rk = str(row["repo_key"] or "").strip()
            if rk:
                repos_by_pid[pid].add(rk)
    finally:
        conn.close()

    out: list[dict[str, Any]] = []
    for p in pipelines:
        pid = str(p["id"])
        wc, cw = wave_counts[pid]
        ic, di, fi, ri = item_counts[pid]
        out.append({
            **p,
            "wave_count": wc,
            "completed_waves": cw,
            "item_count": ic,
            "done_items": di,
            "failed_items": fi,
            "running_items": ri,
            "repos": sorted(repos_by_pid[pid]),
        })
    return out


def enrich_pipeline_detail(
    pipeline: dict[str, Any], *, db: Path | None = None
) -> dict[str, Any]:
    """Attach enriched ``item.flow``, ``item.run``, and ``parent_run`` objects (None when missing)."""
    items = list(pipeline.get("items") or [])
    flow_ids = sorted({
        int(it["flow_id"])
        for it in items
        if it.get("flow_id") is not None
    })
    run_id_set: set[int] = {
        int(it["run_id"])
        for it in items
        if it.get("run_id") is not None
    }
    parent_run_id = pipeline.get("parent_run_id")
    parent_rid_int: int | None = None
    if parent_run_id is not None:
        try:
            parent_rid_int = int(parent_run_id)
            run_id_set.add(parent_rid_int)
        except (TypeError, ValueError):
            parent_rid_int = None

    flows_by_id: dict[int, dict[str, Any]] = {}
    runs_by_id: dict[int, dict[str, Any]] = {}

    if flow_ids or run_id_set:
        path = _ensure_db(db)
        conn = _connect_rows(path)
        try:
            if flow_ids:
                f_ph = ",".join("?" for _ in flow_ids)
                raw_flows = [
                    store_flows._flow_row(r)
                    for r in conn.execute(
                        f"SELECT * FROM flows WHERE id IN ({f_ph})", flow_ids
                    ).fetchall()
                ]
                if raw_flows:
                    for ef in store_flows.enrich_flows_with_runs(path, raw_flows):
                        flows_by_id[int(ef["id"])] = ef

            if run_id_set:
                run_ids = sorted(run_id_set)
                r_ph = ",".join("?" for _ in run_ids)
                for r in conn.execute(
                    f"SELECT id, command, state, worktree_ref, created_at, finished_at, "
                    f"exit_code, harness_name, session_type, metadata "
                    f"FROM runs WHERE id IN ({r_ph})",
                    run_ids,
                ).fetchall():
                    rid = int(r["id"])
                    runs_by_id[rid] = {
                        "id": rid,
                        "state": str(r["state"] or ""),
                        "command": str(r["command"] or ""),
                        "worktree_ref": str(r["worktree_ref"] or ""),
                        "harness_name": str(r["harness_name"] or ""),
                        "session_type": str(r["session_type"] or ""),
                        "created_at": str(r["created_at"] or ""),
                        "finished_at": str(r["finished_at"] or ""),
                        "exit_code": r["exit_code"],
                        "conversation_id": _extract_conversation_id(r["metadata"]),
                    }
        finally:
            conn.close()

    from . import store_tool_bugs

    tool_bugs_all = store_tool_bugs.list_tool_bugs_for_pipeline(
        str(pipeline.get("id") or ""), db=db
    )
    compact_bugs: list[dict[str, Any]] = [
        {
            "id": b["id"],
            "tool_name": b["tool_name"],
            "target_repo": b["target_repo"],
            "title": b["title"],
            "status": b["status"],
            "issue_url": b["issue_url"],
            "issue_number": b["issue_number"],
            "issue_ref": b["issue_ref"],
            "pipeline_item_id": b["pipeline_item_id"],
            "auto_fix_status": b["auto_fix_status"],
            "auto_fix_flow_id": b["auto_fix_flow_id"],
        }
        for b in tool_bugs_all
    ]
    bugs_by_item: dict[str, list[dict[str, Any]]] = {}
    for cb in compact_bugs:
        item_key = str(cb.get("pipeline_item_id") or "")
        if item_key:
            bugs_by_item.setdefault(item_key, []).append(cb)

    enriched_items: list[dict[str, Any]] = []
    for it in items:
        fid = it.get("flow_id")
        rid = it.get("run_id")
        enriched_items.append({
            **it,
            "flow": flows_by_id.get(int(fid)) if fid is not None else None,
            "run": runs_by_id.get(int(rid)) if rid is not None else None,
            "tool_bugs": bugs_by_item.get(str(it.get("item_id") or ""), []),
        })

    parent_run_full = runs_by_id.get(parent_rid_int) if parent_rid_int is not None else None
    parent_run: dict[str, Any] | None = None
    if parent_run_full is not None:
        parent_run = {
            "id": parent_run_full["id"],
            "command": parent_run_full["command"],
            "state": parent_run_full["state"],
            "worktree_ref": parent_run_full["worktree_ref"],
            "harness_name": parent_run_full["harness_name"],
            "created_at": parent_run_full["created_at"],
            "finished_at": parent_run_full["finished_at"],
        }

    from .orchestrator_uri import describe_orchestrator_uri

    notify_uri = str(pipeline.get("notify_orchestrator_uri") or "").strip()
    return {
        **pipeline,
        "notify_orchestrator_uri": notify_uri,
        "orchestrator": describe_orchestrator_uri(notify_uri),
        "items": enriched_items,
        "parent_run": parent_run,
        "tool_bugs": compact_bugs,
    }
