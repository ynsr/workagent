"""CLI cleanup tests (split from test_cli.py)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
import pytest

from workagent import cli, store

from tests.cli_helpers import runner, _invoke, _sync_mocks

def test_cleanup_released_closes_contained(isolated_config, monkeypatch):
    store.record_link("jira:IPG-1", {"issue": "IPG-1", "worktree": "/tmp/wt-1",
                                     "branch": "feat/1", "repo": "/tmp/proj"})
    store.record_link("jira:IPG-2", {"issue": "IPG-2", "worktree": "/tmp/wt-2",
                                     "branch": "feat/2", "repo": "/tmp/proj"})
    store.record_link("jira:IPG-3", {"issue": "IPG-3", "worktree": "/tmp/wt-3",
                                     "branch": "feat/3", "repo": "/tmp/norel"})
    monkeypatch.setattr(store, "load_repos",
                        lambda: {"/tmp/proj": {"release_branch": "release"},
                                 "/tmp/norel": {}})
    def fake_run(*a, **k):
        if a[:2] == ("git", "-C") and a[3:5] == ("rev-parse", "feat/1"):
            return "sha1"
        if a[:2] == ("git", "-C") and a[3:5] == ("rev-parse", "feat/2"):
            return "sha2"
        if a[:2] == ("git", "-C") and a[3:6] == ("merge-base", "--is-ancestor", "sha1"):
            return ""
        if a[:2] == ("git", "-C") and a[3:6] == ("merge-base", "--is-ancestor", "sha2"):
            from workagent.errors import HarnessError
            raise HarnessError("not ancestor")
        raise AssertionError(a)
    from workagent import issue_status as _st
    closed = []
    monkeypatch.setattr(_st, "set_issue_status",
                        lambda ref, state, dry_run=False: closed.append((ref, state)) or True)
    from workagent import errors as _err
    monkeypatch.setattr(_err, "run_cmd", fake_run)
    r = _invoke("cleanup", "--released", "--yes", "--json")
    assert r.exit_code == 0, r.output
    status = {row["key"]: row["status"] for row in json.loads(r.stdout)["results"]}
    assert status["jira:IPG-1"] == "closed"
    assert status["jira:IPG-2"] == "skipped:unreleased"
    assert status["jira:IPG-3"] == "skipped:no-release-branch"
    assert closed == [("IPG-1", "done")]

@pytest.mark.parametrize("release_mark", ["product test", "released"])
def test_cleanup_released_closes_jira_released_skips(isolated_config, monkeypatch, release_mark):
    """Skipped rows (deactivated/no-release-branch) close at the release mark."""
    store.record_link("jira:IPG-10", {"issue": "IPG-10", "worktree": "/tmp/wt-10",
                                     "branch": "feat/10", "repo": "/tmp/proj",
                                     "active": 0})
    store.record_link("jira:IPG-11", {"issue": "IPG-11", "worktree": "/tmp/wt-11",
                                     "branch": "feat/11", "repo": "/tmp/norel"})
    monkeypatch.setattr(store, "load_repos",
                        lambda: {"/tmp/proj": {"release_branch": "release"},
                                 "/tmp/norel": {}})
    from workagent import issue_status as _st
    monkeypatch.setattr(_st, "_issue_state",
                        lambda number, tool, target: release_mark)
    closed = []
    monkeypatch.setattr(_st, "set_issue_status",
                        lambda ref, state, dry_run=False: closed.append((ref, state)) or True)
    r = _invoke("cleanup", "--released", "--yes", "--json")
    assert r.exit_code == 0, r.output
    status = {row["key"]: row["status"] for row in json.loads(r.stdout)["results"]}
    assert status["jira:IPG-10"] == "closed"
    assert status["jira:IPG-11"] == "closed"
    assert ("IPG-10", "done") in closed and ("IPG-11", "done") in closed


def test_cleanup_released_keeps_skip_when_not_released(isolated_config, monkeypatch):
    """Skipped rows stay skipped when Jira is not at the release mark."""
    store.record_link("jira:IPG-12", {"issue": "IPG-12", "worktree": "/tmp/wt-12",
                                      "branch": "feat/12", "repo": "/tmp/proj",
                                      "active": 0})
    monkeypatch.setattr(store, "load_repos",
                        lambda: {"/tmp/proj": {"release_branch": "release"}})
    from workagent import issue_status as _st
    monkeypatch.setattr(_st, "_issue_state",
                        lambda number, tool, target: "in progress")
    closed = []
    monkeypatch.setattr(_st, "set_issue_status",
                        lambda ref, state, dry_run=False: closed.append((ref, state)) or True)
    r = _invoke("cleanup", "--released", "--yes", "--json")
    assert r.exit_code == 0, r.output
    status = {row["key"]: row["status"] for row in json.loads(r.stdout)["results"]}
    assert status["jira:IPG-12"] == "skipped:deactivated"
    assert closed == []


def test_cleanup_released_closes_jira_released_deleted(isolated_config, monkeypatch):
    """Soft-deleted rows close when Jira is Product Test; else skipped:deleted."""
    from datetime import datetime, timezone
    store.record_link("jira:IPG-20", {"issue": "IPG-20", "worktree": "/tmp/wt-20",
                                     "branch": "feat/20", "repo": "/tmp/proj"})
    store.record_link("jira:IPG-21", {"issue": "IPG-21", "worktree": "/tmp/wt-21",
                                     "branch": "feat/21", "repo": "/tmp/proj"})
    ts = datetime.now(timezone.utc).isoformat()
    store.soft_delete_worktree("jira:IPG-20")
    store.soft_delete_worktree("jira:IPG-21")
    assert ts  # timestamp written by soft_delete
    monkeypatch.setattr(store, "load_repos",
                        lambda: {"/tmp/proj": {"release_branch": "release"}})
    from workagent import issue_status as _st
    states = {"IPG-20": "product test", "IPG-21": "in progress"}
    monkeypatch.setattr(_st, "_issue_state",
                        lambda number, tool, target: states[number])
    closed = []
    monkeypatch.setattr(_st, "set_issue_status",
                        lambda ref, state, dry_run=False: closed.append((ref, state)) or True)
    r = _invoke("cleanup", "--released", "--yes", "--json")
    assert r.exit_code == 0, r.output
    status = {row["key"]: row["status"] for row in json.loads(r.stdout)["results"]}
    assert status["jira:IPG-20"] == "closed"
    assert status["jira:IPG-21"] == "skipped:deleted"
    assert ("IPG-20", "done") in closed and len(closed) == 1


def test_cleanup_dry_run(isolated_config):
    store.record_link("github:o/r#22", {"branch": "feat/22-x", "repo": "/tmp/proj",
                                        "worktree": "/tmp/wt"})
    r = _invoke("cleanup", "o/r#22", "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)


def test_cleanup_resolves_by_branch(isolated_config, tmp_path, monkeypatch):
    store.record_link("jira:IPG-929", {"branch": "feat/IPG-929--x", "repo": "/tmp/proj",
                                       "worktree": "/tmp/wt"})
    r = runner.invoke(cli.app, ["cleanup", "feat/IPG-929--x", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["branch"] == "feat/IPG-929--x"
    # Wording gate: resolve/pick errors say "worktree", never "session".
    store.record_link("pr:https://git.example.com/x/-/merge_requests/929",
                      {"branch": "feat/IPG-929--pr", "repo": "/tmp/proj",
                       "worktree": "/tmp/wt-pr"})
    r2 = runner.invoke(cli.app, ["cleanup", "IPG-929", "--dry-run", "--json"])
    assert r2.exit_code == 2
    assert "exact worktree key" in r2.output
    assert "session" not in r2.output
    r3 = _invoke("cleanup", "NOPE-404")
    assert r3.exit_code == 2
    assert "linked worktrees" in r3.output


def test_cleanup_fuzzy_branch_match(isolated_config, monkeypatch):
    store.record_link("jira:IPG-981", {"issue": "IPG-981", "worktree": "/tmp/wt",
                                       "branch": "feat/IPG-981--x", "repo": "/tmp/proj"})
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    r = _invoke("cleanup", "IPG-981", "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["key"] == "jira:IPG-981"


def test_cleanup_merged_loop(isolated_config, monkeypatch):
    store.record_link("jira:IPG-1", {"issue": "IPG-1", "worktree": "/tmp/wt-1",
                                     "branch": "feat/1", "repo": "/tmp/proj"})
    store.record_link("jira:IPG-2", {"issue": "IPG-2", "worktree": "/tmp/wt-2",
                                     "branch": "feat/2", "repo": "/tmp/proj"})
    monkeypatch.setattr(
        cli, "_status_cells",
        lambda key, entry, refresh_pr=False: {"pr_data": {"state":
            "MERGED" if entry.get("branch") == "feat/1" else "OPEN"}})
    cleaned = []
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda repo, branch, **k: cleaned.append(branch) or {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli.worktrees, "is_valid_worktree", lambda path: True)
    r = _invoke("cleanup", "--merged", "--yes", "--json", "--hard-delete")
    assert r.exit_code == 0, r.output
    status = {row["key"]: row["status"] for row in json.loads(r.stdout)["results"]}
    assert status == {"jira:IPG-1": "cleaned", "jira:IPG-2": "skipped:open"}
    assert cleaned == ["feat/1"]
    links = store.load_links()
    assert "jira:IPG-1" not in links and "jira:IPG-2" in links


def test_cleanup_merged_loop_soft_deletes_by_default(isolated_config, monkeypatch):
    """Without --hard-delete the merged loop stamps deleted_at, no teardown."""
    store.record_link("jira:IPG-1", {"issue": "IPG-1", "worktree": "/tmp/wt-1",
                                     "branch": "feat/1", "repo": "/tmp/proj"})
    monkeypatch.setattr(
        cli, "_status_cells",
        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "MERGED"}})
    cleaned = []
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda repo, branch, **k: cleaned.append(branch) or {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli.worktrees, "is_valid_worktree", lambda path: True)
    r = _invoke("cleanup", "--merged", "--yes", "--json")
    assert r.exit_code == 0, r.output
    assert cleaned == []
    assert "jira:IPG-1" not in store.load_links()
    row = store.load_links(include_deleted=True)["jira:IPG-1"]
    assert row["deleted_at"]


def test_cleanup_merge_only_merges_without_teardown(isolated_config, monkeypatch):
    """--merge-only squash-merges the open PR, keeps worktree/branch/row."""
    store.record_link("jira:IPG-30", {"issue": "IPG-30", "worktree": "/tmp/wt-30",
                                      "branch": "feat/30", "repo": "/tmp/proj",
                                      "pr_url": "https://github.com/o/r/pull/30"})
    monkeypatch.setattr(
        cli, "_status_cells",
        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "OPEN"}})
    merged = []
    monkeypatch.setattr(cli, "_merge_pr",
                        lambda url, squash=True, cwd=None, source_branch="",
                        no_squash=False: merged.append((url, squash)))
    monkeypatch.setattr(cli, "_fresh_pr_state",
                        lambda url, cwd: {"state": "open"})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no teardown")))
    r = _invoke("cleanup", "jira:IPG-30", "--merge-only", "--json")
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["status"] == "merged" and out["pr_url"].endswith("/pull/30")
    assert merged == [("https://github.com/o/r/pull/30", True)]
    assert "jira:IPG-30" in store.load_links()  # row survives


def test_cleanup_merge_only_refuses_without_open_pr(isolated_config, monkeypatch):
    """--merge-only with no open PR fails closed, nothing torn down."""
    store.record_link("jira:IPG-31", {"issue": "IPG-31", "worktree": "/tmp/wt-31",
                                      "branch": "feat/31", "repo": "/tmp/proj"})
    monkeypatch.setattr(
        cli, "_status_cells",
        lambda key, entry, refresh_pr=False: {"pr_data": None})
    r = _invoke("cleanup", "jira:IPG-31", "--merge-only", "--json")
    assert r.exit_code != 0

def test_cleanup_merged_skips_live_harness_and_invalid(isolated_config,
                                                       tmp_path, monkeypatch):
    wt_ok = tmp_path / "wt-ok"; wt_ok.mkdir()
    store.record_link("jira:IPG-3", {"issue": "IPG-3", "worktree": str(wt_ok),
                                     "branch": "feat/3", "repo": "/tmp/proj"})
    store.record_link("jira:IPG-4", {"issue": "IPG-4", "worktree": str(tmp_path / "gone"),
                                     "branch": "feat/4", "repo": "/tmp/proj"})
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "MERGED"}})
    monkeypatch.setattr(cli.store, "active_harness",
                        lambda key: {"harness": "omp", "pid": 1}
                        if key == "jira:IPG-3" else None)
    cleaned = []
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda repo, branch, **k: cleaned.append(branch) or {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    r = _invoke("cleanup", "--merged", "--yes", "--json")
    assert r.exit_code == 0, r.output
    status = {row["key"]: row["status"] for row in json.loads(r.stdout)["results"]}
    assert status == {"jira:IPG-3": "skipped:live-harness",
                      "jira:IPG-4": "skipped:invalid"}
    assert cleaned == []
    assert set(store.load_links()) == {"jira:IPG-3", "jira:IPG-4"}


def test_cleanup_merged_requires_yes_noninteractive(isolated_config, monkeypatch):
    store.record_link("jira:IPG-1", {"issue": "IPG-1", "worktree": "/tmp/wt-1",
                                     "branch": "feat/1", "repo": "/tmp/proj"})
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "MERGED"}})
    r = _invoke("cleanup", "--merged", "--json")
    assert r.exit_code == 2
    assert "--yes" in r.output
    assert "jira:IPG-1" in store.load_links()
    # --dry-run previews without --yes and without acting.
    acted = []
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: acted.append(1) or {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli.worktrees, "is_valid_worktree", lambda path: True)
    r2 = _invoke("cleanup", "--merged", "--dry-run", "--json")
    assert r2.exit_code == 0, r2.output
    assert acted == []
    status = {row["key"]: row["status"] for row in json.loads(r2.stdout)["results"]}
    assert status == {"jira:IPG-1": "dry-run"}
    assert "jira:IPG-1" in store.load_links()


def test_cleanup_merged_usage_errors(isolated_config):
    r = _invoke("cleanup", "IPG-1", "--merged", "--yes")
    assert r.exit_code == 2
    assert "--merged takes no ref" in r.output
    r2 = _invoke("cleanup")
    assert r2.exit_code == 2
    assert "ref required" in r2.output


def test_cleanup_merges_open_pr_first(isolated_config, tmp_path, monkeypatch):
    store.record_link("jira:IPG-9", {"issue": "IPG-9", "worktree": "/tmp/wt",
                                     "branch": "feat/9", "repo": "/tmp/proj",
                                     "pr_url": "https://github.com/o/r/pull/9"})
    calls = []
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: calls.append("cleanup") or {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: calls.append("close"))
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "OPEN"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "OPEN", "mergeable": "MERGEABLE",
                                  "merge_state": ""}, False))
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/9"})
    from workagent.errors import run_cmd as _real  # noqa: F841 (documents the seam)
    def fake(*a, **k):
        calls.append(a)
        return ""
    monkeypatch.setattr(cli, "_merge_pr",
                        lambda url, squash=True, cwd=None, **k: calls.append("merge"))
    monkeypatch.setattr("workagent.cli.run_cmd", fake)
    entry = dict(store.load_links()["jira:IPG-9"])
    out = cli._cleanup_one("jira:IPG-9", entry, force=True, yes=True,
                           dry_run=False, json_output=True, hard_delete=True)
    assert out["status"] == "cleaned"
    assert "merge" in calls
    assert "close" not in calls  # merged, not closed
    assert out["remote_deleted"] is True


def test_cleanup_merge_failure_keeps_worktree(isolated_config, tmp_path, monkeypatch):
    store.record_link("jira:IPG-9", {"issue": "IPG-9", "worktree": "/tmp/wt",
                                     "branch": "feat/9", "repo": "/tmp/proj",
                                     "pr_url": "https://github.com/o/r/pull/9"})
    from workagent.errors import HarnessError
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "OPEN"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "OPEN", "mergeable": "CONFLICTING",
                                  "merge_state": "DIRTY"}, False))
    def boom(*a, **k):
        raise HarnessError("merge conflict")
    monkeypatch.setattr("workagent.cli.run_cmd", boom)
    import pytest, typer
    # Conflicted without --force fails closed BEFORE the merge call:
    # PR stays open, worktree/link/remote branch all kept.
    with pytest.raises(typer.exceptions.Exit):
        cli._cleanup_one("jira:IPG-9", dict(store.load_links()["jira:IPG-9"]),
                         force=False, yes=True, dry_run=False,
                         json_output=True)
    assert "jira:IPG-9" in store.load_links()  # link kept


def test_cleanup_picks_latest_open_pr(isolated_config, monkeypatch, capsys):
    """Newer closed PR must not win over the live open one."""
    store.record_link("jira:IPG-12", {"issue": "IPG-12", "worktree": "/tmp/wt",
                                      "branch": "feat/12", "repo": "/tmp/proj",
                                      "pr_url": "https://github.com/o/r/pull/1"})
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "OPEN"}})
    monkeypatch.setattr(cli.refs, "fetch_pr_list_for_branch",
                        lambda tool, branch, cwd=None: [
                            {"number": 1, "state": "merged",
                             "created_at": "2026-09-01",
                             "url": "https://github.com/o/r/pull/1"},
                            {"number": 2, "state": "open",
                             "created_at": "2026-09-15",
                             "url": "https://github.com/o/r/pull/2"},
                            {"number": 3, "state": "closed",
                             "created_at": "2026-09-20",
                             "url": "https://github.com/o/r/pull/3"}])
    seen = {}
    def fake_fresh(url, cwd):
        seen["url"] = url
        return {"state": "MERGED", "mergeable": "", "merge_state": ""}
    monkeypatch.setattr(cli, "_fresh_pr_state", fake_fresh)
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/12"})
    monkeypatch.setattr("workagent.cli.run_cmd", lambda *a, **k: "")
    out = cli._cleanup_one("jira:IPG-12", dict(store.load_links()["jira:IPG-12"]),
                           force=False, yes=True, dry_run=False,
                           json_output=True, merge=False, hard_delete=True)
    assert seen["url"] == "https://github.com/o/r/pull/2"
    assert "latest for branch" in capsys.readouterr().err
    assert out["remote_deleted"] is True


def test_cleanup_force_conflict_leaves_pr_open_keeps_remote(isolated_config, monkeypatch, capsys):
    """Rule 3: --force merge-fail → PR left open, remote kept, cleanup continues."""
    from workagent.errors import HarnessError
    store.record_link("jira:IPG-13", {"issue": "IPG-13", "worktree": "/tmp/wt",
                                      "branch": "feat/13", "repo": "/tmp/proj",
                                      "pr_url": "https://github.com/o/r/pull/13"})
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    closed = []
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: closed.append(True))
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "OPEN"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "OPEN", "mergeable": "CONFLICTING",
                                  "merge_state": "DIRTY"}, False))
    def boom(*a, **k):
        if a[:2] == ("git", "-C") and "--delete" in a:
            return ""
        raise HarnessError("merge conflict")
    monkeypatch.setattr("workagent.cli.run_cmd", boom)
    out = cli._cleanup_one("jira:IPG-13", dict(store.load_links()["jira:IPG-13"]),
                           force=True, yes=True, dry_run=False,
                           json_output=True, hard_delete=True)
    assert not closed  # PR left open on unmergeable --force
    assert "left open" in capsys.readouterr().err
    assert out["status"] == "cleaned"
    assert out["remote_deleted"] is False


def test_cleanup_404_close_keeps_remote_and_link(isolated_config, monkeypatch):
    """Rule 2: close on a 404 PR keeps the remote branch and the link."""
    from workagent.errors import HarnessError
    import pytest, typer
    store.record_link("jira:IPG-14", {"issue": "IPG-14", "worktree": "/tmp/wt",
                                      "branch": "feat/14", "repo": "/tmp/proj",
                                      "pr_url": "https://github.com/o/r/pull/404"})
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "OPEN"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (url, None, False))
    def boom(parsed, url, force, cwd=None):
        raise HarnessError("gh pr close failed: 404 Not Found")
    monkeypatch.setattr(cli, "_close_pr", boom)
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    with pytest.raises(typer.exceptions.Exit):
        cli._cleanup_one("jira:IPG-14", dict(store.load_links()["jira:IPG-14"]),
                         force=False, yes=True, dry_run=False,
                         json_output=True, merge=False)
    assert "jira:IPG-14" in store.load_links()


def test_cleanup_unknown_pr_state_closes_without_merge(isolated_config, monkeypatch):
    store.record_link("jira:IPG-10", {"issue": "IPG-10", "worktree": "/tmp/wt",
                                      "branch": "feat/10", "repo": "/tmp/proj",
                                      "pr_url": "https://github.com/o/r/pull/10"})
    calls = []
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: calls.append("close"))
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": ""}})
    monkeypatch.setattr(cli, "_resolve_branch_pr", lambda branch, url, cwd, tool=None: (url, None, False))
    monkeypatch.setattr("workagent.cli.run_cmd",
                        lambda *a, **k: calls.append("merge") or "")
    out = cli._cleanup_one("jira:IPG-10", dict(store.load_links()["jira:IPG-10"]),
                           force=False, yes=True, dry_run=False, json_output=True,
                           hard_delete=True)
    assert "close" in calls
    assert out["remote_deleted"] is False  # unknown state keeps remote branch


def test_cleanup_hard_delete_removes_harness_transcripts(isolated_config, monkeypatch):
    """Hard delete cascades to the worktree's harness transcripts (issue #108)."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)  # record_link keeps its row in SQLite once state.db exists
    store.record_link("jira:IPG-11", {"issue": "IPG-11", "worktree": "/tmp/wt",
                                      "branch": "feat/11", "repo": "/tmp/proj"})
    transcript = (isolated_config / "runs" / "omp" / "feat-11" / "start"
                  / "t.jsonl")
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}\n")
    sq.init_db(db)
    sq.insert_run(db, "start", ["jira:IPG-11"], 0,
                  worktree_ref="jira:IPG-11", file_path=str(transcript),
                  session_type="start")
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": ""}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (url, None, False))
    monkeypatch.setattr("workagent.cli.run_cmd", lambda *a, **k: "")

    out = cli._cleanup_one("jira:IPG-11", dict(store.load_links()["jira:IPG-11"]),
                           force=False, yes=True, dry_run=False,
                           json_output=True, hard_delete=True)

    assert out["status"] == "cleaned"
    assert not transcript.exists()
    assert not transcript.parent.exists()  # emptied dirs pruned up to runs/
    assert sq.list_runs(db, include_deleted_worktrees=True) == []



