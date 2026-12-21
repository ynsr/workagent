"""Background cache refresh scheduler owned by ``workagent serve`` (issue #315).

Replaces expiring TTL/SWR hard-expiry with non-expiring persistent SQLite read
tables refreshed periodically in the background. Provides:

- Registered ``CacheSpec`` jobs for all 8 managed cache tables.
- Per-cache and per-worktree single-flight locking (shared with ``watcher.py``).
- Error safety: failed refreshes leave existing DB rows and canonical timestamps
  untouched while recording ``last_error``.
- Soft reset (``soft_refresh``): marks in-memory ``force_stale=True`` and
  enqueues a single-flight refresh while keeping existing rows visible.
- Hard reset (``clear_and_refresh``): deletes table rows and immediately
  enqueues a single-flight refresh.
- Cold-miss key refresh (``enqueue_key_refresh``): single-flight background
  fetch for parameterized keys (e.g. ``issue_cache``, ``release_caps``,
  ``harness_options``, ``release_diff_cache``).
- ``status_snapshot()`` powering ``GET /api/caches``.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import store, store_cache, store_sqlite
from .swr import cache_ttl

logger = logging.getLogger("workagent.cache_scheduler")


# ── Configurable poll intervals & freshness thresholds ───────────────────────

def _env_int(name: str, default: int) -> int:
    return cache_ttl(name, default)


def status_open_poll_s() -> int:
    return _env_int("WORKAGENT_STATUS_OPEN_POLL_INTERVAL_SECONDS", 300)


def status_open_fresh_s() -> int:
    return _env_int("WORKAGENT_STATUS_OPEN_TTL_SECONDS", 600)


def active_action_poll_s() -> int:
    return _env_int("WORKAGENT_ACTIVE_ACTION_POLL_INTERVAL_SECONDS", 30)


def active_action_fresh_s() -> int:
    return _env_int("WORKAGENT_ACTIVE_ACTION_TTL_SECONDS", 30)


def status_terminal_poll_s() -> int:
    return _env_int("WORKAGENT_STATUS_POLL_INTERVAL_SECONDS", 86400)


def status_terminal_fresh_s() -> int:
    return _env_int("WORKAGENT_STATUS_TTL_SECONDS", 259200)


def negative_poll_s() -> int:
    return _env_int("WORKAGENT_NEGATIVE_POLL_INTERVAL_SECONDS", 1800)


def negative_fresh_s() -> int:
    return _env_int("WORKAGENT_NEGATIVE_TTL_SECONDS", 1800)


def ci_poll_s() -> int:
    return _env_int("WORKAGENT_CI_POLL_INTERVAL_SECONDS", 300)


def ci_fresh_s() -> int:
    return _env_int("WORKAGENT_CI_TTL_SECONDS", 600)


def ci_running_fresh_s() -> int:
    return _env_int("WORKAGENT_CI_RUNNING_TTL_SECONDS", 30)


def issues_poll_s() -> int:
    return _env_int("WORKAGENT_ISSUES_POLL_INTERVAL_SECONDS", 1800)


def issues_fresh_s() -> int:
    return _env_int("WORKAGENT_ISSUES_TTL_SECONDS", 3600)


def prs_candidates_poll_s() -> int:
    return _env_int("WORKAGENT_PRS_CACHE_POLL_INTERVAL_SECONDS", 600)


def prs_candidates_fresh_s() -> int:
    return _env_int("WORKAGENT_PRS_CACHE_TTL_SECONDS", 600)


def release_diff_poll_s() -> int:
    return _env_int("WORKAGENT_RELEASE_DIFF_POLL_INTERVAL_SECONDS", 900)


def release_diff_fresh_s() -> int:
    return _env_int("WORKAGENT_RELEASE_DIFF_TTL_SECONDS", 3600)


def release_ci_poll_s() -> int:
    return _env_int("WORKAGENT_RELEASE_CI_POLL_INTERVAL_SECONDS", 300)


def release_caps_poll_s() -> int:
    return _env_int("WORKAGENT_RELEASE_CAPS_POLL_INTERVAL_SECONDS", 3600)


def release_caps_fresh_s() -> int:
    return _env_int("WORKAGENT_RELEASE_CAPS_TTL_SECONDS", 21600)


def harness_options_poll_s() -> int:
    return _env_int("WORKAGENT_OPTIONS_POLL_INTERVAL_SECONDS", 3600)


def harness_options_fresh_s() -> int:
    return _env_int("WORKAGENT_OPTIONS_TTL_SECONDS", 86400)


# ── Spec & runtime state ─────────────────────────────────────────────────────

@dataclass
class CacheSpec:
    name: str
    label: str
    poll_interval_s: int | Callable[[], int]
    freshness_threshold_s: int | Callable[[], int]
    refresh_fn: Callable[[bool], None]
    row_count_fn: Callable[[], int]
    last_updated_fn: Callable[[], str | None]
    clear_fn: Callable[[], int]

    def resolved_poll_interval_s(self) -> int:
        val = self.poll_interval_s() if callable(self.poll_interval_s) else self.poll_interval_s
        return max(1, int(val))

    def resolved_freshness_threshold_s(self) -> int:
        val = self.freshness_threshold_s() if callable(self.freshness_threshold_s) else self.freshness_threshold_s
        return max(1, int(val))


@dataclass
class _CacheRuntime:
    last_attempt_at: str | None = None
    last_success_at: str | None = None
    last_error: str | None = None
    refreshing: bool = False
    force_stale: bool = False
    next_run_at: datetime | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


# ── Global active scheduler registry ─────────────────────────────────────────

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_SCHEDULER: CacheScheduler | None = None


def get_active_scheduler() -> CacheScheduler | None:
    with _ACTIVE_LOCK:
        return _ACTIVE_SCHEDULER


def set_active_scheduler(scheduler: CacheScheduler | None) -> None:
    global _ACTIVE_SCHEDULER
    with _ACTIVE_LOCK:
        _ACTIVE_SCHEDULER = scheduler


# ── CacheScheduler ───────────────────────────────────────────────────────────

class CacheScheduler:
    """Periodic background refresh scheduler with single-flight locking."""

    def __init__(self, *, tick_interval_s: float = 5.0, max_workers: int = 4) -> None:
        self._tick_interval_s = max(0.05, float(tick_interval_s))
        self._max_workers = max(1, int(max_workers))
        self._specs: dict[str, CacheSpec] = {}
        self._order: list[str] = []
        self._runtime: dict[str, _CacheRuntime] = {}
        self._state_lock = threading.Lock()
        self._worktree_locks: dict[str, threading.Lock] = {}
        self._worktree_locks_guard = threading.Lock()
        self._key_in_flight: dict[str, set[str]] = {}
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._pool: ThreadPoolExecutor | None = None

    def register(self, spec: CacheSpec) -> None:
        with self._state_lock:
            if spec.name not in self._specs:
                self._order.append(spec.name)
            self._specs[spec.name] = spec
            self._runtime.setdefault(spec.name, _CacheRuntime())
            self._key_in_flight.setdefault(spec.name, set())

    def names(self) -> list[str]:
        with self._state_lock:
            return list(self._order)

    def has_cache(self, name: str) -> bool:
        with self._state_lock:
            return name in self._specs

    def worktree_lock(self, ref_key: str) -> threading.Lock:
        """Per-worktree single-flight lock shared between CacheScheduler and watcher."""
        with self._worktree_locks_guard:
            lock = self._worktree_locks.get(ref_key)
            if lock is None:
                lock = threading.Lock()
                self._worktree_locks[ref_key] = lock
            return lock

    def is_refreshing(self, name: str, key: str | None = None) -> bool:
        with self._state_lock:
            rt = self._runtime.get(name)
            if rt is None:
                return False
            if rt.refreshing:
                return True
            inflight = self._key_in_flight.get(name)
            if not inflight:
                return False
            if key is not None:
                return key in inflight
            return bool(inflight)

    def is_force_stale(self, name: str) -> bool:
        with self._state_lock:
            rt = self._runtime.get(name)
            return bool(rt and rt.force_stale)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._wake.clear()
        now = datetime.now(timezone.utc)
        with self._state_lock:
            for name in self._order:
                rt = self._runtime[name]
                if rt.next_run_at is None:
                    # Run initial due check shortly after startup without blocking boot
                    rt.next_run_at = now
        self._pool = ThreadPoolExecutor(
            max_workers=self._max_workers,
            thread_name_prefix="workagent-cache",
        )
        self._thread = threading.Thread(
            target=self._loop,
            name="workagent-cache-scheduler",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    def _submit(self, fn: Callable[[], None]) -> None:
        pool = self._pool
        if pool is not None and not self._stop.is_set():
            try:
                pool.submit(fn)
                return
            except RuntimeError:
                pass
        threading.Thread(target=fn, name="workagent-cache-adhoc", daemon=True).start()

    def _run_cache_refresh(self, name: str, *, forced: bool) -> None:
        with self._state_lock:
            spec = self._specs.get(name)
            rt = self._runtime.get(name)
        if spec is None or rt is None:
            return
        if not rt.lock.acquire(blocking=False):
            return
        try:
            now_iso = store_cache.now_utc_iso()
            with self._state_lock:
                rt.refreshing = True
                rt.last_attempt_at = now_iso
            try:
                spec.refresh_fn(forced)
            except Exception as exc:
                logger.warning("Cache refresh failed for %s: %s", name, exc)
                with self._state_lock:
                    rt.last_error = str(exc) or exc.__class__.__name__
            else:
                done_iso = store_cache.now_utc_iso()
                with self._state_lock:
                    rt.last_success_at = done_iso
                    rt.last_error = None
                    rt.force_stale = False
            finally:
                poll_s = spec.resolved_poll_interval_s()
                next_dt = datetime.now(timezone.utc) + timedelta(seconds=poll_s)
                with self._state_lock:
                    rt.refreshing = False
                    rt.next_run_at = next_dt
        finally:
            rt.lock.release()

    def trigger_refresh(self, name: str, *, forced: bool = False) -> bool:
        """Enqueue a single-flight background refresh for *name*.

        Returns True if a refresh was enqueued or is already in flight.
        Raises KeyError if *name* is not registered.
        """
        with self._state_lock:
            if name not in self._specs:
                raise KeyError(f"unknown cache: {name!r}")
            rt = self._runtime[name]
            if forced:
                rt.force_stale = True
            if rt.refreshing:
                return True
            rt.refreshing = True

        def _worker() -> None:
            self._run_cache_refresh(name, forced=forced)

        self._submit(_worker)
        return True

    def soft_refresh(self, name: str) -> bool:
        """Soft reset: mark *name* ``force_stale=True`` (keeping DB rows intact)
        and immediately enqueue a single-flight background refresh.
        """
        return self.trigger_refresh(name, forced=True)

    def clear_and_refresh(self, name: str) -> int:
        """Hard reset: delete all rows in *name* and immediately enqueue a
        single-flight background refresh. Returns deleted row count.
        """
        with self._state_lock:
            spec = self._specs.get(name)
            if spec is None:
                raise KeyError(f"unknown cache: {name!r}")
            rt = self._runtime[name]
            rt.force_stale = True
            rt.last_error = None
        deleted = spec.clear_fn()
        self.trigger_refresh(name, forced=True)
        return int(deleted)

    def enqueue_key_refresh(self, cache_name: str, key: str, fn: Callable[[], None]) -> bool:
        """Enqueue a single-flight background fetch for one parameterized key."""
        with self._state_lock:
            if cache_name not in self._specs:
                self._key_in_flight.setdefault(cache_name, set())
            inflight = self._key_in_flight[cache_name]
            if key in inflight:
                return False
            inflight.add(key)

        def _run() -> None:
            try:
                fn()
            except Exception as exc:
                logger.warning("Key refresh failed for %s[%s]: %s", cache_name, key, exc)
                with self._state_lock:
                    rt = self._runtime.get(cache_name)
                    if rt is not None:
                        rt.last_error = str(exc) or exc.__class__.__name__
            else:
                with self._state_lock:
                    rt = self._runtime.get(cache_name)
                    if rt is not None:
                        rt.last_success_at = store_cache.now_utc_iso()
                        rt.last_error = None
            finally:
                with self._state_lock:
                    self._key_in_flight.get(cache_name, set()).discard(key)

        self._submit(_run)
        return True

    def run_once(self, *, now: datetime | None = None) -> list[str]:
        """Run one synchronous scheduler tick (useful in tests and background loop).

        Returns names of caches triggered during this tick.
        """
        ref_now = now if now is not None else datetime.now(timezone.utc)
        due: list[tuple[str, bool]] = []
        with self._state_lock:
            for name in self._order:
                rt = self._runtime[name]
                if rt.refreshing:
                    continue
                if rt.force_stale:
                    due.append((name, True))
                elif rt.next_run_at is None or ref_now >= rt.next_run_at:
                    due.append((name, False))
        triggered: list[str] = []
        for name, forced in due:
            self.trigger_refresh(name, forced=forced)
            triggered.append(name)
        return triggered

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as exc:
                logger.warning("CacheScheduler tick failed: %s", exc)
            self._wake.wait(self._tick_interval_s)
            self._wake.clear()

    def status_snapshot(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Return status descriptors for all registered caches (``GET /api/caches``)."""
        ref_now = now if now is not None else datetime.now(timezone.utc)
        with self._state_lock:
            items = [(name, self._specs[name], self._runtime[name]) for name in self._order]

        out: list[dict[str, Any]] = []
        for name, spec, rt in items:
            try:
                row_count = int(spec.row_count_fn())
            except Exception:
                row_count = 0
            try:
                updated_at = spec.last_updated_fn()
            except Exception:
                updated_at = None

            freshness_s = spec.resolved_freshness_threshold_s()
            poll_s = spec.resolved_poll_interval_s()

            with self._state_lock:
                refreshing = rt.refreshing or bool(self._key_in_flight.get(name))
                force_stale = rt.force_stale
                last_error = rt.last_error
                next_dt = rt.next_run_at

            age_s = store_cache.age_seconds(updated_at, now=ref_now)
            if updated_at is None or age_s is None or force_stale:
                remaining_s = 0
            else:
                remaining_s = max(0, int(freshness_s - age_s))

            if refreshing:
                status = "refreshing"
            elif last_error:
                status = "error"
            elif row_count == 0 and updated_at is None:
                status = "empty"
            elif force_stale or remaining_s == 0:
                status = "stale"
            else:
                status = "fresh"

            out.append({
                "name": name,
                "label": spec.label,
                "row_count": row_count,
                "updated_at": updated_at,
                "freshness_threshold_s": freshness_s,
                "poll_interval_s": poll_s,
                "remaining_seconds": remaining_s,
                "next_refresh_at": next_dt.isoformat() if next_dt is not None else None,
                "status": status,
                "last_error": last_error,
            })
        return out


