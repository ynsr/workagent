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
    res = runner.invoke(cli_mod.app, ["flow", "run", "t255", "wt-255"])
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
    res = runner.invoke(cli_mod.app, ["flow", "run", "t255", "wt-255"])
    assert res.exit_code != 0

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "failed"
    assert flows[0]["step_results"][-1]["status"] == "failed"
    assert "RuntimeError" in flows[0]["step_results"][-1]["detail"]


def test_from_step_validation_error_does_not_leave_flow_running(monkeypatch, isolated_config):
    """Invalid --from-step on --resume fails fast without mutating flow status to running."""
    cli_mod, _db = _setup_flow_env(monkeypatch, [{"kind": "sync", "config": {}}])
    from workagent import store
    flow = store.create_flow(template_label="t255", worktree_ref="wt-255",
                             repo_snapshot={}, effective_steps=[{"kind": "sync", "config": {}}])
    runner = CliRunner()
    res = runner.invoke(
        cli_mod.app,
        ["flow", "run", "--resume", str(flow["id"]), "--from-step", "99"],
    )
    assert res.exit_code == 2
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
    res = runner.invoke(cli_mod.app, ["flow", "run", "t255", "wt-255"])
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


def test_supervisor_finalize_db_run_reconciles_flow_and_descendants(isolated_config):
    """Supervisor exit on a failed flow reconciles running child/grandchild runs and flow (#330)."""
    from workagent.run_supervised import _finalize_db_run

    db = sq.db_path()
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-330")
    sf.update_flow(db, flow["id"], status="running")

    parent_rid = sq.insert_run(
        db, "flow", ["run", "t330", "wt-330"], None,
        state="running", initiator_command="flow", session_type="flow",
        flow_id=flow["id"],
    )
    step_rid = sq.insert_run(
        db, "start", ["wt-330"], None,
        state="running", initiator_command="start", session_type="start",
        flow_id=flow["id"], parent_run_id=parent_rid, step_index=0,
        metadata={"origin": "flow-step"},
    )
    grandchild_rid = sq.insert_run(
        db, "start", ["wt-330"], None,
        state="running", initiator_command="start", session_type="start",
        flow_id=flow["id"], parent_run_id=step_rid,
    )

    _finalize_db_run(db, parent_rid, -9)

    assert sq.get_run(db, parent_rid, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, step_rid, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, step_rid, include_deleted_worktrees=True)["exit_code"] == -9
    assert sq.get_run(db, grandchild_rid, include_deleted_worktrees=True)["state"] == "failed"
    assert sf.get_flow(db, flow["id"], include_deleted_worktrees=True)["status"] == "failed"


def test_finalize_rehydrated_run_reconciles_already_failed_parent_flow(isolated_config):
    """If supervisor already marked parent failed, rehydrate still reconciles running flow/steps (#330)."""
    from workagent import run_store, web_runs
    from workagent.web_runs import Registry

    db = sq.db_path()
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-330")
    sf.update_flow(db, flow["id"], status="running")

    parent_rid = sq.insert_run(
        db, "flow", ["run", "t330", "wt-330"], 1,
        state="failed", initiator_command="flow", session_type="flow",
        flow_id=flow["id"],
        metadata={"origin": "web-run", "web_run_id": "rehyd330"},
    )
    step_rid = sq.insert_run(
        db, "review", ["wt-330"], None,
        state="running", initiator_command="review", session_type="review",
        flow_id=flow["id"], parent_run_id=parent_rid, step_index=0,
        metadata={"origin": "flow-step"},
    )
    d = run_store.new_run_dir("rehyd330")
    run_store.write_meta(d, {
        "command": "flow", "args": ["run", "t330", "wt-330"],
        "target": "flow:t330:wt-330", "created": 100.0,
        "db_run_id": parent_rid,
    })
    run_store.write_exit(d, 1)

    web_runs.rehydrate(Registry())

    assert sq.get_run(db, step_rid, include_deleted_worktrees=True)["state"] == "failed"
    assert sf.get_flow(db, flow["id"], include_deleted_worktrees=True)["status"] == "failed"