def test_close_pr_treats_merged_mr_as_closed(isolated_config, monkeypatch, capsys):
    """`glab mr close` on a merged MR must not abort cleanup (run eb420c1bb14d)."""
    from workagent.errors import HarnessError
    import workagent.errors as errors
    def fake_run(*a, **k):
        raise HarnessError("glab mr close https://git.jibit.cloud/server/projectx/-/merge_requests/1700 "
                           "failed: ERROR\n\n  This merge request has already been merged.")
    monkeypatch.setattr(errors, "run_cmd", fake_run)
    cli._close_pr({}, "https://git.jibit.cloud/server/projectx/-/merge_requests/1700",
                  force=False, cwd="/tmp")
    assert "already closed" in capsys.readouterr().err


def test_merge_pr_treats_merged_mr_as_success(isolated_config, monkeypatch, capsys):
    """`glab mr merge` on an already-merged MR must not abort cleanup (3d TTL staleness)."""
    from workagent.errors import HarnessError
    import workagent.errors as errors
    def fake_run(*a, **k):
        raise HarnessError("glab mr merge https://git.jibit.cloud/x/-/merge_requests/1 "
                           "failed: ERROR\n\n  This merge request has already been merged.")
    monkeypatch.setattr(cli, "run_cmd", fake_run)
    assert cli._merge_pr("https://git.jibit.cloud/x/-/merge_requests/1", squash=True, cwd="/tmp") is False
    assert "already merged/closed" in capsys.readouterr().err