# ── Default refresh functions for the 8 managed cache tables ─────────────────

def _active_worktree_refs() -> set[str]:
    """Return ref_keys of worktrees that currently have a live harness/run."""
    active: set[str] = set()
    try:
        harnesses = store.load_harnesses()
        for k in harnesses:
            if k:
                active.add(str(k))
    except Exception:
        pass
    try:
        db = store_sqlite.db_path()
        if db.exists():
            with store_sqlite.connect(db) as conn:
                rows = conn.execute(
                    "SELECT DISTINCT worktree_ref FROM runs "
                    "WHERE state IN ('running', 'needs_input') AND worktree_ref IS NOT NULL"
                ).fetchall()
                for (ref,) in rows:
                    if ref:
                        active.add(str(ref))
    except Exception:
        pass
    return active


def _should_poll_pr(cached: dict | None, *, active_run: bool, forced: bool) -> bool:
    if forced or not cached:
        return True
    pr = cached.get("pr")
    if active_run:
        interval = active_action_poll_s()
    elif pr:
        state = str((pr or {}).get("state") or "").lower()
        interval = status_terminal_poll_s() if state in ("merged", "closed") else status_open_poll_s()
    else:
        interval = negative_poll_s()
    age = store_cache.age_seconds(str(cached.get("checked_at") or ""))
    return age is None or age >= interval


