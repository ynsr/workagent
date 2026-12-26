"""Persistent state: repo registry, tracker links, session links.

Layout (~/.config/workagent/, override with WORKAGENT_CONFIG_DIR):
  config.json   — {"default_harness": "agy", "repos": {...}, "trackers": {...}}
  links.json    — {"<issue-key>": {"issue": ..., "pr_url": ..., "worktree": ...,
                                   "branch": ..., "repo": ...}}
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_HARNESS = "agy"
DEFAULT_MODEL = ""
DEFAULT_EFFORT = ""
DEFAULT_AUTO_ORCHESTRATOR_HARNESS = ""
SUPPORTED_HARNESSES = ("agy", "omp", "gmd")


def default_harness() -> str:
    return str(load_config().get("default_harness") or DEFAULT_HARNESS)


def default_model() -> str:
    return str(load_config().get("default_model") or DEFAULT_MODEL)


def default_effort() -> str:
    return str(load_config().get("default_effort") or DEFAULT_EFFORT)


def auto_orchestrator_harness() -> str:
    """Return configured harness for lazy auto-minted orchestrators, or '' if disabled."""
    if "WORKAGENT_AUTO_ORCHESTRATOR_HARNESS" in os.environ:
        raw = os.environ["WORKAGENT_AUTO_ORCHESTRATOR_HARNESS"].strip().lower()
        return "" if raw in ("", "none", "off", "false", "0") else raw
    raw = str(load_config().get("auto_orchestrator_harness") or DEFAULT_AUTO_ORCHESTRATOR_HARNESS).strip().lower()
    return "" if raw in ("", "none", "off", "false", "0") else raw



def config_dir() -> Path:
    override = os.environ.get("WORKAGENT_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    new = Path.home() / ".config" / "workagent"
    legacy = Path.home() / ".config" / "harness"
    if not new.exists() and legacy.exists():
        # One-shot auto-migration from the pre-rename layout (issue #25).
        import shutil
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(legacy, new)
    return new


def _read_json(path: Path, default: dict) -> dict:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, OSError) as e:
        raise HarnessError(f"cannot read {path}: {e}")


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Unique temp name per write: shared "<name>.tmp" collides under
    # concurrent writers (CLI + serve threads) and loses the loser with ENOENT.
    with open(path.parent / (path.name + ".lock"), "w") as lock:
        _locked(lock, lambda: _atomic_replace(path, data))


def _locked(lock, fn):
    import fcntl
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    try:
        return fn()
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _atomic_replace(path: Path, data: dict) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(data, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        Path(tmp_name).replace(path)
    except BaseException:
        try:
            Path(tmp_name).unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_config() -> dict:
    cfg = _read_json(config_dir() / "config.json", {})
    cfg.setdefault("default_harness", DEFAULT_HARNESS)
    cfg.setdefault("default_model", DEFAULT_MODEL)
    cfg.setdefault("default_effort", DEFAULT_EFFORT)
    cfg.setdefault("auto_orchestrator_harness", DEFAULT_AUTO_ORCHESTRATOR_HARNESS)
    cfg.setdefault("repos", {})
    cfg.setdefault("trackers", {})
    return cfg


def save_config(cfg: dict) -> None:
    _write_json(config_dir() / "config.json", cfg)


def load_disabled_tracker_domains() -> list[str]:
    """Lowercased disabled-tracker domains (default: empty = none disabled)."""
    raw = load_config().get("disabled_tracker_domains", []) or []
    return sorted({str(d).lower().strip().lstrip(".") for d in raw if str(d).strip()})


def tool_bug_config() -> dict:
    """Return merged tool_bug configuration defaults from config.json."""
    defaults = {
        "auto_fix_enabled": False,
        "auto_fix_allowlist": [],
        "auto_fix_template": "",
        "max_issues_per_24h": 5,
        "max_concurrent_auto_fix": 2,
        "tool_repos": {},
        "skill_dir": "",
    }
    raw = load_config().get("tool_bug")
    if isinstance(raw, dict):
        merged = dict(defaults)
        for key in defaults:
            if key in raw and raw[key] is not None:
                merged[key] = raw[key]
        if not isinstance(merged["auto_fix_allowlist"], list):
            merged["auto_fix_allowlist"] = []
        if not isinstance(merged["tool_repos"], dict):
            merged["tool_repos"] = {}
        merged["auto_fix_enabled"] = bool(merged["auto_fix_enabled"])
        merged["auto_fix_template"] = str(merged["auto_fix_template"] or "")
        merged["skill_dir"] = str(merged["skill_dir"] or "")
        try:
            merged["max_issues_per_24h"] = max(0, int(merged["max_issues_per_24h"]))
        except (TypeError, ValueError):
            merged["max_issues_per_24h"] = defaults["max_issues_per_24h"]
        try:
            merged["max_concurrent_auto_fix"] = max(0, int(merged["max_concurrent_auto_fix"]))
        except (TypeError, ValueError):
            merged["max_concurrent_auto_fix"] = defaults["max_concurrent_auto_fix"]
        return merged
    return defaults


def quick_review_config() -> dict:
    """Return merged quick_review configuration defaults from config.json."""
    defaults = {
        "harness": "",
        "model": "",
        "effort": "",
        "gmd_mode": "chat",
        "timeout_s": 120,
        "max_bytes": 100_000,
    }
    raw = load_config().get("quick_review")
    if not isinstance(raw, dict):
        return defaults
    merged = dict(defaults)
    for key in ("harness", "model", "effort", "gmd_mode"):
        if raw.get(key) is not None:
            merged[key] = str(raw[key]).strip()
    mode = merged["gmd_mode"].lower()
    if mode == "fast":
        merged["gmd_mode"] = "chat"
    elif mode:
        merged["gmd_mode"] = mode
    else:
        merged["gmd_mode"] = defaults["gmd_mode"]
    for key in ("timeout_s", "max_bytes"):
        if raw.get(key) is not None:
            try:
                val = int(raw[key])
                if val > 0:
                    merged[key] = val
            except (TypeError, ValueError):
                pass
    return merged


HARNESS_OPTIONS_CACHE_TTL_S = 86400
HARNESS_OPTIONS_PROBE_TIMEOUT_S = 15


def harness_options_ttl_s() -> int:
    """Freshness threshold for SQLite harness_options cache (default 24h; WORKAGENT_OPTIONS_TTL_SECONDS)."""
    from .swr import cache_ttl as _cache_ttl
    return _cache_ttl("WORKAGENT_OPTIONS_TTL_SECONDS", HARNESS_OPTIONS_CACHE_TTL_S)


def _parse_positive_timeout(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return None
    try:
        val = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0:
        return None
    return val


def harness_options_probe_timeout_s() -> float:
    """Per-request timeout for ACP options discovery (default 15s)."""
    env_val = _parse_positive_timeout(os.environ.get("WORKAGENT_OPTIONS_PROBE_TIMEOUT_SECONDS"))
    if env_val is not None:
        return env_val
    cfg_val = _parse_positive_timeout(load_config().get("options_probe_timeout_s"))
    if cfg_val is not None:
        return cfg_val
    return float(HARNESS_OPTIONS_PROBE_TIMEOUT_S)


def _harness_options_cache_path() -> Path:
    return config_dir() / "harness_options_cache.json"


def save_harness_options_cache(harness_name: str, payload: dict) -> None:
    """Persist discovered harness options to SQLite ``harness_options`` table."""
    if not harness_name or not isinstance(payload, dict):
        return
    try:
        from . import store_cache as _sc
        from . import store_sqlite as _sq
        db = _sq.db_path()
        existing, _ = _sc.get_harness_options_entry(db, harness_name)
        merged: dict = dict(existing) if isinstance(existing, dict) else {}
        merged.update(payload)
        _sc.set_harness_options_entry(db, harness_name, merged)
    except Exception:
        pass


_DEFAULT_OPTIONS_TTL = object()


def load_harness_options_cache(harness_name: str,
                               max_age_s: float | None | object = _DEFAULT_OPTIONS_TTL) -> dict | None:
    """Load cached harness options from SQLite ``harness_options`` (non-expiring when max_age_s=None)."""
    if not harness_name:
        return None
    try:
        from . import store_cache as _sc
        from . import store_sqlite as _sq
        db = _sq.db_path()
        payload, updated_at = _sc.get_harness_options_entry(db, harness_name)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    eff_max_age = harness_options_ttl_s() if max_age_s is _DEFAULT_OPTIONS_TTL else max_age_s
    if eff_max_age is not None:
        age = _sc.age_seconds(updated_at)
        if age is None or age > float(eff_max_age):
            return None
    out = dict(payload)
    out["updated_at"] = updated_at
    return out


def cached_model_efforts(harness_name: str, model: str,
                         max_age_s: float | None | object = _DEFAULT_OPTIONS_TTL) -> list[str] | None:
    """Return cached supported effort IDs for *model* (`[]` = known unsupported, `None` = unknown)."""
    if not harness_name or not model:
        return None
    entry = load_harness_options_cache(harness_name, max_age_s=max_age_s)
    if not entry:
        return None
    me = entry.get("model_efforts")
    if not isinstance(me, dict) or model not in me:
        return None
    raw = me.get(model)
    if not isinstance(raw, list):
        return None
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            eid = str(item.get("id") or "").strip()
            if eid:
                out.append(eid)
        elif isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


def save_disabled_tracker_domains(domains: list[str]) -> list[str]:
    """Replace the disabled-tracker domain list (normalized, sorted, deduped)."""
    clean = sorted({str(d).lower().strip().lstrip(".") for d in domains if str(d).strip()})
    cfg = load_config()
    cfg["disabled_tracker_domains"] = clean
    save_config(cfg)
    return clean

def _sqlite_path():
    try:
        from . import store_sqlite as sq
        p = sq.db_path()
        return p if p.exists() else None
    except Exception:
        return None


def load_links(include_inactive: bool = False, include_deleted: bool = False) -> dict:
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.load_links_rows(db, include_inactive=include_inactive,
                                  include_deleted=include_deleted)
    links = _read_json(config_dir() / "links.json", {})
    for key, entry in links.items():
        if isinstance(entry, dict):
            entry.setdefault("ref_key", key)
            entry.setdefault("active", 1)
            entry.setdefault("deleted_at", "")
            entry.setdefault("related_repos", [])
            if entry.get("parent_key_ref") == key:
                entry["parent_key_ref"] = ""
            else:
                entry.setdefault("parent_key_ref", "")
    if not include_inactive:
        links = {k: v for k, v in links.items()
                 if not isinstance(v, dict) or v.get("active", 1) != 0}
    if not include_deleted:
        links = {k: v for k, v in links.items()
                 if not isinstance(v, dict) or not v.get("deleted_at")}
    return links


def _mutate_links_json(fn: Callable[[dict], tuple[object, bool]]):
    path = config_dir() / "links.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.parent / (path.name + ".lock"), "w") as lock:
        def _run():
            links = _read_json(path, {})
            result, dirty = fn(links)
            if dirty:
                _atomic_replace(path, links)
            return result
        return _locked(lock, _run)


def set_worktree_active(key: str, active: bool) -> None:
    """Flip a worktree's active flag (pure DB; no git/host side effects)."""
    from .errors import HarnessError
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        sq.set_worktree_active(db, key, active)
        return

    def _op(links: dict) -> tuple[None, bool]:
        if key not in links:
            raise HarnessError(f"no worktree link for {key}", exit_code=2)
        links[key]["active"] = 1 if active else 0
        return None, True

    _mutate_links_json(_op)


