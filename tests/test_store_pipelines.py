"""Tests for pipeline SQLite schema, CDC triggers, and store_pipelines CRUD."""
from __future__ import annotations

import pytest

from workagent import store
from workagent import store_sqlite as sq


def test_pipeline_schema_and_cdc_triggers():
    db = sq.db_path()
    sq.init_db(db)
    conn = sq.connect(db)
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for name in (
            "pipeline_templates",
            "pipelines",
            "pipeline_waves",
            "pipeline_items",
            "pipeline_edges",
        ):
            assert name in tables
        # Idempotent re-run
        sq._migrate_pipelines(conn)
        triggers = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        }
        for tbl in (
            "pipeline_templates",
            "pipelines",
            "pipeline_waves",
            "pipeline_items",
        ):
            assert f"trg_cdc_{tbl}_insert" in triggers
        assert sq._schema_current(db) is True
    finally:
        conn.close()


def test_pipeline_template_crud():
    spec = {
        "name": "demo",
        "waves": [
            {
                "name": "w0",
                "items": [
                    {"id": "a", "kind": "action", "action": "sync", "ref": "org/repo#1"}
                ],
            }
        ],
    }
    tpl = store.create_pipeline_template(name="Demo Pipe", spec=spec, description="test")
    assert tpl["label"] == "demo_pipe"
    assert store.get_pipeline_template("demo_pipe")["name"] == "Demo Pipe"
    assert len(store.list_pipeline_templates()) == 1
    updated = store.update_pipeline_template(
        "demo_pipe", name="Demo v2", new_label="demo_v2"
    )
    assert updated["label"] == "demo_v2"
    assert store.get_pipeline_template("demo_pipe") is None
    assert store.delete_pipeline_template("demo_v2") is True
    assert store.delete_pipeline_template("demo_v2") is False


def test_pipeline_crud_and_active_collisions():
    p1 = store.create_pipeline(
        name="p1",
        spec={"name": "p1", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "i1",
                "wave_index": 0,
                "kind": "action",
                "ref": "org/repo#1",
                "canonical_target": "github:org/repo#1",
                "repo_key": "repo",
                "spec_json": "{}",
            }
        ],
        edges=[],
    )
    assert p1["id"].startswith("pipe_")
    store.update_pipeline(p1["id"], status="running")
    hits = store.find_active_target_collisions(["github:org/repo#1"])
    assert len(hits) == 1 and hits[0]["pipeline_id"] == p1["id"]
    # Self-excluded
    assert (
        store.find_active_target_collisions(
            ["github:org/repo#1"], exclude_pipeline_id=p1["id"]
        )
        == []
    )
    # Terminal pipelines ignored
    store.update_pipeline(p1["id"], status="done")
    assert store.find_active_target_collisions(["github:org/repo#1"]) == []
    assert store.delete_pipeline(p1["id"]) is True


def test_delete_non_terminal_pipeline_raises():
    p = store.create_pipeline(
        name="active",
        spec={"name": "active", "waves": []},
        waves=[],
        items=[],
        edges=[],
    )
    store.update_pipeline(p["id"], status="running")
    with pytest.raises(store.PipelineConflictError):
        store.delete_pipeline(p["id"])


def test_pending_pipeline_triggers_active_collision():
    p = store.create_pipeline(
        name="pending-pipe",
        spec={"name": "pending-pipe", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "i1",
                "wave_index": 0,
                "kind": "action",
                "ref": "org/repo#9",
                "canonical_target": "github:org/repo#9",
                "repo_key": "repo",
                "spec_json": "{}",
            }
        ],
        edges=[],
    )
    assert p["status"] == "pending"
    hits = store.find_active_target_collisions(["github:org/repo#9"])
    assert len(hits) == 1 and hits[0]["pipeline_id"] == p["id"]


def test_schema_current_detects_missing_retry_columns(tmp_path):
    old_db = tmp_path / "old_state.db"
    sq.init_db(old_db)
    assert sq._schema_current(old_db) is True
    conn = sq.connect(old_db)
    try:
        conn.execute("ALTER TABLE pipeline_items DROP COLUMN retry_fresh")
        conn.commit()
    finally:
        conn.close()
    assert sq._schema_current(old_db) is False
    # Simulate a fresh process opening the older DB file
    sq._INIT_CACHE.pop(str(old_db), None)
    sq.init_db(old_db)
    assert sq._schema_current(old_db) is True
