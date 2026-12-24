"""SQLite trackers + repos tables (split from store_sqlite; re-exported via facade)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .store_sqlite import _norm, _tracker_meta, connect, init_db, normalize_vendor

def _parse_ci_ignore(raw: object) -> list[str]:
    """ci_ignore JSON text -> list[str]; invalid/empty -> [] (never raise)."""
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if not raw or not isinstance(raw, str):
        return []
    import json as _json
    try:
        data = _json.loads(raw)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
    except (_json.JSONDecodeError, TypeError):
        pass
    return []


def _parse_commands(raw: object) -> dict:
    """commands JSON text → dict; invalid/empty → {} (no gate, never raise)."""
    import json
    if not raw or not isinstance(raw, str):
        return {}
    try:
        val = json.loads(raw)
    except Exception:
        return {}
    return val if isinstance(val, dict) else {}
def _parse_overlay_buttons(raw: object) -> dict:
    """overlay_buttons JSON text → {button_id: bool}; invalid/empty → {} (all visible, never raise)."""
    import json
    if not raw or not isinstance(raw, str):
        return {}
    try:
        val = json.loads(raw)
    except Exception:
        return {}
    if not isinstance(val, dict):
        return {}
    return {str(k): bool(v) for k, v in val.items()}


def rename_overlay_key(path: Path, kind: str, old_label: str, new_label: str) -> int:
    """Move one overlay key (`<kind>:<old>` → `<kind>:<new>`) on every repo row.

    *kind* is ``flow`` or ``action``. The old visibility carries over unless
    the new key already exists on that repo (explicit wins, stale old dropped
    either way). Returns the repo-row count touched.
    """
    old_id, new_id = f"{kind}:{old_label}", f"{kind}:{new_label}"
    init_db(path)
    import json as _json
    touched = 0
    with connect(path) as conn:
        rows = conn.execute("SELECT key_ref, overlay_buttons FROM repos").fetchall()
        for key_ref, raw in rows:
            cur = _parse_overlay_buttons(raw)
            if old_id not in cur:
                continue
            old_v = cur.pop(old_id)
            cur.setdefault(new_id, old_v)
            conn.execute("UPDATE repos SET overlay_buttons = ? WHERE key_ref = ?",
                         (_json.dumps(cur), key_ref))
            touched += 1
    return touched


def prune_overlay_keys(path: Path, kind: str, label: str) -> int:
    """Drop one overlay key (`<kind>:<label>`) from every repo row.

    Used on item delete; returns the repo-row count touched.
    """
    dead = f"{kind}:{label}"
    init_db(path)
    import json as _json
    touched = 0
    with connect(path) as conn:
        rows = conn.execute("SELECT key_ref, overlay_buttons FROM repos").fetchall()
        for key_ref, raw in rows:
            cur = _parse_overlay_buttons(raw)
            if dead not in cur:
                continue
            del cur[dead]
            conn.execute("UPDATE repos SET overlay_buttons = ? WHERE key_ref = ?",
                         (_json.dumps(cur), key_ref))
            touched += 1
    return touched

def load_trackers(path: Path) -> dict:
    """{tracker_id: {"repos", "vendor", "remote_url, "fetch_enabled", "is_enabled"}} — SQLite source of truth."""
    if not path.exists():
        return {}
    init_db(path)
    with connect(path) as conn:
        conn.row_factory = sqlite3.Row
        out: dict = {}
        for t in conn.execute("SELECT key_ref, vendor, remote_url, fetch_enabled, is_enabled FROM trackers ORDER BY key_ref"):
            tid = t["key_ref"]
            rows = conn.execute(
                "SELECT r.path FROM tracker_repos tr JOIN repos r"
                " ON r.key_ref = tr.repo_key WHERE tr.tracker_key = ?"
                " ORDER BY r.path", (tid,))
            out[tid] = {"repos": [r["path"] for r in rows],
                        "vendor": t["vendor"], "remote_url": t["remote_url"],
                        "fetch_enabled": bool(t["fetch_enabled"]),
                        "is_enabled": bool(t["is_enabled"])}
        return out


def load_tracker_rows(path: Path) -> list[dict]:
    """Flat tracker rows for CRUD UIs: key/vendor/remote_url/fetch/is_enabled + repo count."""
    if not path.exists():
        return []
    init_db(path)
    with connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            "SELECT t.key_ref AS key, t.vendor, t.remote_url, t.fetch_enabled, t.is_enabled,"
            " COUNT(tr.repo_key) AS repos"
            " FROM trackers t LEFT JOIN tracker_repos tr"
            " ON tr.tracker_key = t.key_ref GROUP BY t.key_ref ORDER BY t.key_ref")]

