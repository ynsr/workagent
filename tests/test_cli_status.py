"""CLI status-table tests (split from test_cli.py)."""

from __future__ import annotations

import json
import subprocess
import csv
from pathlib import Path
from datetime import datetime, timedelta, timezone
import pytest

from workagent import cli, store

from tests.cli_helpers import runner, _invoke, _link_session

def test_status_empty(isolated_config):
    r = _invoke("status", "--json")
    assert r.exit_code == 0
    assert json.loads(r.stdout) == {}


def test_status_table_shows_behind_ahead(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.repos, "ahead_behind",
                        lambda wt, db, branch="": {"behind": 5, "ahead": 8})
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: None)
    r = _invoke("status", "--json")
    data = json.loads(r.stdout)
    assert data["jira:IPG-929"]["commits"] == "5|8"
    assert data["jira:IPG-929"]["pr"] == "-"


def test_status_pr_from_cache(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    store.cache_pr_status("feat/IPG-929--x", {"number": 123, "state": "merged",
                                              "title": "T", "author": "a",
                                              "created_at": "2026-09-15",
                                              "url": "https://x/mr/123",
                                              "target_branch": "main"},
                          repo=str(repo_dir))
    monkeypatch.setattr(cli.repos, "ahead_behind", lambda wt, db, branch="": None)
    r = _invoke("status", "--json")
    data = json.loads(r.stdout)
    assert data["jira:IPG-929"]["pr"] == "PR #123 (merged)"


def test_status_pr_live_query_then_cache(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.repos, "ahead_behind", lambda wt, db, branch="": None)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: "glab")
    calls = []
    def fake_list(tool, branch, cwd=None, timeout=None):
        calls.append((tool, branch))
        return [{"number": 77, "state": "open", "title": "T", "author": "a",
                 "created_at": "2026-09-15", "url": "https://x/mr/77",
                 "target_branch": "main"}]
    monkeypatch.setattr(cli.refs, "fetch_pr_list_for_branch", fake_list)
    r = _invoke("status", "--json")
    assert json.loads(r.stdout)["jira:IPG-929"]["pr"] == "PR #77 (open)"
    assert calls == [("glab", "feat/IPG-929--x")]
    assert store.get_cached_pr_status("feat/IPG-929--x", str(repo_dir))["number"] == 77

def test_status_query_uses_short_timeout(isolated_config, tmp_path, monkeypatch):
    """Status-path gh waits bounded time (Dashboard stall: 60s x rows)."""
    from workagent import cli as _cli
    from workagent import refs as _refs
    seen = {}
    def fake_list(tool, branch, cwd=None, timeout=None):
        seen["timeout"] = timeout
        raise _refs.HarnessError("boom")
    monkeypatch.setattr(_cli, "_repo_tool", lambda repo: "gh")
    monkeypatch.setattr(_cli.refs, "fetch_pr_list_for_branch", fake_list)
    try:
        _cli._query_pr(str(tmp_path), "feat/x")
    except Exception:
        pass
    assert seen.get("timeout") is not None and seen["timeout"] <= 15


def test_status_deleted_row_with_missing_repo_keeps_query_alive(
    isolated_config, tmp_path, monkeypatch):
    """Deleted rows pointing at a stale registry repo (FK conflict) must not
    kill the whole status query — tool refresh degrades to a warning."""
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    # Simulate a stale registry row whose tool refresh raises (e.g. pytest
    # tmp repo leaked into the DB with an FK conflict on UPDATE).
    from workagent import errors as _err
    def boom(*a, **k):
        raise _err.HarnessError("FOREIGN KEY constraint failed")
    monkeypatch.setattr("workagent.store_sqlite.register_repo_row_unlinked", boom)
    monkeypatch.setattr("workagent.store_sqlite.register_repo_row", boom)
    data = json.loads(_invoke("status", "--json").stdout)
    assert "jira:IPG-929" in data


def test_status_cache_reused_until_tip_or_ttl(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: None)
    tips = {"HEAD": "a1", "origin/main": "b1"}
    monkeypatch.setattr(cli, "_git_tip", lambda wt, ref: tips.get(ref))
    store.cache_pr_status("feat/IPG-929--x", {"number": 9, "state": "open",
                                              "title": "T", "author": "a",
                                              "created_at": "2026-09-15",
                                              "url": "https://x/mr/9",
                                              "target_branch": "main"},
                          tool="glab", base_branch="main", repo=str(repo_dir),
                          branch_tip="a1", base_tip="b1", behind=5, ahead=1)
    ab_calls = []
    monkeypatch.setattr(cli.repos, "ahead_behind",
                        lambda wt, db, branch="": ab_calls.append(db)
                        or {"behind": 9, "ahead": 9})
    data = json.loads(_invoke("status", "--json").stdout)
    assert data["jira:IPG-929"]["commits"] == "5|1"  # served from cache
    assert ab_calls == []
    # base branch gained commits → cache invalid → recompute counts
    tips["origin/main"] = "b2"
    data = json.loads(_invoke("status", "--json").stdout)
    assert data["jira:IPG-929"]["commits"] == "9|9"
    assert ab_calls == ["main"]
    # PR stays cached even on invalidation (lookup unavailable)
    assert data["jira:IPG-929"]["pr"] == "PR #9 (open)"