def _should_poll_ci(cached: dict | None, *, active_run: bool, forced: bool) -> bool:
    if forced or not cached:
        return True
    ci_state = str(cached.get("ci") or "").lower()
    if active_run or ci_state in ("running", "not_started"):
        interval = min(ci_poll_s(), ci_running_fresh_s())
    else:
        interval = ci_poll_s()
    age = store_cache.age_seconds(str(cached.get("ci_checked_at") or ""))
    return age is None or age >= interval


def _should_poll_reviews(cached: dict | None, *, active_run: bool, forced: bool) -> bool:
    if forced or not cached:
        return True
    interval = active_action_poll_s() if active_run else ci_poll_s()
    age = store_cache.age_seconds(str(cached.get("reviews_checked_at") or ""))
    return age is None or age >= interval


def refresh_worktree_pr_cache(
    scheduler: CacheScheduler,
    ref_key: str,
    entry: dict[str, Any],
    *,
    refresh_pr: bool = True,
    refresh_ci: bool = True,
    refresh_reviews: bool = True,
    refresh_issue: bool = True,
    forced: bool = False,
) -> None:
    """Refresh PR, CI, reviews, and issue_status for one worktree under single-flight lock."""
    from . import cli_status as _cs
    lock = scheduler.worktree_lock(ref_key)
    if not lock.acquire(blocking=False):
        return
    try:
        branch = str(entry.get("branch") or "").strip()
        repo = str(entry.get("repo") or "").strip()
        if not branch:
            return
        cached = store.lookup_pr_cache(branch, repo)
        active_refs = _active_worktree_refs()
        is_active = ref_key in active_refs

        if refresh_pr and _should_poll_pr(cached, active_run=is_active, forced=forced):
            cells = _cs._pr_cells(entry, refresh_pr=True, accelerate=is_active)
        else:
            cells = _cs._pr_cells_from_db(entry)

        if refresh_ci and _should_poll_ci(cached, active_run=is_active, forced=forced):
            _cs._ci_cell(entry, cells, refresh_pr=True, key=ref_key, accelerate=is_active)

        if refresh_reviews and _should_poll_reviews(cached, active_run=is_active, forced=forced):
            _cs._reviews_cell(entry, cells, refresh_pr=True, key=ref_key, accelerate=is_active)

        if refresh_issue and _should_poll_reviews(cached, active_run=is_active, forced=forced):
            _cs._issue_cell(ref_key, entry, refresh_pr=True, accelerate=is_active)
    finally:
        lock.release()