def test_rehydrate_reconciles_orphaned_web_flow_run_and_steps(isolated_config):
    """Orphaned web flow run (run_dir gone) reconciles parent, child step, and flow (#330)."""
    from workagent import web_runs
    from workagent.web_runs import Registry

    db = sq.db_path()
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-330")
    sf.update_flow(db, flow["id"], status="running")

    parent_rid = sq.insert_run(
        db, "flow", ["run", "t330", "wt-330"], None,
        state="running", initiator_command="flow", session_type="flow",
        flow_id=flow["id"],
        metadata={"origin": "web-run", "web_run_id": "gone330"},
    )
    step_rid = sq.insert_run(
        db, "cleanup", ["wt-330"], None,
        state="running", initiator_command="cleanup", session_type="cleanup",
        flow_id=flow["id"], parent_run_id=parent_rid, step_index=1,
        metadata={"origin": "flow-step"},
    )

    web_runs.rehydrate(Registry())

    assert sq.get_run(db, parent_rid, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, step_rid, include_deleted_worktrees=True)["state"] == "failed"
    assert sf.get_flow(db, flow["id"], include_deleted_worktrees=True)["status"] == "failed"


def test_reconcile_stale_flows_heals_pre255_and_terminal_flows(isolated_config):
    """Stale running flow whose linked runs are already terminal (including pre-#255 shape) becomes failed (#330)."""
    db = sq.db_path()
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-330")
    sf.update_flow(db, flow["id"], status="running")

    # Pre-#255 shape: parent web-run lacks flow_id; child step has flow_id.
    parent_rid = sq.insert_run(
        db, "flow", ["run", "t330", "wt-330"], 1,
        state="failed", initiator_command="flow", session_type="flow",
        metadata={"origin": "web-run", "web_run_id": "old330"},
    )
    step_rid = sq.insert_run(
        db, "sync", ["wt-330"], None,
        state="running", initiator_command="sync", session_type="sync",
        flow_id=flow["id"], parent_run_id=parent_rid, step_index=0,
        metadata={"origin": "flow-step"},
    )

    reconciled = sq.reconcile_stale_flows(db, active_web_ids=set())

    assert flow["id"] in reconciled
    assert sq.get_run(db, step_rid, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, step_rid, include_deleted_worktrees=True)["exit_code"] == 1
    assert sf.get_flow(db, flow["id"], include_deleted_worktrees=True)["status"] == "failed"


def test_reconcile_stale_flows_handles_dead_vs_live_cli_flow(isolated_config):
    """Dead cli-flow PID reconciles to failed; live cli-flow PID stays running (#330)."""
    db = sq.db_path()
    sq.init_db(db)

    dead_flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-dead")
    sf.update_flow(db, dead_flow["id"], status="running")
    dead_parent = sq.insert_run(
        db, "flow", ["run", "t330", "wt-dead"], None,
        state="running", initiator_command="flow", session_type="flow",
        flow_id=dead_flow["id"],
        metadata={"origin": "cli-flow", "flow_id": dead_flow["id"], "pid": 999999999, "pid_ticks": 1},
    )
    dead_step = sq.insert_run(
        db, "start", ["wt-dead"], None,
        state="running", initiator_command="start", session_type="start",
        flow_id=dead_flow["id"], parent_run_id=dead_parent, step_index=0,
        metadata={"origin": "flow-step"},
    )

    live_flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-live")
    sf.update_flow(db, live_flow["id"], status="running")
    live_parent = sq.insert_run(
        db, "flow", ["run", "t330", "wt-live"], None,
        state="running", initiator_command="flow", session_type="flow",
        flow_id=live_flow["id"],
        metadata={
            "origin": "cli-flow",
            "flow_id": live_flow["id"],
            "pid": os.getpid(),
            "pid_ticks": store._proc_start_ticks(os.getpid()),
        },
    )

    sq.reconcile_stale_flows(db, active_web_ids=set())

    assert sq.get_run(db, dead_parent, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, dead_step, include_deleted_worktrees=True)["state"] == "failed"
    assert sf.get_flow(db, dead_flow["id"], include_deleted_worktrees=True)["status"] == "failed"

    assert sq.get_run(db, live_parent, include_deleted_worktrees=True)["state"] == "running"
    assert sf.get_flow(db, live_flow["id"], include_deleted_worktrees=True)["status"] == "running"