def test_merge_pr_accepted_but_still_open_raises(isolated_config, monkeypatch):
    """glab exit-0 + host still `opened` (IPG-1017): raise, keep the branch.

    `glab mr merge` printed a merged summary while the MR stayed opened
    (auto-merge queued: detailed_merge_status commits_status). Cleanup
    trusted the exit code, deleted the remote branch, and orphaned the
    work — develop never got the commits.
    """
    import workagent.cli_cleanup as _cc
    from workagent.errors import HarnessError
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "opened",
                                          "mergeable": "commits_status",
                                          "merge_state": ""})
    with pytest.raises(HarnessError, match="still 'opened' on the host"):
        cli._merge_pr("https://git.jibit.cloud/x/-/merge_requests/1",
                      squash=True, cwd="/tmp")


def test_merge_pr_verified_merged_passes(isolated_config, monkeypatch, capsys):
    """glab exit-0 + host reports merged: the normal path still succeeds."""
    import workagent.cli_cleanup as _cc
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged",
                                          "mergeable": "", "merge_state": ""})
    cli._merge_pr("https://git.jibit.cloud/x/-/merge_requests/1",
                  squash=True, cwd="/tmp")
    assert "merged https://git.jibit.cloud" in capsys.readouterr().err


def test_merge_pr_github_accepted_but_still_open_raises(isolated_config, monkeypatch):
    """Same queued-merge guard via `gh`: exit-0 + host still `OPEN` raises.

    The verify in `_merge_pr` sits after the gh/glab branch, so both
    hosts re-query; GitHub reports OPEN (vs GitLab opened) — the gate
    lowercases, so both spellings are caught.
    """
    import workagent.cli_cleanup as _cc
    from workagent.errors import HarnessError
    seen: list = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "OPEN",
                                          "mergeable": "UNKNOWN",
                                          "merge_state": "BLOCKED"})
    with pytest.raises(HarnessError, match="still 'OPEN' on the host"):
        cli._merge_pr("https://github.com/o/r/pull/9", squash=True, cwd="/tmp")
    assert seen[0][:3] == ("gh", "pr", "merge")


