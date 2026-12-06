"""Regression tests for issue #255: failed flows must not remain in 'running' status."""
from __future__ import annotations

import os
import signal

import typer
from typer.testing import CliRunner

from workagent import store, store_flows as sf, store_sqlite as sq
from workagent.web_runs import Run, _mirror_run


def _setup_flow_env(monkeypatch, steps):
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod

    db = sq.db_path()
    sq.init_db(db)
    tpl = {"label": "t255", "name": "T255", "steps": steps}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {})
    monkeypatch.delenv("WORKAGENT_RUN_ID", raising=False)
    monkeypatch.delenv("WORKAGENT_PARENT_RUN_ID", raising=False)
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("wt-255", {}, None))
    return cli_mod, db


def test_step_typer_exit_marks_flow_failed(monkeypatch, isolated_config):
    """Example 1 (Flow 253): step calling _fail() raises typer.Exit(1) — flow must become failed."""
    cli_mod, db = _setup_flow_env(
        monkeypatch,
        [
            {"kind": "review", "config": {}},
            {"kind": "fix_comments", "config": {}},
            {"kind": "cleanup", "config": {}},
        ],
    )
    monkeypatch.setattr(cli_mod, "_run_review_step", lambda *a, **k: {"status": "reviewed"})

    def _boom_cleanup(*a, **k):
        raise typer.Exit(1)

    monkeypatch.setattr(cli_mod, "_run_cleanup_step", _boom_cleanup)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "t255", "wt-255", "--yes"])
    assert res.exit_code == 1

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "failed"
    assert flows[0]["current_step"] == 2
    assert flows[0]["step_results"][-1]["kind"] == "cleanup"
    assert flows[0]["step_results"][-1]["status"] == "failed"


def test_step_unexpected_exception_marks_flow_failed(monkeypatch, isolated_config):
    """Any unexpected exception in a step must mark both the step run and flow failed."""
    cli_mod, db = _setup_flow_env(monkeypatch, [{"kind": "sync", "config": {}}])

    def _boom_sync(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli_mod, "_run_sync_step", _boom_sync)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "t255", "wt-255", "--yes"])
    assert res.exit_code != 0

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "failed"
    assert flows[0]["step_results"][-1]["status"] == "failed"
    assert "RuntimeError" in flows[0]["step_results"][-1]["detail"]


def test_skip_steps_validation_error_does_not_leave_flow_running(monkeypatch, isolated_config):
    """Failure after status='running' is set (outside step loop) must not leave flow running."""
    cli_mod, _db = _setup_flow_env(monkeypatch, [{"kind": "sync", "config": {}}])
    runner = CliRunner()
    res = runner.invoke(
        cli_mod.app,
        ["flow", "run", "t255", "wt-255", "--yes", "--skip-steps", "99"],
    )
    assert res.exit_code != 0
    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "pending"


def test_sigterm_during_step_marks_flow_and_step_failed(monkeypatch, isolated_config):
    """Examples 2 & 3 (Flows 252, 178): SIGTERM during a step marks flow and step run failed."""
    cli_mod, db = _setup_flow_env(monkeypatch, [{"kind": "sync", "config": {}}])

    def _send_sigterm(*a, **k):
        os.kill(os.getpid(), signal.SIGTERM)
        return {"status": "ok"}

    monkeypatch.setattr(cli_mod, "_run_sync_step", _send_sigterm)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "t255", "wt-255", "--yes"])
    assert res.exit_code != 0

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "failed"

    runs = sq.list_runs(db, limit=20, include_deleted_worktrees=True)
    sync_runs = [r for r in runs if r["command"] == "sync"]
    assert len(sync_runs) == 1
    assert sync_runs[0]["state"] == "failed"


def test_web_mirror_run_reconciles_orphaned_running_flow_on_kill(isolated_config):
    """Defense-in-depth: if a web-launched flow process dies (e.g. SIGKILL/-15),
    _mirror_run marks any still-running child step runs and flow as failed."""
    db = sq.db_path()
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t255", worktree_ref="wt-255")
    sf.update_flow(db, flow["id"], status="running")

    parent_rid = sq.insert_run(
        db, "flow", ["run", "t255", "wt-255"], None,
        state="running", initiator_command="flow", session_type="flow",
    )
    child_rid = sq.insert_run(
        db, "start", ["wt-255"], None,
        state="running", initiator_command="start", session_type="start",
        flow_id=flow["id"], parent_run_id=parent_rid, step_index=0,
    )

    run = Run(
        id=f"db-{parent_rid}",
        command="flow",
        args=["run", "t255", "wt-255"],
        target="flow:t255:wt-255",
        db_run_id=parent_rid,
    )
    run.exit_code = -15
    run.state = "failed"

    _mirror_run(run)

    updated_flow = sf.get_flow(db, flow["id"], include_deleted_worktrees=True)
    assert updated_flow is not None
    assert updated_flow["status"] == "failed"

    updated_child = sq.get_run(db, child_rid, include_deleted_worktrees=True)
    assert updated_child is not None
    assert updated_child["state"] == "failed"
    assert updated_child["exit_code"] == -15