def delete_worktree_row(key: str) -> dict:
    """Delete a worktree row and its dependent records; files/branch/PR stay."""
    from .errors import HarnessError
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.delete_worktree_row(db, key)

    def _op(links: dict) -> tuple[dict, bool]:
        if key not in links:
            raise HarnessError(f"no worktree link for {key}", exit_code=2)
        del links[key]
        return {"runs": 0, "flows": 0, "messages": 0, "parent_links": 0}, True

    return _mutate_links_json(_op)


def soft_delete_worktree(key: str) -> str:
    """Stamp deleted_at (soft-delete); row, its runs, and files all survive."""
    from .errors import HarnessError
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.soft_delete_worktree(db, key)

    def _op(links: dict) -> tuple[str, bool]:
        if key not in links:
            raise HarnessError(f"no worktree link for {key}", exit_code=2)
        ts = _now_iso()
        links[key]["deleted_at"] = ts
        return ts, True

    return _mutate_links_json(_op)


def undelete_worktree(key: str) -> None:
    """Clear deleted_at (restore a soft-deleted row)."""
    from .errors import HarnessError
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        sq.undelete_worktree(db, key)
        return

    def _op(links: dict) -> tuple[None, bool]:
        if key not in links:
            raise HarnessError(f"no worktree link for {key}", exit_code=2)
        links[key]["deleted_at"] = ""
        return None, True

    _mutate_links_json(_op)