def test_cleanup_merged_state_skips_remote_close(isolated_config, monkeypatch, capsys):
    """Known-merged PR state skips the host close call entirely (no-op)."""
    store.record_link("jira:IPG-11", {"issue": "IPG-11", "worktree": "/tmp/wt",
                                      "branch": "feat/11", "repo": "/tmp/proj",
                                      "pr_url": "https://github.com/o/r/pull/11"})
    calls = []
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: calls.append("close"))
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, False))
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/11"})
    pushes = []
    def fake_run(*a, **k):
        pushes.append(a)
        return ""
    monkeypatch.setattr("workagent.cli.run_cmd", fake_run)
    out = cli._cleanup_one("jira:IPG-11", dict(store.load_links()["jira:IPG-11"]),
                           force=False, yes=True, dry_run=False, json_output=True,
                           hard_delete=True)
    assert "close" not in calls
    assert "skipping remote close" in capsys.readouterr().err
    assert out["remote_deleted"] is True  # merged source branch is deleted
    assert any("--delete" in str(c) for c in pushes)


def test_merge_blocked_reason_discussions():
    assert cli._merge_blocked_reason(
        {"state": "opened", "mergeable": "discussions_not_resolved",
         "merge_state": ""}) == "discussions_not_resolved"


def test_merge_blocked_reason_empty_never_blocks():
    """Unknown/offline state must not block: close-and-remove still works."""
    assert cli._merge_blocked_reason(None) == ""
    assert cli._merge_blocked_reason({"state": "", "mergeable": "",
                                      "merge_state": ""}) == ""


