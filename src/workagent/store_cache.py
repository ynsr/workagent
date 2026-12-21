"""Persistent SQLite cache helpers for all managed cache tables.

Provides atomic upsert, read, clear, row-count, and canonical-timestamp
stats helpers normalized to ISO-8601 UTC ``updated_at``, plus error-safety
guards and repo-scoped CI invalidation.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import store_sqlite as _sq

#: Mapping of managed cache name -> (sqlite_table, canonical_timestamp_column).
MANAGED_CACHE_TABLES: dict[str, tuple[str, str]] = {
    "pr_cache": ("pr_cache", "checked_at"),
    "pr_checks": ("pr_checks", "updated_at"),
    "pr_review_threads": ("pr_review_threads", "updated_at"),
    "issue_cache": ("issue_cache", "fetched_at"),
    "pr_candidates_cache": ("pr_candidates_cache", "fetched_at"),
    "release_diff_cache": ("release_diff_cache", "fetched_at"),
    "release_caps": ("release_caps", "updated_at"),
    "harness_options": ("harness_options", "updated_at"),
}


def now_utc_iso() -> str:
    """Return current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def parse_iso_utc(raw: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string into an aware UTC datetime, or None."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def age_seconds(updated_at: str | None, *, now: datetime | None = None) -> float | None:
    """Elapsed seconds since *updated_at*, or None if missing/unparseable."""
    dt = parse_iso_utc(updated_at)
    if dt is None:
        return None
    ref = now if now is not None else datetime.now(timezone.utc)
    return max(0.0, (ref - dt).total_seconds())


def is_fresh(updated_at: str | None, threshold_s: int, *, now: datetime | None = None) -> bool:
    """True when *updated_at* is valid and younger than *threshold_s*."""
    age = age_seconds(updated_at, now=now)
    if age is None:
        return False
    return age < max(0, int(threshold_s))


# ── Generic cache table stats & clear ────────────────────────────────────────

def _table_spec(name: str) -> tuple[str, str]:
    spec = MANAGED_CACHE_TABLES.get(name)
    if spec is None:
        raise ValueError(f"unknown managed cache: {name!r}")
    return spec


def cache_row_count(path: Path, name: str) -> int:
    """Return total row count in managed cache table *name*."""
    table, _ = _table_spec(name)
    _sq.init_db(path)
    with _sq.connect(path) as conn:
        row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        return int(row[0]) if row else 0


def cache_last_updated(path: Path, name: str) -> str | None:
    """Return the most recent canonical timestamp (as ISO-8601 UTC) in *name*, or None."""
    table, ts_col = _table_spec(name)
    _sq.init_db(path)
    with _sq.connect(path) as conn:
        row = conn.execute(
            f"SELECT MAX({ts_col}) FROM {table} WHERE {ts_col} != ''"
        ).fetchone()
        if not row or not row[0]:
            return None
        return str(row[0])


def cache_stats(path: Path, name: str) -> dict[str, Any]:
    """Return ``{'row_count': int, 'updated_at': str | None}`` for *name*."""
    table, ts_col = _table_spec(name)
    _sq.init_db(path)
    with _sq.connect(path) as conn:
        row = conn.execute(
            f"SELECT COUNT(*), MAX(NULLIF({ts_col}, '')) FROM {table}"
        ).fetchone()
    if not row:
        return {"row_count": 0, "updated_at": None}
    return {
        "row_count": int(row[0] or 0),
        "updated_at": str(row[1]) if row[1] else None,
    }


def clear_cache_table(path: Path, name: str) -> int:
    """Delete all rows in managed cache table *name* and return deleted row count."""
    table, _ = _table_spec(name)
    _sq.init_db(path)
    with _sq.connect(path) as conn:
        cur = conn.execute(f"DELETE FROM {table}")
        return int(cur.rowcount or 0)


# ── release_caps persistent table helpers ────────────────────────────────────

def release_caps_key(tool: str, repo_path: str, release_branch: str) -> str:
    """Canonical composite key for release_caps rows."""
    return f"{tool}\x1f{repo_path}\x1f{release_branch}"


def get_release_caps_entry(path: Path, key: str) -> tuple[dict | None, str | None]:
    """Return ``(payload_dict, updated_at)`` for *key*, or ``(None, None)``."""
    _sq.init_db(path)
    try:
        with _sq.connect(path) as conn:
            row = conn.execute(
                "SELECT payload, updated_at FROM release_caps WHERE cache_key = ?",
                (key,),
            ).fetchone()
    except sqlite3.Error:
        return None, None
    if row is None:
        return None, None
    try:
        payload = json.loads(row[0] or "{}")
    except ValueError:
        return None, None
    if not isinstance(payload, dict):
        return None, None
    return payload, str(row[1] or "") or None


def set_release_caps_entry(path: Path, key: str, payload: dict) -> str:
    """Atomically upsert a release_caps row and return its updated_at ISO timestamp."""
    if not key or not isinstance(payload, dict):
        raise ValueError("release_caps requires non-empty key and dict payload")
    _sq.init_db(path)
    ts = now_utc_iso()
    with _sq.connect(path) as conn:
        conn.execute(
            "INSERT INTO release_caps (cache_key, payload, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(cache_key) DO UPDATE SET payload = excluded.payload, "
            "updated_at = excluded.updated_at",
            (key, json.dumps(payload), ts),
        )
    return ts


def delete_release_caps_entry(path: Path, key: str) -> int:
    """Delete one release_caps row by key."""
    _sq.init_db(path)
    with _sq.connect(path) as conn:
        cur = conn.execute("DELETE FROM release_caps WHERE cache_key = ?", (key,))
        return int(cur.rowcount or 0)


def clear_release_caps(path: Path) -> int:
    """Delete all release_caps rows."""
    return clear_cache_table(path, "release_caps")


# ── harness_options persistent table helpers ─────────────────────────────────

def get_harness_options_entry(path: Path, harness: str) -> tuple[dict | None, str | None]:
    """Return ``(payload_dict, updated_at)`` for *harness*, or ``(None, None)``."""
    if not harness:
        return None, None
    _sq.init_db(path)
    try:
        with _sq.connect(path) as conn:
            row = conn.execute(
                "SELECT payload, updated_at FROM harness_options WHERE harness = ?",
                (harness,),
            ).fetchone()
    except sqlite3.Error:
        return None, None
    if row is None:
        return None, None
    try:
        payload = json.loads(row[0] or "{}")
    except ValueError:
        return None, None
    if not isinstance(payload, dict):
        return None, None
    return payload, str(row[1] or "") or None


def set_harness_options_entry(path: Path, harness: str, payload: dict) -> str:
    """Atomically upsert a harness_options row and return its updated_at ISO timestamp."""
    if not harness or not isinstance(payload, dict):
        raise ValueError("harness_options requires non-empty harness and dict payload")
    _sq.init_db(path)
    ts = now_utc_iso()
    with _sq.connect(path) as conn:
        conn.execute(
            "INSERT INTO harness_options (harness, payload, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(harness) DO UPDATE SET payload = excluded.payload, "
            "updated_at = excluded.updated_at",
            (harness, json.dumps(payload), ts),
        )
    return ts


def delete_harness_options_entry(path: Path, harness: str) -> int:
    """Delete one harness_options row."""
    _sq.init_db(path)
    with _sq.connect(path) as conn:
        cur = conn.execute("DELETE FROM harness_options WHERE harness = ?", (harness,))
        return int(cur.rowcount or 0)


def clear_harness_options(path: Path) -> int:
    """Delete all harness_options rows."""
    return clear_cache_table(path, "harness_options")


# ── Repo-scoped CI invalidation ──────────────────────────────────────────────

def invalidate_repo_pr_ci_cache(repo_name: str, repo_path: str = "") -> int:
    """Clear ``ci_checked_at`` on pr_cache entries belonging to *repo_name* without
    dropping cached values, so the next poll/refresh re-evaluates CI with updated
    ``ci_ignore`` rules.
    """
    from . import store as _store
    links = _store.load_links(include_inactive=True)
    repos = _store.load_repos()
    repo_info = repos.get(repo_name) or {}
    target_paths = {p for p in (repo_path, str(repo_info.get("path") or "")) if p}
    target_keys = {k for k in (repo_name, *target_paths) if k}
    updated = 0
    for entry in links.values():
        if not isinstance(entry, dict):
            continue
        branch = str(entry.get("branch") or "")
        entry_repo = str(entry.get("repo") or "")
        if not branch:
            continue
        if entry_repo in target_keys or (repo_name and entry.get("repo_key") == repo_name):
            if _store.invalidate_pr_cache_fields(branch, {"ci"}, repo=entry_repo):
                updated += 1
    return updated