def upsert_tracker(path: Path, tid: str, vendor: str = "", remote_url: str = "",
                   fetch_enabled: bool | None = None,
                   is_enabled: bool | None = None) -> dict:
    """Create/update a tracker row; blank vendor derives from the key.

    remote_url is mandatory and stored as given (no key fallback);
    blank raises ValueError. fetch_enabled/is_enabled None keep the
    existing value (or the default for new rows); explicit bool sets it.
    Returns the stored row.
    """
    init_db(path)
    vendor = normalize_vendor(vendor)
    v, _u = _tracker_meta(tid)
    vendor = vendor or v
    remote_url = (remote_url or "").strip()
    if not remote_url:
        raise ValueError(f"remote_url is required for tracker {tid!r}")
    from .store_sqlite import _default_fetch_enabled
    with connect(path) as conn:
        cur = conn.execute("SELECT fetch_enabled, is_enabled FROM trackers WHERE key_ref = ?", (tid,)).fetchone()
        default = _default_fetch_enabled(tid=tid)
        fe = default if cur is None else cur[0]
        ie = 1 if cur is None else cur[1]
        if fetch_enabled is not None:
            fe = 1 if fetch_enabled else 0
        if is_enabled is not None:
            ie = 1 if is_enabled else 0
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url, fetch_enabled, is_enabled) VALUES (?, ?, ?, ?, ?)"
                     " ON CONFLICT(key_ref) DO UPDATE SET vendor=excluded.vendor,"
                     " remote_url=excluded.remote_url, fetch_enabled=excluded.fetch_enabled,"
                     " is_enabled=excluded.is_enabled",
                     (tid, vendor, remote_url, fe, ie))
        conn.execute("DELETE FROM issue_cache")
        conn.row_factory = sqlite3.Row
        return dict(conn.execute("SELECT key_ref AS key, vendor, remote_url, fetch_enabled, is_enabled FROM trackers"
                                 " WHERE key_ref = ?", (tid,)).fetchone())

def _upsert_tracker_conn(conn, tid: str, vendor: str = "", remote_url: str = "") -> None:
    """Conn-scoped ensure (no nested connect → no lock).

    Blank vendor/remote_url never clobbers a customized row: INSERT fills
    derived defaults only when the row is new, and the conflict branch
    updates just the explicitly passed fields.
    """
    vendor = normalize_vendor(vendor)
    v, u = _tracker_meta(tid)
    dv, du = v, u
    if vendor and remote_url:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES (?, ?, ?)"
                     " ON CONFLICT(key_ref) DO UPDATE SET vendor=excluded.vendor,"
                     " remote_url=excluded.remote_url", (tid, vendor, remote_url))
    elif vendor:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES (?, ?, ?)"
                     " ON CONFLICT(key_ref) DO UPDATE SET vendor=excluded.vendor",
                     (tid, vendor, du))
    elif remote_url:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES (?, ?, ?)"
                     " ON CONFLICT(key_ref) DO UPDATE SET remote_url=excluded.remote_url",
                     (tid, dv, remote_url))
    else:
        conn.execute("INSERT OR IGNORE INTO trackers (key_ref, vendor, remote_url)"
                     " VALUES (?, ?, ?)", (tid, dv, du))