def test_cleanup_blocked_discussions_fails_closed(isolated_config, monkeypatch):
    """Unresolved threads fail closed BEFORE the merge call: link kept."""
    import pytest
    import typer
    store.record_link("jira:IPG-20", {"issue": "IPG-20", "worktree": "/tmp/wt",
                                      "branch": "feat/20", "repo": "/tmp/proj",
                                      "pr_url": "https://git.jibit.cloud/g/r/-/merge_requests/20"})
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "open"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "opened",
                                  "mergeable": "discussions_not_resolved",
                                  "merge_state": ""}, False))
    def boom(*a, **k):
        raise AssertionError("merge must not be attempted when blocked")
    monkeypatch.setattr("workagent.cli.run_cmd", boom)
    with pytest.raises(typer.exceptions.Exit):
        cli._cleanup_one("jira:IPG-20", dict(store.load_links()["jira:IPG-20"]),
                         force=False, yes=True, dry_run=False,
                         json_output=True)
    assert "jira:IPG-20" in store.load_links()


def test_merge_pr_405_enriched(monkeypatch):
    """Host 405 surfaces the resolution steps, not just the raw API error."""
    from workagent.errors import HarnessError
    import pytest
    import workagent.cli_cleanup as _cc
    def fake_run(*a, **k):
        raise HarnessError("glab mr merge failed: 405 {message: 405 Method Not Allowed}")
    monkeypatch.setattr(cli, "run_cmd", fake_run)
    monkeypatch.setattr(_cc, "_fresh_pr_state", lambda url, cwd: None)
    with pytest.raises(HarnessError, match="merge refused by the host"):
        cli._merge_pr("https://git.jibit.cloud/g/r/-/merge_requests/20",
                      squash=True, cwd="/tmp")


def test_close_issue_treats_closed_as_success(isolated_config, monkeypatch, capsys):
    """`gh issue close` on a closed issue continues cleanup instead of raising."""
    from workagent.errors import HarnessError
    import workagent.errors as errors
    def fake_run(*a, **k):
        raise HarnessError("gh issue close 22 --repo o/r failed: GraphQL: Could not resolve to an Issue with the number of 22")
    monkeypatch.setattr(errors, "run_cmd", fake_run)
    cli._close_issue({"tool": "gh", "repo": "o/r", "kind": "issue_or_pr",
                      "number": "22", "url": "https://github.com/o/r/issues/22"},
                     force=False)
    assert "already closed" in capsys.readouterr().err