def test_status_cache_expired_by_swr(isolated_config, tmp_path, monkeypatch):
    """A cached no-PR entry older than the SWR window (1 day) is not reused."""
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: None)
    monkeypatch.setattr(cli, "_git_tip", lambda wt, ref: "a1" if ref == "HEAD" else None)
    store.cache_pr_status("feat/IPG-929--x", None, tool=None, base_branch="main",
                          branch_tip="a1", base_tip=None, behind=5, ahead=1,
                          repo=str(repo_dir))
    cache = store.load_pr_cache()
    cache[store.pr_cache_key(str(repo_dir), "feat/IPG-929--x")]["checked_at"] = (
        datetime.now(timezone.utc) - timedelta(hours=36)).isoformat()
    store.save_pr_cache(cache)
    monkeypatch.setattr(cli.repos, "ahead_behind",
                        lambda wt, db, branch="": {"behind": 7, "ahead": 0})
    data = json.loads(_invoke("status", "--json").stdout)
    assert data["jira:IPG-929"]["commits"] == "7|0"


def test_status_refresh_pr_requeries(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: "glab")
    tips = {"HEAD": "a1", "origin/main": "b1"}
    monkeypatch.setattr(cli, "_git_tip", lambda wt, ref: tips.get(ref))
    store.cache_pr_status("feat/IPG-929--x", {"number": 9, "state": "open",
                                              "title": "T", "author": "a",
                                              "created_at": "2026-09-15",
                                              "url": "https://x/mr/9",
                                              "target_branch": "main"},
                          tool="glab", base_branch="main", repo=str(repo_dir),
                          branch_tip="a1", base_tip="b1", behind=5, ahead=1)
    monkeypatch.setattr(cli.refs, "fetch_pr_list_for_branch",
                        lambda tool, branch, cwd=None, timeout=None: [
                            {"number": 44, "state": "merged", "title": "N",
                             "author": "a", "created_at": "2026-09-16",
                             "url": "https://x/mr/44", "target_branch": "main"}])
    data = json.loads(_invoke("status", "--json").stdout)
    assert data["jira:IPG-929"]["pr"] == "PR #9 (open)"  # valid cache, no re-query
    data = json.loads(_invoke("status", "--refresh-pr", "--json").stdout)
    assert data["jira:IPG-929"]["pr"] == "PR #44 (merged)"  # forced re-query
    assert store.get_cached_pr_status("feat/IPG-929--x", str(repo_dir))["number"] == 44
    assert store.get_cached_pr_tool("feat/IPG-929--x", str(repo_dir)) == "glab"


def test_status_missing_worktree_gone(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    _link_session(repo_dir, tmp_path / "missing", monkeypatch)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: None)
    r = _invoke("status", "--json")
    assert json.loads(r.stdout)["jira:IPG-929"]["commits"] == "gone"


def test_status_cells_recorded_pr_wins(isolated_config, tmp_path):
    # Cached negative (no PR found) must not hide the recorded pr_url.
    store.cache_pr_status("feat/x", None, tool=None, base_branch="main",
                          branch_tip="t", base_tip="b", behind=0, ahead=0,
                          repo=str(tmp_path / "repo"))
    entry = {"worktree": str(tmp_path / "gone"), "branch": "feat/x",
             "repo": str(tmp_path / "repo"),
             "pr_url": "https://git.jibit.cloud/g/p/-/merge_requests/1706"}
    cells = cli._status_cells("k", entry)
    assert cells["pr"] == "MR #1706"
    assert cells["pr_data"]["url"].endswith("/merge_requests/1706")


def test_status_cells_cached_pr_beats_recorded(isolated_config, tmp_path):
    store.cache_pr_status("feat/x", {"number": 5, "state": "open",
                                     "url": "https://x/mr/5"},
                          base_branch="main", repo=str(tmp_path / "repo"))
    entry = {"worktree": str(tmp_path / "gone"), "branch": "feat/x",
             "repo": str(tmp_path / "repo"),
             "pr_url": "https://git.jibit.cloud/g/p/-/merge_requests/1706"}
    cells = cli._status_cells("k", entry)
    assert cells["pr"] == "PR #5 (open)"
    assert cells["pr_data"]["number"] == 5


def test_recorded_pr_parses_github_and_gitlab():
    gh = "https://github.com/o/r/pull/1706"
    gl = "https://git.jibit.cloud/g/p/-/merge_requests/1706"
    assert cli._recorded_pr(gh) == {"number": 1706, "state": "", "url": gh}
    assert cli._recorded_pr(gl) == {"number": 1706, "state": "", "url": gl}
    assert cli._fmt_pr(cli._recorded_pr(gh)) == "PR #1706"
    assert cli._fmt_pr(cli._recorded_pr(gl)) == "MR #1706"
    assert cli._recorded_pr("https://example.com/bogus") is None