def delete_tracker(path: Path, tid: str) -> bool:
    """Delete a tracker row (links cascade); True when it existed."""
    init_db(path)
    with connect(path) as conn:
        deleted = conn.execute("DELETE FROM trackers WHERE key_ref = ?", (tid,)).rowcount > 0
        if deleted:
            conn.execute("DELETE FROM issue_cache")
        return deleted


def load_repos(path: Path) -> dict:
    """{name: {path, trackers, remote, tool}} registry from SQLite.

    Trackers come only from the tracker_repos join (repos.tracker_key is
    gone — schema v2). ``trackers`` is the sorted linked-tracker list;
    ``tracker`` keeps the first for backward-compatible callers.
    """
    if not path.exists():
        return {}
    init_db(path)
    with connect(path) as conn:
        conn.row_factory = sqlite3.Row
        out: dict = {}
        for r in conn.execute("SELECT key_ref, name, path, remote, tool, fetch_enabled, default_branch, release_branch, commands, overlay_buttons, auto_fix_ci, auto_fix_reviews, ci_ignore, rollback_var, rollback_workflow, rollback_ref_kind FROM repos ORDER BY name"):
            d = dict(r)
            tids = [x["tracker_key"] for x in conn.execute(
                "SELECT tracker_key FROM tracker_repos WHERE repo_key = ? ORDER BY tracker_key",
                (d["key_ref"],))]
            out[d["name"] or d["key_ref"]] = {
                "path": d["path"], "trackers": tids, "tracker": tids[0] if tids else "",
                "remote": d["remote"], "tool": d["tool"] or None,
                "fetch_enabled": bool(d.get("fetch_enabled", 1)),
                "default_branch": d.get("default_branch") or "",
                "release_branch": d.get("release_branch") or "",
                "commands": _parse_commands(d.get("commands")),
                "overlay_buttons": _parse_overlay_buttons(d.get("overlay_buttons")),
                "auto_fix_ci": bool(d.get("auto_fix_ci", 0)),
                "auto_fix_reviews": bool(d.get("auto_fix_reviews", 0)),
                "ci_ignore": _parse_ci_ignore(d.get("ci_ignore")),
                "rollback_var": d.get("rollback_var") or "",
                "rollback_workflow": d.get("rollback_workflow") or "",
                "rollback_ref_kind": d.get("rollback_ref_kind") or "tags"}
        return out


def ensure_tracker(path: Path, tid: str) -> None:
    """Ensure a tracker row exists (vendor/remote_url derived from the key)."""
    init_db(path)
    with connect(path) as conn:
        _upsert_tracker_conn(conn, tid)


def add_tracker_repo(path: Path, tid: str, repo_path: str) -> bool:
    """Link *repo_path* under *tid*; True when newly recorded.

    Pure join write: ensures the tracker row (meta derived from the key)
    and a path-keyed repo row, then the tracker_repos link.
    """
    init_db(path)
    norm = _norm(repo_path)
    with connect(path) as conn:
        conn.row_factory = sqlite3.Row
        _upsert_tracker_conn(conn, tid)
        row = conn.execute("SELECT key_ref FROM repos WHERE path = ?", (norm,)).fetchone()
        if row is None:
            key = norm
            base = key.rsplit("/", 1)[-1] if "/" in key else key
            repo_key = _insert_path_keyed_repo(conn, key, base)
        else:
            repo_key = row["key_ref"]
        cur = conn.execute(
            "SELECT 1 FROM tracker_repos WHERE tracker_key = ? AND repo_key = ?",
            (tid, repo_key)).fetchone()
        if cur is None:
            conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES (?, ?)",
                         (tid, repo_key))
            return True
        return False