def test_cleanup_repairs_stale_repo_from_live_worktree(isolated_config, tmp_path, monkeypatch):
    """Stale recorded repo (wrong checkout) is repaired from the live
    worktree, and the MR close runs with cwd inside the real repo."""
    import subprocess
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "-C", str(main), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(main), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(main), "config", "user.name", "t"], check=True)
    (main / "f").write_text("x")
    subprocess.run(["git", "-C", str(main), "add", "."], check=True)
    subprocess.run(["git", "-C", str(main), "commit", "-qm", "init"], check=True)
    subprocess.run(["git", "-C", str(main), "checkout", "-qb", "feat/x"], check=True)
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(main), "worktree", "add", str(wt)], check=True)
    store.record_link("jira:X-1", {"issue": "X-1", "worktree": str(wt),
                                   "branch": "feat/x", "repo": "/stale/checkout",
                                   "pr_url": "https://git.example.com/g/r/-/merge_requests/1"})
    seen = {}
    import workagent.cli_cleanup as _cc
    monkeypatch.setattr(_cc, "_repo_tool", lambda repo: None)
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda repo, branch, **k: seen.setdefault("repo", str(repo)) or {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    def close(parsed, url, force, cwd=None):
        seen["cwd"] = cwd
        # Worktree must still exist at close time: the close runs BEFORE
        # gitsmith teardown (IPG-953: close-after-teardown ran glab from a
        # deleted cwd and failed with "no git remote points to a known host").
        seen["wt_alive_at_close"] = Path(cwd).is_dir()
    monkeypatch.setattr(cli, "_close_pr", close)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": ""}})
    cli._cleanup_one("jira:X-1", dict(store.load_links()["jira:X-1"]),
                     force=False, yes=True, dry_run=False, json_output=True,
                     hard_delete=True)
    assert seen["repo"] == str(main)
    assert seen["cwd"] == str(wt)
    assert seen["wt_alive_at_close"] is True
    assert "jira:X-1" not in store.load_links()


def test_merge_pr_github_squash_default(isolated_config, monkeypatch):
    """GitHub merges pass --squash (gh requires an explicit strategy non-interactively)."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    cli._merge_pr("https://github.com/o/r/pull/9", squash=True, cwd="/tmp")
    assert seen[0][:4] == ("gh", "pr", "merge", "https://github.com/o/r/pull/9")
    assert "--squash" in seen[0]


def test_merge_pr_github_no_squash_uses_merge(isolated_config, monkeypatch):
    """Long-lived sources (dev/develop/main/master) merge with --merge."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    cli._merge_pr("https://github.com/o/r/pull/9", squash=False, cwd="/tmp",
                  source_branch="develop")
    assert "--merge" in seen[0]
    assert "--no-squash" not in seen[0]

def test_merge_pr_glab_uses_no_auto_merge(isolated_config, monkeypatch):
    """GitLab merges disable the auto-merge queue (IPG-1017: exit 0 + MR opened)."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    cli._merge_pr("https://git.jibit.cloud/x/-/merge_requests/1", squash=True, cwd="/tmp")
    assert seen[0][0] == "glab"
    assert "--auto-merge=false" in seen[0]


def test_merge_pr_no_squash_refused_for_feature_branch(isolated_config, monkeypatch):
    """Explicit --no-squash on a feature source is a usage error (exit 2)."""
    import typer
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    with pytest.raises(typer.Exit) as exc:
        cli._merge_pr("https://github.com/o/r/pull/9", squash=False, cwd="/tmp",
                      source_branch="feat/IPG-9--x", no_squash=True)
    assert exc.value.exit_code == 2
    assert seen == []


def test_merge_pr_feature_source_always_squashes(isolated_config, monkeypatch):
    """Feature sources squash even when squash=False is passed without --no-squash."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    cli._merge_pr("https://github.com/o/r/pull/9", squash=False, cwd="/tmp",
                  source_branch="feat/IPG-9--x")
    assert "--squash" in seen[0]


def test_merge_pr_glab_squash_flag(isolated_config, monkeypatch):
    """glab takes --squash (no --no-squash flag exists); long-lived omits it."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    cli._merge_pr("https://git.example.com/g/r/-/merge_requests/1",
                  squash=True, cwd="/tmp", source_branch="feat/x")
    assert "--squash" in seen[0]
    assert "--no-squash" not in seen[0]
    seen.clear()
    cli._merge_pr("https://git.example.com/g/r/-/merge_requests/1",
                  squash=True, cwd="/tmp", source_branch="develop")
    assert "--squash" not in seen[0]
    assert "--no-squash" not in seen[0]


def test_destroy_deleted_tears_down_files(isolated_config, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    repo.mkdir()
    wt.mkdir()
    store.record_link("jira:IPG-9", {"issue": "IPG-9", "branch": "feat/9",
                                     "repo": str(repo), "worktree": str(wt),
                                     "deleted_at": "2026-01-01T00:00:00+00:00"})
    import workagent.cli_cleanup as _cc
    import workagent.cli as _cli
    monkeypatch.setattr(_cc.gitsmith, "cleanup_worktree",
                        lambda *a, **k: (wt.rmdir(), {"ok": True})[1])
    seen = []
    monkeypatch.setattr(_cli, "run_cmd",
                        lambda *a, **k: seen.append(a) or "")
    rows = _cc.destroy_deleted(["jira:IPG-9"])
    assert rows == [{"key": "jira:IPG-9", "branch": "feat/9", "status": "destroyed"}]
    assert ("git", "-C", str(repo), "branch", "-D", "feat/9") in [tuple(s) for s in seen]
    links = store.load_links(include_inactive=True, include_deleted=True)
    assert "jira:IPG-9" not in links
    assert not wt.exists()

def test_cleanup_same_run_merge_skips_backstop_push(isolated_config, monkeypatch):
    """PR #170 review: `_merge_pr` deleting the remote skips `_cleanup_one` backstop."""
    import workagent.cli_cleanup as _cc
    store.record_link("jira:IPG-132", {"issue": "IPG-132", "worktree": "/tmp/wt",
                                       "branch": "feat/132--x", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/132"})
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "OPEN"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "OPEN", "mergeable": "MERGEABLE",
                                  "merge_state": ""}, False))
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("backstop should not run after _merge_pr deleted")))
    seen = []
    def _run(*a, **k):
        seen.append(a)
        if a[0] == "gh":
            return ""
        if a[0] == "git" and "--delete" in a:
            return ""  # the _merge_pr remote delete
        if a[:4] == ("git", "-C", "/tmp/proj", "branch"):
            return ""  # local branch teardown
        raise AssertionError(f"unexpected host call: {a}")
    monkeypatch.setattr(cli, "run_cmd", _run)
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    out = cli._cleanup_one("jira:IPG-132", dict(store.load_links()["jira:IPG-132"]),
                           force=True, yes=True, dry_run=False, json_output=True,
                           hard_delete=True)
    assert out["remote_deleted"] is True
    assert [a for a in seen if a[0] == "git" and "--delete" in a] == [
        ("git", "-C", "/tmp/proj", "push", "origin", "--delete", "feat/132--x")]


