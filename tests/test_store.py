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


def test_record_link_parallel_does_not_delete_sibling_worktrees_or_runs(sqlite_store, tmp_path):
    """Concurrent record_link() calls must never wipe sibling worktrees or cascade-delete runs (#379)."""
    import threading
    from workagent import store_sqlite as sq

    db = sq.db_path()
    # Pre-seed a live worktree with a run, a deactivated worktree, and a soft-deleted worktree.
    store.record_link("seed:live", _wt(tmp_path, "seed-live", "feat/seed-live"))
    seed_run_id = sq.insert_run(db, "start", [], 0, worktree_ref="seed:live",
                                file_path="/f/seed-live.jsonl")
    store.record_link("seed:inactive", _wt(tmp_path, "seed-inactive", "feat/seed-inactive"))
    store.set_worktree_active("seed:inactive", False)
    store.record_link("seed:deleted", _wt(tmp_path, "seed-deleted", "feat/seed-deleted"))
    store.soft_delete_worktree("seed:deleted")

    n_workers = 12
    barrier = threading.Barrier(n_workers)
    errors: list[BaseException] = []
    run_ids: list[int] = []
    run_lock = threading.Lock()

    def worker(idx: int) -> None:
        key = f"github:o/r#{100 + idx}"
        branch = f"feat/worker-{idx}"
        wt_path = str(tmp_path / f"wt-{idx}")
        repo = str(tmp_path / "repo")
        try:
            barrier.wait()
            store.record_link(key, {"worktree": wt_path, "branch": branch, "repo": repo})
            rid = sq.insert_run(db, "start", [], 0, worktree_ref=key,
                                file_path=f"/f/worker-{idx}.jsonl")
            with run_lock:
                run_ids.append(rid)
            store.record_link(key, {"pr_url": f"https://github.com/o/r/pull/{100 + idx}"})
        except BaseException as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"concurrent record_link raised: {errors!r}"
    assert len(run_ids) == n_workers

    links = store.load_links(include_inactive=True, include_deleted=True)
    assert {"seed:live", "seed:inactive", "seed:deleted"}.issubset(links.keys())
    for i in range(n_workers):
        key = f"github:o/r#{100 + i}"
        assert key in links
        assert links[key]["branch"] == f"feat/worker-{i}"
        assert links[key]["worktree"] == str(tmp_path / f"wt-{i}")
        assert links[key]["pr_url"] == f"https://github.com/o/r/pull/{100 + i}"

    with sq.connect(db) as conn:
        wt_count = conn.execute("SELECT COUNT(*) FROM worktrees").fetchone()[0]
        live_run_ids = {r[0] for r in conn.execute("SELECT id FROM runs").fetchall()}
    assert wt_count == n_workers + 3
    assert {seed_run_id, *run_ids}.issubset(live_run_ids)


def test_record_link_sqlite_preserves_inactive_revives_soft_deleted_and_keeps_added_at(
    sqlite_store, tmp_path, monkeypatch
):
    from workagent import store_sqlite as sq

    db = sq.db_path()
    stamps = iter([
        "2026-10-01T09:00:00+00:00",
        "2026-10-01T10:00:00+00:00",
        "2026-10-01T11:00:00+00:00",
        "2026-10-01T12:00:00+00:00",
    ])
    monkeypatch.setattr(store, "_now_iso", lambda: next(stamps))

    store.record_link("sib:1", _wt(tmp_path, "sib", "feat/sib"))
    sib_run = sq.insert_run(db, "start", [], 0, worktree_ref="sib:1", file_path="/f/sib.jsonl")

    store.record_link("target:1", _wt(tmp_path, "t1", "feat/t1"))
    store.set_worktree_active("target:1", False)
    store.record_link("target:1", {"pr_url": "https://example.com/pr/1"})
    links = store.load_links(include_inactive=True, include_deleted=True)
    assert links["target:1"]["active"] == 0
    assert links["target:1"]["pr_url"] == "https://example.com/pr/1"
    assert links["target:1"]["added_at"] == "2026-10-01T10:00:00+00:00"

    store.soft_delete_worktree("target:1")
    store.record_link("target:1", {"pr_title": "Revived"})
    links = store.load_links(include_inactive=True, include_deleted=True)
    assert links["target:1"]["deleted_at"] == ""
    assert links["target:1"]["pr_title"] == "Revived"
    assert links["target:1"]["added_at"] == "2026-10-01T10:00:00+00:00"
    assert "sib:1" in links
    with sq.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM runs WHERE id = ?", (sib_run,)).fetchone()[0] == 1