def remove_tracker_repo(path: Path, tid: str, repo_path: str | None = None) -> bool:
    """Drop one repo link (or the whole tracker when *repo_path* is None)."""
    init_db(path)
    with connect(path) as conn:
        if repo_path is None:
            cur = conn.execute("DELETE FROM trackers WHERE key_ref = ?", (tid,))
            return cur.rowcount > 0
        norm = _norm(repo_path)
        row = conn.execute("SELECT key_ref FROM repos WHERE path = ?", (norm,)).fetchone()
        if row is None:
            return False
        cur = conn.execute(
            "DELETE FROM tracker_repos WHERE tracker_key = ? AND repo_key = ?",
            (tid, row["key_ref"]))
        if cur.rowcount == 0:
            return False
        left = conn.execute("SELECT 1 FROM tracker_repos WHERE tracker_key = ?",
                            (tid,)).fetchone()
        if left is None:
            conn.execute("DELETE FROM trackers WHERE key_ref = ?", (tid,))
        return True
def _claim_repo_name(conn, base: str, skip_key_ref: str = "") -> str:
    """Free repo name for *base* (issue #54): ``base``, else ``base-2…``.

    Used by path-keyed auto-creates whose basename may collide (two
    hosts, two dirs, one basename). Rows named by ``skip_key_ref`` never
    block the claim (self-rename). Never raises — always returns a name
    the UNIQUE index will accept.
    """
    want = (base or "").strip() or "repo"
    taken = {r[0] for r in conn.execute("SELECT name FROM repos WHERE key_ref != ?", (skip_key_ref,))}
    if want not in taken:
        return want
    i = 2
    while f"{want}-{i}" in taken:
        i += 1
    return f"{want}-{i}"
def _insert_path_keyed_repo(conn, norm: str, base: str) -> str:
    """INSERT a path-keyed repo row, retrying on concurrent name claims.

    _claim_repo_name is check-then-insert: two processes can claim the
    same suffix and the loser hits the name UNIQUE index. Retry with a
    fresh claim instead of leaking sqlite3.IntegrityError (single-user
    CLI; concurrent runs are rare but auto-create paths must not crash).
    Returns the repo key_ref (the path). Raises HarnessError when the
    path is already registered under a different key (should not happen —
    callers check first).
    """
    for _ in range(5):
        name = _claim_repo_name(conn, base)
        try:
            conn.execute("INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
                         (norm, norm, name))
        except sqlite3.IntegrityError:
            clash = conn.execute(
                "SELECT key_ref, path FROM repos WHERE path = ? OR name = ?",
                (norm, name)).fetchone()
            if clash is not None and clash[1] == norm:
                return clash[0]
            continue
        return norm
    from .errors import HarnessError  # local: store_sqlite imports this module at load
    raise HarnessError(
        f"could not auto-register repo {norm!r}: concurrent registration;"
        " retry the command", exit_code=2)