def gc_soft_deleted(retention_days: int = 7) -> list[dict]:
    """Hard-delete rows soft-deleted longer than *retention_days* ago.

    Returns [{ref_key, path, branch, repo}] for the caller to tear down
    on disk before/after (row and its runs are already gone).
    """
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.gc_soft_deleted(db, retention_days=retention_days)
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()

    def _op(links: dict) -> tuple[list[dict], bool]:
        expired = [k for k, v in links.items()
                   if isinstance(v, dict) and v.get("deleted_at") and v["deleted_at"] < cutoff]
        rows = [{"ref_key": k, "path": links[k].get("worktree", ""),
                 "branch": links[k].get("branch", ""),
                 "repo": links[k].get("repo", "")} for k in expired]
        for k in expired:
            del links[k]
        return rows, bool(expired)

    return _mutate_links_json(_op)

def purge_orphans(dry_run: bool = False) -> dict:
    """Delete records whose worktree row no longer exists (issue #108).

    Returns counts per table plus the orphan runs' transcript targets; the
    caller removes those files (they live under config_dir()/runs).
    """
    empty = {"runs": 0, "flows": 0, "messages": 0, "parent_links": 0,
             "transcripts": []}
    db = _sqlite_path()
    if db is None:
        return empty
    from . import store_sqlite as sq
    return sq.purge_orphans(db, dry_run=dry_run)


def save_links(links: dict) -> None:
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        sq.save_links_rows(db, links)
        return
    _write_json(config_dir() / "links.json", links)

def record_link(issue_key: str, entry: dict) -> None:
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        sq.upsert_link_row(db, issue_key, entry, now_iso=_now_iso())
        return

    def _op(links: dict) -> tuple[None, bool]:
        existing = links.get(issue_key, {})
        merged = {**existing, **entry}
        # First-seen stamp; never bumped by later updates (Task 7 sorts by it).
        if not merged.get("added_at"):
            merged["added_at"] = _now_iso()
        if existing.get("deleted_at") and "deleted_at" not in entry:
            merged["deleted_at"] = ""
        links[issue_key] = merged
        return None, True

    _mutate_links_json(_op)


def drop_link_fields(key: str, fields: Iterable[str]) -> bool:
    """Remove *fields* from a single link entry without rewriting siblings.

    In SQLite mode only non-promoted JSON ``payload`` fields (e.g.
    ``reviewed``, ``reviewed_at``) are removed; promoted columns are left
    untouched.
    """
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.drop_link_fields_row(db, key, fields)
    drop = {str(f) for f in fields if f}
    if not drop:
        return False

    def _op(links: dict) -> tuple[bool, bool]:
        entry = links.get(key)
        if not isinstance(entry, dict):
            return False, False
        changed = False
        for field in drop:
            if field in entry:
                entry.pop(field, None)
                changed = True
        return changed, changed

    return _mutate_links_json(_op)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def load_trackers() -> dict:
    """{tracker_id: {"repos", "vendor", "remote_url}} — SQLite post-migration, else config.json."""
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.load_trackers(db)
    return load_config().get("trackers", {})


def load_repos() -> dict:
    """{name: {path, trackers, tracker, remote, tool}} — SQLite post-migration, else config.json."""
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.load_repos(db)
    cfg = load_config()
    tmap: dict = {}
    for tid, entry in (cfg.get("trackers", {}) or {}).items():
        for r in (entry or {}).get("repos", []):
            try:
                key = str(Path(r).expanduser().resolve())
            except Exception:
                continue
            cur = tmap.get(key, "")
            if not cur or (cur.startswith("jira:") and str(tid).startswith(("github:", "gitlab:"))):
                tmap[key] = tid
    out: dict = {}
    for name, v in (cfg.get("repos", {}) or {}).items():
        raw = str((v or {}).get("path", ""))
        try:
            key = str(Path(raw).expanduser().resolve()) if raw else ""
        except Exception:
            key = ""
        ov = (v or {}).get("overlay_buttons", {})
        ci_ignore = (v or {}).get("ci_ignore") or []
        out[name] = {"path": raw, "tracker": tmap.get(key, ""),
                     "remote": str((v or {}).get("remote", "") or ""),
                     "tool": (v or {}).get("tool"),
                     "default_branch": str((v or {}).get("default_branch", "") or ""),
                     "release_branch": str((v or {}).get("release_branch", "") or ""),
                     "commands": dict((v or {}).get("commands") or {}),
                     "auto_fix_ci": bool((v or {}).get("auto_fix_ci", False)),
                     "auto_fix_reviews": bool((v or {}).get("auto_fix_reviews", False)),
                     "overlay_buttons": dict(ov) if isinstance(ov, dict) else {},
                     "ci_ignore": [str(x).strip() for x in ci_ignore
                                   if str(x).strip()] if isinstance(ci_ignore, list) else [],
                     "rollback_var": str((v or {}).get("rollback_var", "") or ""),
                     "rollback_workflow": str((v or {}).get("rollback_workflow", "") or ""),
                     "rollback_ref_kind": str((v or {}).get("rollback_ref_kind", "") or "tags")}
    return out


def add_tracker_repo(tid: str, repo_path: str) -> bool:
    """Link *repo_path* under *tid*; True when newly recorded (dual-write pre-migration)."""
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.add_tracker_repo(db, tid, repo_path)
    cfg = load_config()
    entry = cfg.setdefault("trackers", {}).setdefault(tid, {"repos": []})
    norm = str(Path(repo_path).expanduser().resolve())
    if norm in [str(Path(r).expanduser().resolve()) for r in entry.get("repos", [])]:
        return False
    entry.setdefault("repos", []).append(norm)
    save_config(cfg)
    return True


