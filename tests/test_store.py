"""Store round-trips under an isolated config dir."""

import pytest
import os
import subprocess
from datetime import datetime
from unittest import mock

from workagent import store


def test_config_defaults(isolated_config):
    cfg = store.load_config()
    assert cfg["default_harness"] == "agy"
    assert cfg["repos"] == {} and cfg["trackers"] == {}


def test_default_harness_is_agy(isolated_config):
    from workagent import store
    assert store.DEFAULT_HARNESS == "agy"
    assert set(store.SUPPORTED_HARNESSES) == {"agy", "gmd", "omp"}
    assert store.default_harness() == "agy"
    cfg = store.load_config()
    assert cfg["default_harness"] == "agy"



def test_record_and_lookup_link(isolated_config):
    store.record_link("github:o/r#22", {"branch": "feat/22-x", "worktree": "/tmp/wt"})
    entry = store.lookup_link("github:o/r#22")
    assert entry["branch"] == "feat/22-x"
    # Merge, don't clobber.
    store.record_link("github:o/r#22", {"pr_url": "https://example.com/pr/1"})
    entry = store.lookup_link("github:o/r#22")
    assert entry["worktree"] == "/tmp/wt" and "pr" in entry["pr_url"]


def test_missing_link_is_none(isolated_config):
    assert store.lookup_link("github:nope#1") is None


def test_pr_cache_roundtrip(isolated_config):
    pr = {"number": 123, "state": "open", "title": "T", "author": "a",
          "created_at": "2026-09-15", "url": "https://x/pr/123"}
    store.cache_pr_status("feat/x", pr)
    cached = store.get_cached_pr_status("feat/x")
    assert cached == pr
    raw = store.load_pr_cache()
    assert raw["feat/x"]["pr"] == pr and "checked_at" in raw["feat/x"]


def test_pr_cache_none_roundtrip(isolated_config):
    store.cache_pr_status("feat/y", None)
    assert store.get_cached_pr_status("feat/y") is None


def test_pr_cache_missing_branch(isolated_config):
    assert store.get_cached_pr_status("feat/nope") is None


def test_pr_cache_rewrite_preserves_ci(isolated_config):
    """A PR re-query must not wipe still-fresh CI fields (P3 finding)."""
    pr = {"number": 1, "state": "open", "title": "T",
          "url": "https://github.com/o/r/pull/1"}
    store.cache_pr_status("feat/x", pr)
    store.cache_ci_status("feat/x", "success", sha="abc",
                              ci_url="https://git.example.com/g/p/-/jobs/194493")
    store.cache_pr_status("feat/x", pr)
    raw = store.load_pr_cache()["feat/x"]
    assert raw["ci"] == "success" and raw["ci_sha"] == "abc"
    assert raw["ci_url"] == "https://git.example.com/g/p/-/jobs/194493"
    assert raw["pr"] == pr


def test_load_links_backfills_ref_key(isolated_config):
    store.save_links({"jira:IPG-1": {"branch": "feat/x", "worktree": "/tmp/wt"}})
    links = store.load_links()
    assert links["jira:IPG-1"]["ref_key"] == "jira:IPG-1"


def test_load_links_issue_fallback_strips_repo_suffix(tmp_path, monkeypatch):
    """Link rows have no `issue` column; the ref_key fallback must not leak
    the `@repo` suffix (release discovery got `IPG-934@projectx`, which
    parse_ref rejected — only IPG-934 transitioned to released)."""
    import sqlite3
    from workagent import store_sqlite as sq
    db = tmp_path / "s.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('myrepo', 'myrepo', 'myrepo')")
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('jira:IPG-934@projectx', '/tmp/wt', 'feat/IPG-934--x',"
            " 'myrepo', '2026-01-01', '{}')")
    with sq.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(worktrees)")}
        assert "issue" not in cols  # fallback path is live, not vestigial
    from workagent import store as _store
    links = _store.load_links(include_deleted=True)
    assert links["jira:IPG-934@projectx"]["issue"] == "IPG-934"


