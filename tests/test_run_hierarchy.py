"""Tests for parent_run_id & step_index run hierarchy (issue #143 / T06)."""
from __future__ import annotations

import os
from pathlib import Path

from workagent import store_sqlite as sq
from workagent import web_runs as wr


def test_runs_parent_migration_and_on_delete_set_null(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    sq.init_db(db)
    parent_id = sq.insert_run(db, "flow", ["run", "ship", "IPG-1"], 0, state="finished")
    child_id = sq.insert_run(
        db, "start", ["IPG-1"], 0, state="finished",
        parent_run_id=parent_id, step_index=0,
    )
    row = sq.get_run(db, child_id)
    assert row is not None
    assert row["parent_run_id"] == parent_id
    assert row["step_index"] == 0

    listed = {r["id"]: r for r in sq.list_runs(db)}
    assert listed[child_id]["parent_run_id"] == parent_id
    assert listed[child_id]["step_index"] == 0

    # ON DELETE SET NULL preserves child when parent is deleted
    with sq.connect(db) as conn:
        conn.execute("DELETE FROM runs WHERE id = ?", (parent_id,))
    after = sq.get_run(db, child_id)
    assert after is not None
    assert after["parent_run_id"] is None


def test_insert_run_reads_parent_env_and_ignores_missing_parent(tmp_path: Path, monkeypatch) -> None:
    db = tmp_path / "state.db"
    sq.init_db(db)
    parent_id = sq.insert_run(db, "flow", ["run", "ship", "IPG-1"], None, state="running")
    monkeypatch.setenv("WORKAGENT_PARENT_RUN_ID", str(parent_id))
    monkeypatch.setenv("WORKAGENT_STEP_INDEX", "2")
    child_id = sq.insert_run(db, "review", ["IPG-1"], 0, state="finished")
    row = sq.get_run(db, child_id)
    assert row is not None
    assert row["parent_run_id"] == parent_id
    assert row["step_index"] == 2

    # Nonexistent parent in env must not raise IntegrityError
    monkeypatch.setenv("WORKAGENT_PARENT_RUN_ID", "999999")
    orphan_id = sq.insert_run(db, "sync", ["IPG-1"], 0, state="finished")
    orphan = sq.get_run(db, orphan_id)
    assert orphan is not None
    assert orphan["parent_run_id"] is None


def test_persisted_summary_serializes_parent_and_step(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    sq.init_db(db)
    parent_id = sq.insert_run(db, "flow", ["run", "ship", "IPG-1"], 0, state="finished")
    child_id = sq.insert_run(
        db, "start", ["IPG-1"], 0, state="finished",
        parent_run_id=parent_id, step_index=1,
    )
    row = sq.get_run(db, child_id)
    assert row is not None
    summary = wr._persisted_summary(row)
    assert summary["parent_run_id"] == f"db-{parent_id}"
    assert summary["step_index"] == 1


def test_insert_child_backfills_parent_worktree_ref(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at) "
            "VALUES ('wt-1', '/tmp/wt-1', 'feat/1', 'r1', '2026-12-17T00:00:00Z')"
        )
    parent_id = sq.insert_run(db, "flow", ["run", "tpl", "gh#1"], None, state="running")
    assert sq.get_run(db, parent_id)["worktree_ref"] == ""

    sq.insert_run(
        db, "start", ["wt-1"], 0,
        worktree_ref="wt-1", parent_run_id=parent_id, step_index=0,
    )
    parent = sq.get_run(db, parent_id)
    assert parent is not None
    assert parent["worktree_ref"] == "wt-1"
    assert wr._persisted_summary(parent)["worktree_ref"] == "wt-1"


def test_insert_child_does_not_backfill_review_all_parent(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at) "
            "VALUES ('wt-1', '/tmp/wt-1', 'feat/1', 'r1', '2026-12-17T00:00:00Z')"
        )
    parent_id = sq.insert_run(db, "review", ["--all"], None, state="running")
    sq.insert_run(
        db, "review", ["wt-1"], 0,
        worktree_ref="wt-1", parent_run_id=parent_id,
    )
    assert sq.get_run(db, parent_id)["worktree_ref"] == ""


def test_migrate_backfill_parent_worktree_ref(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at) "
            "VALUES ('wt-1', '/tmp/wt-1', 'feat/1', 'r1', '2026-12-17T00:00:00Z'),"
            "       ('wt-2', '/tmp/wt-2', 'feat/2', 'r1', '2026-12-17T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO runs (command, args, created_at, state, worktree_ref) "
            "VALUES ('flow', '[\"run\"]', '2026-12-17T00:00:00Z', 'finished', NULL)"
        )
        single_parent = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO runs (command, args, created_at, state, worktree_ref, parent_run_id) "
            "VALUES ('start', '[]', '2026-12-17T00:00:01Z', 'finished', 'wt-1', ?)",
            (single_parent,),
        )
        conn.execute(
            "INSERT INTO runs (command, args, created_at, state, worktree_ref) "
            "VALUES ('review', '[\"--all\"]', '2026-12-17T00:00:00Z', 'finished', NULL)"
        )
        multi_parent = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO runs (command, args, created_at, state, worktree_ref, parent_run_id) "
            "VALUES ('review', '[]', '2026-12-17T00:00:01Z', 'finished', 'wt-1', ?),"
            "       ('review', '[]', '2026-12-17T00:00:02Z', 'finished', 'wt-2', ?)",
            (multi_parent, multi_parent),
        )
        sq._migrate_backfill_parent_worktree_ref(conn)

    assert sq.get_run(db, single_parent)["worktree_ref"] == "wt-1"
    assert sq.get_run(db, multi_parent)["worktree_ref"] == ""
