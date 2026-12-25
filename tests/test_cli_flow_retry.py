"""Tests for failure_phase attribution, conversation_id forwarding, and two-mode flow recovery (#364)."""
from __future__ import annotations

import pytest

from workagent.errors import HarnessError


def test_action_pre_execution_failure_raises_phase_inside_flow(monkeypatch, tmp_path):
    from workagent import (
        cli_action,
        cli_flow_steps,
        release_gates,
        store,
        store_custom_actions as sca,
        store_sqlite as sq,
    )

    db = sq.db_path()
    sq.init_db(db)
    sca.create_action(db, name="PreFail", label="prefail", prompt="do it", pre_execution="exit 3")
    wt = tmp_path / "wt"
    wt.mkdir()
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    monkeypatch.setattr(cli_action.worktrees, "is_valid_worktree", lambda *a, **k: True)
    monkeypatch.setattr(
        release_gates,
        "run_repo_command",
        lambda *a, **k: (_ for _ in ()).throw(HarnessError("bad pre")),
    )
    monkeypatch.setenv("WORKAGENT_FLOW_ID", "1")

    with pytest.raises(HarnessError) as exc_info:
        cli_flow_steps._call(cli_action.action_run.__wrapped__, "prefail", "k1", launch=True, yes=True)
    assert exc_info.value.failure_phase == "pre_execution"


def test_action_post_execution_failure_raises_phase_inside_flow(monkeypatch, tmp_path):
    from workagent import (
        cli_action,
        cli_flow_steps,
        release_gates,
        store,
        store_custom_actions as sca,
        store_sqlite as sq,
    )

    db = sq.db_path()
    sq.init_db(db)
    sca.create_action(
        db,
        name="PostFail",
        label="postfail",
        prompt="",
        pre_execution="echo ok",
        post_execution="exit 4",
    )
    wt = tmp_path / "wt"
    wt.mkdir()
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    monkeypatch.setattr(cli_action.worktrees, "is_valid_worktree", lambda *a, **k: True)

    def _fake_gate(label, phase, *a, **k):
        if phase == "post-execution":
            raise HarnessError("bad post")
        return ""

    monkeypatch.setattr(release_gates, "run_repo_command", _fake_gate)
    monkeypatch.setenv("WORKAGENT_FLOW_ID", "1")

    with pytest.raises(HarnessError) as exc_info:
        cli_flow_steps._call(cli_action.action_run.__wrapped__, "postfail", "k1", launch=True, yes=True)
    assert exc_info.value.failure_phase == "post_execution"


def test_sync_handle_merge_conflict_tags_harness_phase(monkeypatch, tmp_path):
    from workagent import cli, cli_sync

    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr(cli, "_guard_harness", lambda *a, **k: None)
    monkeypatch.setattr(
        cli,
        "_run_harness",
        lambda *a, **k: (_ for _ in ()).throw(HarnessError("harness boom")),
    )
    with pytest.raises(HarnessError) as exc_info:
        cli_sync._handle_merge_conflict(
            "k1", str(wt), "feat/x", str(tmp_path / "state.db"), {}, yes=True,
        )
    assert exc_info.value.failure_phase == "harness"


def test_cleanup_default_harness_invoke_tags_harness_phase(monkeypatch, tmp_path):
    from workagent import cleanup_recovery as cr, cli_harness

    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr(cli_harness, "_guard_harness", lambda *a, **k: None)
    monkeypatch.setattr(
        cli_harness,
        "_run_harness",
        lambda *a, **k: (_ for _ in ()).throw(HarnessError("autofix boom")),
    )
    cfg = cr.RecoveryConfig(auto_fix_tests=True)
    with pytest.raises(HarnessError) as exc_info:
        cr._default_harness_invoke("k1", {"worktree": str(wt), "repo": "r", "branch": "feat/x"}, cfg, "fix tests")
    assert exc_info.value.failure_phase == "harness"


def test_adhoc_continue_run_forwards_conversation_id(monkeypatch, tmp_path):
    from workagent import cli_adhoc, cli_flow_steps, cli_harness, store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt"
    wt.mkdir()
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    monkeypatch.setattr(cli_adhoc.worktrees, "is_valid_worktree", lambda *a, **k: True)
    monkeypatch.setattr(cli_adhoc, "_guard_harness", lambda *a, **k: None)
    prev = sq.insert_run(
        db, "review", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", metadata={"conversation_id": "conv-123"},
    )
    captured = {}

    def _fake_run(hname, body, wt_dir, repo, no_tty, launch, run_result, *a, **k):
        captured["run_result"] = run_result

    monkeypatch.setattr(cli_adhoc, "_run_harness", _fake_run)
    cli_flow_steps._call(
        cli_adhoc.adhoc.__wrapped__, ["k1"],
        prompt="fix it", continue_run=prev, follow_up=True,
        harness="agy", run_mode="headless", yes=True,
    )
    assert captured["run_result"]["session_metadata"]["conversation_id"] == "conv-123"
