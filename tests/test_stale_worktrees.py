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


def _backdate_worktree(wt_path: Path, days: int) -> None:
    """Backdate both worktree dir/pointer and its resolved gitdir metadata."""
    old_ts = os.path.getmtime(wt_path) - days * 86400
    targets = [wt_path, wt_path / ".git"]
    from workagent.cli_cleanup_gc import _resolve_linked_gitdir
    gitdir = _resolve_linked_gitdir(wt_path)
    if gitdir is not None:
        targets.extend([gitdir / "index", gitdir / "HEAD", gitdir / "logs" / "HEAD"])
    for target in targets:
        if target.exists():
            os.utime(target, (old_ts, old_ts))


def test_prune_stale_worktrees_respects_min_age_days(tmp_path):
    repo = _init_repo(tmp_path / "repo")
    store.save_config({"repos": {"demo": {"path": str(repo)}}})

    recent_wt = _add_wt(repo, tmp_path / "wt-recent", "feat/recent")
    res = prune_stale_worktrees(min_age_days=7)
    assert len(res) == 1
    assert res[0]["status"] == "skipped:recent"
    assert recent_wt.exists()

    # Backdate mtime by 10 days (including gitdir metadata)
    _backdate_worktree(recent_wt, 10)

    res2 = prune_stale_worktrees(min_age_days=7)
    assert len(res2) == 1
    assert res2[0]["status"] == "removed"
    assert not recent_wt.exists()


def test_prune_stale_worktrees_treats_recent_commit_in_old_worktree_as_recent(tmp_path):
    repo = _init_repo(tmp_path / "repo")
    store.save_config({"repos": {"demo": {"path": str(repo)}}})

    active_wt = _add_wt(repo, tmp_path / "wt-active", "feat/active")
    _backdate_worktree(active_wt, 10)

    # A new commit in a subdirectory updates gitdir HEAD/index/logs even if
    # top-level wt_path and `.git` pointer retain their old mtimes.
    sub = active_wt / "sub"
    sub.mkdir()
    (sub / "file.txt").write_text("work\n")
    _git(active_wt, "add", "sub/file.txt")
    _git(active_wt, "commit", "-m", "recent work")
    old_ts = os.path.getmtime(active_wt) - 10 * 86400
    os.utime(active_wt, (old_ts, old_ts))
    os.utime(active_wt / ".git", (old_ts, old_ts))

    res = prune_stale_worktrees(min_age_days=7)
    assert len(res) == 1
    assert res[0]["status"] == "skipped:recent"
    assert active_wt.exists()


def test_destroy_deleted_also_cleans_associated_stale_worktrees(tmp_path, monkeypatch):
    repo = _init_repo(tmp_path / "repo")
    store.save_config({"repos": {"demo": {"path": str(repo)}}})

    deleted_wt_1 = _add_wt(repo, tmp_path / "wt-del-1", "feat/del-1")
    store.record_link("demo:del-1", {"branch": "feat/del-1",
                      "worktree": str(deleted_wt_1), "repo": str(repo)})
    store.soft_delete_worktree("demo:del-1")

    deleted_wt_2 = _add_wt(repo, tmp_path / "wt-del-2", "feat/del-2")
    store.record_link("demo:del-2", {"branch": "feat/del-2",
                      "worktree": str(deleted_wt_2), "repo": str(repo)})
    store.soft_delete_worktree("demo:del-2")

    # Prunable worktree (always cleaned) + aged stale worktree (cleaned) + recent manual worktree (preserved)
    prunable_wt = _add_wt(repo, tmp_path / "wt-prunable", "feat/prunable")
    shutil.rmtree(prunable_wt)
    old_stale_wt = _add_wt(repo, tmp_path / "wt-old-stale", "feat/old-stale")
    _backdate_worktree(old_stale_wt, 10)
    recent_manual_wt = _add_wt(repo, tmp_path / "wt-recent-manual", "feat/recent-manual")

    # Dry-run includes stale worktrees in would_remove without mutating
    dry_rows = destroy_deleted(["demo:del-1", "demo:del-2"], dry_run=True, include_report=True)
    all_would = [item for r in dry_rows for item in r["would_remove"]]
    assert any(f"stale worktree {prunable_wt}" in item for item in all_would)
    assert any(f"stale worktree {old_stale_wt}" in item for item in all_would)
    assert not any(f"stale worktree {recent_manual_wt}" in item for item in all_would)
    assert old_stale_wt.exists()

    # Bulk destroy deduplicates per-repo pruning and preserves recent manual worktrees
    prune_calls: list[str] = []
    import workagent.cli_cleanup_gc as _gc
    orig_prune = _gc.prune_stale_worktrees

    def _spy_prune(**kwargs):
        prune_calls.append(str(kwargs.get("repo_filter")))
        return orig_prune(**kwargs)

    monkeypatch.setattr(_gc, "prune_stale_worktrees", _spy_prune)
    rows = destroy_deleted(["demo:del-1", "demo:del-2"], include_report=True)
    assert [r["status"] for r in rows] == ["destroyed", "destroyed"]
    assert len(prune_calls) == 1
    assert not deleted_wt_1.exists()
    assert not deleted_wt_2.exists()
    assert not old_stale_wt.exists()
    assert recent_manual_wt.exists()
    all_removed = [item for r in rows for item in r["removed"]]
    assert not (repo / ".git" / "worktrees" / "wt-prunable").exists()
    assert any(f"stale worktree {old_stale_wt}" in item for item in all_removed)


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