def test_negative_cache_swr_window():
    """Cached rows stay servable within max(fresh TTL * 10, 1 day)."""
    old = (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
    cached = {"checked_at": old, "pr": None, "branch_tip": "t", "base_tip": "b"}
    assert cli._cache_usable(cached) is True        # negative: within 1d SWR
    day_old = {**cached, "checked_at": (datetime.now(timezone.utc) - timedelta(hours=36)).isoformat()}
    assert cli._cache_usable(day_old) is False      # negative: past 1d SWR
    cached_pos = {**cached, "pr": {"number": 1, "state": "OPEN"}}
    assert cli._cache_usable(cached_pos) is True    # positive: within 30d SWR
    stale_pos = {**cached_pos, "checked_at": (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()}
    assert cli._cache_usable(stale_pos) is False    # positive: past 30d SWR


def test_status_cells_partial_entry():
    cells = cli._status_cells("k", {"worktree": "", "branch": "", "repo": ""})
    assert cells["pr"] == "-" and cells["commits"] == "-"


def test_status_cells_ci_cache_reuse(isolated_config, tmp_path, monkeypatch):
    wt_dir = tmp_path / "wt"; wt_dir.mkdir()
    entry = {"worktree": str(wt_dir), "branch": "feat/x", "repo": "/repo"}
    store.cache_pr_status("feat/x", {"number": 9, "state": "open",
                                     "url": "https://x/mr/9"},
                          tool="glab", base_branch="main", repo="/repo",
                          branch_tip="a1", base_tip="b1", behind=0, ahead=0)
    tips = {"HEAD": "a1", "origin/main": "b1"}
    monkeypatch.setattr(cli, "_git_tip", lambda wt, ref: tips.get(ref))
    monkeypatch.setattr(cli.repos, "ahead_behind", lambda wt, db, branch="": None)
    fetches = []
    monkeypatch.setattr(cli.refs, "fetch_ci",
                        lambda tool, url, cwd=None: (fetches.append(url)
                        or ("success", "https://ci.example.com/jobs/7")))
    monkeypatch.setattr(cli.refs, "fetch_pr_comment_stats",
                        lambda tool, url, cwd=None: {"reviews": 0, "unresolved": 0, "resolved": 0})
    c1 = cli._status_cells("k", entry)
    assert c1["ci"] == "success"
    assert c1["ci_url"] == "https://ci.example.com/jobs/7"
    assert fetches == ["https://x/mr/9"]
    # same tip, fresh checked_at -> served from cache, no second fetch
    c2 = cli._status_cells("k", entry)
    assert c2["ci"] == "success"
    assert len(fetches) == 1
    cached = store.load_pr_cache()[store.pr_cache_key("/repo", "feat/x")]
    assert cached["ci"] == "success" and cached["ci_sha"] == "a1"
    assert "ci_checked_at" in cached
    # branch tip moved -> refetch
    tips["HEAD"] = "a2"
    c3 = cli._status_cells("k", entry)
    assert c3["ci"] == "success"
    assert len(fetches) == 2
    assert store.load_pr_cache()[store.pr_cache_key("/repo", "feat/x")]["ci_sha"] == "a2"
    # --refresh-pr forces a refetch even on an unchanged tip
    tips["HEAD"] = "a1"
    cli._status_cells("k", entry, refresh_pr=True)
    assert len(fetches) == 3


def test_status_cells_ci_reuse_within_swr(isolated_config, tmp_path,
                                          monkeypatch):
    """CI cached within the SWR window (1 day) is reused; past it, refetched."""
    wt_dir = tmp_path / "wt"; wt_dir.mkdir()
    entry = {"worktree": str(wt_dir), "branch": "feat/x", "repo": "/repo"}
    store.cache_pr_status("feat/x", {"number": 9, "state": "open",
                                     "url": "https://x/mr/9"},
                          tool="glab", base_branch="main", repo="/repo",
                          branch_tip="a1", base_tip="b1", behind=0, ahead=0)
    store.cache_ci_status("feat/x", "success", "a1", repo="/repo")
    monkeypatch.setattr(cli, "_git_tip",
                        lambda wt, ref: "a1" if ref == "HEAD" else None)
    fetches = []
    monkeypatch.setattr(cli.refs, "fetch_ci",
                        lambda tool, url, cwd=None: (fetches.append(url)
                        or ("failure", "https://ci.example.com/jobs/8")))
    monkeypatch.setattr(cli.refs, "fetch_pr_comment_stats",
                        lambda tool, url, cwd=None: {"reviews": 0, "unresolved": 0, "resolved": 0})
    cache = store.load_pr_cache()
    cache[store.pr_cache_key("/repo", "feat/x")]["ci_checked_at"] = (
        datetime.now(timezone.utc) - timedelta(hours=20)).isoformat()
    store.save_pr_cache(cache)
    assert cli._status_cells("k", entry)["ci"] == "success"  # 20h < 1d SWR: reused
    assert len(fetches) == 0
    cache = store.load_pr_cache()
    cache[store.pr_cache_key("/repo", "feat/x")]["ci_checked_at"] = (
        datetime.now(timezone.utc) - timedelta(hours=36)).isoformat()
    store.save_pr_cache(cache)
    assert cli._status_cells("k", entry)["ci"] == "failure"  # 36h > 1d SWR: refetched
    assert len(fetches) == 1


def test_status_cells_ci_none_without_pr(isolated_config):
    cells = cli._status_cells("k", {"worktree": "", "branch": "feat/x",
                               "repo": "/repo"})
    assert cells["ci"] is None
    assert cells["ci_url"] == ""


def test_status_ci_column_symbols_json_csv(isolated_config, tmp_path,
                                           monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.repos, "ahead_behind", lambda wt, db, branch="": None)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: "glab")
    tips = {"HEAD": "a1", "origin/main": "b1"}
    monkeypatch.setattr(cli, "_git_tip", lambda wt, ref: tips.get(ref))
    pr9 = [{"number": 9, "state": "open", "title": "T", "author": "a",
            "created_at": "2026-09-15", "url": "https://x/mr/9",
            "target_branch": "main"}]
    monkeypatch.setattr(cli.refs, "fetch_pr_list_for_branch",
                        lambda tool, branch, cwd=None, timeout=None:
                        [] if branch == "no-pr" else pr9)
    monkeypatch.setattr(cli.refs, "fetch_ci",
                        lambda tool, url, cwd=None: ("failure", "https://ci.example.com/jobs/9"))
    monkeypatch.setattr(cli.refs, "fetch_pr_comment_stats",
                        lambda tool, url, cwd=None: {"reviews": 1, "unresolved": 0, "resolved": 1})
    rows, columns = cli._session_rows(store.load_links(), False, False)
    assert columns.index("ci") == columns.index("pr") + 1
    assert rows[0]["ci"] == "failure"  # raw, machine-readable
    colored = cli._colorize_session(rows[0])
    assert "✗" in colored["ci"] and "bright_red" in colored["ci"]
    assert "failure" not in colored["ci"]
    # cache now has ci; JSON map carries it
    data = json.loads(_invoke("status", "--json").stdout)
    assert data["jira:IPG-929"]["ci"] == "failure"
    r = _invoke("status", "--csv")
    rows_csv = list(csv.reader(r.stdout.splitlines()))
    assert rows_csv[0][columns.index("ci")] == "ci"
    assert rows_csv[1][columns.index("ci")] == "failure"
    # no PR -> ci cell renders '-' in the table, empty in CSV
    links = {"other:x": {"branch": "no-pr", "repo": str(repo_dir),
                         "worktree": str(wt_dir)}}
    rows2, _ = cli._session_rows(links, False, False)
    assert cli._colorize_session(rows2[0])["ci"] == "-"
    assert rows2[0]["ci"] == ""


def test_status_reviews_column_and_force_all(isolated_config, tmp_path, monkeypatch):
    """Issue #28: reviews R|U|R column rides rows/JSON; --force-all re-includes."""
    from workagent import store as _store
    a = tmp_path / "a"; a.mkdir(); (a / ".git").mkdir()
    b = tmp_path / "b"; b.mkdir(); (b / ".git").mkdir()
    pr = "https://github.com/o/r/pull/1"
    _store.record_link("jira:A-1", {"branch": "feat/a", "worktree": str(a),
                                    "repo": str(tmp_path), "pr_url": pr})
    _store.record_link("jira:B-2", {"branch": "feat/b", "worktree": str(b),
                                    "repo": str(tmp_path), "pr_url": pr})
    monkeypatch.setattr(cli.worktrees, "is_valid_worktree", lambda p: True)
    monkeypatch.setattr(cli.store, "active_harness", lambda key: None)
    monkeypatch.setattr(cli.refs, "fetch_pr_list_for_branch",
                        lambda tool, branch, cwd=None, timeout=None: [])
    monkeypatch.setattr(cli, "_repo_default_branch", lambda repo: None)
    _store.cache_pr_status("feat/a", {"number": 1, "state": "open", "url": pr},
                           tool="gh", base_branch="main", branch_tip="a1",
                           base_tip="b1", behind=0, ahead=1, repo=str(tmp_path))
    _store.cache_review_stats("feat/a", {"reviews": 2, "unresolved": 1, "resolved": 3},
                              sha="a1", repo=str(tmp_path))
    monkeypatch.setattr(cli, "_git_tip", lambda wt, ref: "a1" if ref == "HEAD" else None)
    monkeypatch.setattr(cli.repos, "ahead_behind", lambda wt, db, branch="": None)
    monkeypatch.setattr(cli.refs, "fetch_ci", lambda tool, url, cwd=None: (None, ""))
    monkeypatch.setattr(cli.refs, "fetch_pr_comment_stats",
                        lambda tool, url, cwd=None: {"reviews": 0, "unresolved": 0, "resolved": 0})
    rows, columns = cli._session_rows(_store.load_links(), False, False)
    assert columns[-1] == "reviews"
    assert rows[0]["reviews"] == "2|1|3"
    keys = [k for k, _ in cli._reviewable_keys(_store.load_links())]
    assert "jira:B-2" in keys and "jira:A-1" not in keys  # unresolved skip
    forced = [k for k, _ in cli._reviewable_keys(_store.load_links(), force=True)]
    assert "jira:A-1" in forced  # --force-all re-includes
    data = json.loads(_invoke("status", "--json").stdout)
    assert data["jira:A-1"]["reviews"] == "2|1|3"
    assert data["jira:A-1"]["reviews_detail"] == {"reviews": 2, "unresolved": 1, "resolved": 3}


def test_status_json_detail_carries_ci(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.repos, "ahead_behind", lambda wt, db, branch="": None)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: "glab")
    monkeypatch.setattr(cli, "_git_tip", lambda wt, ref: None)
    monkeypatch.setattr(cli.refs, "fetch_pr_list_for_branch",
                        lambda tool, branch, cwd=None, timeout=None: [
                            {"number": 9, "state": "open", "title": "T",
                             "author": "a", "created_at": "2026-09-15",
                             "url": "https://x/mr/9",
                             "target_branch": "main"}])
    monkeypatch.setattr(cli.refs, "fetch_ci",
                        lambda tool, url, cwd=None: ("running", ""))
    monkeypatch.setattr(cli.refs, "fetch_pr_comment_stats",
                        lambda tool, url, cwd=None: {"reviews": 1, "unresolved": 1, "resolved": 0})
    data = json.loads(_invoke("status", "IPG-929", "--json").stdout)
    assert data["ci"] == "running"
    enriched = json.loads(_invoke("status", "--json").stdout)
    assert enriched["jira:IPG-929"]["ci"] == "running"