def remove_tracker_repo(tid: str, repo_path: str | None = None) -> bool:
    """Drop one repo link (or the whole tracker); dual-write pre-migration."""
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.remove_tracker_repo(db, tid, repo_path)
    cfg = load_config()
    trackers = cfg.get("trackers", {})
    if tid not in trackers:
        return False
    if repo_path is None:
        del trackers[tid]
        save_config(cfg)
        return True
    norm = str(Path(repo_path).expanduser().resolve())
    kept = [r for r in trackers[tid].get("repos", [])
            if str(Path(r).expanduser().resolve()) != norm]
    if len(kept) == len(trackers[tid].get("repos", [])):
        return False
    if kept:
        trackers[tid]["repos"] = kept
    else:
        del trackers[tid]
    save_config(cfg)
    return True

def lookup_link(issue_key: str) -> dict | None:
    return load_links().get(issue_key)


def load_pr_cache() -> dict:
    db = _sqlite_path()
    if db is not None:
        import json as _json
        import sqlite3 as _sqlite3
        from . import store_sqlite as sq
        try:
            sq.init_db(db)
            with sq.connect(db) as conn:
                out = {}
                for row in conn.execute("SELECT branch, payload, checked_at FROM pr_cache"):
                    try:
                        payload = _json.loads(row[1] or "{}")
                    except ValueError:
                        payload = {}
                    entry = payload if isinstance(payload, dict) else {"pr": payload}
                    entry.setdefault("pr", None)
                    entry.setdefault("checked_at", row[2] or "")
                    out[row[0]] = entry
                return out
        except _sqlite3.OperationalError:
            return _read_json(config_dir() / "pr_cache.json", {})
    return _read_json(config_dir() / "pr_cache.json", {})


def _write_pr_cache(cache: dict) -> None:
    import json as _json
    from . import store_sqlite as sq
    db = _sqlite_path()
    assert db is not None
    sq.init_db(db)
    conn = sq.connect(db)
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        if not cache:
            conn.execute("DELETE FROM pr_cache")
        else:
            existing = {
                r[0] for r in conn.execute("SELECT branch FROM pr_cache").fetchall()
            }
            for stale_key in existing - set(cache.keys()):
                conn.execute("DELETE FROM pr_cache WHERE branch = ?", (stale_key,))
            for branch, entry in cache.items():
                payload = dict(entry) if isinstance(entry, dict) else {"pr": entry}
                checked = str(payload.pop("checked_at", "")
                              or datetime.now(timezone.utc).isoformat())
                conn.execute(
                    "INSERT INTO pr_cache (branch, payload, checked_at)"
                    " VALUES (?, ?, ?)"
                    " ON CONFLICT(branch) DO UPDATE SET"
                    " payload = excluded.payload, checked_at = excluded.checked_at"
                    " WHERE pr_cache.payload != excluded.payload"
                    " OR pr_cache.checked_at != excluded.checked_at",
                    (branch, _json.dumps(payload), checked))
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _update_pr_cache_entry_json(
    key: str,
    fallback_branch: str,
    build_entry: Callable[[dict | None, dict | None], dict | None],
) -> None:
    """Read and update a single pr_cache entry in ``pr_cache.json`` under the file lock."""
    path = config_dir() / "pr_cache.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.parent / (path.name + ".lock"), "w") as lock:
        def _update() -> None:
            cache = _read_json(path, {})
            prev_key = cache.get(key)
            prev_branch = (
                cache.get(fallback_branch)
                if fallback_branch and fallback_branch != key
                else None
            )
            updated = build_entry(prev_key, prev_branch)
            if updated is None:
                return
            cache[key] = updated
            _atomic_replace(path, cache)
        _locked(lock, _update)


def _update_pr_cache_entry(
    key: str,
    fallback_branch: str,
    build_entry: Callable[[dict | None, dict | None], dict | None],
    *,
    touch_checked_at: bool = False,
    use_fallback: bool = True,
) -> None:
    """Atomically read-modify-write a single pr_cache entry in SQLite or JSON."""
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        fb = fallback_branch if use_fallback else ""
        sq.upsert_pr_cache_entry(
            db,
            key,
            lambda existing: build_entry(existing or None, existing or None),
            fallback_key=fb,
            touch_checked_at=touch_checked_at,
        )
    else:
        _update_pr_cache_entry_json(key, fallback_branch, build_entry)


def save_pr_cache(cache: dict) -> None:
    if _sqlite_path() is not None:
        _write_pr_cache(cache)
        return
    _write_json(config_dir() / "pr_cache.json", cache)


def pr_cache_key(repo: str = "", branch: str = "") -> str:
    """pr_cache key namespaced by repo: ``<repo>\\x1f<branch>`` when both known.

    Branch names repeat across repos (IPG-1002 in projectx + ipg-commons),
    so a bare branch key would let one repo's PR/CI/review stats leak into
    the other's status cells. Bare-branch reads stay as fallback so
    pre-migration cache entries keep working.
    """
    return f"{repo}\x1f{branch}" if repo and branch else branch


def lookup_pr_cache(branch: str, repo: str = "") -> dict | None:
    """Cache entry for (repo, branch), falling back to the bare branch key."""
    if not branch:
        return None
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.get_pr_cache_entry(db, pr_cache_key(repo, branch), branch)
    cache = load_pr_cache()
    return cache.get(pr_cache_key(repo, branch), cache.get(branch))


def delete_pr_cache_entry(branch: str, repo: str = "") -> int:
    """Delete pr_cache entry for (repo, branch) and bare branch fallback."""
    if not branch:
        return 0
    key = pr_cache_key(repo, branch)
    db = _sqlite_path()
    if db is not None:
        from . import store_sqlite as sq
        return sq.delete_pr_cache_entry(db, key, branch)
    path = config_dir() / "pr_cache.json"
    if not path.exists():
        return 0
    removed = 0
    with open(path.parent / (path.name + ".lock"), "w") as lock:
        def _rm() -> None:
            nonlocal removed
            cache = _read_json(path, {})
            for k in dict.fromkeys((key, branch)):
                if k in cache:
                    del cache[k]
                    removed += 1
            if removed:
                _atomic_replace(path, cache)
        _locked(lock, _rm)
    return removed