def _refresh_pr_cache_all(scheduler: CacheScheduler, forced: bool) -> None:
    links = store.load_links(include_inactive=False, include_deleted=False)
    for ref_key, entry in links.items():
        if not isinstance(entry, dict):
            continue
        refresh_worktree_pr_cache(scheduler, ref_key, entry, forced=forced)


def _refresh_pr_checks_all(scheduler: CacheScheduler, forced: bool) -> None:
    links = store.load_links(include_inactive=False, include_deleted=False)
    for ref_key, entry in links.items():
        if not isinstance(entry, dict):
            continue
        refresh_worktree_pr_cache(
            scheduler, ref_key, entry,
            refresh_pr=False, refresh_ci=True, refresh_reviews=False, refresh_issue=False,
            forced=forced,
        )


def _refresh_pr_review_threads_all(scheduler: CacheScheduler, forced: bool) -> None:
    links = store.load_links(include_inactive=False, include_deleted=False)
    for ref_key, entry in links.items():
        if not isinstance(entry, dict):
            continue
        refresh_worktree_pr_cache(
            scheduler, ref_key, entry,
            refresh_pr=False, refresh_ci=False, refresh_reviews=True, refresh_issue=False,
            forced=forced,
        )


def _refresh_issue_cache_all(forced: bool) -> None:
    from . import trackers as _tr
    # Pre-populated default key sets: (mine=True, days=90) and (mine=True, days=365)
    targets: list[tuple[int, bool]] = [(90, True), (365, True)]
    # Also refresh any existing ad-hoc keys already in issue_cache
    db = store_sqlite.db_path()
    seen_targets = set(targets)
    try:
        if db.exists():
            with store_sqlite.connect(db) as conn:
                for (src,) in conn.execute("SELECT source FROM issue_cache").fetchall():
                    # format: "<vendor>:<days>d:<mine|all>" or "<vendor>"
                    parts = str(src or "").split(":")
                    if len(parts) == 3 and parts[1].endswith("d"):
                        try:
                            d = int(parts[1][:-1])
                            m = parts[2] == "mine"
                            if (d, m) not in seen_targets:
                                seen_targets.add((d, m))
                                targets.append((d, m))
                        except ValueError:
                            pass
    except Exception:
        pass
    errors: list[str] = []
    for days, mine in targets:
        w: list[str] = []
        _tr.list_my_issues(w, force=True if forced else False, days=days, mine=mine)
        if forced:
            # force=True already refreshed live
            pass
        else:
            # Poll only stale/missing keys
            _tr.refresh_issues_if_stale(w, days=days, mine=mine, max_age_s=issues_poll_s())
        errors.extend(w)