def test_status_ref_detail(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.repos, "ahead_behind",
                        lambda wt, db, branch="": {"behind": 1, "ahead": 2})
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: None)
    r = _invoke("status", "IPG-929", "--json")
    out = json.loads(r.stdout)
    assert out["commits"] == "1|2"
    assert out["commits_detail"]["ahead"] == 2
    assert out["worktree"] == str(wt_dir)


def test_status_detail_issue_url(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: None)
    monkeypatch.setattr(cli.refs, "jira_site", lambda: "https://jira.example.com")
    r = _invoke("status", "IPG-929", "--json")
    out = json.loads(r.stdout)
    assert out["issue_url"] == "https://jira.example.com/browse/IPG-929"
    r = _invoke("status", "IPG-929")
    assert "issue: https://jira.example.com/browse/IPG-929" in r.output


def test_link_list_worktrees_enriched(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.repos, "ahead_behind", lambda wt, db, branch="": None)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: None)
    r = _invoke("link", "list", "--json")
    data = json.loads(r.stdout)
    assert "sessions" not in data
    assert data["worktrees"]["jira:IPG-929"]["pr"] == "-"


def test_link_list_table_renders_worktree_links(isolated_config, tmp_path, monkeypatch):
    """The non-JSON path resolves the status helpers through the cli shim.

    Regression: `link list` called `_session_rows`/`_colorize_session` as
    bare names (they live in cli_status) and raised NameError.
    """
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.repos, "ahead_behind", lambda wt, db, branch="": None)
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: None)
    r = _invoke("link", "list")
    assert r.exit_code == 0, r.output
    assert "Worktree links" in r.output
    assert "jira:IPG-929" in r.output