def cache_pr_status(branch: str, pr: dict | None, tool: str | None = None,
                    base_branch: str | None = None, branch_tip: str | None = None,
                    base_tip: str | None = None, behind: int | None = None,
                    ahead: int | None = None, repo: str = "") -> None:
    key = pr_cache_key(repo, branch)
    entry = {"pr": pr, "tool": tool,
             "checked_at": datetime.now(timezone.utc).isoformat()}
    if base_branch:
        entry["base_branch"] = base_branch
    for k, v in (("branch_tip", branch_tip), ("base_tip", base_tip),
                 ("behind", behind), ("ahead", ahead)):
        if v is not None:
            entry[k] = v
    def _merge(prev_key: dict | None, _prev_branch: dict | None) -> dict:
        prev = prev_key or {}
        merged = dict(entry)
        for k in ("ci", "ci_checked_at", "ci_sha", "ci_url",
                  "reviews", "unresolved", "resolved",
                  "reviews_checked_at", "reviews_sha",
                  "issue_status", "issue_status_checked_at"):
            if k in prev and k not in merged:
                merged[k] = prev[k]
        return merged
    _update_pr_cache_entry(key, branch, _merge, touch_checked_at=True, use_fallback=False)


def get_cached_pr_status(branch: str, repo: str = "") -> dict | None:
    cached = lookup_pr_cache(branch, repo)
    return (cached or {}).get("pr")


def get_cached_pr_tool(branch: str, repo: str = "") -> str | None:
    cached = lookup_pr_cache(branch, repo)
    return (cached or {}).get("tool")

def cache_ci_status(branch: str, ci: str | None, sha: str | None = None,
                    ci_url: str | None = None, repo: str = "") -> dict | None:
    """Record CI pipeline status (+ latest job URL) on a branch's entry.

    Reads-modifies the branch entry under the cache lock so the PR fields
    written by ``cache_pr_status`` survive. A ``None`` ci (lookup failed)
    writes nothing, so the next run retries the lookup.

    Returns the previous cache entry snapshot observed atomically under the
    lock (``{}`` when none existed), or ``None`` when ``ci is None``.
    """
    if ci is None:
        return None
    key = pr_cache_key(repo, branch)
    prev_snapshot: dict = {}

    def _set_ci(prev_key: dict | None, prev_branch: dict | None) -> dict:
        nonlocal prev_snapshot
        base = prev_key if prev_key is not None else (prev_branch or {})
        prev_snapshot = dict(base)
        entry = dict(base)
        entry["ci"] = ci
        entry["ci_checked_at"] = datetime.now(timezone.utc).isoformat()
        if sha:
            entry["ci_sha"] = sha
        if ci_url is not None:
            entry["ci_url"] = ci_url
        return entry

    _update_pr_cache_entry(key, branch, _set_ci)
    return prev_snapshot

def cache_review_stats(branch: str, stats: dict | None, sha: str | None = None,
                       repo: str = "") -> dict | None:
    """Record {reviews, unresolved, resolved} on a branch's pr_cache entry.

    Mirrors cache_ci_status: a None stats (lookup failed) writes nothing so
    the next run retries.

    Returns the previous cache entry snapshot observed atomically under the
    lock (``{}`` when none existed), or ``None`` when ``stats is None``.
    """
    if stats is None:
        return None
    key = pr_cache_key(repo, branch)
    prev_snapshot: dict = {}

    def _set_reviews(prev_key: dict | None, prev_branch: dict | None) -> dict:
        nonlocal prev_snapshot
        base = prev_key if prev_key is not None else (prev_branch or {})
        prev_snapshot = dict(base)
        entry = dict(base)
        entry["reviews"] = int(stats.get("reviews") or 0)
        entry["unresolved"] = int(stats.get("unresolved") or 0)
        entry["resolved"] = int(stats.get("resolved") or 0)
        entry["reviews_checked_at"] = datetime.now(timezone.utc).isoformat()
        if sha:
            entry["reviews_sha"] = sha
        return entry

    _update_pr_cache_entry(key, branch, _set_reviews)
    return prev_snapshot

def cache_issue_status(branch: str, issue_status: str | None, repo: str = "") -> None:
    """Record the linked-issue status on a branch's pr_cache entry.

    An empty status means the lookup succeeded but the issue carries
    no status label: it is stored as an explicit negative with a fresh
    timestamp, so the SWR window suppresses repeat host-CLI queries for
    the same unknown result. A None status means the lookup itself
    failed and writes nothing, so the next run retries and any prior
    cached value is preserved. The reader treats a present-but-empty
    value as a usable negative; only a missing timestamp or an expired
    window triggers a re-query.
    """
    if issue_status is None:
        return
    key = pr_cache_key(repo, branch)

    def _set_issue_status(prev_key: dict | None, prev_branch: dict | None) -> dict:
        entry = dict(prev_key) if prev_key is not None else dict(prev_branch or {})
        entry["issue_status"] = issue_status
        entry["issue_status_checked_at"] = datetime.now(timezone.utc).isoformat()
        return entry

    _update_pr_cache_entry(key, branch, _set_issue_status)


_PR_CACHE_TIMESTAMP_FIELDS: dict[str, str] = {
    "pr": "checked_at",
    "ci": "ci_checked_at",
    "reviews": "reviews_checked_at",
    "issue_status": "issue_status_checked_at",
}


def invalidate_pr_cache_fields(
    branch: str,
    fields: set[str] | frozenset[str] | tuple[str, ...] | list[str],
    repo: str = "",
) -> bool:
    """Expire selected pr_cache sub-fields for *(repo, branch)* without dropping
    their last-known values.

    Clears the corresponding ``*_checked_at`` timestamp(s) so the next status
    read treats those cells as expired and re-fetches immediately. Returns True
    if an existing cache entry was updated, False otherwise.
    """
    if not branch or not fields:
        return False
    ts_keys = [_PR_CACHE_TIMESTAMP_FIELDS[f] for f in fields if f in _PR_CACHE_TIMESTAMP_FIELDS]
    if not ts_keys:
        return False
    existing = lookup_pr_cache(branch, repo)
    if not existing:
        return False
    if not any(existing.get(k) for k in ts_keys):
        return False
    key = pr_cache_key(repo, branch)
    changed = False

    def _clear_ts(prev_key: dict | None, prev_branch: dict | None) -> dict:
        nonlocal changed
        base = prev_key if prev_key is not None else (prev_branch or {})
        entry = dict(base)
        for tk in ts_keys:
            if entry.get(tk):
                entry[tk] = ""
                changed = True
        return entry

    _update_pr_cache_entry(key, branch, _clear_ts)
    return changed