def _refresh_pr_candidates_all(forced: bool) -> None:
    from . import cli_candidates as _cand
    db = store_sqlite.db_path()
    raw, warnings, any_ok = _cand._fetch_raw_open_prs()
    if any_ok:
        store_sqlite.set_pr_candidates_cache(db, raw)
    elif warnings:
        raise RuntimeError("; ".join(warnings))


def refresh_single_release_repo(
    repo_name: str,
    info: dict[str, Any],
    *,
    refresh_diff: bool = True,
    refresh_ci: bool = True,
) -> None:
    """Refresh release_diff_cache (diff count, behind, has_remote_diff, branch CI) for one repo."""
    from . import repos_release as _rr
    default = str(info.get("default_branch", "") or "")
    release = str(info.get("release_branch", "") or "")
    path = str(info.get("path", "") or "")
    if not default or not release or default == release or not path:
        return
    db = store_sqlite.db_path()
    ci_payload: str | None = None
    ci_ts: str | None = None
    if refresh_ci:
        ci_data, is_complete = _rr.fetch_branch_ci_for_repo(repo_name, info, default, release)
        if ci_data is not None and is_complete:
            ci_payload = json.dumps(ci_data)
            ci_ts = store_cache.now_utc_iso()
    if refresh_diff:
        count = _rr.release_diff_count(Path(path).expanduser(), default, release)
        behind = _rr._behind_count(path, default, release)
        has_remote_diff = _rr._has_remote_diff(path, default)
        store_sqlite.set_release_diff_cache(
            db, repo_name, count,
            default_branch=default, release_branch=release,
            ci_json=ci_payload, ci_fetched_at=ci_ts,
            has_remote_diff=has_remote_diff, behind=behind,
        )
    elif ci_payload is not None:
        store_sqlite.set_release_branch_ci_cache(
            db, repo_name, ci_payload, ci_ts,
            default_branch=default, release_branch=release,
        )