def register_repo_row(path: Path, name: str, repo_path: str, tracker_key: str,
                      remote: str = "", tool: str | None = None,
                      fetch_enabled: bool | None = None,
                      default_branch: str | None = None,
                      release_branch: str | None = None,
                      commands: dict | None = None,
                      overlay_buttons: dict | None = None,
                      auto_fix_ci: bool | None = None,
                      auto_fix_reviews: bool | None = None,
                      ci_ignore: list[str] | None = None) -> None:
    """Upsert a named registry row and link it to *tracker_key* (join-only).

    tracker_key stays mandatory: an explicit key wins, else the caller
    derives it from the origin remote. The repo row itself carries no
    tracker column — the mapping lives in tracker_repos. Branch args None
    preserve the stored values; explicit '' clears. overlay_buttons None
    preserves; {} (empty dict) resets to all-visible. A taken *name* bound
    to another path raises (issue #54 — names are UNIQUE); the same path
    under a different name re-keys (issue #30).
    """
    if not tracker_key:
        raise ValueError("tracker_key is mandatory")
    init_db(path)
    norm = _norm(repo_path)
    with connect(path) as conn:
        # Defer FK enforcement to commit for the whole txn (no-op if set
        # after the first write — issue #30): the same-path rename below
        # re-keys repos.key_ref while children still reference the old key.
        conn.execute("PRAGMA defer_foreign_keys = ON")
        _upsert_tracker_conn(conn, tracker_key)
        # Same normalized path under a different registry name: reuse the
        # existing row (update name/remote/tool) instead of dying on the
        hit = conn.execute("SELECT key_ref FROM repos WHERE path = ?", (norm,)).fetchone()
        clash = conn.execute(
            "SELECT path, key_ref FROM repos WHERE name = ?", (name,)).fetchone()
        from .errors import HarnessError  # local: store_sqlite imports this module at load
        if clash is not None and (hit is None or clash[1] != hit[0]) \
                and _norm(clash[0]) != norm:
            raise HarnessError(
                f"repo name {name!r} already registered for {clash[0]};"
                " use another --name or remove it first", exit_code=2)
        if hit is not None and hit[0] != name:
            # Deferred-FK same-path rename (issue #30): child re-keys and
            # the parent rename land before commit-time checks.
            conn.execute("UPDATE OR IGNORE tracker_repos SET repo_key = ? WHERE repo_key = ?",
                         (name, hit[0]))
            conn.execute("UPDATE worktrees SET repo_key = ? WHERE repo_key = ?",
                         (name, hit[0]))
            conn.execute("UPDATE repos SET key_ref = ?, name = ?, remote = ?, tool = ?"
                         " WHERE key_ref = ?",
                         (name, name, remote or "", tool or "", hit[0]))
        fe_cur = conn.execute("SELECT fetch_enabled, default_branch, release_branch, commands, overlay_buttons, auto_fix_ci, auto_fix_reviews, ci_ignore FROM repos WHERE key_ref = ? OR path = ?",
                              (name, norm)).fetchone()
        from .store_sqlite import _default_fetch_enabled
        fe = fe_cur[0] if fe_cur is not None else _default_fetch_enabled(tool=tool or "")
        if fetch_enabled is not None:
            fe = 1 if fetch_enabled else 0
        stored_default = fe_cur[1] if fe_cur is not None else ""
        stored_release = fe_cur[2] if fe_cur is not None else ""
        new_default = stored_default if default_branch is None else default_branch
        new_release = stored_release if release_branch is None else release_branch
        import json as _json
        stored_commands = _parse_commands(fe_cur[3] if fe_cur is not None else None)
        new_commands = stored_commands if commands is None else (commands or {})
        stored_overlay = _parse_overlay_buttons(fe_cur[4] if fe_cur is not None else None)
        new_overlay = stored_overlay if overlay_buttons is None else (overlay_buttons or {})
        stored_auto_ci = int(fe_cur[5]) if fe_cur is not None and fe_cur[5] is not None else 0
        stored_auto_rev = int(fe_cur[6]) if fe_cur is not None and fe_cur[6] is not None else 0
        new_auto_ci = stored_auto_ci if auto_fix_ci is None else (1 if auto_fix_ci else 0)
        new_auto_rev = stored_auto_rev if auto_fix_reviews is None else (1 if auto_fix_reviews else 0)
        stored_ci_ignore = _parse_ci_ignore(fe_cur[7] if fe_cur is not None else None)
        new_ci_ignore = stored_ci_ignore if ci_ignore is None else [str(x).strip() for x in ci_ignore if str(x).strip()]
        conn.execute("INSERT INTO repos (key_ref, path, name, remote, tool, fetch_enabled, default_branch, release_branch, commands, overlay_buttons, auto_fix_ci, auto_fix_reviews, ci_ignore)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                     " ON CONFLICT(key_ref) DO UPDATE SET path=excluded.path, name=excluded.name,"
                     " remote=excluded.remote, tool=excluded.tool, fetch_enabled=excluded.fetch_enabled,"
                     " default_branch=excluded.default_branch, release_branch=excluded.release_branch,"
                     " commands=excluded.commands, overlay_buttons=excluded.overlay_buttons,"
                     " auto_fix_ci=excluded.auto_fix_ci, auto_fix_reviews=excluded.auto_fix_reviews,"
                     " ci_ignore=excluded.ci_ignore",
                     (name, norm, name, remote or "", tool or "", fe, new_default or "", new_release or "", _json.dumps(new_commands), _json.dumps(new_overlay), new_auto_ci, new_auto_rev, _json.dumps(new_ci_ignore)))
        conn.execute("INSERT OR IGNORE INTO tracker_repos (tracker_key, repo_key) VALUES (?, ?)",
                     (tracker_key, name))


