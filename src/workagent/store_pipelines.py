"""SQLite CRUD and projections for multi-wave pipelines and templates."""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import store_sqlite as sq

_LABEL_RE = re.compile(r"^[a-z0-9_]+$")

PIPELINE_STATUSES = frozenset({
    "pending", "running", "pausing", "paused",
    "waiting_approval", "done", "failed", "cancelled",
})
PIPELINE_ACTIVE_STATUSES = frozenset({"pending", "running", "pausing", "paused", "waiting_approval"})
PIPELINE_TERMINAL_STATUSES = frozenset({"done", "failed", "cancelled"})
WAVE_STATUSES = frozenset({"pending", "running", "waiting_approval", "done", "failed", "cancelled"})
ITEM_STATUSES = frozenset({"pending", "running", "done", "failed", "paused", "skipped", "cancelled"})
_ITEM_NON_TERMINAL_COLLISION = frozenset({"pending", "running", "failed", "paused"})

DEFAULT_NOTIFY_ON: tuple[str, ...] = ("done", "waiting_approval", "failed", "timeout", "item_failed")

_PIPELINE_UPDATE_COLS = frozenset({
    "name", "status", "control_state", "on_failure", "max_concurrency",
    "max_per_repo", "coordinator_pid", "heartbeat_at", "parent_run_id",
    "waiting_gate_wave", "summary_artifact_id", "error", "started_at", "finished_at",
    "notify_orchestrator_uri", "notify_on_json", "step_timeout_s",
    "idle_timeout_s", "wave_timeout_s", "max_recovery_attempts",
    "auto_fix_tool_bugs",
})
_WAVE_UPDATE_COLS = frozenset({
    "name", "status", "on_failure", "approval_gate_json", "approved_at",
    "pre_wave_json", "post_wave_json", "hook_status", "hook_phase",
    "hook_error", "started_at", "finished_at",
})
_ITEM_UPDATE_COLS = frozenset({
    "status", "attempt_number", "child_pid", "flow_id", "run_id",
    "retry_fresh", "retry_prompt",
    "outputs_json", "error", "skip_reason", "started_at", "finished_at",
    "canonical_target", "repo_key", "ref",
    "recovery_attempts", "max_recovery_attempts", "last_failure_fingerprint",
    "consecutive_same_fingerprint", "circuit_open", "timeout_kind",
})


class PipelineError(Exception):
    """Base error for pipeline store operations."""


class PipelineNotFoundError(PipelineError):
    """Raised when a pipeline or pipeline template does not exist."""


class PipelineValidationError(PipelineError):
    """Raised when a pipeline or template input is invalid."""