def _refresh_release_diff_all(forced: bool) -> None:
    db = store_sqlite.db_path()
    repos = store.load_repos()
    errors: list[str] = []
    for repo_name, info in repos.items():
        if not isinstance(info, dict):
            continue
        default = str(info.get("default_branch", "") or "")
        release = str(info.get("release_branch", "") or "")
        if not default or not release or default == release:
            continue
        entry = store_sqlite.get_release_diff_cache_entry(
            db, repo_name, default_branch=default, release_branch=release,
        )
        diff_age = store_cache.age_seconds(entry["fetched_at"] if entry else None)
        ci_age = store_cache.age_seconds(entry["ci_fetched_at"] if entry else None)
        need_diff = forced or entry is None or diff_age is None or diff_age >= release_diff_poll_s()
        ci_poll = release_ci_poll_s()
        if entry and entry.get("ci_json"):
            try:
                parsed_ci = json.loads(entry["ci_json"])
                if str(parsed_ci.get("ci") or "").lower() in ("running", "not_started"):
                    ci_poll = min(ci_poll, ci_running_fresh_s())
            except Exception:
                pass
        need_ci = forced or entry is None or ci_age is None or ci_age >= ci_poll
        if not need_diff and not need_ci:
            continue
        try:
            refresh_single_release_repo(
                repo_name, info, refresh_diff=need_diff, refresh_ci=need_ci,
            )
        except Exception as exc:
            errors.append(f"{repo_name}: {exc}")
    if errors:
        raise RuntimeError("; ".join(errors))


def _refresh_release_caps_all(forced: bool) -> None:
    from . import release_caps as _rc
    repos = store.load_repos()
    errors: list[str] = []
    for repo_name, info in repos.items():
        if not isinstance(info, dict):
            continue
        release = str(info.get("release_branch", "") or "")
        tool = str(info.get("tool", "") or "")
        path = str(info.get("path", "") or "")
        if not release or tool not in ("gh", "glab") or not path:
            continue
        if not forced:
            cached, updated_at = _rc.get_cached_caps(tool, path, release)
            if cached is not None and store_cache.is_fresh(updated_at, release_caps_poll_s()):
                continue
        try:
            _rc.refresh_caps(tool, path, release)
        except Exception as exc:
            errors.append(f"{repo_name}: {exc}")
    if errors:
        raise RuntimeError("; ".join(errors))


def _refresh_harness_options_all(forced: bool) -> None:
    from . import backend as _backend
    from . import web_runs_routes as _wrr
    _backend._load_harnesses()
    errors: list[str] = []
    for name, harness in _backend.HARNESSES.items():
        if not (getattr(harness, "supports_model_options", False) or getattr(harness, "supports_acp", False)):
            continue
        if not forced:
            cached, updated_at = store_cache.get_harness_options_entry(store_sqlite.db_path(), name)
            if cached is not None and store_cache.is_fresh(updated_at, harness_options_poll_s()):
                continue
        try:
            _wrr.refresh_harness_options_to_db(name)
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    if errors:
        raise RuntimeError("; ".join(errors))