def test_status_cells_unknown_issue_status_cached(isolated_config, tmp_path, monkeypatch):
    """A gh issue with no status label resolves to "" once, then serves the
    cached negative within the SWR window instead of re-querying gh live
    on every status poll (the StatusTable block)."""
    from workagent import cli_status, issue_status
    wt_dir = tmp_path / "wt"; wt_dir.mkdir()
    entry = {"worktree": str(wt_dir), "branch": "feat/55--x",
             "repo": "/repo",
             "issue": "https://github.com/o/r/issues/22"}
    monkeypatch.setattr(cli, "_git_tip",
                        lambda wt, ref: "a1" if ref == "HEAD" else None)
    fetches = []
    monkeypatch.setattr(issue_status, "_issue_state",
                        lambda number, tool, target: (fetches.append(target)
                        or ""))
    c1 = cli_status._status_cells("github:o/r#22", entry)
    assert c1["issue_status"] is None
    assert fetches == ["https://github.com/o/r/issues/22"]
    c2 = cli_status._status_cells("github:o/r#22", entry)
    assert c2["issue_status"] is None
    assert len(fetches) == 1

def test_status_cells_failed_issue_lookup_preserves_cache(isolated_config, tmp_path, monkeypatch):
    """A failed lookup (None) preserves a seeded good cached status and
    retries on the next run instead of caching a negative."""
    from workagent import cli_status, issue_status, store
    wt_dir = tmp_path / "wt"; wt_dir.mkdir()
    entry = {"worktree": str(wt_dir), "branch": "feat/55--y",
             "repo": "/repo",
             "issue": "https://github.com/o/r/issues/23"}
    monkeypatch.setattr(cli, "_git_tip",
                        lambda wt, ref: "a1" if ref == "HEAD" else None)
    store.cache_issue_status("feat/55--y", "in progress", repo="/repo")
    fetches = []
    def _fail(number, tool, target):
        fetches.append(target)
        return None
    monkeypatch.setattr(issue_status, "_issue_state", _fail)
    c1 = cli_status._status_cells("github:o/r#23", entry, refresh_pr=True)
    assert c1["issue_status"] == "in progress"
    c2 = cli_status._status_cells("github:o/r#23", entry, refresh_pr=True)
    assert c2["issue_status"] == "in progress"
    assert len(fetches) == 2


