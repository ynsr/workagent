"""SQLite CRUD for reusable multi-wave pipeline templates."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

_LABEL_RE = re.compile(r"^[a-z0-9_]+$")


def _normalize_label(raw: str) -> str:
    from .store_pipelines import PipelineValidationError

    s = re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")
    if not s or not _LABEL_RE.match(s):
        raise PipelineValidationError(f"invalid pipeline template label: {raw!r}")
    return s


def _template_row(row: sqlite3.Row) -> dict[str, Any]:
    from .store_pipelines import _json_loads

    return {
        "id": row["id"],
        "label": row["label"],
        "name": row["name"],
        "description": row["description"],
        "spec": _json_loads(row["spec_json"], {}),
        "spec_json": row["spec_json"],
        "created_at": row["created_at"],
        "modified_at": row["modified_at"],
    }


def create_pipeline_template(
    name: str,
    spec: dict[str, Any] | str,
    *,
    label: str = "",
    description: str = "",
    db: Path | None = None,
) -> dict[str, Any]:
    from .store_pipelines import (
        PipelineConflictError,
        PipelineValidationError,
        _connect_rows,
        _ensure_db,
        _json_str,
        _now_iso,
    )

    nm = (name or "").strip()
    if not nm:
        raise PipelineValidationError("template name must not be empty")
    lbl = _normalize_label(label or nm)
    spec_s = _json_str(spec)
    now = _now_iso()
    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        cur = conn.execute(
            "INSERT INTO pipeline_templates (label, name, description, spec_json, created_at, modified_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (lbl, nm, description or "", spec_s, now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM pipeline_templates WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _template_row(row)
    except sqlite3.IntegrityError as exc:
        raise PipelineConflictError(f"pipeline template label already exists: {lbl!r}") from exc
    finally:
        conn.close()


def list_pipeline_templates(*, db: Path | None = None) -> list[dict[str, Any]]:
    from .store_pipelines import _connect_rows, _ensure_db

    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        rows = conn.execute("SELECT * FROM pipeline_templates ORDER BY label ASC").fetchall()
        return [_template_row(r) for r in rows]
    finally:
        conn.close()


def get_pipeline_template(label: str, *, db: Path | None = None) -> dict[str, Any] | None:
    from .store_pipelines import _connect_rows, _ensure_db

    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        row = conn.execute("SELECT * FROM pipeline_templates WHERE label = ?", (label,)).fetchone()
        return _template_row(row) if row is not None else None
    finally:
        conn.close()


def update_pipeline_template(
    label: str,
    *,
    name: str | None = None,
    description: str | None = None,
    spec: dict[str, Any] | str | None = None,
    new_label: str | None = None,
    db: Path | None = None,
) -> dict[str, Any]:
    from .store_pipelines import (
        PipelineConflictError,
        PipelineNotFoundError,
        PipelineValidationError,
        _connect_rows,
        _ensure_db,
        _json_str,
        _now_iso,
    )

    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        existing = conn.execute("SELECT * FROM pipeline_templates WHERE label = ?", (label,)).fetchone()
        if existing is None:
            raise PipelineNotFoundError(f"unknown pipeline template: {label!r}")
        updates: dict[str, Any] = {"modified_at": _now_iso()}
        if name is not None:
            nm = name.strip()
            if not nm:
                raise PipelineValidationError("template name must not be empty")
            updates["name"] = nm
        if description is not None:
            updates["description"] = description
        if spec is not None:
            updates["spec_json"] = _json_str(spec)
        target_label = label
        if new_label is not None:
            target_label = _normalize_label(new_label)
            updates["label"] = target_label
        sets = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(
            f"UPDATE pipeline_templates SET {sets} WHERE label = ?",
            [*updates.values(), label],
        )
        conn.commit()
        row = conn.execute("SELECT * FROM pipeline_templates WHERE label = ?", (target_label,)).fetchone()
        return _template_row(row)
    except sqlite3.IntegrityError as exc:
        raise PipelineConflictError(f"pipeline template label already exists: {new_label!r}") from exc
    finally:
        conn.close()


def delete_pipeline_template(label: str, *, db: Path | None = None) -> bool:
    from .store_pipelines import _connect_rows, _ensure_db

    path = _ensure_db(db)
    conn = _connect_rows(path)
    try:
        cur = conn.execute("DELETE FROM pipeline_templates WHERE label = ?", (label,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()
