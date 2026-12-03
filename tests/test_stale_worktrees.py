"""Tests for stale git worktree pruning, Destroy cleanup, CLI, and maintenance."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from workagent import cli, store
from workagent.cli_cleanup_gc import destroy_deleted, prune_stale_worktrees
from workagent.webapp import run_startup_maintenance

runner = CliRunner()


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    (path / "README.md").write_text("hello\n")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "init")
    return path


def _add_wt(repo: Path, wt_path: Path, branch: str) -> Path:
    _git(repo, "worktree", "add", "-b", branch, str(wt_path))
    return wt_path


def test_prune_stale_worktrees_removes_untracked_and_prunable(tmp_path):
    repo = _init_repo(tmp_path / "repo")
    store.save_config({"repos": {"demo": {"path": str(repo)}}})

    tracked_wt = _add_wt(repo, tmp_path / "wt-tracked", "feat/tracked")
    store.record_link("demo:tracked", {"branch": "feat/tracked",
                      "worktree": str(tracked_wt), "repo": str(repo)})

    stale_wt = _add_wt(repo, tmp_path / "wt-stale", "feat/stale")
    prunable_wt = _add_wt(repo, tmp_path / "wt-prunable", "feat/prunable")
    shutil.rmtree(prunable_wt)

    dirty_wt = _add_wt(repo, tmp_path / "wt-dirty", "feat/dirty")
    (dirty_wt / "untracked.txt").write_text("wip\n")

    # Dry-run reports without mutating
    dry = prune_stale_worktrees(dry_run=True)
    by_path = {r["path"]: r for r in dry}
    assert by_path[str(stale_wt)]["status"] == "dry-run"
    assert by_path[str(prunable_wt)]["status"] == "dry-run"
    assert by_path[str(dirty_wt)]["status"] == "skipped:dirty"
    assert str(tracked_wt) not in by_path
    assert stale_wt.exists()

    # Live run removes clean stale + prunes missing, preserves tracked and dirty
    res = prune_stale_worktrees()
    by_path = {r["path"]: r for r in res}
    assert by_path[str(stale_wt)]["status"] == "removed"
    assert by_path[str(prunable_wt)]["status"] == "pruned"
    assert by_path[str(dirty_wt)]["status"] == "skipped:dirty"
    assert not stale_wt.exists()
    assert tracked_wt.exists()
    assert dirty_wt.exists()

    # Force removes dirty too
    res_force = prune_stale_worktrees(force=True)
    by_path_f = {r["path"]: r for r in res_force}
    assert by_path_f[str(dirty_wt)]["status"] == "removed"
    assert not dirty_wt.exists()
    assert tracked_wt.exists()


def test_prune_stale_worktrees_respects_min_age_days(tmp_path):
    repo = _init_repo(tmp_path / "repo")
    store.save_config({"repos": {"demo": {"path": str(repo)}}})

    recent_wt = _add_wt(repo, tmp_path / "wt-recent", "feat/recent")
    res = prune_stale_worktrees(min_age_days=7)
    assert len(res) == 1
    assert res[0]["status"] == "skipped:recent"
    assert recent_wt.exists()

    # Backdate mtime by 10 days
    old_ts = os.path.getmtime(recent_wt) - 10 * 86400
    os.utime(recent_wt, (old_ts, old_ts))
    os.utime(recent_wt / ".git", (old_ts, old_ts))

    res2 = prune_stale_worktrees(min_age_days=7)
    assert len(res2) == 1
    assert res2[0]["status"] == "removed"
    assert not recent_wt.exists()


def test_destroy_deleted_also_cleans_associated_stale_worktrees(tmp_path):
    repo = _init_repo(tmp_path / "repo")
    store.save_config({"repos": {"demo": {"path": str(repo)}}})

    deleted_wt = _add_wt(repo, tmp_path / "wt-del", "feat/del")
    store.record_link("demo:del", {"branch": "feat/del",
                      "worktree": str(deleted_wt), "repo": str(repo)})
    store.soft_delete_worktree("demo:del")

    stale_wt = _add_wt(repo, tmp_path / "wt-stale", "feat/stale")

    rows = destroy_deleted(["demo:del"], include_report=True)
    assert rows[0]["status"] == "destroyed"
    assert not deleted_wt.exists()
    assert not stale_wt.exists()
    assert any(f"stale worktree {stale_wt}" in item for item in rows[0]["removed"])


def test_cli_link_prune_worktrees_json(tmp_path):
    repo = _init_repo(tmp_path / "repo")
    store.save_config({"repos": {"demo": {"path": str(repo)}}})
    stale_wt = _add_wt(repo, tmp_path / "wt-cli-stale", "feat/cli-stale")

    out = runner.invoke(cli.app, ["link", "prune-worktrees", "--dry-run", "--json"])
    assert out.exit_code == 0, out.output
    data = json.loads(out.stdout)
    assert any(r["path"] == str(stale_wt) and r["status"] == "dry-run"
               for r in data["results"])
    assert stale_wt.exists()

    out2 = runner.invoke(cli.app, ["link", "prune-worktrees", "--json"])
    assert out2.exit_code == 0, out2.output
    data2 = json.loads(out2.stdout)
    assert any(r["path"] == str(stale_wt) and r["status"] == "removed"
               for r in data2["results"])
    assert not stale_wt.exists()


def test_run_startup_maintenance_includes_stale_worktrees(tmp_path, monkeypatch):
    from workagent.store_sqlite import db_path, init_db
    init_db(db_path())
    repo = _init_repo(tmp_path / "repo")
    add_res = runner.invoke(cli.app, ["repo", "add", "--name", "demo", "--path", str(repo), "--tracker", "github:org/demo", "--no-fetch"])
    assert add_res.exit_code == 0, add_res.output
    prunable_wt = _add_wt(repo, tmp_path / "wt-maint", "feat/maint")
    shutil.rmtree(prunable_wt)
    monkeypatch.setenv("WORKAGENT_STALE_WT_DAYS", "7")

    out = run_startup_maintenance()
    assert "stale_worktrees" in out
    assert any(r["path"] == str(prunable_wt) and r["status"] == "pruned"
               for r in out["stale_worktrees"])