def test_reconcile_stale_flows_zero_run_grace_period(isolated_config):
    """Zero-run running flows stay running within grace period and fail once stale (#330)."""
    db = sq.db_path()
    sq.init_db(db)

    fresh_flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-fresh")
    sf.update_flow(db, fresh_flow["id"], status="running")

    old_flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-old")
    sf.update_flow(db, old_flow["id"], status="running")
    with sq.connect(db) as conn:
        conn.execute(
            "UPDATE flows SET modified_at = ? WHERE id = ?",
            ("2020-01-01T00:00:00+00:00", old_flow["id"]),
        )

    reconciled = sq.reconcile_stale_flows(db, active_web_ids=set(), orphan_grace_seconds=60.0)

    assert old_flow["id"] in reconciled
    assert fresh_flow["id"] not in reconciled
    assert sf.get_flow(db, old_flow["id"], include_deleted_worktrees=True)["status"] == "failed"
    assert sf.get_flow(db, fresh_flow["id"], include_deleted_worktrees=True)["status"] == "running"


def test_web_mirror_run_reconciles_message_flow_command(isolated_config):
    """message flow run failing non-zero also reconciles its flow and step runs (#330)."""
    db = sq.db_path()
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t330", worktree_ref="wt-msg")
    sf.update_flow(db, flow["id"], status="running")

    parent_rid = sq.insert_run(
        db, "message", ["flow", "run", "t330", "wt-msg"], None,
        state="running", initiator_command="message", session_type="flow",
        flow_id=flow["id"],
    )
    child_rid = sq.insert_run(
        db, "start", ["wt-msg"], None,
        state="running", initiator_command="start", session_type="start",
        flow_id=flow["id"], parent_run_id=parent_rid, step_index=0,
        metadata={"origin": "flow-step"},
    )

    run = Run(
        id=f"db-{parent_rid}",
        command="message",
        args=["flow", "run", "t330", "wt-msg"],
        target="message:flow:t330",
        db_run_id=parent_rid,
    )
    run.exit_code = 1
    run.state = "failed"

    _mirror_run(run)

    assert sf.get_flow(db, flow["id"], include_deleted_worktrees=True)["status"] == "failed"
    assert sq.get_run(db, child_rid, include_deleted_worktrees=True)["state"] == "failed"


def test_api_flows_and_cli_flow_list_reconcile_stale_flows(isolated_config):
    """GET /api/flows and `workagent flow list` heal stale running flows without a restart (#330)."""
    from fastapi.testclient import TestClient
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    from workagent.webapp import create_app

    db = sq.db_path()
    sq.init_db(db)

    flow_api = sf.create_flow(db, template_label="t330", worktree_ref="wt-api")
    sf.update_flow(db, flow_api["id"], status="running")
    sq.insert_run(
        db, "flow", ["run", "t330", "wt-api"], 1,
        state="failed", initiator_command="flow", session_type="flow",
        flow_id=flow_api["id"],
    )

    client = TestClient(
        create_app(
            isolated_config,
            "127.0.0.1",
            3344,
            frozenset({"127.0.0.1", "localhost", "testserver"}),
        ),
        base_url="http://127.0.0.1:3344",
    )
    resp = client.get("/api/flows")
    assert resp.status_code == 200
    flows_body = resp.json()["flows"]
    by_id = {f["id"]: f for f in flows_body}
    assert by_id[flow_api["id"]]["status"] == "failed"

    # Also verify GET /api/status reconciles a newly-stale flow.
    flow_status = sf.create_flow(db, template_label="t330", worktree_ref="wt-status")
    sf.update_flow(db, flow_status["id"], status="running")
    sq.insert_run(
        db, "flow", ["run", "t330", "wt-status"], 1,
        state="failed", initiator_command="flow", session_type="flow",
        flow_id=flow_status["id"],
    )
    status_resp = client.get("/api/status")
    assert status_resp.status_code == 200
    assert sf.get_flow(db, flow_status["id"], include_deleted_worktrees=True)["status"] == "failed"

    # Also verify CLI `flow list` reconciles a newly-stale flow.
    flow_cli = sf.create_flow(db, template_label="t330", worktree_ref="wt-cli")
    sf.update_flow(db, flow_cli["id"], status="running")
    sq.insert_run(
        db, "flow", ["run", "t330", "wt-cli"], 1,
        state="failed", initiator_command="flow", session_type="flow",
        flow_id=flow_cli["id"],
    )
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "list", "--json"])
    assert res.exit_code == 0
    assert sf.get_flow(db, flow_cli["id"], include_deleted_worktrees=True)["status"] == "failed"

    # Also verify CLI `flow show` reconciles a newly-stale flow.
    flow_show = sf.create_flow(db, template_label="t330", worktree_ref="wt-show")
    sf.update_flow(db, flow_show["id"], status="running")
    sq.insert_run(
        db, "flow", ["run", "t330", "wt-show"], 1,
        state="failed", initiator_command="flow", session_type="flow",
        flow_id=flow_show["id"],
    )
    res_show = runner.invoke(cli_mod.app, ["flow", "show", str(flow_show["id"]), "--json"])
    assert res_show.exit_code == 0
    assert sf.get_flow(db, flow_show["id"], include_deleted_worktrees=True)["status"] == "failed"