def build_default_scheduler(*, tick_interval_s: float = 5.0) -> CacheScheduler:
    """Create a ``CacheScheduler`` with all 8 managed cache tables registered."""
    sched = CacheScheduler(tick_interval_s=tick_interval_s)

    def _rc(table: str) -> Callable[[], int]:
        return lambda: store_cache.cache_row_count(store_sqlite.db_path(), table)

    def _lu(table: str) -> Callable[[], str | None]:
        return lambda: store_cache.cache_last_updated(store_sqlite.db_path(), table)

    def _cl(table: str) -> Callable[[], int]:
        return lambda: store_cache.clear_cache_table(store_sqlite.db_path(), table)

    sched.register(CacheSpec(
        name="pr_cache",
        label="PR & Worktree Status",
        poll_interval_s=status_open_poll_s,
        freshness_threshold_s=status_open_fresh_s,
        refresh_fn=lambda forced: _refresh_pr_cache_all(sched, forced),
        row_count_fn=_rc("pr_cache"),
        last_updated_fn=_lu("pr_cache"),
        clear_fn=_cl("pr_cache"),
    ))
    sched.register(CacheSpec(
        name="pr_checks",
        label="PR CI Checks",
        poll_interval_s=ci_poll_s,
        freshness_threshold_s=ci_fresh_s,
        refresh_fn=lambda forced: _refresh_pr_checks_all(sched, forced),
        row_count_fn=_rc("pr_checks"),
        last_updated_fn=_lu("pr_checks"),
        clear_fn=_cl("pr_checks"),
    ))
    sched.register(CacheSpec(
        name="pr_review_threads",
        label="PR Review Threads",
        poll_interval_s=ci_poll_s,
        freshness_threshold_s=ci_fresh_s,
        refresh_fn=lambda forced: _refresh_pr_review_threads_all(sched, forced),
        row_count_fn=_rc("pr_review_threads"),
        last_updated_fn=_lu("pr_review_threads"),
        clear_fn=_cl("pr_review_threads"),
    ))
    sched.register(CacheSpec(
        name="issue_cache",
        label="Tracker Issues",
        poll_interval_s=issues_poll_s,
        freshness_threshold_s=issues_fresh_s,
        refresh_fn=_refresh_issue_cache_all,
        row_count_fn=_rc("issue_cache"),
        last_updated_fn=_lu("issue_cache"),
        clear_fn=_cl("issue_cache"),
    ))
    sched.register(CacheSpec(
        name="pr_candidates_cache",
        label="Open PR/MR Candidates",
        poll_interval_s=prs_candidates_poll_s,
        freshness_threshold_s=prs_candidates_fresh_s,
        refresh_fn=_refresh_pr_candidates_all,
        row_count_fn=_rc("pr_candidates_cache"),
        last_updated_fn=_lu("pr_candidates_cache"),
        clear_fn=_cl("pr_candidates_cache"),
    ))
    sched.register(CacheSpec(
        name="release_diff_cache",
        label="Release Diff & Branch CI",
        poll_interval_s=release_diff_poll_s,
        freshness_threshold_s=release_diff_fresh_s,
        refresh_fn=_refresh_release_diff_all,
        row_count_fn=_rc("release_diff_cache"),
        last_updated_fn=_lu("release_diff_cache"),
        clear_fn=_cl("release_diff_cache"),
    ))
    sched.register(CacheSpec(
        name="release_caps",
        label="Release Merge Capabilities",
        poll_interval_s=release_caps_poll_s,
        freshness_threshold_s=release_caps_fresh_s,
        refresh_fn=_refresh_release_caps_all,
        row_count_fn=_rc("release_caps"),
        last_updated_fn=_lu("release_caps"),
        clear_fn=_cl("release_caps"),
    ))
    sched.register(CacheSpec(
        name="harness_options",
        label="Harness Model Options",
        poll_interval_s=harness_options_poll_s,
        freshness_threshold_s=harness_options_fresh_s,
        refresh_fn=_refresh_harness_options_all,
        row_count_fn=_rc("harness_options"),
        last_updated_fn=_lu("harness_options"),
        clear_fn=_cl("harness_options"),
    ))
    return sched