def register_repo_row_unlinked(path: Path, name: str, repo_path: str,
                               remote: str = "", tool: str | None = None) -> None:
    """Refresh remote/tool on a repo row without touching its tracker links.

    Used by the host-tool refresh when the repo survived a `tracker remove`
    cascade unlinked: re-deriving a tracker there could hit the network,
    and the mandatory-tracker guard must not crash a read path. A *name*
    taken by another path raises like register_repo_row (issue #54) —
    the caller (a refresh read path) catches and warns, never renaming
    a repo row out from under its links.
    """
    init_db(path)
    norm = _norm(repo_path)
    with connect(path) as conn:
        conn.execute("PRAGMA defer_foreign_keys = ON")
        hit = conn.execute("SELECT key_ref FROM repos WHERE path = ?", (norm,)).fetchone()
        clash = conn.execute(
            "SELECT path, key_ref FROM repos WHERE name = ?", (name,)).fetchone()
        from .errors import HarnessError  # local: store_sqlite imports this module at load
        if clash is not None and (hit is None or clash[1] != hit[0]) \
                and _norm(clash[0]) != norm:
            raise HarnessError(
                f"repo name {name!r} already registered for {clash[0]};"
                " use another --name or remove it first", exit_code=2)
        if hit is not None and hit[0] != name:
            # Deferred-FK same-path rename (issue #30): child re-keys and
            # the parent rename land before commit-time checks.
            conn.execute("UPDATE OR IGNORE tracker_repos SET repo_key = ? WHERE repo_key = ?",
                         (name, hit[0]))
            conn.execute("UPDATE worktrees SET repo_key = ? WHERE repo_key = ?",
                         (name, hit[0]))
            conn.execute("UPDATE repos SET key_ref = ?, name = ?, remote = ?, tool = ?"
                         " WHERE key_ref = ?",
                         (name, name, remote or "", tool or "", hit[0]))
        for _ in range(5):
            claimed = _claim_repo_name(conn, name, skip_key_ref=name)
            try:
                conn.execute("INSERT INTO repos (key_ref, path, name, remote, tool)"
                             " VALUES (?, ?, ?, ?, ?)"
                             " ON CONFLICT(key_ref) DO UPDATE SET remote=excluded.remote,"
                             " tool=excluded.tool",
                             (name, norm, claimed, remote or "", tool or ""))
            except sqlite3.IntegrityError:
                continue
            break


def remove_repo_row(path: Path, name: str) -> bool:
    """Delete the *name* registry row; True when it existed.

    tracker_repos and worktrees cascade via FK, and each worktree takes its
    runs with it (v26 FK cascade). Its flows, message worktree links, and
    child parent labels carry no FK, so they are purged explicitly from the
    snapshot of worktree keys taken before the repo row goes.
    Caller guards against live worktrees first.
    """
    from .store_links import _purge_dependents_conn
    init_db(path)
    with connect(path) as conn:
        keys = [r[0] for r in conn.execute(
            "SELECT ref_key FROM worktrees WHERE repo_key = ?", (name,))]
        cur = conn.execute("DELETE FROM repos WHERE key_ref = ?", (name,))
        conn.execute("DELETE FROM release_diff_cache WHERE repo_key = ?", (name,))
        _purge_dependents_conn(conn, keys)
        return cur.rowcount > 0


def worktree_count_for_repo(path: Path, name: str) -> int:
    """Number of linked worktrees registered under repo *name*."""
    init_db(path)
    with connect(path) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM worktrees WHERE repo_key = ?", (name,)).fetchone()[0]


