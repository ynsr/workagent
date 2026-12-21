"""Tests for persistent DB cache scheduler, /api/caches endpoints, and zero-subprocess Web GETs."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from workagent import cache_scheduler as cs
from workagent import store, store_cache as sc, store_sqlite as sq, store_timeline as tl
from tests.webapp_helpers import _register_repo, client


EXPECTED_CACHES = {
    "pr_cache",
    "pr_checks",
    "pr_review_threads",
    "issue_cache",
    "pr_candidates_cache",
    "release_diff_cache",
    "release_caps",
    "harness_options",
}


def test_default_scheduler_registers_all_eight_caches(isolated_config):
    sched = cs.build_default_scheduler()
    snap = sched.status_snapshot()
    names = {c["name"] for c in snap}
    assert names == EXPECTED_CACHES
    for c in snap:
        assert {
            "name",
            "label",
            "row_count",
            "updated_at",
            "freshness_threshold_s",
            "poll_interval_s",
            "remaining_seconds",
            "next_refresh_at",
            "status",
            "last_error",
        } <= set(c)
        assert c["row_count"] == 0
        assert c["status"] == "empty"
        assert c["remaining_seconds"] == 0
        assert c["updated_at"] is None


def test_scheduler_fresh_stale_error_and_preserve_timestamp(isolated_config):
    db = sq.db_path()
    sq.init_db(db)
    ts = sc.set_harness_options_entry(db, "agy", {"models": [{"id": "m1", "name": "M1"}]})

    should_fail = {"flag": False}
    calls = {"n": 0}

    def fake_refresh(forced: bool) -> None:
        calls["n"] += 1
        if should_fail["flag"]:
            raise RuntimeError("upstream timeout")
        sc.set_harness_options_entry(db, "agy", {"models": [{"id": "m2", "name": "M2"}]})

    spec = cs.CacheSpec(
        name="harness_options",
        label="Harness Options",
        poll_interval_s=lambda: 3600,
        freshness_threshold_s=lambda: 600,
        refresh_fn=fake_refresh,
        row_count_fn=lambda: sc.cache_row_count(db, "harness_options"),
        last_updated_fn=lambda: sc.cache_last_updated(db, "harness_options"),
        clear_fn=lambda: sc.clear_cache_table(db, "harness_options"),
    )
    sched = cs.CacheScheduler()
    sched.register(spec)

    # Fresh row has positive remaining_seconds
    snap = sched.status_snapshot()[0]
    assert snap["status"] == "fresh"
    assert snap["row_count"] == 1
    assert snap["updated_at"] == ts
    assert 0 < snap["remaining_seconds"] <= 600

    # Error preserves existing row & timestamp, sets last_error and status="error"
    should_fail["flag"] = True
    sched._run_cache_refresh("harness_options", forced=True)
    assert calls["n"] == 1
    snap_err = sched.status_snapshot()[0]
    assert snap_err["status"] == "error"
    assert "upstream timeout" in (snap_err["last_error"] or "")
    payload, after_ts = sc.get_harness_options_entry(db, "agy")
    assert payload == {"models": [{"id": "m1", "name": "M1"}]}
    assert after_ts == ts

    # Subsequent successful run clears last_error and updates row
    should_fail["flag"] = False
    sched._run_cache_refresh("harness_options", forced=True)
    snap_ok = sched.status_snapshot()[0]
    assert snap_ok["status"] == "fresh"
    assert snap_ok["last_error"] is None
    payload2, _ = sc.get_harness_options_entry(db, "agy")
    assert payload2 == {"models": [{"id": "m2", "name": "M2"}]}


def test_scheduler_single_flight_and_soft_vs_hard_reset(isolated_config):
    db = sq.db_path()
    sq.init_db(db)
    sc.set_release_caps_entry(db, "gh:/repo:main", {"merge": True})

    gate = threading.Event()
    started = threading.Event()
    calls = {"n": 0}

    def slow_refresh(forced: bool) -> None:
        calls["n"] += 1
        started.set()
        gate.wait(timeout=3.0)
        sc.set_release_caps_entry(db, "gh:/repo:main", {"merge": True, "squash": True})

    spec = cs.CacheSpec(
        name="release_caps",
        label="Release Capabilities",
        poll_interval_s=lambda: 3600,
        freshness_threshold_s=lambda: 600,
        refresh_fn=slow_refresh,
        row_count_fn=lambda: sc.cache_row_count(db, "release_caps"),
        last_updated_fn=lambda: sc.cache_last_updated(db, "release_caps"),
        clear_fn=lambda: sc.clear_cache_table(db, "release_caps"),
    )
    sched = cs.CacheScheduler()
    sched.register(spec)

    # Soft refresh keeps existing rows while refreshing and deduplicates concurrent triggers
    assert sched.soft_refresh("release_caps") is True
    assert started.wait(timeout=2.0)
    # Existing row is still readable during soft refresh
    assert sc.cache_row_count(db, "release_caps") == 1
    snap_mid = sched.status_snapshot()[0]
    assert snap_mid["status"] == "refreshing"
    assert snap_mid["remaining_seconds"] == 0
    # Second concurrent trigger is accepted and coalesced (single-flight -> calls["n"] == 1)
    assert sched.soft_refresh("release_caps") is True

    gate.set()
    deadline = time.monotonic() + 3.0
    while sched.is_refreshing("release_caps") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert calls["n"] == 1
    assert sc.get_release_caps_entry(db, "gh:/repo:main")[0] == {"merge": True, "squash": True}

    # Hard clear deletes rows immediately before re-populating
    gate.clear()
    started.clear()
    deleted = sched.clear_and_refresh("release_caps")
    assert deleted == 1
    assert sc.cache_row_count(db, "release_caps") == 0
    gate.set()
    deadline = time.monotonic() + 3.0
    while sched.is_refreshing("release_caps") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sc.cache_row_count(db, "release_caps") == 1


def test_coupled_pr_checks_clear_preserves_pr_cache_and_threads(isolated_config, tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    repo = _register_repo(tmp_path)
    store.record_link("github:o/r#5", {
        "worktree": str(tmp_path / "wt"),
        "branch": "feat/5",
        "repo": str(repo),
        "pr_url": "https://github.com/o/r/pull/5",
    })
    store.save_pr_cache({
        store.pr_cache_key("feat/5", str(repo)): {
            "pr": {"url": "https://github.com/o/r/pull/5", "state": "open"},
            "checked_at": sc.now_utc_iso(),
        }
    })
    tl.replace_pr_checks(db, "github:o/r#5", [
        {"name": "ci", "commit_sha": "abc", "status": "completed", "conclusion": "success", "url": ""},
    ])
    tl.replace_pr_review_threads(db, "github:o/r#5", [
        {"thread_id": "t1", "author": "alice", "body": "nit", "resolved": False},
    ])

    deleted = sc.clear_cache_table(db, "pr_checks")
    assert deleted == 1
    assert sc.cache_row_count(db, "pr_checks") == 0
    assert sc.cache_row_count(db, "pr_cache") == 1
    assert sc.cache_row_count(db, "pr_review_threads") == 1


def test_api_caches_endpoints(client, monkeypatch):
    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(sched, "soft_refresh", lambda name: True)
    monkeypatch.setattr(sched, "clear_and_refresh", lambda name: 0)

    r = client.get("/api/caches")
    assert r.status_code == 200
    caches = r.json()["caches"]
    assert {c["name"] for c in caches} == EXPECTED_CACHES

    r_ref = client.post("/api/caches/issue_cache/refresh")
    assert r_ref.status_code == 202
    assert r_ref.json() == {"name": "issue_cache", "action": "refresh", "accepted": True}

    r_clr = client.post("/api/caches/issue_cache/clear")
    assert r_clr.status_code == 202
    assert r_clr.json() == {"name": "issue_cache", "action": "clear", "deleted": 0, "accepted": True}

    assert client.post("/api/caches/nonexistent/refresh").status_code == 404
    assert client.post("/api/caches/nonexistent/clear").status_code == 404


def test_web_get_endpoints_never_call_external_clis(client, monkeypatch, tmp_path):
    """All decoupled Web GET endpoints read strictly from SQLite with zero CLI subprocesses."""
    import subprocess
    from workagent import errors, refs, trackers

    db = sq.db_path()
    sq.init_db(db)
    repo = _register_repo(tmp_path)
    wt = tmp_path / "wt"
    wt.mkdir()
    store.record_link("github:o/r#9", {
        "worktree": str(wt),
        "branch": "feat/9",
        "repo": str(repo),
        "pr_url": "https://github.com/o/r/pull/9",
    })

    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(sched, "soft_refresh", lambda name: True)
    monkeypatch.setattr(sched, "enqueue_key_refresh", lambda name, key, fn: True)

    calls = []
    real_run_cmd = errors.run_cmd

    def forbid_external(*a, **k):
        argv = a[0] if (a and isinstance(a[0], (list, tuple))) else a
        cmd = str(argv[0]) if argv else ""
        is_net_git = cmd == "git" and any(x in argv for x in ("fetch", "ls-remote", "pull", "push"))
        if cmd in ("gh", "glab", "jira", "agy-guard", "omp") or is_net_git:
            calls.append(argv)
            raise AssertionError(f"Unexpected external CLI call on Web GET: {argv}")
        return real_run_cmd(*a, **k)

    monkeypatch.setattr(errors, "run_cmd", forbid_external)
    monkeypatch.setattr(refs, "run_cmd", forbid_external)
    monkeypatch.setattr(trackers, "run_cmd", forbid_external)

    for url in (
        "/api/status",
        "/api/issues",
        "/api/candidates",
        "/api/candidates/prs",
        "/api/candidates/issues",
        "/api/release/status?name=proj",
        "/api/worktrees/github:o%2Fr%239/timeline",
        "/api/harnesses/agy/options",
        "/api/caches",
    ):
        resp = client.get(url)
        assert resp.status_code == 200, f"{url} -> {resp.status_code}: {resp.text}"
    assert calls == []


def test_invalidate_repo_pr_ci_cache_and_repo_removal_prunes_release_diff(isolated_config, tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    repo = _register_repo(tmp_path)
    store.record_link("github:o/r#10", {
        "worktree": str(tmp_path / "wt10"),
        "branch": "feat/10",
        "repo": str(repo),
    })
    store.save_pr_cache({
        store.pr_cache_key(str(repo), "feat/10"): {
            "pr": {"url": "https://github.com/o/r/pull/10", "state": "open"},
            "checked_at": sc.now_utc_iso(),
            "ci": "failing",
            "ci_checked_at": sc.now_utc_iso(),
        }
    })
    assert store.lookup_pr_cache("feat/10", str(repo))["ci_checked_at"]

    updated = sc.invalidate_repo_pr_ci_cache("proj", str(repo))
    assert updated >= 1
    entry = store.lookup_pr_cache("feat/10", str(repo))
    assert entry["ci"] == "failing"  # value preserved
    assert not entry["ci_checked_at"]  # freshness cleared

    # release_diff_cache pruned on repo removal
    sq.set_release_diff_cache(db, "proj", 3, default_branch="main", release_branch="master", has_remote_diff=True, behind=1)
    assert sc.cache_row_count(db, "release_diff_cache") == 1
    sq.remove_repo_row(db, "proj")
    assert sc.cache_row_count(db, "release_diff_cache") == 0