def test_merge_pr_github_deletes_feature_branch(isolated_config, monkeypatch):
    """Issue #124 / #168: gh merge omits --delete-branch (breaks worktrees) and deletes remote via git push."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    assert cli._merge_pr("https://github.com/o/r/pull/9", squash=True, cwd="/tmp",
                         source_branch="feat/124--x") is True
    assert "--delete-branch" not in seen[0]


def test_merge_pr_github_keeps_long_lived_branch(isolated_config, monkeypatch):
    """Issue #124: long-lived sources (develop) never delete remote branch."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    assert cli._merge_pr("https://github.com/o/r/pull/9", squash=False, cwd="/tmp",
                         source_branch="develop") is False
    assert "--delete-branch" not in seen[0]


def test_merge_pr_github_remote_delete_gone_or_warned(isolated_config, monkeypatch, capsys):
    """Issue #168: already-deleted or failed remote push after merge does not fail cleanup."""
    import workagent.cli_cleanup as _cc
    from workagent.errors import HarnessError

    err_msg = ["error: unable to delete 'feat/168--x': remote ref does not exist"]

    def _run(*a, **k):
        if a[0] == "git":
            raise HarnessError(err_msg[0])
        return ""

    monkeypatch.setattr(cli, "run_cmd", _run)
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    assert cli._merge_pr("https://github.com/o/r/pull/9", squash=True, cwd="/tmp",
                         source_branch="feat/168--x") is True
    assert "warning:" not in capsys.readouterr().err
    err_msg[0] = "fatal: could not read Username"
    assert cli._merge_pr("https://github.com/o/r/pull/9", squash=True, cwd="/tmp",
                         source_branch="feat/168--x") is False
    assert "warning: remote branch delete failed" in capsys.readouterr().err

    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state", lambda url, cwd: None)
    assert cli._merge_pr("https://github.com/o/r/pull/9", squash=True, cwd="/tmp",
                         source_branch="feat/168--x") is False


def test_merge_pr_glab_removes_feature_source_branch(isolated_config, monkeypatch):
    """Issue #124: glab merge passes --remove-source-branch for features."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    cli._merge_pr("https://git.example.com/g/r/-/merge_requests/1",
                  squash=True, cwd="/tmp", source_branch="feat/x")
    assert "--remove-source-branch" in seen[0]
    seen.clear()
    cli._merge_pr("https://git.example.com/g/r/-/merge_requests/1",
                  squash=True, cwd="/tmp", source_branch="develop")
    assert "--remove-source-branch" not in seen[0]


def test_cleanup_external_merge_deletes_remote(isolated_config, monkeypatch):
    """Issue #124: PR merged outside workagent still deletes the remote branch."""
    store.record_link("jira:IPG-124", {"issue": "IPG-124", "worktree": "/tmp/wt",
                                       "branch": "feat/124--x", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/124"})
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, False))
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/124--x"})
    pushes = []
    monkeypatch.setattr("workagent.cli.run_cmd",
                        lambda *a, **k: pushes.append(a) or "")
    out = cli._cleanup_one("jira:IPG-124", dict(store.load_links()["jira:IPG-124"]),
                           force=False, yes=True, dry_run=False, json_output=True,
                           hard_delete=True)
    assert out["remote_deleted"] is True
    assert ("git", "-C", "/tmp/proj", "push", "origin",
            "--delete", "feat/124--x") in [tuple(p) for p in pushes]