def test_ci_and_review_cells_emit_worktree_events(isolated_config, tmp_path, monkeypatch):
    """CI and review state transitions persist normalized rows and emit worktree_events."""
    from workagent import cli_status, refs, store, store_sqlite

    store_sqlite.init_db(isolated_config / "state.db")
    wt_dir = tmp_path / "wt"
    wt_dir.mkdir()
    key = "github:o/r#151"
    entry = {"worktree": str(wt_dir), "branch": "feat/151", "repo": "/repo"}
    store.record_link(key, entry)
    cells = {"pr_data": {"url": "https://github.com/o/r/pull/151"}, "_tip": "abc123"}

    # 1. CI fails with a check that has status=="failed" (empty conclusion)
    monkeypatch.setattr(
        refs,
        "fetch_ci_details",
        lambda tool, url, repo: (
            "failure",
            "https://ci/1",
            [{"name": "unit-tests", "status": "failed", "conclusion": "", "url": "https://ci/1"}],
        ),
    )
    ci, ci_url = cli_status._ci_cell(entry, cells, refresh_pr=True, key=key)
    assert ci == "failure" and ci_url == "https://ci/1"
    events = store.list_worktree_events(key)
    assert any(
        e["event_type"] == "ci_failed"
        and e["summary"] == "CI failed: unit-tests"
        and e["details"]["failing_checks"] == ["unit-tests"]
        for e in events
    )

    # 2. CI transitions to passed
    monkeypatch.setattr(
        refs,
        "fetch_ci_details",
        lambda tool, url, repo: (
            "success",
            "https://ci/2",
            [{"name": "unit-tests", "status": "completed", "conclusion": "success", "url": "https://ci/2"}],
        ),
    )
    cli_status._ci_cell(entry, cells, refresh_pr=True, key=key)
    events = store.list_worktree_events(key)
    assert any(e["event_type"] == "ci_passed" for e in events)

    # 3. Unresolved review comments arrive, then resolve
    monkeypatch.setattr(
        refs,
        "fetch_pr_review_details",
        lambda tool, url, repo: (
            {"reviews": 1, "unresolved": 2, "resolved": 0},
            [
                {"thread_id": "t1", "author": "alice", "body": "fix 1", "resolved": False},
                {"thread_id": "t2", "author": "bob", "body": "fix 2", "resolved": False},
            ],
        ),
    )
    cli_status._reviews_cell(entry, cells, refresh_pr=True, key=key)
    monkeypatch.setattr(
        refs,
        "fetch_pr_review_details",
        lambda tool, url, repo: (
            {"reviews": 1, "unresolved": 0, "resolved": 2},
            [
                {"thread_id": "t1", "author": "alice", "body": "fix 1", "resolved": True},
                {"thread_id": "t2", "author": "bob", "body": "fix 2", "resolved": True},
            ],
        ),
    )
    cli_status._reviews_cell(entry, cells, refresh_pr=True, key=key)
    ev_types = [e["event_type"] for e in store.list_worktree_events(key)]
    assert "review_comments_arrived" in ev_types
    assert "review_comments_resolved" in ev_types


def test_concurrent_ci_and_review_cells_emit_single_event(isolated_config, tmp_path, monkeypatch):
    """Issue #206: concurrent _ci_cell / _reviews_cell refreshes emit at most one event per transition."""
    import concurrent.futures
    import threading
    from workagent import cli_status, refs, store, store_sqlite

    store_sqlite.init_db(isolated_config / "state.db")
    wt_dir = tmp_path / "wt"
    wt_dir.mkdir()
    key = "github:o/r#206"
    entry = {"worktree": str(wt_dir), "branch": "feat/206", "repo": "/repo"}
    store.record_link(key, entry)
    cells = {"pr_data": {"url": "https://github.com/o/r/pull/206"}, "_tip": "abc206"}

    n_workers = 4
    ci_barrier = threading.Barrier(n_workers)
    rev_barrier = threading.Barrier(n_workers)

    def _fetch_ci(tool, url, repo):
        ci_barrier.wait(timeout=5)
        return (
            "running",
            "https://ci/206",
            [{"name": "unit-tests", "status": "in_progress", "conclusion": "", "url": "https://ci/206"}],
        )

    def _fetch_reviews(tool, url, repo):
        rev_barrier.wait(timeout=5)
        return (
            {"reviews": 1, "unresolved": 5, "resolved": 0},
            [{"thread_id": f"t{i}", "author": "alice", "body": f"fix {i}", "resolved": False} for i in range(5)],
        )

    monkeypatch.setattr(refs, "fetch_ci_details", _fetch_ci)
    monkeypatch.setattr(refs, "fetch_pr_review_details", _fetch_reviews)

    with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
        ci_futs = [pool.submit(cli_status._ci_cell, entry, cells, True, key) for _ in range(n_workers)]
        rev_futs = [pool.submit(cli_status._reviews_cell, entry, cells, True, key) for _ in range(n_workers)]
        for f in ci_futs + rev_futs:
            f.result(timeout=10)

    events = store.list_worktree_events(key)
    ci_events = [e for e in events if e["event_type"] == "ci_running"]
    rev_events = [e for e in events if e["event_type"] == "review_comments_arrived"]
    assert len(ci_events) == 1
    assert len(rev_events) == 1


