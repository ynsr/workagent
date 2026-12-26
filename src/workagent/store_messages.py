"""Messages store: registered chat messages (messages table)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

#: Supported source apps — an enum, never free text.
APPS = ("mattermost",)

def extract_message_id(ref: str) -> str:
    """Return the raw message id for a bare id or a Mattermost permalink.

    Permalink shape: ``https://<host>/<team>/pl/<message_id>`` — the team
    segment is ignored, the trailing segment is the id (26-char lowercase
    alnum). Query/fragment/trailing slash tolerated. Anything else passes
    through unchanged; downstream resolution still rejects unknown ids.
    Mirrors ``extractMessageId`` in ``web/src/lib/messageLaunchConfig.ts`` —
    keep the two in sync when changing permalink rules.
    """
    raw = (ref or "").strip()
    if not raw or "/pl/" not in raw:
        return raw
    tail = raw.split("/pl/", 1)[1].strip().strip("/")
    tail = tail.split("?", 1)[0].split("#", 1)[0].strip().strip("/")
    cand = tail.split("/")[-1].strip() if tail else ""
    if len(cand) == 26 and all(c.islower() or c.isdigit() for c in cand):
        return cand
    return raw

def _connect(db: Path):
    from .store_sqlite import connect
    return connect(db)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row(r: sqlite3.Row | tuple) -> dict:
    d = dict(r) if isinstance(r, sqlite3.Row) else dict(r)
    try:
        d["repos"] = json.loads(d.get("repos") or "[]")
    except (TypeError, ValueError):
        d["repos"] = []
    try:
        d["worktrees"] = json.loads(d.get("worktrees") or "[]")
    except (TypeError, ValueError):
        d["worktrees"] = []
    try:
        d["related_repos"] = json.loads(d.get("related_repos") or "[]")
    except (TypeError, ValueError):
        d["related_repos"] = []
    return d


def _check_repos(conn, repos) -> list[str]:
    """Validate repos is a non-empty list of known repo keys."""
    from .errors import HarnessError
    keys = list(repos or [])
    if not keys:
        raise HarnessError("at least one --repo is required", exit_code=2)
    have = {r[0] for r in conn.execute(
        f"SELECT key_ref FROM repos WHERE key_ref IN ({', '.join('?' * len(keys))})",
        keys).fetchall()}
    missing = [k for k in keys if k not in have]
    if missing:
        raise HarnessError(f"unknown repos: {', '.join(missing)}", exit_code=2)
    return keys


def _check_worktrees(conn, worktrees) -> list[str]:
    """Validate worktrees is a list of known worktree ref_keys (may be empty)."""
    from .errors import HarnessError
    keys = list(worktrees or [])
    have = {r[0] for r in conn.execute(
        f"SELECT ref_key FROM worktrees WHERE ref_key IN ({', '.join('?' * len(keys))})",
        keys).fetchall()} if keys else set()
    missing = [k for k in keys if k not in have]
    if missing:
        raise HarnessError(f"unknown worktrees: {', '.join(missing)}", exit_code=2)
    return keys


def _check_related_repos(conn, related_repos) -> list[str]:
    """Validate related_repos is a list of known repo keys (may be empty)."""
    from .errors import HarnessError
    keys = list(related_repos or [])
    have = {r[0] for r in conn.execute(
        f"SELECT key_ref FROM repos WHERE key_ref IN ({', '.join('?' * len(keys))})",
        keys).fetchall()} if keys else set()
    missing = [k for k in keys if k not in have]
    if missing:
        raise HarnessError(f"unknown related repos: {', '.join(missing)}", exit_code=2)
    return keys


def create_message(db: Path, *, message_id: str, thread_id: str = "",
                   app_name: str = "mattermost", sender_username: str = "",
                   content: str = "", ts: str = "", repos=None,
                   related_repos=None, worktrees=None) -> dict:
    """Insert a registered message; repos must reference known repo keys.

    Accepts a bare id or a Mattermost permalink (normalized to the 26-char
    id, so the Register button can hand the permalink straight through).
    """
    from .errors import HarnessError
    message_id = extract_message_id(message_id or "")
    if not message_id.strip():
        raise HarnessError("--message-id is required", exit_code=2)
    if (app_name or "mattermost") not in APPS:
        raise HarnessError(f"app_name must be one of {', '.join(APPS)}",
                           exit_code=2)
    with _connect(db) as conn:
        keys = _check_repos(conn, repos)
        rel_keys = _check_related_repos(conn, related_repos)
        wt_keys = _check_worktrees(conn, worktrees)
        try:
            cur = conn.execute(
                "INSERT INTO messages (message_id, thread_id, app_name,"
                " sender_username, content, ts, repos, related_repos, worktrees, added_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (message_id.strip(), thread_id or "", app_name or "mattermost",
                 sender_username or "", content or "", ts or "",
                 json.dumps(keys), json.dumps(rel_keys), json.dumps(wt_keys), _now_iso()))
        except sqlite3.IntegrityError:
            raise HarnessError(
                f"message {message_id!r} already registered",
                exit_code=2) from None
        conn.row_factory = sqlite3.Row
        return _row(conn.execute("SELECT * FROM messages WHERE id = ?",
                                 (cur.lastrowid,)).fetchone())


def list_messages(db: Path, thread_id: str = "") -> list[dict]:
    """All messages (optionally scoped to one thread), oldest first."""
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        if thread_id:
            rows = conn.execute(
                "SELECT * FROM messages WHERE thread_id = ? ORDER BY id",
                (thread_id,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM messages ORDER BY id").fetchall()
        return [_row(r) for r in rows]


def get_message(db: Path, ref: str) -> dict | None:
    """One message by row id or message_id; None when unknown."""
    ref = extract_message_id(ref or "")
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        try:
            r = conn.execute("SELECT * FROM messages WHERE id = ?",
                             (ref,)).fetchone()
        except (sqlite3.InterfaceError, ValueError):
            r = None
        if r is not None:
            return _row(r)
        r = conn.execute("SELECT * FROM messages WHERE message_id = ?",
                         (ref,)).fetchone()
        return _row(r) if r is not None else None


def resolve_message(db: Path, ref: str) -> dict:
    """Exact (id/message_id) → substring fallback; miss/ambiguity → exit 2."""
    from .errors import HarnessError
    ref = extract_message_id(ref or "")
    hit = get_message(db, ref)
    if hit is not None:
        return hit
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        rows = [_row(r) for r in conn.execute(
            "SELECT * FROM messages WHERE message_id LIKE ?"
            " OR thread_id = ? OR content LIKE ?",
            (f"%{ref}%", ref, f"%{ref}%"))]
    if not rows:
        raise HarnessError(f"unknown message: {ref!r}", exit_code=2)
    if len(rows) > 1:
        raise HarnessError(
            "ambiguous message ref %r: %s"
            % (ref, ", ".join(r["message_id"] for r in rows)),
            exit_code=2)
    return rows[0]


def update_message(db: Path, ref: str, **fields) -> dict:
    """Update mutable fields (pass ``new_message_id`` to rename)."""
    from .errors import HarnessError
    import sqlite3 as _sqlite3
    allowed = {"thread_id", "app_name", "sender_username", "content", "ts",
               "repos", "related_repos", "worktrees", "new_message_id"}
    unknown = set(fields) - allowed
    if unknown:
        raise HarnessError(f"unknown fields: {sorted(unknown)}", exit_code=2)
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        base = resolve_message(db, ref)
        if "repos" in fields:
            fields["repos"] = json.dumps(_check_repos(conn, fields["repos"]))
        if "related_repos" in fields:
            fields["related_repos"] = json.dumps(_check_related_repos(conn, fields["related_repos"]))
        if "worktrees" in fields:
            fields["worktrees"] = json.dumps(_check_worktrees(conn, fields["worktrees"]))
        if "new_message_id" in fields:
            new_id = (fields.pop("new_message_id") or "").strip()
            if not new_id:
                raise HarnessError("--new-message-id must not be blank",
                                   exit_code=2)
            fields["message_id"] = new_id
        if "app_name" in fields and fields["app_name"] not in APPS:
            raise HarnessError(
                f"app_name must be one of {', '.join(APPS)}", exit_code=2)
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            try:
                conn.execute(f"UPDATE messages SET {sets} WHERE id = ?",
                             (*fields.values(), base["id"]))
            except _sqlite3.IntegrityError:
                raise HarnessError(
                    f"message {fields.get('message_id', '')!r} already registered",
                    exit_code=2) from None
        return _row(conn.execute("SELECT * FROM messages WHERE id = ?",
                                 (base["id"],)).fetchone())


def delete_message(db: Path, ref: str) -> None:
    """Delete one message; unknown ref → HarnessError exit 2."""
    with _connect(db) as conn:
        base = resolve_message(db, ref)
        conn.execute("DELETE FROM messages WHERE id = ?", (base["id"],))


_CRUD_MESSAGE_SUBS = frozenset({"add", "list", "show", "update", "remove"})


def _is_crud_message_run(row: dict) -> bool:
    """True for non-session message CRUD commands (add/list/show/update/remove)."""
    if str(row.get("command") or "") != "message":
        return False
    args = row.get("args") or []
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            args = []
    return bool(args) and str(args[0]) in _CRUD_MESSAGE_SUBS


def _resolve_run_message_id(row: dict) -> str:
    """Resolve the exact message_id attributed to *row* (or ``""``)."""
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    direct = str(meta.get("message_id") or "").strip()
    if direct:
        return direct
    from .web_runs import _message_id_for_run
    args = row.get("args") if isinstance(row.get("args"), list) else []
    return _message_id_for_run(
        str(row.get("command") or ""),
        list(args),
        str(meta.get("target") or ""),
        meta,
    )


def _run_matches_message(row: dict, mid: str) -> bool:
    """True when *row* is attributed to exact message_id *mid* (no substring false positives)."""
    return _resolve_run_message_id(row) == mid


def _collapse_and_sort_runs(by_id: dict[int, dict], *, collapse_wrappers: bool = True) -> list[dict]:
    """Optionally hide ``origin='web-run'`` wrappers when a child row is present; sort newest first."""
    if not by_id:
        return []
    if collapse_wrappers:
        parents_with_children = {
            int(d["parent_run_id"])
            for d in by_id.values()
            if d.get("parent_run_id") is not None and int(d["parent_run_id"]) in by_id
        }
        filtered = [
            d for rid, d in by_id.items()
            if not (
                rid in parents_with_children
                and isinstance(d.get("metadata"), dict)
                and d["metadata"].get("origin") == "web-run"
            )
        ]
    else:
        filtered = list(by_id.values())
    filtered.sort(key=lambda d: int(d["id"]), reverse=True)
    return filtered


def _latest_run_summary(rows: list[dict]) -> dict | None:
    """Return the newest resumable run summary, or the newest summary if none are resumable."""
    if not rows:
        return None
    first: dict | None = None
    for r in rows:
        s = message_run_summary(r)
        if first is None:
            first = s
        if _is_resumable_summary(s):
            return s
    return first


def repo_name_for_workdir(workdir: str, candidate_repos: list[str] | None = None) -> str:
    """Resolve registered repo name matching *workdir* (preferring *candidate_repos*)."""
    wd = (workdir or "").strip()
    if not wd:
        return ""
    try:
        from . import store as _store
        reg = _store.load_repos() or {}
        cands = list(candidate_repos) if candidate_repos else list(reg.keys())
        for name in cands:
            info = reg.get(name) or {}
            if str(info.get("path") or "").strip() == wd:
                return name
    except Exception:
        pass
    return ""


def runs_for_message(
    db: Path,
    message_id: str,
    limit: int | None = 50,
    *,
    collapse_wrappers: bool = True,
) -> list[dict]:
    """Persisted runs attributed to *message_id*, newest first.

    Matches canonical ``metadata.message_id`` as well as legacy rows whose
    ``metadata.target`` or ``args`` reference *message_id* (exact match after
    SQL pre-filter to prevent substring/wildcard collisions), plus child runs
    spawned under any matched web-run wrapper. Pure CRUD commands
    (add/list/show/update/remove) are excluded. When *collapse_wrappers* is
    True, an outer ``origin='web-run'`` row is hidden if one of its child
    harness rows is already in the matched set so each invocation counts once.
    Pass ``limit=None`` to return all matched rows without truncation.
    """
    mid = extract_message_id(message_id or "").strip()
    if not mid or not db.exists():
        return []
    from . import store_sqlite as _sq
    like_mid = f"%{mid}%"
    like_target = f"message:%{mid}%"
    like_msg_arg = f"%msg:{mid}%"
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        direct_rows = conn.execute(
            "SELECT r.* FROM runs r"
            " WHERE json_extract(r.metadata, '$.message_id') = ?"
            "    OR json_extract(r.metadata, '$.target') = ?"
            "    OR json_extract(r.metadata, '$.target') LIKE ?"
            "    OR (r.command = 'message' AND r.args LIKE ?)"
            "    OR r.args LIKE ?"
            " ORDER BY r.id DESC",
            (mid, f"message:{mid}", like_target, like_mid, like_msg_arg),
        ).fetchall()
        by_id: dict[int, dict] = {}
        for r in direct_rows:
            d = _sq._run_dict(r)
            if _is_crud_message_run(d):
                continue
            if not _run_matches_message(d, mid):
                continue
            by_id[int(d["id"])] = d
        if by_id:
            placeholders = ", ".join("?" * len(by_id))
            child_rows = conn.execute(
                f"SELECT r.* FROM runs r WHERE r.parent_run_id IN ({placeholders})"
                " ORDER BY r.id DESC",
                tuple(by_id.keys()),
            ).fetchall()
            for r in child_rows:
                d = _sq._run_dict(r)
                if _is_crud_message_run(d):
                    continue
                by_id[int(d["id"])] = d
    filtered = _collapse_and_sort_runs(by_id, collapse_wrappers=collapse_wrappers)
    if limit is None:
        return filtered
    return filtered[:max(1, int(limit))]


def _safe_http_url(raw: object) -> str | None:
    s = str(raw or "").strip()
    return s if s.startswith(("http://", "https://")) else None


def extract_run_chat_url(harness_name: str, session_file: str, metadata: dict | None) -> str | None:
    """Return a validated http(s) chat_url for a run, or None."""
    from .gmd_harness import GmdHarness
    meta = metadata if isinstance(metadata, dict) else {}
    if harness_name == GmdHarness.name:
        try:
            from .gmd_helpers import extract_gmd_run_details
            _cu, _ = extract_gmd_run_details(session_file, meta)
            return _safe_http_url(_cu)
        except Exception:
            return _safe_http_url(meta.get("chat_url"))
    if meta.get("chat_url"):
        return _safe_http_url(meta.get("chat_url"))
    return None


def message_run_summary(row: dict) -> dict:
    """Compact session/run summary for message list/detail API & CLI."""
    from .web_runs import _persisted_summary
    s = _persisted_summary(row)
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    action = str(meta.get("subcommand") or meta.get("action") or s.get("command") or "")
    hname = s.get("harness_name") or ""
    session_file = s.get("session_file") or ""
    chat_url = extract_run_chat_url(hname, session_file, meta)
    return {
        "id": s["id"],
        "db_id": int(row["id"]),
        "command": s["command"],
        "action": action,
        "harness_name": hname,
        "model_id": s.get("model_id") or "",
        "state": s.get("state") or "",
        "session_file": session_file,
        "transcript_ready": bool(s.get("transcript_ready")),
        "resume_command": s.get("resume_command") or "",
        "chat_url": chat_url,
        "workdir": s.get("workdir") or s.get("worktree") or "",
        "worktree_ref": s.get("worktree_ref"),
        "created_at": str(row.get("created_at") or ""),
        "created": s.get("created") or 0.0,
    }


def _is_resumable_summary(s: dict) -> bool:
    from .gmd_harness import GmdHarness
    if s.get("harness_name") == GmdHarness.name:
        return bool(s.get("chat_url") or s.get("transcript_ready"))
    return bool(s.get("transcript_ready") and s.get("workdir") and s.get("session_file"))


def enrich_message_with_runs(db: Path, msg: dict) -> dict:
    """Return a copy of *msg* augmented with exact ``run_count`` and ``latest_run``."""
    out = dict(msg)
    rows = runs_for_message(db, str(msg.get("message_id") or ""), limit=None)
    out["run_count"] = len(rows)
    out["latest_run"] = _latest_run_summary(rows)
    return out


def enrich_messages_with_runs(db: Path, messages: list[dict]) -> list[dict]:
    """Batch-load message runs in O(1) queries and attach ``run_count`` and ``latest_run``."""
    if not messages:
        return []
    wanted = {
        extract_message_id(str(m.get("message_id") or "")).strip()
        for m in messages
    }
    wanted.discard("")
    if not wanted or not db.exists():
        return [{**m, "run_count": 0, "latest_run": None} for m in messages]
    from . import store_sqlite as _sq
    grouped: dict[str, dict[int, dict]] = {}
    parent_to_mid: dict[int, str] = {}
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        direct_rows = conn.execute(
            "SELECT r.* FROM runs r"
            " WHERE (json_extract(r.metadata, '$.message_id') IS NOT NULL"
            "        AND json_extract(r.metadata, '$.message_id') != '')"
            "    OR json_extract(r.metadata, '$.target') LIKE 'message:%'"
            "    OR r.command = 'message'"
            "    OR r.args LIKE '%msg:%'"
            " ORDER BY r.id DESC"
        ).fetchall()
        for r in direct_rows:
            d = _sq._run_dict(r)
            if _is_crud_message_run(d):
                continue
            mid = _resolve_run_message_id(d)
            if mid not in wanted:
                continue
            rid = int(d["id"])
            grouped.setdefault(mid, {})[rid] = d
            parent_to_mid[rid] = mid
        parent_ids = list(parent_to_mid.keys())
        for i in range(0, len(parent_ids), 500):
            chunk = parent_ids[i:i + 500]
            placeholders = ", ".join("?" * len(chunk))
            child_rows = conn.execute(
                f"SELECT r.* FROM runs r WHERE r.parent_run_id IN ({placeholders})"
                " ORDER BY r.id DESC",
                tuple(chunk),
            ).fetchall()
            for r in child_rows:
                d = _sq._run_dict(r)
                if _is_crud_message_run(d):
                    continue
                pmid = parent_to_mid.get(int(d["parent_run_id"]))
                if pmid:
                    grouped.setdefault(pmid, {})[int(d["id"])] = d
    result: list[dict] = []
    for m in messages:
        out = dict(m)
        mid = extract_message_id(str(m.get("message_id") or "")).strip()
        rows = _collapse_and_sort_runs(grouped.get(mid, {}), collapse_wrappers=True)
        out["run_count"] = len(rows)
        out["latest_run"] = _latest_run_summary(rows)
        result.append(out)
    return result