def test_reconcile_dead_web_run_with_running_step_and_orphaned_grandchild(isolated_config):
    """Dead web-run with running flow-step and orphaned step with running grandchild both reconcile in one pass."""
    db = sq.db_path()
    sq.init_db(db)

    # 1. Dead web-run parent + still-running flow-step child.
    flow1 = sf.create_flow(db, template_label="t330", worktree_ref="wt-web-dead")
    sf.update_flow(db, flow1["id"], status="running")
    web_parent = sq.insert_run(
        db, "flow", ["run", "t330", "wt-web-dead"], 1,
        state="running", initiator_command="flow", session_type="flow",
        flow_id=flow1["id"],
        metadata={"origin": "web-run", "web_run_id": "web-dead-1"},
    )
    web_child = sq.insert_run(
        db, "start", ["t330"], 1,
        state="running", initiator_command="flow", session_type="start",
        parent_run_id=web_parent, flow_id=flow1["id"], step_index=0,
        metadata={"origin": "flow-step"},
    )

    # 2. Failed parent -> orphaned flow-step child -> still-running grandchild.
    flow2 = sf.create_flow(db, template_label="t330", worktree_ref="wt-grandchild")
    sf.update_flow(db, flow2["id"], status="running")
    dead_parent = sq.insert_run(
        db, "flow", ["run", "t330", "wt-grandchild"], 1,
        state="failed", initiator_command="flow", session_type="flow",
        flow_id=flow2["id"],
    )
    orphan_step = sq.insert_run(
        db, "start", ["t330"], 1,
        state="running", initiator_command="flow", session_type="start",
        parent_run_id=dead_parent, flow_id=flow2["id"], step_index=0,
        metadata={"origin": "flow-step"},
    )
    grandchild = sq.insert_run(
        db, "review", ["t330"], 1,
        state="running", initiator_command="flow", session_type="review",
        parent_run_id=orphan_step, flow_id=flow2["id"], step_index=1,
    )

    reconciled = sq.reconcile_stale_flows(db, active_web_ids=set())
    assert flow1["id"] in reconciled
    assert flow2["id"] in reconciled
    assert sq.get_run(db, web_parent, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, web_child, include_deleted_worktrees=True)["state"] == "failed"
    assert sf.get_flow(db, flow1["id"], include_deleted_worktrees=True)["status"] == "failed"
    assert sq.get_run(db, orphan_step, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, grandchild, include_deleted_worktrees=True)["state"] == "failed"
    assert sf.get_flow(db, flow2["id"], include_deleted_worktrees=True)["status"] == "failed"