def test_append_worktree_event_dedupes_consecutive_state_transitions(isolated_config, tmp_path):
    """Issue #206: consecutive identical state-transition events are deduplicated, non-consecutive kept."""
    from workagent import store, store_sqlite

    store_sqlite.init_db(isolated_config / "state.db")
    wt_dir = tmp_path / "wt"
    wt_dir.mkdir()
    key = "github:o/r#206-dedupe"
    store.record_link(key, {"worktree": str(wt_dir), "branch": "feat/206d", "repo": "/repo"})

    id1 = store.append_worktree_event(key, "ci_passed", "CI passed")
    id2 = store.append_worktree_event(key, "ci_passed", "CI passed")
    assert id1 is not None and id2 == id1

    id3 = store.append_worktree_event(key, "ci_running", "CI running")
    id4 = store.append_worktree_event(key, "ci_passed", "CI passed")
    assert id3 != id1 and id4 != id1

    events = store.list_worktree_events(key)
    assert [(e["event_type"], e["summary"]) for e in events] == [
        ("ci_passed", "CI passed"),
        ("ci_running", "CI running"),
        ("ci_passed", "CI passed"),
    ]


def test_append_worktree_event_concurrent_dedupes_under_contention(isolated_config, tmp_path):
    """Issue #206: direct concurrent store.append_worktree_event calls serialize via BEGIN IMMEDIATE."""
    import concurrent.futures
    import threading
    from workagent import store, store_sqlite

    store_sqlite.init_db(isolated_config / "state.db")
    wt_dir = tmp_path / "wt"
    wt_dir.mkdir()
    key = "github:o/r#206-concurrent"
    store.record_link(key, {"worktree": str(wt_dir), "branch": "feat/206c", "repo": "/repo"})

    n_workers = 8
    barrier = threading.Barrier(n_workers)

    def _emit() -> int | None:
        barrier.wait(timeout=5)
        return store.append_worktree_event(key, "ci_passed", "CI passed")

    with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
        ids = [f.result(timeout=10) for f in [pool.submit(_emit) for _ in range(n_workers)]]

    assert all(eid is not None and eid == ids[0] for eid in ids)
    events = store.list_worktree_events(key)
    assert len(events) == 1
    assert (events[0]["event_type"], events[0]["summary"]) == ("ci_passed", "CI passed")


def test_ci_cell_passes_ci_url_fallback_to_populate_failing_check_logs(
    isolated_config, tmp_path, monkeypatch
):
    """cli_status._ci_cell passes ci_url as fallback_url when checks have empty urls."""
    from workagent import cli_status, refs, refs_ci, store, store_sqlite

    store_sqlite.init_db(isolated_config / "state.db")
    wt_dir = tmp_path / "wt"
    wt_dir.mkdir()
    key = "jira:IPG-500"
    entry = {"worktree": str(wt_dir), "branch": "feat/500", "repo": "/repo"}
    store.record_link(key, entry)
    cells = {
        "pr_data": {"url": "https://git.jibit.cloud/server/projectx/-/merge_requests/500"},
        "_tip": "def456",
    }

    monkeypatch.setattr(
        refs,
        "fetch_ci_details",
        lambda tool, url, repo: (
            "failure",
            "https://git.jibit.cloud/server/projectx/-/pipelines/500",
            [{"name": "test", "status": "failed", "conclusion": "failure", "url": ""}],
        ),
    )
    seen = []

    def fake_log(tool, url, *, cwd=None, tail_lines=50):
        seen.append((tool, url))
        return "FAILED test_cli_fallback"

    monkeypatch.setattr(refs_ci, "fetch_ci_job_log", fake_log)
    cli_status._ci_cell(entry, cells, refresh_pr=True, key=key)
    assert seen == [("glab", "https://git.jibit.cloud/server/projectx/-/pipelines/500")]
    saved = store.list_pr_checks(key)
    assert saved[0]["url"] == "https://git.jibit.cloud/server/projectx/-/pipelines/500"
    assert saved[0]["log_tail"] == "FAILED test_cli_fallback"


def test_status_cells_missing_deleted_worktree_reuses_cache_without_remote_calls(
    isolated_config, tmp_path, monkeypatch, capsys
):
    """Missing/deleted worktrees with cached PR/CI/reviews must not re-query host CLIs or warn."""
    from workagent import refs, store, store_sqlite

    store_sqlite.init_db(isolated_config / "state.db")
    gone_wt = tmp_path / "deleted-wt"
    repo_dir = str(tmp_path / "repo")
    branch = "feat-branch-only"
    entry = {
        "worktree": str(gone_wt),
        "branch": branch,
        "repo": repo_dir,
        "deleted_at": "2026-11-25T06:00:00+00:00",
    }
    store.record_link(branch, entry)
    store.cache_pr_status(
        branch,
        {"number": 42, "state": "open", "url": "https://git.jibit.cloud/g/p/-/merge_requests/42"},
        tool="glab",
        base_branch="develop",
        branch_tip="deadbeef",
        base_tip="cafebabe",
        behind=0,
        ahead=1,
        repo=repo_dir,
    )
    store.cache_ci_status(branch, "success", sha="deadbeef", ci_url="https://ci/1", repo=repo_dir)
    store.cache_review_stats(
        branch, {"reviews": 1, "unresolved": 0, "resolved": 2}, sha="deadbeef", repo=repo_dir
    )

    remote_calls: list[str] = []
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: "glab")
    monkeypatch.setattr(
        refs, "fetch_pr_list_for_branch", lambda *a, **kw: remote_calls.append("pr") or []
    )
    monkeypatch.setattr(
        refs, "fetch_ci_details", lambda *a, **kw: remote_calls.append("ci") or ("success", "", [])
    )
    monkeypatch.setattr(
        refs, "fetch_pr_review_details", lambda *a, **kw: remote_calls.append("rev") or ({}, [])
    )

    cells = cli._status_cells(branch, entry)
    err = capsys.readouterr().err
    assert remote_calls == []
    assert "cannot set issue status" not in err
    assert cells["commits"] == "gone"
    assert cells["pr"] == "MR #42 (open)"
    assert cells["ci"] == "success"
    assert cells["reviews"] == "1|0|2"