def _pid_alive(pid: int) -> bool:
    # Zombie (state Z) counts as dead: SIGTERM'd children whose parent has
    # not reaped them still answer kill(0), which made stop_terminal_run
    # spin its full 10s SIGTERM wait on an already-dead process.
    try:
        if Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z":
            return False
    except (OSError, IndexError):
        pass
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _harness_path() -> Path:
    return config_dir() / "harnesses.json"


def save_harnesses_raw(data: dict) -> None:
    _write_json(_harness_path(), data)


def _sweep(data: dict) -> tuple[dict, bool]:
    alive = {k: v for k, v in data.items() if _live_rec(v) is not None}
    return alive, len(alive) != len(data)


def _proc_start_ticks(pid: int) -> int | None:
    """Process start time in clock ticks since boot (/proc/<pid>/stat
    field 22); None on non-Linux or unreadable pid. Pairs with the
    recorded `start_ticks` to detect pid reuse."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    # comm (field 2) may contain spaces/parens — parse after the last ')'.
    fields = text.rpartition(")")[2].split()
    try:
        return int(fields[19])  # field 22 overall = index 19 after ')'
    except (IndexError, ValueError):
        return None


def _live_rec(rec: object) -> dict | None:
    """Return the record if it describes a live harness, else None."""
    if not isinstance(rec, dict):
        return None
    pid = rec.get("pid", -1)
    if not isinstance(pid, int) or not _pid_alive(pid):
        return None
    ticks = rec.get("start_ticks")
    if isinstance(ticks, int) and ticks > 0:
        # Linux pid-reuse guard: a live /proc entry whose start time
        # differs from the recorded one is a different process — the
        # agent behind this lock is gone. Non-Linux (None) skips the guard.
        if _proc_start_ticks(pid) not in (None, ticks):
            return None
    return rec


def load_harnesses() -> dict:
    data = _read_json(_harness_path(), {})
    alive, changed = _sweep(data)
    if changed:
        save_harnesses_raw(alive)
    return alive


def record_harness_run(key: str, harness: str, worktree: str = "",
                       origin: str = "headless", pid: int | None = None,
                       overwrite: bool = False) -> dict | None:
    """Claim the per-key harness slot; returns the live record that blocks us.

    A stale record whose pid is dead is reclaimed silently (crash-orphan
    fix); a live record on the same key — or the same worktree path under
    a different key — blocks the claim and is returned so callers can
    report it without a second lookup. `origin` is 'headless' (the CLI/
    web spawn this process owns) or 'terminal' (a detached terminal run;
    stoppable via stop_terminal_run). `overwrite` replaces the caller's own
    live record (the pre-claim a spawner made under the same key) with the
    real spawned pid; another key holding the worktree still blocks.
    """
    path = _harness_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.parent / (path.name + ".lock"), "w") as lock:
        return _locked(lock, lambda: _record_harness_locked(
            path, key, harness, worktree, origin, pid, overwrite))


def _record_harness_locked(path: Path, key: str, harness: str, worktree: str,
                           origin: str = "headless", pid: int | None = None,
                           overwrite: bool = False) -> dict | None:
    data, _ = _sweep(_read_json(path, {}))
    live = _live_rec(data.get(key))
    if live is not None and overwrite:
        live = None
    if live is None and worktree:
        for k, v in data.items():
            if k != key and isinstance(v, dict) and v.get("worktree") == worktree:
                live = _live_rec(v)
                if live is not None:
                    break
    if live is not None:
        return live
    pid = pid if isinstance(pid, int) else os.getpid()
    rec = {"harness": harness, "pid": pid,
           "started_at": time.time(), "worktree": worktree,
           "origin": origin or "headless"}
    ticks = _proc_start_ticks(pid)
    if ticks is not None:
        rec["start_ticks"] = ticks
    data[key] = rec
    _atomic_replace(path, data)
    return None


def stop_terminal_run(key: str) -> bool:
    """SIGTERM→SIGKILL the terminal PID behind *key*; False when no live terminal lock.

    PID-reuse guard: a live /proc entry whose start-ticks differ from the
    recorded ones is a different process — refuse to kill it and drop
    the stale lock. Non-Linux (no start-ticks) relies on the lock's short
    lifetime.
    """
    import signal as _signal
    rec = load_harnesses().get(key)
    if not isinstance(rec, dict) or rec.get("origin") != "terminal":
        return False
    pid = rec.get("pid", -1)
    if not isinstance(pid, int) or pid <= 1 or not _pid_alive(pid):
        clear_harness_run(key)
        return False
    ticks = rec.get("start_ticks")
    if isinstance(ticks, int) and ticks > 0 and _proc_start_ticks(pid) not in (None, ticks):
        # Pid reused by an unrelated process: never kill it.
        clear_harness_run(key)
        return False
    try:
        os.kill(pid, _signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        clear_harness_run(key)
        return False
    for _ in range(50):
        if not _pid_alive(pid):
            break
        time.sleep(0.2)
    else:
        try:
            os.kill(pid, _signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    clear_harness_run(key)
    return True


def clear_harness_run(key: str) -> None:
    path = _harness_path()
    if not path.exists():
        return
    with open(path.parent / (path.name + ".lock"), "w") as lock:
        _locked(lock, lambda: _clear_harness_locked(path, key))


def _clear_harness_locked(path: Path, key: str) -> None:
    data = _read_json(path, {})
    if key in data:
        del data[key]
        _atomic_replace(path, data)


def active_harness(key: str) -> dict | None:
    return load_harnesses().get(key)

from . import store_custom_actions as _ca


def list_actions() -> list:
    """All custom actions (state.db; empty pre-migration)."""
    from . import store_sqlite as _sq
    return _ca.list_actions(_sq.db_path())


def get_action(label: str) -> dict | None:
    """One custom action by label; None when unknown."""
    from . import store_sqlite as _sq
    return _ca.get_action(_sq.db_path(), label)


def create_action(**fields) -> dict:
    """Create a custom action (delegates to store_custom_actions)."""
    from . import store_sqlite as _sq
    return _ca.create_action(_sq.db_path(), **fields)


def update_action(label: str, **fields) -> dict:
    """Update a custom action (rename via new_label; flow steps + overlay keys cascade)."""
    from . import store_sqlite as _sq
    db = _sq.db_path()
    row = _ca.update_action(db, label, **fields)
    new_label = fields.get("new_label")
    if new_label is not None and new_label != label:
        for t in _fl.list_templates(db):
            steps = t.get("steps") or []
            if not isinstance(steps, list):
                try:
                    steps = json.loads(steps)
                except (TypeError, ValueError):
                    continue
            if not any(isinstance(s, dict) and s.get("action_label") == label
                       for s in steps):
                continue
            new_steps = [dict(s, action_label=new_label)
                         if isinstance(s, dict) and s.get("action_label") == label
                         else s for s in steps]
            _fl.update_template(db, t["label"], steps=json.dumps(new_steps))
        from . import store_trackers as _st
        _st.rename_overlay_key(db, "action", label, new_label)
    return row


def delete_action(label: str) -> None:
    """Delete a custom action (prunes overlay keys)."""
    from . import store_sqlite as _sq
    db = _sq.db_path()
    _ca.delete_action(db, label)
    from . import store_trackers as _st
    _st.prune_overlay_keys(db, "action", label)

from . import store_flows as _fl


def list_templates() -> list:
    """All flow templates (state.db; empty pre-migration)."""
    from . import store_sqlite as _sq
    return _fl.list_templates(_sq.db_path())


def get_template(label: str) -> dict | None:
    """One flow template by label; None when unknown."""
    from . import store_sqlite as _sq
    return _fl.get_template(_sq.db_path(), label)


def create_template(**fields) -> dict:
    """Create a flow template (delegates to store_flows)."""
    from . import store_sqlite as _sq
    return _fl.create_template(_sq.db_path(), **fields)


def update_template(label: str, **fields) -> dict:
    """Update a flow template (rename retargets overlay keys)."""
    from . import store_sqlite as _sq
    db = _sq.db_path()
    row = _fl.update_template(db, label, **fields)
    new_label = fields.get("new_label")
    if new_label is not None and new_label != label:
        from . import store_trackers as _st
        _st.rename_overlay_key(db, "flow", label, new_label)
    return row


def delete_template(label: str) -> None:
    """Delete a flow template (prunes overlay keys)."""
    from . import store_sqlite as _sq
    db = _sq.db_path()
    _fl.delete_template(db, label)
    from . import store_trackers as _st
    _st.prune_overlay_keys(db, "flow", label)
from . import store_messages as _msg


def create_message(**fields) -> dict:
    """Create a registered chat message (delegates to store_messages)."""
    from . import store_sqlite as _sq
    return _msg.create_message(_sq.db_path(), **fields)


def list_messages(thread_id: str = "") -> list:
    """All messages, optionally scoped to one thread."""
    from . import store_sqlite as _sq
    return _msg.list_messages(_sq.db_path(), thread_id)


def get_message(ref: str) -> dict | None:
    """One message by id/message_id; None when unknown."""
    from . import store_sqlite as _sq
    return _msg.get_message(_sq.db_path(), ref)


def resolve_message(ref: str) -> dict:
    """Resolve a message ref (exact → substring); miss/ambiguity → exit 2."""
    from . import store_sqlite as _sq
    return _msg.resolve_message(_sq.db_path(), ref)


def update_message(ref: str, **fields) -> dict:
    """Update a message (rename via new_message_id)."""
    from . import store_sqlite as _sq
    return _msg.update_message(_sq.db_path(), ref, **fields)


def delete_message(ref: str) -> None:
    """Delete a message (delegates to store_messages)."""
    from . import store_sqlite as _sq
    return _msg.delete_message(_sq.db_path(), ref)


def runs_for_message(message_id: str, limit: int = 50, *,
                     collapse_wrappers: bool = True) -> list[dict]:
    """Persisted runs attributed to *message_id*, newest first."""
    from . import store_sqlite as _sq
    return _msg.runs_for_message(_sq.db_path(), message_id, limit=limit,
                                 collapse_wrappers=collapse_wrappers)


def enrich_message_with_runs(msg: dict) -> dict:
    """Attach run_count and latest_run to one message dict."""
    from . import store_sqlite as _sq
    return _msg.enrich_message_with_runs(_sq.db_path(), msg)


def enrich_messages_with_runs(messages: list[dict]) -> list[dict]:
    """Attach run_count and latest_run to a list of message dicts."""
    from . import store_sqlite as _sq
    return _msg.enrich_messages_with_runs(_sq.db_path(), messages)



def create_flow(**fields) -> dict:
    """Create a flow run (delegates to store_flows)."""
    from . import store_sqlite as _sq
    return _fl.create_flow(_sq.db_path(), **fields)


def get_flow(flow_id: int,
             include_deleted_worktrees: bool = False) -> dict | None:
    """One flow by id; None when unknown."""
    from . import store_sqlite as _sq
    return _fl.get_flow(_sq.db_path(), flow_id,
                        include_deleted_worktrees=include_deleted_worktrees)


def list_flows(worktree: str = "",
               include_deleted_worktrees: bool = False) -> list:
    """All flows, optionally scoped to one worktree."""
    from . import store_sqlite as _sq
    return _fl.list_flows(_sq.db_path(), worktree,
                          include_deleted_worktrees)


def update_flow(flow_id: int, **fields) -> dict:
    """Update a flow run (delegates to store_flows)."""
    from . import store_sqlite as _sq
    return _fl.update_flow(_sq.db_path(), flow_id, **fields)


def upsert_prodtest(key: str, **fields) -> dict:
    """Create-or-update a prodtest item (delegates to store_sqlite)."""
    from . import store_sqlite as _sq
    return _sq.upsert_prodtest(_sq.db_path(), key, **fields)


def get_prodtest(key: str) -> dict | None:
    """One prodtest item by key; None when unknown."""
    from . import store_sqlite as _sq
    return _sq.get_prodtest(_sq.db_path(), key)


def set_prodtest_status(key: str, status: str) -> dict:
    """Set a prodtest item's status (delegates to store_sqlite)."""
    from . import store_sqlite as _sq
    return _sq.set_prodtest_status(_sq.db_path(), key, status)

