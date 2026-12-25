"""Tests for store_tool_bugs schema migrations, CRUD, and guardrail queries."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from workagent import store, store_flows, store_pipelines, store_sqlite, store_tool_bugs


def test_tool_bugs_migration_and_cdc_trigger(isolated_config):
    db = store_sqlite.db_path()
    store_sqlite.init_db(db)
    seq_before = store_sqlite.latest_change_seq(db)
    bug = store_tool_bugs.create_tool_bug(
        tool_name="Gitsmith",
        title="crash on empty branch",
        fingerprint="gitsmith:wt:empty_branch",
        target_repo="ynsr/gitsmith",
        category="tool_bug",
        confidence="high",
        status="filed",
        issue_url="https://github.com/ynsr/gitsmith/issues/12",
        issue_number=12,
        issue_ref="github:ynsr/gitsmith#12",
        pipeline_id="pipe_abcd",
        pipeline_item_id="item_1",
        db=db,
    )
    assert bug["id"].startswith("bug_")
    assert bug["tool_name"] == "gitsmith"
    assert bug["issue_number"] == 12
    assert bug["auto_fix_requested"] is False

    changes = store_sqlite.read_change_log(db, after_seq=seq_before)
    assert any(c.get("table", c.get("table_name")) == "tool_bugs" and c.get("row_key") == bug["id"] for c in changes)

    updated = store_tool_bugs.update_tool_bug(
        bug["id"], status="commented", auto_fix_requested=True, db=db
    )
    assert updated is not None
    assert updated["status"] == "commented"
    assert updated["auto_fix_requested"] is True
    assert store_tool_bugs.get_tool_bug(bug["id"], db=db)["status"] == "commented"
    assert len(store_tool_bugs.list_tool_bugs_for_pipeline("pipe_abcd", db=db)) == 1


def test_tool_bug_config_defaults_and_merge(isolated_config):
    cfg = store.tool_bug_config()
    assert cfg["auto_fix_enabled"] is False
    assert cfg["max_issues_per_24h"] == 5
    assert cfg["max_concurrent_auto_fix"] == 2
    assert cfg["tool_repos"] == {}
    assert cfg["auto_fix_allowlist"] == []

    raw = store.load_config()
    raw["tool_bug"] = {
        "auto_fix_enabled": True,
        "max_issues_per_24h": 10,
        "tool_repos": {"mytool": "org/mytool"},
    }
    store.save_config(raw)
    merged = store.tool_bug_config()
    assert merged["auto_fix_enabled"] is True
    assert merged["max_issues_per_24h"] == 10
    assert merged["max_concurrent_auto_fix"] == 2
    assert merged["tool_repos"] == {"mytool": "org/mytool"}


def test_pipeline_auto_fix_tool_bugs_column(isolated_config):
    db = store_sqlite.db_path()
    pipe = store_pipelines.create_pipeline(
        name="p1",
        spec={},
        waves=[],
        items=[],
        edges=[],
        auto_fix_tool_bugs=True,
        db=db,
    )
    assert pipe["auto_fix_tool_bugs"] is True
    fetched = store_pipelines.get_pipeline(pipe["id"], db=db)
    assert fetched is not None
    assert fetched["auto_fix_tool_bugs"] is True


def test_count_filed_last_24h_excludes_old_and_comments(isolated_config):
    db = store_sqlite.db_path()
    now = datetime.now(timezone.utc)
    store_tool_bugs.create_tool_bug(
        tool_name="workagent", title="t1", fingerprint="f1", status="filed",
        created_at=(now - timedelta(hours=1)).isoformat(), db=db,
    )
    store_tool_bugs.create_tool_bug(
        tool_name="workagent", title="t2", fingerprint="f2", status="commented",
        created_at=(now - timedelta(hours=1)).isoformat(), db=db,
    )
    store_tool_bugs.create_tool_bug(
        tool_name="workagent", title="t3", fingerprint="f3", status="filed",
        created_at=(now - timedelta(hours=25)).isoformat(), db=db,
    )
    assert store_tool_bugs.count_filed_last_24h(now=now, db=db) == 1


def test_active_auto_fix_flows_duplicate_and_recursion_detection(isolated_config, monkeypatch):
    db = store_sqlite.db_path()
    store_sqlite.init_db(db)
    flow = store_flows.create_flow(
        template_label="_inline",
        worktree_ref="",
        repo_snapshot={"launch_ref": "github:ynsr/gitsmith#42"},
        origin="auto_fix_tool_bug",
        source_bug_id="bug_abc123",
        db=db,
    )
    assert flow["origin"] == "auto_fix_tool_bug"
    assert flow["source_bug_id"] == "bug_abc123"
    assert store_tool_bugs.count_active_auto_fix_flows(db=db) == 1

    dup = store_tool_bugs.find_active_auto_fix_for_issue("github:ynsr/gitsmith#42", db=db)
    assert dup is not None
    assert dup["kind"] == "flow"
    assert dup["flow_id"] == flow["id"]

    # Direct flow_id recursion detection
    assert store_tool_bugs.is_auto_fix_origin(flow_id=flow["id"], db=db) == "bug_abc123"

    # Run -> flow_id recursion detection
    run_id = store_sqlite.insert_run(db, "start", ["github:ynsr/gitsmith#42"], None, flow_id=flow["id"])
    assert store_tool_bugs.is_auto_fix_origin(run_id=run_id, db=db) == "bug_abc123"

    # Nested child run (flow_id NULL, parent_run_id -> run_id) recursion detection
    child_run_id = store_sqlite.insert_run(db, "review", ["github:ynsr/gitsmith#42"], None, parent_run_id=run_id)
    assert store_tool_bugs.is_auto_fix_origin(run_id=child_run_id, db=db) == "bug_abc123"

    # Env var recursion detection
    monkeypatch.setenv("WORKAGENT_AUTO_FIX_BUG_ID", "bug_env999")
    assert store_tool_bugs.is_auto_fix_origin(db=db) == "bug_env999"
    monkeypatch.delenv("WORKAGENT_AUTO_FIX_BUG_ID")

    # Done flow no longer counts as active
    store_flows.update_flow(db, flow["id"], status="done")
    assert store_tool_bugs.count_active_auto_fix_flows(db=db) == 0
    assert store_tool_bugs.find_active_auto_fix_for_issue("github:ynsr/gitsmith#42", db=db) is None