def test_status_cells_gitlab_running_pipeline_with_failed_job_reports_failure(
    isolated_config, tmp_path, monkeypatch
):
    """Issue #279: _status_cells reports failure + ci_failed event when required GitLab job fails mid-pipeline."""
    from workagent import refs, refs_ci, store, store_sqlite

    store_sqlite.init_db(isolated_config / "state.db")
    wt = tmp_path / "wt-279"
    wt.mkdir()
    repo_dir = str(tmp_path / "repo")
    branch = "IPG-1142--test"
    key = "jira:IPG-1142@projectx"
    pr_url = "https://git.example.com/server/projectx/-/merge_requests/1858"
    entry = {"worktree": str(wt), "branch": branch, "repo": repo_dir, "pr_url": pr_url}
    store.record_link(key, entry)
    store.cache_pr_status(
        branch,
        {"number": 1858, "state": "open", "url": pr_url, "target_branch": "develop"},
        tool="glab",
        base_branch="develop",
        branch_tip="sha279",
        base_tip="base279",
        behind=0,
        ahead=2,
        repo=repo_dir,
    )

    def fake_run(cmd, *args, **kw):
        api = args[1] if len(args) > 1 else ""
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 83551, "status": "running", "sha": "sha279", "source": "push",
                 "web_url": "https://git.example.com/server/projectx/-/pipelines/83551"},
            ])
        if api.endswith("/merge_requests/1858"):
            return json.dumps({"sha": "sha279"})
        if "/pipelines/83551/jobs" in api:
            return json.dumps([
                {"id": 211937, "name": "test", "stage": "test", "status": "failed",
                 "allow_failure": False,
                 "web_url": "https://git.example.com/server/projectx/-/jobs/211937"},
                {"id": 211938, "name": "trivy:source", "stage": "security", "status": "created",
                 "allow_failure": True,
                 "web_url": "https://git.example.com/server/projectx/-/jobs/211938"},
            ])
        if "/jobs/211937/trace" in api:
            return "FAILED tests/test_x.py"
        return "[]"

    monkeypatch.setattr(cli, "_git_tip", lambda path, ref: "base279" if ref.startswith("origin/") else "sha279")
    monkeypatch.setattr(refs, "run_cmd", fake_run)
    monkeypatch.setattr(refs, "fetch_pr_review_details", lambda *a, **kw: ({"reviews": 0, "unresolved": 0, "resolved": 0}, []))
    monkeypatch.setattr(refs_ci, "_repo_ci_ignore", lambda cwd: [])

    cells = cli._status_cells(key, entry, refresh_pr=False)
    assert cells["ci"] == "failure"
    assert cells["ci_url"] == "https://git.example.com/server/projectx/-/jobs/211937"
    assert cells["failing_checks"] == ["test"]
    events = store.list_worktree_events(key)
    assert any(ev["event_type"] == "ci_failed" for ev in events)


def test_status_cells_cancelled_ci_emits_ci_cancelled_event(
    isolated_config, tmp_path, monkeypatch
):
    """Issue #283: failure -> cancelled appends ci_cancelled so the stale
    ci_failed row stops being the newest timeline entry."""
    from workagent import cli_status, refs, store, store_sqlite

    store_sqlite.init_db(isolated_config / "state.db")
    wt = tmp_path / "wt-283"
    wt.mkdir()
    key = "github:o/r#283"
    entry = {"worktree": str(wt), "branch": "feat/283", "repo": "/repo"}
    store.record_link(key, entry)
    cells = {"pr_data": {"url": "https://github.com/o/r/pull/283"}, "_tip": "sha283"}

    monkeypatch.setattr(
        refs,
        "fetch_ci_details",
        lambda tool, url, repo: (
            "failure",
            "https://ci/bad",
            [{"name": "unit-tests", "status": "completed", "conclusion": "failure", "url": "https://ci/bad"}],
        ),
    )
    cli_status._ci_cell(entry, cells, refresh_pr=True, key=key)
    assert [e["event_type"] for e in store.list_worktree_events(key)] == ["ci_failed"]

    monkeypatch.setattr(
        refs,
        "fetch_ci_details",
        lambda tool, url, repo: (
            "cancelled",
            "https://ci/cancelled",
            [{"name": "unit-tests", "status": "canceled", "conclusion": "cancelled", "url": "https://ci/cancelled"}],
        ),
    )
    cli_status._ci_cell(entry, cells, refresh_pr=True, key=key)
    events = store.list_worktree_events(key)
    assert [e["event_type"] for e in events] == ["ci_failed", "ci_cancelled"]
    assert events[-1]["summary"] == "CI cancelled"
    assert events[-1]["details"]["prior_ci"] == "failure"