def test_cli_flow_under_parent_run_id_creates_standalone_run_and_survives_reconcile(
    isolated_config, monkeypatch,
):
    """CLI flow launched with WORKAGENT_PARENT_RUN_ID creates its own cli-flow run and survives reconcile (#395)."""
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    from typer.testing import CliRunner

    db = sq.db_path()
    sq.init_db(db)
    store.record_link(
        "wt-395",
        {"branch": "wt-395", "worktree": str(db.parent / "wt-395"), "repo": "r395"},
    )
    orch_rid = sq.insert_run(
        db, "orchestrate", ["--prompt", "wave"], 0,
        state="finished", initiator_command="orchestrate",
    )
    tpl = {"label": "t395", "name": "T395", "steps": [{"kind": "sync", "config": {}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {})
    monkeypatch.delenv("WORKAGENT_RUN_ID", raising=False)
    monkeypatch.setenv("WORKAGENT_PARENT_RUN_ID", str(orch_rid))
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("wt-395", {}, None))

    observed: dict = {}

    def _sync_step(*a, **k):
        flows = store.list_flows(include_deleted_worktrees=True)
        fid = flows[0]["id"]
        runs = sq.list_runs(db, limit=20, include_deleted_worktrees=True)
        cli_flow_runs = [
            r for r in runs
            if isinstance(r.get("metadata"), dict) and r["metadata"].get("origin") == "cli-flow"
        ]
        step_runs = [
            r for r in runs
            if isinstance(r.get("metadata"), dict) and r["metadata"].get("origin") == "flow-step"
        ]
        reconciled = sq.reconcile_stale_flows(db, active_web_ids=set())
        observed["fid"] = fid
        observed["reconciled"] = reconciled
        observed["cli_flow_runs"] = cli_flow_runs
        observed["step_runs"] = step_runs
        observed["orch_after"] = sq.get_run(db, orch_rid, include_deleted_worktrees=True)
        if cli_flow_runs:
            observed["cli_flow_after"] = sq.get_run(
                db, cli_flow_runs[0]["id"], include_deleted_worktrees=True,
            )
        if step_runs:
            observed["step_after"] = sq.get_run(
                db, step_runs[0]["id"], include_deleted_worktrees=True,
            )
        observed["flow_after"] = sf.get_flow(db, fid, include_deleted_worktrees=True)
        return {"status": "ok"}

    monkeypatch.setattr(cli_mod, "_run_sync_step", _sync_step)

    res = CliRunner().invoke(cli_mod.app, ["flow", "run", "t395", "wt-395"])
    assert res.exit_code == 0, res.output

    assert len(observed["cli_flow_runs"]) == 1
    assert len(observed["step_runs"]) == 1
    cli_flow_row = observed["cli_flow_runs"][0]
    step_row = observed["step_runs"][0]

    # Standalone cli-flow row is linked under orchestrator run without hijacking orchestrator.flow_id.
    assert cli_flow_row["parent_run_id"] == orch_rid
    assert cli_flow_row["flow_id"] == observed["fid"]
    assert cli_flow_row["metadata"].get("pid") == os.getpid()
    assert observed["orch_after"]["flow_id"] is None

    # Step row is attached to standalone cli-flow row and carries live pid metadata.
    assert step_row["parent_run_id"] == cli_flow_row["id"]
    assert step_row["metadata"].get("pid") == os.getpid()

    # Mid-run reconcile_stale_flows must not mark either run or the flow as failed/cancelled.
    assert observed["fid"] not in observed["reconciled"]
    assert observed["cli_flow_after"]["state"] == "running"
    assert observed["step_after"]["state"] == "running"
    assert observed["step_after"]["exit_code"] is None
    assert observed["flow_after"]["status"] == "running"

    # After completion, both rows and flow finalize cleanly.
    final_cli = sq.get_run(db, cli_flow_row["id"], include_deleted_worktrees=True)
    final_step = sq.get_run(db, step_row["id"], include_deleted_worktrees=True)
    final_flow = sf.get_flow(db, observed["fid"], include_deleted_worktrees=True)
    assert final_cli["state"] == "finished" and final_cli["exit_code"] == 0
    assert final_step["state"] == "finished" and final_step["exit_code"] == 0
    assert final_flow["status"] == "done"


def test_reconcile_stale_flows_pass2_guards_live_pid_and_reaps_dead_pid(isolated_config):
    """Pass 2 never reaps live flow-step or cli-flow processes whose parent finished, but still reaps dead ones (#395)."""
    db = sq.db_path()
    sq.init_db(db)

    finished_orch = sq.insert_run(
        db, "orchestrate", [], 0,
        state="finished", initiator_command="orchestrate",
    )

    live_flow = sf.create_flow(db, template_label="t395", worktree_ref="wt-live-step")
    sf.update_flow(db, live_flow["id"], status="running")
    live_cli = sq.insert_run(
        db, "flow", ["run", "t395", "wt-live-step"], None,
        state="running", initiator_command="flow", session_type="flow",
        flow_id=live_flow["id"], parent_run_id=finished_orch,
        metadata={
            "origin": "cli-flow",
            "flow_id": live_flow["id"],
            "pid": os.getpid(),
            "pid_ticks": store._proc_start_ticks(os.getpid()),
        },
    )
    live_step = sq.insert_run(
        db, "start", ["wt-live-step"], None,
        state="running", initiator_command="start", session_type="start",
        flow_id=live_flow["id"], parent_run_id=finished_orch, step_index=0,
        metadata={
            "origin": "flow-step",
            "flow_id": live_flow["id"],
            "pid": os.getpid(),
            "pid_ticks": store._proc_start_ticks(os.getpid()),
        },
    )

    dead_flow = sf.create_flow(db, template_label="t395", worktree_ref="wt-dead-step")
    sf.update_flow(db, dead_flow["id"], status="running")
    dead_step = sq.insert_run(
        db, "start", ["wt-dead-step"], None,
        state="running", initiator_command="start", session_type="start",
        flow_id=dead_flow["id"], parent_run_id=finished_orch, step_index=0,
        metadata={
            "origin": "flow-step",
            "flow_id": dead_flow["id"],
            "pid": 999999999,
            "pid_ticks": 1,
        },
    )

    legacy_cli_flow = sf.create_flow(db, template_label="t395", worktree_ref="wt-legacy-cli")
    sf.update_flow(db, legacy_cli_flow["id"], status="running")
    legacy_cli = sq.insert_run(
        db, "flow", ["run", "t395", "wt-legacy-cli"], None,
        state="running", initiator_command="flow", session_type="flow",
        flow_id=legacy_cli_flow["id"], parent_run_id=finished_orch,
        metadata={"origin": "cli-flow", "flow_id": legacy_cli_flow["id"]},
    )

    reconciled = sq.reconcile_stale_flows(db, active_web_ids=set())

    assert live_flow["id"] not in reconciled
    assert sq.get_run(db, live_cli, include_deleted_worktrees=True)["state"] == "running"
    assert sq.get_run(db, live_step, include_deleted_worktrees=True)["state"] == "running"
    assert sf.get_flow(db, live_flow["id"], include_deleted_worktrees=True)["status"] == "running"

    assert dead_flow["id"] in reconciled
    assert sq.get_run(db, dead_step, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, dead_step, include_deleted_worktrees=True)["exit_code"] == -1
    assert sf.get_flow(db, dead_flow["id"], include_deleted_worktrees=True)["status"] == "failed"

    assert legacy_cli_flow["id"] in reconciled
    assert sq.get_run(db, legacy_cli, include_deleted_worktrees=True)["state"] == "failed"
    assert sq.get_run(db, legacy_cli, include_deleted_worktrees=True)["exit_code"] == -1
    assert sf.get_flow(db, legacy_cli_flow["id"], include_deleted_worktrees=True)["status"] == "failed"


def test_resolve_flow_notify_uri_falls_back_to_fallback_parent_run_id(monkeypatch):
    """_resolve_flow_notify_uri falls back to fallback_parent_run_id when parent_run_id has no URI (#395)."""
    from workagent.cli_flow_run import _resolve_flow_notify_uri

    monkeypatch.delenv("WORKAGENT_ORCHESTRATOR_URI", raising=False)
    calls: list[int] = []

    def _fake_resolve(rid: int) -> str:
        calls.append(rid)
        if rid == 202:
            return "agy://conv-orch-202"
        return ""

    monkeypatch.setattr("workagent.orchestrator_uri.resolve_orchestrator_uri_from_run", _fake_resolve)

    uri = _resolve_flow_notify_uri(None, parent_run_id=101, fallback_parent_run_id=202)
    assert uri == "agy://conv-orch-202"
    assert calls == [101, 202]