def list_prodtests() -> list[dict]:
    """All prodtest items, newest first (delegates to store_sqlite)."""
    from . import store_sqlite as _sq
    return _sq.list_prodtests(_sq.db_path())


def delete_prodtest(key: str) -> bool:
    """Delete one prodtest item row; True when a row existed."""
    from . import store_sqlite as _sq
    return _sq.delete_prodtest(_sq.db_path(), key)


def insert_prodtest_release_run(**fields) -> int:
    """Insert a release-scoped prodtest run rollup row."""
    from . import store_sqlite as _sq
    return _sq.insert_prodtest_release_run(_sq.db_path(), **fields)


def update_prodtest_release_run(run_id: int, **fields) -> dict | None:
    """Update a release-scoped prodtest run rollup row."""
    from . import store_sqlite as _sq
    return _sq.update_prodtest_release_run(_sq.db_path(), run_id, **fields)


def get_prodtest_release_run(run_id: int) -> dict | None:
    """Fetch one release-scoped prodtest run by id."""
    from . import store_sqlite as _sq
    return _sq.get_prodtest_release_run(_sq.db_path(), run_id)


def list_prodtest_release_runs(repo_key: str | None = None, limit: int = 20) -> list[dict]:
    """List release-scoped prodtest runs, newest first."""
    from . import store_sqlite as _sq
    return _sq.list_prodtest_release_runs(_sq.db_path(), repo_key=repo_key, limit=limit)