def test_clear_reviewed_single_row_preserves_soft_deleted_and_concurrent_siblings(sqlite_store, tmp_path):
    import threading
    from workagent import cli_review, store_sqlite as sq

    db = sq.db_path()
    store.record_link("rev:target", {**_wt(tmp_path, "rev-t", "feat/rev-t"),
                                     "reviewed": True, "reviewed_at": "abc123"})
    store.set_worktree_active("rev:target", False)
    store.record_link("rev:deleted", _wt(tmp_path, "rev-d", "feat/rev-d"))
    store.soft_delete_worktree("rev:deleted")
    store.record_link("rev:sib", _wt(tmp_path, "rev-s", "feat/rev-s"))
    sib_run = sq.insert_run(db, "start", [], 0, worktree_ref="rev:sib", file_path="/f/rev-s.jsonl")

    barrier = threading.Barrier(7)
    errors: list[BaseException] = []

    def clear_worker() -> None:
        try:
            barrier.wait()
            cli_review._clear_reviewed("rev:target")
        except BaseException as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    def add_worker(idx: int) -> None:
        try:
            barrier.wait()
            store.record_link(f"rev:new-{idx}", _wt(tmp_path, f"rev-n-{idx}", f"feat/rev-n-{idx}"))
        except BaseException as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    threads = [threading.Thread(target=clear_worker)] + [
        threading.Thread(target=add_worker, args=(i,)) for i in range(6)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"concurrent clear_reviewed raised: {errors!r}"
    links = store.load_links(include_inactive=True, include_deleted=True)
    target = links["rev:target"]
    assert "reviewed" not in target and "reviewed_at" not in target
    assert target["active"] == 0
    assert "rev:deleted" in links and links["rev:deleted"]["deleted_at"]
    assert "rev:sib" in links
    for i in range(6):
        assert f"rev:new-{i}" in links
    with sq.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM runs WHERE id = ?", (sib_run,)).fetchone()[0] == 1


def test_json_fallback_record_link_revives_soft_deleted_backfills_added_at_and_drops_fields(
    isolated_config, tmp_path, monkeypatch
):
    stamps = iter([
        "2026-10-01T08:00:00+00:00",
        "2026-10-01T09:00:00+00:00",
        "2026-10-01T10:00:00+00:00",
    ])
    monkeypatch.setattr(store, "_now_iso", lambda: next(stamps))

    store.record_link("json:sib", {**_wt(tmp_path, "jsib", "feat/jsib"), "reviewed": True})
    store.record_link("json:t", {**_wt(tmp_path, "jt", "feat/jt"), "added_at": "",
                                 "reviewed": True, "reviewed_at": "deadbeef"})
    links = store.load_links(include_inactive=True, include_deleted=True)
    assert links["json:t"]["added_at"] == "2026-10-01T09:00:00+00:00"

    store.soft_delete_worktree("json:t")
    store.record_link("json:t", {"pr_title": "Revived JSON"})
    links = store.load_links(include_inactive=True, include_deleted=True)
    assert links["json:t"]["deleted_at"] == ""
    assert links["json:t"]["pr_title"] == "Revived JSON"
    assert links["json:t"]["added_at"] == "2026-10-01T09:00:00+00:00"

    assert store.drop_link_fields("json:t", ("reviewed", "reviewed_at")) is True
    assert store.drop_link_fields("json:t", ("reviewed", "reviewed_at")) is False
    links = store.load_links(include_inactive=True, include_deleted=True)
    assert "reviewed" not in links["json:t"] and "reviewed_at" not in links["json:t"]
    assert links["json:sib"]["reviewed"] is True


def test_row_to_entry_handles_corrupt_and_non_dict_payload(sqlite_store, tmp_path):
    from workagent import store_sqlite as sq

    db = sq.db_path()
    store.record_link("bad:json", _wt(tmp_path, "bj", "feat/bj"))
    store.record_link("bad:list", _wt(tmp_path, "bl", "feat/bl"))
    with sq.connect(db) as conn:
        conn.execute("UPDATE worktrees SET payload = ? WHERE ref_key = ?", ("{not json", "bad:json"))
        conn.execute("UPDATE worktrees SET payload = ? WHERE ref_key = ?", ('["a", "b"]', "bad:list"))

    links = store.load_links(include_inactive=True, include_deleted=True)
    assert links["bad:json"]["branch"] == "feat/bj"
    assert links["bad:list"]["branch"] == "feat/bl"

    store.record_link("bad:json", {"pr_title": "Recovered"})
    store.record_link("bad:list", {"pr_title": "Recovered List"})
    links = store.load_links(include_inactive=True, include_deleted=True)
    assert links["bad:json"]["pr_title"] == "Recovered"
    assert links["bad:list"]["pr_title"] == "Recovered List"