def test_harness_run_roundtrip(isolated_config):
    store.record_harness_run("jira:IPG-1", "omp", "/tmp/wt-a")
    rec = store.active_harness("jira:IPG-1")
    assert rec is not None and rec["harness"] == "omp" and rec["pid"] == os.getpid()
    store.clear_harness_run("jira:IPG-1")
    assert store.active_harness("jira:IPG-1") is None


def test_harness_run_dead_pid_swept(isolated_config):
    store.save_harnesses_raw({"jira:OLD": {"harness": "omp", "pid": _dead_pid(), "started_at": 0.0}})
    assert store.active_harness("jira:OLD") is None
    assert store.load_harnesses() == {}


def test_harness_run_live_foreign_pid(isolated_config):
    # A pid we cannot signal counts as alive (PermissionError branch).
    with mock.patch.object(store.os, "kill", side_effect=PermissionError):
        store.record_harness_run("jira:P", "omp", "")
        assert store.active_harness("jira:P") is not None


def _dead_pid() -> int:
    p = subprocess.Popen(["sleep", "0"])
    p.wait()
    return p.pid


def test_record_link_added_at(isolated_config, monkeypatch):
    stamps = iter(["2026-09-21T10:00:00+00:00", "2026-09-21T11:00:00+00:00"])
    monkeypatch.setattr(store, "_now_iso", lambda: next(stamps))
    store.record_link("github:o/r#22", {"branch": "feat/22-x"})
    entry = store.lookup_link("github:o/r#22")
    assert entry["added_at"] == "2026-09-21T10:00:00+00:00"
    # Update merges but must not bump added_at.
    store.record_link("github:o/r#22", {"pr_url": "https://example.com/pr/1"})
    entry = store.lookup_link("github:o/r#22")
    assert entry["added_at"] == "2026-09-21T10:00:00+00:00"
    assert entry["pr_url"].endswith("/pr/1")
    assert entry["branch"] == "feat/22-x"


def test_record_link_added_at_backfills_missing(isolated_config):
    """Pre-existing entries without added_at get stamped on the next write."""
    store.save_links({"jira:IPG-1": {"branch": "feat/x"}})
    store.record_link("jira:IPG-1", {"worktree": "/tmp/wt"})
    entry = store.lookup_link("jira:IPG-1")
    assert datetime.fromisoformat(entry["added_at"])
    assert entry["branch"] == "feat/x" and entry["worktree"] == "/tmp/wt"


def test_harness_claim_blocks_live_same_key(isolated_config):
    assert store.record_harness_run("jira:A", "omp", "/tmp/wt-a") is None
    blocker = store.record_harness_run("jira:A", "omp", "/tmp/wt-a")
    assert blocker is not None and blocker["pid"] == os.getpid()
    store.clear_harness_run("jira:A")


def test_harness_claim_blocks_live_same_worktree_other_key(isolated_config):
    assert store.record_harness_run("jira:A", "omp", "/tmp/wt-a") is None
    blocker = store.record_harness_run("pr:https://x/1", "omp", "/tmp/wt-a")
    assert blocker is not None and blocker["pid"] == os.getpid()
    store.clear_harness_run("jira:A")


def test_harness_claim_reclaims_dead_pid(isolated_config):
    store.save_harnesses_raw({"jira:OLD": {"harness": "omp", "pid": _dead_pid(),
                                           "started_at": 0.0, "worktree": "/tmp/wt-a"}})
    assert store.record_harness_run("jira:OLD", "omp", "/tmp/wt-a") is None
    store.clear_harness_run("jira:OLD")


def test_harness_terminal_origin_blocks_headless(isolated_config):
    assert store.record_harness_run("jira:T", "omp", "/tmp/wt-t",
                                    origin="terminal") is None
    rec = store.active_harness("jira:T")
    assert rec["origin"] == "terminal"
    blocker = store.record_harness_run("jira:T2", "omp", "/tmp/wt-t")
    assert blocker is not None and blocker["origin"] == "terminal"
    store.clear_harness_run("jira:T")


