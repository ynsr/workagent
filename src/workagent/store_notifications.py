"""SQLite CRUD and rate-limit query helpers for orchestrator/worker notifications."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import store_sqlite as sq

_NOTIFICATION_UPDATE_COLS = frozenset({
    "status", "attempts", "exit_code", "error", "payload_json", "delivered_at", "fingerprint",
})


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


def _json_str(value: Any, default: str = "{}") -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return default
    return json.dumps(value, sort_keys=True)


def _json_loads(raw: Any, default: Any) -> Any:
    if not raw or not isinstance(raw, str):
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def _notification_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "source": row["source"],
        "event": row["event"],
        "uri": row["uri"],
        "harness": row["harness"],
        "pipeline_id": row["pipeline_id"],
        "wave_index": row["wave_index"],
        "item_id": row["item_id"],
        "flow_id": row["flow_id"],
        "run_id": row["run_id"],
        "status": row["status"],
        "attempts": row["attempts"],
        "exit_code": row["exit_code"],
        "error": row["error"],
        "payload": _json_loads(row["payload_json"], {}),
        "payload_json": row["payload_json"],
        "fingerprint": row["fingerprint"],
        "created_at": row["created_at"],
        "delivered_at": row["delivered_at"],
    }


def create_notification(
    *,
    source: str,
    event: str,
    uri: str,
    harness: str = "",
    pipeline_id: str = "",
    wave_index: int | None = None,
    item_id: str = "",
    flow_id: int | None = None,
    run_id: int | None = None,
    status: str = "pending",
    payload: dict[str, Any] | str | None = None,
    fingerprint: str = "",
    db: Path | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    payload_s = _json_str(payload, default="{}")
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        cur = conn.execute(
            "INSERT INTO notifications "
            "(source, event, uri, harness, pipeline_id, wave_index, item_id, "
            "flow_id, run_id, status, payload_json, fingerprint, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(source or "engine"),
                str(event or ""),
                str(uri or ""),
                str(harness or ""),
                str(pipeline_id or ""),
                int(wave_index) if wave_index is not None else None,
                str(item_id or ""),
                int(flow_id) if flow_id is not None else None,
                int(run_id) if run_id is not None else None,
                str(status or "pending"),
                payload_s,
                str(fingerprint or ""),
                now,
            ),
        )
        nid = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM notifications WHERE id = ?", (nid,)).fetchone()
        return _notification_dict(row)
    finally:
        conn.close()


def get_notification(notification_id: int, *, db: Path | None = None) -> dict[str, Any] | None:
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        row = conn.execute(
            "SELECT * FROM notifications WHERE id = ?", (int(notification_id),)
        ).fetchone()
        return _notification_dict(row) if row else None
    finally:
        conn.close()


def update_notification(
    notification_id: int, *, db: Path | None = None, **fields: Any
) -> dict[str, Any] | None:
    updates: dict[str, Any] = {}
    for k, v in fields.items():
        if k == "payload":
            updates["payload_json"] = _json_str(v, default="{}")
        elif k in _NOTIFICATION_UPDATE_COLS:
            updates[k] = v
    if not updates:
        return get_notification(notification_id, db=db)
    set_clause = ", ".join(f"{col} = ?" for col in updates)
    params = [*updates.values(), int(notification_id)]
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        conn.execute(f"UPDATE notifications SET {set_clause} WHERE id = ?", params)
        conn.commit()
        row = conn.execute(
            "SELECT * FROM notifications WHERE id = ?", (int(notification_id),)
        ).fetchone()
        return _notification_dict(row) if row else None
    finally:
        conn.close()


def list_notifications(
    *,
    pipeline_id: str = "",
    flow_id: int | None = None,
    source: str = "",
    uri: str = "",
    limit: int = 50,
    db: Path | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if pipeline_id:
        clauses.append("pipeline_id = ?")
        params.append(pipeline_id)
    if flow_id is not None:
        clauses.append("flow_id = ?")
        params.append(int(flow_id))
    if source:
        clauses.append("source = ?")
        params.append(source)
    if uri:
        clauses.append("uri = ?")
        params.append(uri)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, min(int(limit), 500)))
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        rows = conn.execute(
            f"SELECT * FROM notifications{where} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
        return [_notification_dict(r) for r in rows]
    finally:
        conn.close()


def count_recent_worker_notifications(
    *,
    uri: str,
    pipeline_id: str = "",
    flow_id: int | None = None,
    run_id: int | None = None,
    db: Path | None = None,
) -> tuple[int, str]:
    """Return ``(count, latest_created_at_iso)`` for ``source='worker'`` sends in scope.

    Counts only ``status IN ('pending', 'sent')``. Scope is ``(uri, pipeline_id)``,
    else ``(uri, flow_id)``, else ``(uri, run_id)``, else per-``uri``.
    """
    clauses = ["source = 'worker'", "uri = ?", "status IN ('pending', 'sent')"]
    params: list[Any] = [str(uri)]
    if pipeline_id:
        clauses.append("pipeline_id = ?")
        params.append(str(pipeline_id))
    elif flow_id is not None:
        clauses.append("flow_id = ?")
        params.append(int(flow_id))
    elif run_id is not None:
        clauses.append("run_id = ?")
        params.append(int(run_id))
    where = " AND ".join(clauses)
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        row = conn.execute(
            f"SELECT COUNT(*), COALESCE(MAX(created_at), '') FROM notifications WHERE {where}",
            params,
        ).fetchone()
        return (int(row[0] or 0), str(row[1] or "")) if row else (0, "")
    finally:
        conn.close()