def gc_blocked_by_prodtest(key: str) -> bool:
    """True when GC must skip *key* (prodtest pending/running)."""
    from . import store_sqlite as _sq
    try:
        return bool(_sq.gc_blocked_by_prodtest(_sq.db_path(), key))
    except Exception:
        return False


def replace_pr_checks(worktree_ref: str, checks: list[dict]) -> int:
    """Replace normalized PR check rows for *worktree_ref*."""
    db = _sqlite_path()
    if db is None:
        return 0
    from . import store_timeline as _tl
    return _tl.replace_pr_checks(db, worktree_ref, checks)


def list_pr_checks(worktree_ref: str) -> list[dict]:
    """List normalized PR check rows for *worktree_ref*."""
    db = _sqlite_path()
    if db is None:
        return []
    from . import store_timeline as _tl
    return _tl.list_pr_checks(db, worktree_ref)


def replace_pr_review_threads(worktree_ref: str, threads: list[dict]) -> int:
    """Replace normalized PR review thread rows for *worktree_ref*."""
    db = _sqlite_path()
    if db is None:
        return 0
    from . import store_timeline as _tl
    return _tl.replace_pr_review_threads(db, worktree_ref, threads)


def list_pr_review_threads(worktree_ref: str, *, unresolved_only: bool = False) -> list[dict]:
    """List normalized PR review thread rows for *worktree_ref*."""
    db = _sqlite_path()
    if db is None:
        return []
    from . import store_timeline as _tl
    return _tl.list_pr_review_threads(
        db, worktree_ref, unresolved_only=unresolved_only
    )


def append_worktree_event(
    worktree_ref: str,
    event_type: str,
    summary: str = "",
    details: dict | None = None,
    created_at: str | None = None,
) -> int | None:
    """Append a chronological event for *worktree_ref*."""
    db = _sqlite_path()
    if db is None:
        return None
    from . import store_timeline as _tl
    return _tl.append_worktree_event(
        db, worktree_ref, event_type, summary, details, created_at
    )


def list_worktree_events(worktree_ref: str, *, limit: int = 100) -> list[dict]:
    """List chronological events for *worktree_ref* (oldest->newest)."""
    db = _sqlite_path()
    if db is None:
        return []
    from . import store_timeline as _tl
    return _tl.list_worktree_events(db, worktree_ref, limit=limit)


# ── Artifact registry re-exports ─────────────────────────────────────────────
from .store_artifacts import (  # noqa: E402,F401
    MAX_ARTIFACT_BYTES,
    VALID_KINDS,
    ArtifactAmbiguousError,
    ArtifactError,
    ArtifactNotFoundError,
    ArtifactTooLargeError,
    ArtifactValidationError,
    add_artifact,
    artifacts_root,
    delete_artifact,
    detect_mime_type,
    detect_worktree_ref,
    generate_artifact_id,
    get_artifact,
    is_artifact_id,
    list_artifact_versions,
    list_artifacts,
    normalize_kind,
    read_artifact_content,
    resolve_artifact,
    update_artifact,
    validate_filename,
    validate_mime_type,
)

from .store_pipelines import (  # noqa: E402,F401
    ITEM_STATUSES,
    PIPELINE_ACTIVE_STATUSES,
    PIPELINE_STATUSES,
    PIPELINE_TERMINAL_STATUSES,
    WAVE_STATUSES,
    PipelineConflictError,
    PipelineError,
    PipelineNotFoundError,
    PipelineValidationError,
    create_pipeline,
    create_pipeline_template,
    delete_pipeline,
    delete_pipeline_template,
    find_active_target_collisions,
    find_stale_running_pipelines,
    generate_pipeline_id,
    get_pipeline,
    get_pipeline_template,
    link_active_pipeline_item,
    list_pipeline_templates,
    list_pipelines,
    update_pipeline,
    update_pipeline_item,
    update_pipeline_template,
    update_pipeline_wave,
)

from .store_notifications import (  # noqa: E402,F401
    count_recent_worker_notifications,
    create_notification,
    get_notification,
    list_notifications,
    update_notification,
)

from .store_tool_bugs import (  # noqa: E402,F401
    count_active_auto_fix_flows,
    count_filed_last_24h,
    create_tool_bug,
    find_active_auto_fix_for_issue,
    generate_tool_bug_id,
    get_tool_bug,
    is_auto_fix_origin,
    list_tool_bugs,
    list_tool_bugs_for_pipeline,
    update_tool_bug,
)