class PipelineConflictError(PipelineError):
    """Raised on illegal state transitions, duplicate labels, or non-terminal delete."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_label(raw: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")
    if not s or not _LABEL_RE.match(s):
        raise PipelineValidationError(f"invalid pipeline template label: {raw!r}")
    return s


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


def _ensure_db(db: Path | None = None) -> Path:
    path = db if db is not None else sq.db_path()
    sq.init_db(path)
    return path


def _connect_rows(path: Path) -> sqlite3.Connection:
    conn = sq.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def generate_pipeline_id() -> str:
    return f"pipe_{secrets.token_hex(4)}"


# ── Templates (re-exported from store_pipeline_templates) ────────────────

from .store_pipeline_templates import (  # noqa: E402, F401
    create_pipeline_template,
    delete_pipeline_template,
    get_pipeline_template,
    list_pipeline_templates,
    update_pipeline_template,
)


# ── Pipelines, Waves, Items & Edges ──────────────────────────────────────


def _wave_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "pipeline_id": row["pipeline_id"],
        "wave_index": row["wave_index"],
        "name": row["name"],
        "status": row["status"],
        "on_failure": row["on_failure"],
        "approval_gate": _json_loads(row["approval_gate_json"], None) if row["approval_gate_json"] else None,
        "approval_gate_json": row["approval_gate_json"],
        "approved_at": row["approved_at"],
        "pre_wave": _json_loads(row["pre_wave_json"], []),
        "post_wave": _json_loads(row["post_wave_json"], []),
        "hook_status": row["hook_status"],
        "hook_phase": row["hook_phase"],
        "hook_error": row["hook_error"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "updated_at": row["updated_at"],
    }


def _item_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "pipeline_id": row["pipeline_id"],
        "item_id": row["item_id"],
        "wave_index": row["wave_index"],
        "kind": row["kind"],
        "ref": row["ref"],
        "canonical_target": row["canonical_target"],
        "repo_key": row["repo_key"],
        "spec": _json_loads(row["spec_json"], {}),
        "spec_json": row["spec_json"],
        "status": row["status"],
        "attempt_number": row["attempt_number"],
        "child_pid": row["child_pid"],
        "flow_id": row["flow_id"],
        "run_id": row["run_id"],
        "retry_fresh": bool(row["retry_fresh"]),
        "retry_prompt": row["retry_prompt"],
        "outputs": _json_loads(row["outputs_json"], {}),
        "outputs_json": row["outputs_json"],
        "error": row["error"],
        "skip_reason": row["skip_reason"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "updated_at": row["updated_at"],
        "recovery_attempts": row["recovery_attempts"] if "recovery_attempts" in row.keys() else 0,
        "max_recovery_attempts": row["max_recovery_attempts"] if "max_recovery_attempts" in row.keys() else 3,
        "last_failure_fingerprint": row["last_failure_fingerprint"] if "last_failure_fingerprint" in row.keys() else "",
        "consecutive_same_fingerprint": row["consecutive_same_fingerprint"] if "consecutive_same_fingerprint" in row.keys() else 0,
        "circuit_open": bool(row["circuit_open"]) if "circuit_open" in row.keys() else False,
        "timeout_kind": row["timeout_kind"] if "timeout_kind" in row.keys() else "",
    }


def _pipeline_summary(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    return {
        "id": row["id"],
        "name": row["name"],
        "template_label": row["template_label"],
        "spec": _json_loads(row["spec_json"], {}),
        "status": row["status"],
        "control_state": row["control_state"],
        "on_failure": row["on_failure"],
        "max_concurrency": row["max_concurrency"],
        "max_per_repo": row["max_per_repo"],
        "coordinator_pid": row["coordinator_pid"],
        "heartbeat_at": row["heartbeat_at"],
        "parent_run_id": row["parent_run_id"],
        "waiting_gate_wave": row["waiting_gate_wave"],
        "summary_artifact_id": row["summary_artifact_id"],
        "error": row["error"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "updated_at": row["updated_at"],
        "notify_orchestrator_uri": row["notify_orchestrator_uri"] if "notify_orchestrator_uri" in keys else "",
        "notify_on": _json_loads(row["notify_on_json"], list(DEFAULT_NOTIFY_ON)) if "notify_on_json" in keys else list(DEFAULT_NOTIFY_ON),
        "step_timeout_s": row["step_timeout_s"] if "step_timeout_s" in keys else 3600,
        "idle_timeout_s": row["idle_timeout_s"] if "idle_timeout_s" in keys else 900,
        "wave_timeout_s": row["wave_timeout_s"] if "wave_timeout_s" in keys else 10800,
        "max_recovery_attempts": row["max_recovery_attempts"] if "max_recovery_attempts" in keys else 3,
        "auto_fix_tool_bugs": bool(row["auto_fix_tool_bugs"]) if "auto_fix_tool_bugs" in keys else False,
    }


def create_pipeline(
    name: str,
    spec: dict[str, Any] | str,
    waves: list[dict[str, Any]],
    items: list[dict[str, Any]],
    edges: list[tuple[str, str]],
    *,
    template_label: str = "",
    on_failure: str = "continue-independent",
    max_concurrency: int = 4,
    max_per_repo: int = 2,
    parent_run_id: int | None = None,
    notify_orchestrator_uri: str = "",
    notify_on: list[str] | tuple[str, ...] | None = None,
    step_timeout_s: int = 3600,
    idle_timeout_s: int = 900,
    wave_timeout_s: int = 10800,
    max_recovery_attempts: int = 3,
    auto_fix_tool_bugs: bool = False,
    db: Path | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    spec_s = _json_str(spec)
    notify_on_list = list(notify_on) if notify_on is not None else list(DEFAULT_NOTIFY_ON)
    notify_on_s = json.dumps(notify_on_list)
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        pid = ""
        for _ in range(10):
            candidate = generate_pipeline_id()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "INSERT INTO pipelines "
                    "(id, name, template_label, spec_json, status, on_failure, max_concurrency, "
                    "max_per_repo, parent_run_id, notify_orchestrator_uri, notify_on_json, "
                    "step_timeout_s, idle_timeout_s, wave_timeout_s, max_recovery_attempts, "
                    "auto_fix_tool_bugs, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        candidate, name, template_label or "", spec_s, on_failure,
                        int(max_concurrency), int(max_per_repo), parent_run_id,
                        str(notify_orchestrator_uri or ""), notify_on_s,
                        int(step_timeout_s), int(idle_timeout_s), int(wave_timeout_s),
                        int(max_recovery_attempts), int(bool(auto_fix_tool_bugs)), now, now,
                    ),
                )
                pid = candidate
                break
            except sqlite3.IntegrityError:
                conn.rollback()
        if not pid:
            raise PipelineError("failed to generate unique pipeline id")
        for w in waves:
            conn.execute(
                "INSERT INTO pipeline_waves "
                "(pipeline_id, wave_index, name, status, on_failure, approval_gate_json, "
                "pre_wave_json, post_wave_json, updated_at) "
                "VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?)",
                (
                    pid,
                    int(w["wave_index"]),
                    str(w.get("name") or f"wave-{w['wave_index']}"),
                    str(w.get("on_failure") or ""),
                    _json_str(w.get("approval_gate_json") if "approval_gate_json" in w else w.get("approval_gate"), default="")
                    if (w.get("approval_gate_json") or w.get("approval_gate"))
                    else "",
                    _json_str(w.get("pre_wave_json") if "pre_wave_json" in w else w.get("pre_wave"), default="[]"),
                    _json_str(w.get("post_wave_json") if "post_wave_json" in w else w.get("post_wave"), default="[]"),
                    now,
                ),
            )
        for it in items:
            conn.execute(
                "INSERT INTO pipeline_items "
                "(pipeline_id, item_id, wave_index, kind, ref, canonical_target, repo_key, spec_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pid,
                    str(it["item_id"]),
                    int(it["wave_index"]),
                    str(it["kind"]),
                    str(it["ref"]),
                    str(it.get("canonical_target") or ""),
                    str(it.get("repo_key") or ""),
                    _json_str(it.get("spec_json") if "spec_json" in it else it.get("spec"), default="{}"),
                    now,
                ),
            )
        for src, dst in edges:
            conn.execute(
                "INSERT OR IGNORE INTO pipeline_edges (pipeline_id, from_item_id, to_item_id) "
                "VALUES (?, ?, ?)",
                (pid, str(src), str(dst)),
            )
        conn.commit()
    finally:
        conn.close()
    return get_pipeline(pid, db=path)  # type: ignore[return-value]


def get_pipeline(pipeline_id: str, *, db: Path | None = None) -> dict[str, Any] | None:
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        row = conn.execute("SELECT * FROM pipelines WHERE id = ?", (pipeline_id,)).fetchone()
        if row is None:
            return None
        out = _pipeline_summary(row)
        waves = conn.execute(
            "SELECT * FROM pipeline_waves WHERE pipeline_id = ? ORDER BY wave_index ASC",
            (pipeline_id,),
        ).fetchall()
        items = conn.execute(
            "SELECT * FROM pipeline_items WHERE pipeline_id = ? ORDER BY wave_index ASC, id ASC",
            (pipeline_id,),
        ).fetchall()
        edges = conn.execute(
            "SELECT from_item_id, to_item_id FROM pipeline_edges WHERE pipeline_id = ? "
            "ORDER BY from_item_id ASC, to_item_id ASC",
            (pipeline_id,),
        ).fetchall()
        out["waves"] = [_wave_dict(w) for w in waves]
        out["items"] = [_item_dict(i) for i in items]
        out["edges"] = [{"from": e["from_item_id"], "to": e["to_item_id"]} for e in edges]
        out["outputs"] = {i["item_id"]: i["outputs"] for i in out["items"]}
        return out
    finally:
        conn.close()


def list_pipelines(
    *,
    status: str | None = None,
    parent_run_id: int | None = None,
    limit: int = 50,
    db: Path | None = None,
) -> list[dict[str, Any]]:
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if parent_run_id is not None:
            clauses.append("parent_run_id = ?")
            params.append(int(parent_run_id))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        rows = conn.execute(
            f"SELECT * FROM pipelines{where} ORDER BY updated_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [_pipeline_summary(r) for r in rows]
    finally:
        conn.close()


def update_pipeline(pipeline_id: str, *, db: Path | None = None, **fields: Any) -> dict[str, Any] | None:
    clean = {k: v for k, v in fields.items() if k in _PIPELINE_UPDATE_COLS}
    if not clean:
        return get_pipeline(pipeline_id, db=db)
    clean["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in clean)
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        conn.execute(f"UPDATE pipelines SET {sets} WHERE id = ?", [*clean.values(), pipeline_id])
        conn.commit()
    finally:
        conn.close()
    return get_pipeline(pipeline_id, db=path)


def update_pipeline_wave(
    pipeline_id: str, wave_index: int, *, db: Path | None = None, **fields: Any
) -> dict[str, Any] | None:
    clean = {k: v for k, v in fields.items() if k in _WAVE_UPDATE_COLS}
    if not clean:
        return None
    clean["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in clean)
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        conn.execute(
            f"UPDATE pipeline_waves SET {sets} WHERE pipeline_id = ? AND wave_index = ?",
            [*clean.values(), pipeline_id, int(wave_index)],
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM pipeline_waves WHERE pipeline_id = ? AND wave_index = ?",
            (pipeline_id, int(wave_index)),
        ).fetchone()
        return _wave_dict(row) if row is not None else None
    finally:
        conn.close()


def update_pipeline_item(
    pipeline_id: str, item_id: str, *, db: Path | None = None, **fields: Any
) -> dict[str, Any] | None:
    clean = {k: v for k, v in fields.items() if k in _ITEM_UPDATE_COLS}
    if not clean:
        return None
    if "outputs_json" in clean and not isinstance(clean["outputs_json"], str):
        clean["outputs_json"] = _json_str(clean["outputs_json"])
    clean["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in clean)
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        conn.execute(
            f"UPDATE pipeline_items SET {sets} WHERE pipeline_id = ? AND item_id = ?",
            [*clean.values(), pipeline_id, item_id],
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM pipeline_items WHERE pipeline_id = ? AND item_id = ?",
            (pipeline_id, item_id),
        ).fetchone()
        return _item_dict(row) if row is not None else None
    finally:
        conn.close()


def delete_pipeline(pipeline_id: str, *, db: Path | None = None) -> bool:
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        row = conn.execute("SELECT status FROM pipelines WHERE id = ?", (pipeline_id,)).fetchone()
        if row is None:
            return False
        if row["status"] not in PIPELINE_TERMINAL_STATUSES:
            raise PipelineConflictError(
                f"cannot delete non-terminal pipeline {pipeline_id} (status={row['status']})"
            )
        cur = conn.execute("DELETE FROM pipelines WHERE id = ?", (pipeline_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def find_active_target_collisions(
    targets: list[str],
    *,
    exclude_pipeline_id: str = "",
    db: Path | None = None,
) -> list[dict[str, Any]]:
    uniq = sorted({t.strip() for t in targets if (t or "").strip()})
    if not uniq:
        return []
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        t_ph = ",".join("?" for _ in uniq)
        p_ph = ",".join("?" for _ in PIPELINE_ACTIVE_STATUSES)
        i_ph = ",".join("?" for _ in _ITEM_NON_TERMINAL_COLLISION)
        params: list[Any] = [*uniq, *sorted(PIPELINE_ACTIVE_STATUSES), *sorted(_ITEM_NON_TERMINAL_COLLISION)]
        excl = ""
        if exclude_pipeline_id:
            excl = " AND p.id != ?"
            params.append(exclude_pipeline_id)
        rows = conn.execute(
            f"SELECT pi.pipeline_id, pi.item_id, pi.canonical_target, pi.status AS item_status, "
            f"p.status AS pipeline_status, p.name AS pipeline_name "
            f"FROM pipeline_items pi "
            f"JOIN pipelines p ON p.id = pi.pipeline_id "
            f"WHERE pi.canonical_target IN ({t_ph}) "
            f"AND p.status IN ({p_ph}) "
            f"AND pi.status IN ({i_ph}){excl} "
            f"ORDER BY pi.pipeline_id ASC, pi.item_id ASC",
            params,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def find_stale_running_pipelines(
    stale_seconds: float = 30.0, *, db: Path | None = None
) -> list[dict[str, Any]]:
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        rows = conn.execute(
            "SELECT * FROM pipelines WHERE status IN ('running', 'pausing')"
        ).fetchall()
        now = datetime.now(timezone.utc)
        out: list[dict[str, Any]] = []
        for r in rows:
            hb = (r["heartbeat_at"] or "").strip()
            stale = not hb
            if hb:
                try:
                    dt = datetime.fromisoformat(hb.replace("Z", "+00:00"))
                    stale = (now - dt).total_seconds() >= stale_seconds
                except ValueError:
                    stale = True
            if stale:
                out.append(_pipeline_summary(r))
        return out
    finally:
        conn.close()


def link_active_pipeline_item(
    *,
    flow_id: int | None = None,
    run_id: int | None = None,
    only_if_unset: bool = False,
    db: Path | None = None,
) -> bool:
    """Best-effort eager linkage of active ``flow_id`` / ``run_id`` to the current pipeline item."""
    pipeline_id = (os.environ.get("WORKAGENT_PIPELINE_ID") or "").strip()
    item_id = (os.environ.get("WORKAGENT_PIPELINE_ITEM_ID") or "").strip()
    if not pipeline_id or not item_id:
        return False
    try:
        updates: dict[str, Any] = {}
        if flow_id is not None:
            fid = int(flow_id)
            if fid > 0:
                updates["flow_id"] = fid
        if run_id is not None:
            rid = int(run_id)
            if rid > 0:
                updates["run_id"] = rid
        if not updates:
            return False
        if only_if_unset:
            path = _ensure_db(db)
            conn = _connect_rows(path)
            try:
                assignments = [f"{k} = COALESCE({k}, ?)" for k in updates]
                assignments.append("updated_at = ?")
                cur = conn.execute(
                    f"UPDATE pipeline_items SET {', '.join(assignments)} "
                    "WHERE pipeline_id = ? AND item_id = ?",
                    [*updates.values(), _now_iso(), pipeline_id, item_id],
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()
        res = update_pipeline_item(pipeline_id, item_id, db=db, **updates)
        return res is not None
    except Exception:
        return False