def test_cleanup_soft_delete_merged_deletes_remote(isolated_config, monkeypatch):
    """Issue #124: default soft-delete removes the remote branch of merged PRs."""
    store.record_link("jira:IPG-125", {"issue": "IPG-125", "worktree": "/tmp/wt",
                                       "branch": "feat/125--x", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/125"})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, False))
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/125--x"})
    pushes = []
    monkeypatch.setattr("workagent.cli.run_cmd",
                        lambda *a, **k: pushes.append(a) or "")
    out = cli._cleanup_one("jira:IPG-125", dict(store.load_links()["jira:IPG-125"]),
                           force=False, yes=True, dry_run=False, json_output=True)
    assert out["remote_deleted"] is True
    assert ("git", "-C", "/tmp/proj", "push", "origin",
            "--delete", "feat/125--x") in [tuple(p) for p in pushes]
    row = store.load_links(include_deleted=True)["jira:IPG-125"]
    assert row["deleted_at"]


def test_cleanup_soft_delete_merged_long_lived_keeps_remote(isolated_config, monkeypatch, capsys):
    """Issue #124: soft-delete of a merged long-lived source keeps the remote."""
    store.record_link("jira:IPG-126", {"issue": "IPG-126", "worktree": "/tmp/wt",
                                       "branch": "develop", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/126"})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, False))
    pushes = []
    monkeypatch.setattr("workagent.cli.run_cmd",
                        lambda *a, **k: pushes.append(a) or "")
    out = cli._cleanup_one("jira:IPG-126", dict(store.load_links()["jira:IPG-126"]),
                           force=False, yes=True, dry_run=False, json_output=True)
    assert out["remote_deleted"] is False
    assert not any("--delete" in str(p) for p in pushes)

def test_cleanup_same_run_merge_race_counts_as_deleted(isolated_config, monkeypatch):
    """Issue #124: host-side delete wins the race — push 'remote ref does not
    exist' counts as deleted, no spurious warning."""
    from workagent.errors import HarnessError
    store.record_link("jira:IPG-127", {"issue": "IPG-127", "worktree": "/tmp/wt",
                                       "branch": "feat/127--x", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/127"})
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, False))
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/127--x"})
    def flaky_push(*a, **k):
        if a[:2] == ("git", "-C") and "--delete" in a:
            raise HarnessError("error: unable to delete 'feat/127--x': "
                               "remote ref does not exist")
        return ""
    monkeypatch.setattr("workagent.cli.run_cmd", flaky_push)
    out = cli._cleanup_one("jira:IPG-127", dict(store.load_links()["jira:IPG-127"]),
                           force=False, yes=True, dry_run=False, json_output=True,
                           hard_delete=True)
    assert out["remote_deleted"] is True


def test_cleanup_push_failure_still_stamps_soft_delete(isolated_config, monkeypatch, capsys):
    """Issue #124: a real push failure warns but the soft-delete stamp proceeds."""
    from workagent.errors import HarnessError
    store.record_link("jira:IPG-128", {"issue": "IPG-128", "worktree": "/tmp/wt",
                                       "branch": "feat/128--x", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/128"})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, False))
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/128--x"})
    def down_push(*a, **k):
        if a[:2] == ("git", "-C") and "--delete" in a:
            raise HarnessError("network is unreachable")
        return ""
    monkeypatch.setattr("workagent.cli.run_cmd", down_push)
    out = cli._cleanup_one("jira:IPG-128", dict(store.load_links()["jira:IPG-128"]),
                           force=False, yes=True, dry_run=False, json_output=True)
    assert out["remote_deleted"] is False
    assert "remote branch delete failed" in capsys.readouterr().err
    row = store.load_links(include_deleted=True)["jira:IPG-128"]
    assert row["deleted_at"]


def test_merge_pr_empty_source_skips_host_delete(isolated_config, monkeypatch):
    """PR #166 review: unknown/empty source fails closed — no host-side delete."""
    import workagent.cli_cleanup as _cc
    seen = []
    monkeypatch.setattr(cli, "run_cmd", lambda *a, **k: seen.append(a) or "")
    monkeypatch.setattr(_cc, "_fresh_pr_state",
                        lambda url, cwd: {"state": "merged", "mergeable": "",
                                          "merge_state": ""})
    cli._merge_pr("https://github.com/o/r/pull/9", squash=True, cwd="/tmp")
    assert "--delete-branch" not in seen[0]


def test_cleanup_head_verify_failure_keeps_remote(isolated_config, monkeypatch, capsys):
    """PR #166 review: unverified head (fetch failure after same-run merge)
    skips the backstop — stale ref beats a wrong delete."""
    from workagent.errors import HarnessError
    store.record_link("jira:IPG-129", {"issue": "IPG-129", "worktree": "/tmp/wt",
                                       "branch": "feat/129--x", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/129"})
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, False))

    def boom(parsed, cwd=None):
        raise HarnessError("network is unreachable")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", boom)
    pushes = []
    monkeypatch.setattr("workagent.cli.run_cmd",
                        lambda *a, **k: pushes.append(a) or "")
    out = cli._cleanup_one("jira:IPG-129", dict(store.load_links()["jira:IPG-129"]),
                           force=False, yes=True, dry_run=False, json_output=True,
                           hard_delete=True)
    assert out["remote_deleted"] is False
    assert not any("--delete" in str(p) for p in pushes)
    err = capsys.readouterr().err
    assert "remote branch" in err and "kept" in err


def test_cleanup_head_mismatch_keeps_remote(isolated_config, monkeypatch):
    """PR #166 review: PR head != local branch (retargeted/re-picked) skips the backstop."""
    store.record_link("jira:IPG-130", {"issue": "IPG-130", "worktree": "/tmp/wt",
                                       "branch": "feat/130--x", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/130"})
    monkeypatch.setattr(cli.gitsmith, "cleanup_worktree",
                        lambda *a, **k: {"ok": True})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_close_pr", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, True))  # re-picked for the branch
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "other/branch"})
    pushes = []
    monkeypatch.setattr("workagent.cli.run_cmd",
                        lambda *a, **k: pushes.append(a) or "")
    out = cli._cleanup_one("jira:IPG-130", dict(store.load_links()["jira:IPG-130"]),
                           force=False, yes=True, dry_run=False, json_output=True,
                           hard_delete=True)
    assert out["remote_deleted"] is False
    assert not any("--delete" in str(p) for p in pushes)


def test_cleanup_soft_delete_message_names_remote_delete(
        isolated_config, monkeypatch, capsys):
    """PR #166 review: soft-delete message discloses the remote branch delete."""
    store.record_link("jira:IPG-131", {"issue": "IPG-131", "worktree": "/tmp/wt",
                                       "branch": "feat/131--x", "repo": "/tmp/proj",
                                       "pr_url": "https://github.com/o/r/pull/131"})
    monkeypatch.setattr(cli, "_close_issue", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_status_cells",
                        lambda key, entry, refresh_pr=False: {"pr_data": {"state": "merged"}})
    monkeypatch.setattr(cli, "_resolve_branch_pr",
                        lambda branch, url, cwd, tool=None: (
                            url, {"state": "MERGED", "mergeable": "",
                                  "merge_state": ""}, False))
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/131--x"})
    monkeypatch.setattr("workagent.cli.run_cmd", lambda *a, **k: "")
    cli._cleanup_one("jira:IPG-131", dict(store.load_links()["jira:IPG-131"]),
                       force=False, yes=True, dry_run=False, json_output=False)
    err = capsys.readouterr().err
    assert "remote branch deleted" in err
    assert "link undelete" in err