def test_stop_terminal_run_kills_and_clears(isolated_config):
    import signal
    p = subprocess.Popen(["sleep", "30"])
    try:
        store.record_harness_run("jira:S", "omp", "/tmp/wt-s",
                                 origin="terminal", pid=p.pid)
        assert store.stop_terminal_run("jira:S") is True
        assert store.active_harness("jira:S") is None
        assert p.poll() is not None
    finally:
        try:
            p.kill()
        except OSError:
            pass


def test_conftest_isolates_config_and_antigravity_home_by_default(tmp_path):
    """Even without isolated_config, autouse isolation prevents touching prod DB/home."""
    from pathlib import Path
    from workagent import agy_harness, store_sqlite as sq

    cfg = store.config_dir().resolve()
    real_cfg = (Path.home() / ".config" / "workagent").resolve()
    assert cfg != real_cfg
    assert cfg.is_relative_to(tmp_path.resolve())
    assert sq.db_path().resolve().is_relative_to(tmp_path.resolve())
    agy_home = agy_harness.antigravity_home().resolve()
    assert agy_home != (Path.home() / ".gemini" / "antigravity-cli").resolve()
    assert agy_home.is_relative_to(tmp_path.resolve())


@pytest.fixture
def sqlite_store(isolated_config):
    from workagent import store_sqlite
    store_sqlite.init_db(store.config_dir() / "state.db")
    return isolated_config


def _wt(tmp_path, name="wt", branch="b"):
    return {"branch": branch, "worktree": str(tmp_path / name), "repo": str(tmp_path / "repo")}


def test_record_link_evicts_soft_deleted_path_collision(sqlite_store, tmp_path):
    """Soft-deleted row on the same path is evicted (issue #119)."""
    store.record_link("feat/old", _wt(tmp_path, branch="feat/old"))
    store.soft_delete_worktree("feat/old")
    store.record_link("feat/new", _wt(tmp_path, branch="feat/new"))
    links = store.load_links(include_deleted=True)
    assert "feat/new" in links
    assert "feat/old" not in links


def test_record_link_evicts_soft_deleted_same_repo_branch(sqlite_store, tmp_path):
    store.record_link("jira:A-1", _wt(tmp_path, "w1"))
    store.soft_delete_worktree("jira:A-1")
    store.record_link("pr:u", _wt(tmp_path, "w2"))
    links = store.load_links(include_deleted=True)
    assert "pr:u" in links and "jira:A-1" not in links


def test_record_link_live_path_collision_raises_and_keeps_row(sqlite_store, tmp_path):
    from workagent.errors import HarnessError
    store.record_link("live", _wt(tmp_path, branch="b1"))
    with pytest.raises(HarnessError):
        store.record_link("other", _wt(tmp_path, branch="b2"))
    links = store.load_links(include_deleted=True)
    assert "live" in links and "other" not in links


def test_record_link_live_same_repo_branch_raises(sqlite_store, tmp_path):
    from workagent.errors import HarnessError
    store.record_link("jira:X", _wt(tmp_path, "w1"))
    with pytest.raises(HarnessError):
        store.record_link("pr:u", _wt(tmp_path, "w2"))
    assert "jira:X" in store.load_links(include_deleted=True)


def test_record_link_eviction_purges_dependents(sqlite_store, tmp_path):
    from workagent import store_sqlite as sq
    store.record_link("old", _wt(tmp_path, branch="b1"))
    db = sq.db_path()
    store.soft_delete_worktree("old")
    store.record_link("new", _wt(tmp_path, branch="b2"))
    with sq.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM worktrees WHERE ref_key='old'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM runs WHERE worktree_ref='old'").fetchone()[0] == 0


def test_record_link_invalid_empty_entry_is_noop_safe(isolated_config):
    store.record_link("bare", {"branch": ""})
    assert "bare" in store.load_links(include_deleted=True)


def test_issue283_cancelled_checks_are_not_failing():
    from workagent import store_timeline

    checks = [
        {"name": "test", "status": "canceled", "conclusion": "cancelled"},
        {"name": "lint", "status": "completed", "conclusion": "canceled"},
        {"name": "unit", "status": "completed", "conclusion": "failure"},
    ]
    assert store_timeline.failing_check_names(checks) == ["unit"]
    assert not store_timeline.is_failing_check(checks[0])
