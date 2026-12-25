"""SQLite CRUD and guardrail queries for the tool_bugs table."""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import store_sqlite as sq

ACTIVE_AUTO_FIX_FLOW_STATUSES = ("pending", "running", "paused")
AUTO_FIX_ORIGIN = "auto_fix_tool_bug"

_UPDATABLE_COLS = frozenset({
    "tool_name",
    "target_repo",
    "title",
    "fingerprint",
    "category",
    "confidence",
    "status",
    "issue_url",
    "issue_number",
    "issue_ref",
    "command",
    "exit_code",
    "root_cause",
    "expected",
    "actual",
    "workaround",
    "log_excerpt",
    "pipeline_id",
    "wave_index",
    "pipeline_item_id",
    "source_flow_id",
    "source_run_id",
    "auto_fix_requested",
    "auto_fix_status",
    "auto_fix_flow_id",
    "auto_fix_error",
    "mask_summary",
    "error",
})


def generate_tool_bug_id() -> str:
    return f"bug_{secrets.token_hex(6)}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_db(db: Path | None = None) -> Path:
    path = db if db is not None else sq.db_path()
    sq.init_db(path)
    return path


def _connect_rows(path: Path) -> sqlite3.Connection:
    conn = sq.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "tool_name": row["tool_name"],
        "target_repo": row["target_repo"],
        "title": row["title"],
        "fingerprint": row["fingerprint"],
        "category": row["category"],
        "confidence": row["confidence"],
        "status": row["status"],
        "issue_url": row["issue_url"],
        "issue_number": row["issue_number"],
        "issue_ref": row["issue_ref"],
        "command": row["command"],
        "exit_code": row["exit_code"],
        "root_cause": row["root_cause"],
        "expected": row["expected"],
        "actual": row["actual"],
        "workaround": row["workaround"],
        "log_excerpt": row["log_excerpt"],
        "pipeline_id": row["pipeline_id"],
        "wave_index": row["wave_index"],
        "pipeline_item_id": row["pipeline_item_id"],
        "source_flow_id": row["source_flow_id"],
        "source_run_id": row["source_run_id"],
        "auto_fix_requested": bool(row["auto_fix_requested"]),
        "auto_fix_status": row["auto_fix_status"],
        "auto_fix_flow_id": row["auto_fix_flow_id"],
        "auto_fix_error": row["auto_fix_error"],
        "mask_summary": row["mask_summary"],
        "error": row["error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_tool_bug(
    *,
    tool_name: str,
    title: str,
    fingerprint: str,
    target_repo: str = "",
    category: str = "tool_bug",
    confidence: str = "medium",
    status: str = "recorded",
    issue_url: str = "",
    issue_number: int | None = None,
    issue_ref: str = "",
    command: str = "",
    exit_code: int | None = None,
    root_cause: str = "",
    expected: str = "",
    actual: str = "",
    workaround: str = "",
    log_excerpt: str = "",
    pipeline_id: str = "",
    wave_index: int | None = None,
    pipeline_item_id: str = "",
    source_flow_id: int | None = None,
    source_run_id: int | None = None,
    auto_fix_requested: bool = False,
    auto_fix_status: str = "",
    auto_fix_flow_id: int | None = None,
    auto_fix_error: str = "",
    mask_summary: str = "",
    error: str = "",
    bug_id: str | None = None,
    created_at: str | None = None,
    db: Path | None = None,
) -> dict[str, Any]:
    path = _ensure_db(db)
    now = created_at or _now_iso()
    bid = bug_id or generate_tool_bug_id()
    conn = _connect_rows(path)
    try:
        conn.execute(
            "INSERT INTO tool_bugs ("
            "id, tool_name, target_repo, title, fingerprint, category, confidence, status, "
            "issue_url, issue_number, issue_ref, command, exit_code, root_cause, expected, "
            "actual, workaround, log_excerpt, pipeline_id, wave_index, pipeline_item_id, "
            "source_flow_id, source_run_id, auto_fix_requested, auto_fix_status, "
            "auto_fix_flow_id, auto_fix_error, mask_summary, error, created_at, updated_at"
            ") VALUES ("
            "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?"
            ")",
            (
                bid,
                str(tool_name or "").strip().lower(),
                str(target_repo or ""),
                str(title or ""),
                str(fingerprint or ""),
                str(category or "tool_bug"),
                str(confidence or "medium"),
                str(status or "recorded"),
                str(issue_url or ""),
                int(issue_number) if issue_number is not None else None,
                str(issue_ref or ""),
                str(command or ""),
                int(exit_code) if exit_code is not None else None,
                str(root_cause or ""),
                str(expected or ""),
                str(actual or ""),
                str(workaround or ""),
                str(log_excerpt or ""),
                str(pipeline_id or ""),
                int(wave_index) if wave_index is not None else None,
                str(pipeline_item_id or ""),
                int(source_flow_id) if source_flow_id is not None else None,
                int(source_run_id) if source_run_id is not None else None,
                int(bool(auto_fix_requested)),
                str(auto_fix_status or ""),
                int(auto_fix_flow_id) if auto_fix_flow_id is not None else None,
                str(auto_fix_error or ""),
                str(mask_summary or ""),
                str(error or ""),
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM tool_bugs WHERE id = ?", (bid,)).fetchone()
        return _row_to_dict(row)
    finally:
        conn.close()


def get_tool_bug(bug_id: str, *, db: Path | None = None) -> dict[str, Any] | None:
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        row = conn.execute("SELECT * FROM tool_bugs WHERE id = ?", (bug_id,)).fetchone()
        return _row_to_dict(row) if row is not None else None
    finally:
        conn.close()


def update_tool_bug(
    bug_id: str, *, db: Path | None = None, **fields: Any
) -> dict[str, Any] | None:
    clean = {k: v for k, v in fields.items() if k in _UPDATABLE_COLS}
    if not clean:
        return get_tool_bug(bug_id, db=db)
    if "auto_fix_requested" in clean:
        clean["auto_fix_requested"] = int(bool(clean["auto_fix_requested"]))
    clean["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in clean)
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        conn.execute(f"UPDATE tool_bugs SET {sets} WHERE id = ?", [*clean.values(), bug_id])
        conn.commit()
        row = conn.execute("SELECT * FROM tool_bugs WHERE id = ?", (bug_id,)).fetchone()
        return _row_to_dict(row) if row is not None else None
    finally:
        conn.close()


def list_tool_bugs(
    *,
    pipeline_id: str | None = None,
    tool_name: str | None = None,
    status: str | None = None,
    limit: int = 50,
    db: Path | None = None,
) -> list[dict[str, Any]]:
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if pipeline_id:
            clauses.append("pipeline_id = ?")
            params.append(pipeline_id)
        if tool_name:
            clauses.append("tool_name = ?")
            params.append(tool_name.strip().lower())
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        rows = conn.execute(
            f"SELECT * FROM tool_bugs{where} ORDER BY created_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def list_tool_bugs_for_pipeline(
    pipeline_id: str, *, db: Path | None = None
) -> list[dict[str, Any]]:
    if not pipeline_id:
        return []
    return list_tool_bugs(pipeline_id=pipeline_id, limit=500, db=db)


def count_filed_last_24h(*, now: datetime | None = None, db: Path | None = None) -> int:
    path = _ensure_db(db)
    ref_now = now or datetime.now(timezone.utc)
    cutoff = (ref_now - timedelta(hours=24)).isoformat()
    conn = _connect_rows(path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM tool_bugs WHERE status = 'filed' AND created_at >= ?",
            (cutoff,),
        ).fetchone()
        return int(row[0]) if row and row[0] is not None else 0
    finally:
        conn.close()


def count_active_auto_fix_flows(*, db: Path | None = None) -> int:
    path = _ensure_db(db)
    ph = ", ".join("?" for _ in ACTIVE_AUTO_FIX_FLOW_STATUSES)
    conn = _connect_rows(path)
    try:
        row = conn.execute(
            f"SELECT COUNT(*) FROM flows WHERE origin = ? AND status IN ({ph})",
            (AUTO_FIX_ORIGIN, *ACTIVE_AUTO_FIX_FLOW_STATUSES),
        ).fetchone()
        return int(row[0]) if row and row[0] is not None else 0
    finally:
        conn.close()


def _issue_url_from_ref(issue_ref: str) -> str:
    raw = (issue_ref or "").strip()
    if raw.startswith("github:") and "#" in raw:
        slug, num = raw[len("github:"):].split("#", 1)
        if "/" in slug and num.isdigit():
            return f"https://github.com/{slug}/issues/{num}"
    return ""


def find_active_auto_fix_for_issue(
    issue_ref: str, *, db: Path | None = None
) -> dict[str, Any] | None:
    """Return a dict describing an active auto-fix flow or existing linked worktree for *issue_ref*."""
    ref = (issue_ref or "").strip()
    if not ref:
        return None
    path = _ensure_db(db)
    ph = ", ".join("?" for _ in ACTIVE_AUTO_FIX_FLOW_STATUSES)
    conn = _connect_rows(path)
    try:
        rows = conn.execute(
            f"SELECT id, worktree_ref, repo_snapshot, status, source_bug_id FROM flows "
            f"WHERE origin = ? AND status IN ({ph}) ORDER BY id DESC",
            (AUTO_FIX_ORIGIN, *ACTIVE_AUTO_FIX_FLOW_STATUSES),
        ).fetchall()
        for r in rows:
            wt_ref = str(r["worktree_ref"] or "")
            launch_ref = ""
            try:
                snap = json.loads(r["repo_snapshot"] or "{}")
                if isinstance(snap, dict):
                    launch_ref = str(snap.get("launch_ref") or "")
            except (TypeError, ValueError):
                launch_ref = ""
            if wt_ref == ref or launch_ref == ref:
                return {
                    "kind": "flow",
                    "flow_id": int(r["id"]),
                    "status": str(r["status"]),
                    "source_bug_id": str(r["source_bug_id"] or ""),
                }
        issue_url = _issue_url_from_ref(ref)
        wt_row = conn.execute(
            "SELECT ref_key, pr_url, issue_url FROM worktrees "
            "WHERE (deleted_at IS NULL OR deleted_at = '') AND active = 1 "
            "AND (ref_key = ? OR (? != '' AND issue_url = ?)) LIMIT 1",
            (ref, issue_url, issue_url),
        ).fetchone()
        if wt_row is not None:
            return {
                "kind": "worktree",
                "worktree_ref": str(wt_row["ref_key"]),
                "pr_url": str(wt_row["pr_url"] or ""),
            }
        return None
    finally:
        conn.close()


def is_auto_fix_origin(
    *,
    flow_id: int | None = None,
    run_id: int | None = None,
    db: Path | None = None,
) -> str | None:
    """Return the originating bug id if running inside an auto-fix flow/run, else None."""
    env_bug_id = str(os.environ.get("WORKAGENT_AUTO_FIX_BUG_ID") or "").strip()
    if env_bug_id:
        return env_bug_id
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        resolved_flow_id = flow_id
        if resolved_flow_id is None and run_id is not None:
            curr_run_id: int | None = int(run_id)
            seen: set[int] = set()
            for _ in range(16):
                if curr_run_id is None or curr_run_id in seen:
                    break
                seen.add(curr_run_id)
                r_row = conn.execute(
                    "SELECT flow_id, parent_run_id FROM runs WHERE id = ?",
                    (curr_run_id,),
                ).fetchone()
                if r_row is None:
                    break
                if r_row["flow_id"] is not None:
                    resolved_flow_id = int(r_row["flow_id"])
                    break
                parent_id = r_row["parent_run_id"]
                curr_run_id = int(parent_id) if parent_id is not None else None
        if resolved_flow_id is not None:
            f_row = conn.execute(
                "SELECT origin, source_bug_id FROM flows WHERE id = ?",
                (int(resolved_flow_id),),
            ).fetchone()
            if f_row is not None and str(f_row["origin"] or "") == AUTO_FIX_ORIGIN:
                return str(f_row["source_bug_id"] or f"flow:{resolved_flow_id}")
        return None
    finally:
        conn.close()
