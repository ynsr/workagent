"""Tests for the 2-level Flow/Run model, migration, and /api/activity (issue #413)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from workagent import store, store_flows as sf, store_sqlite as sq
from workagent.run_events_writer import DbEventWriter, FLOW_MARKER_PREFIX, STEP_MARKER_PREFIX
from workagent.webapp import create_app


def test_flow_run_and_resume_create_no_synthetic_wrapper_and_persist_flow_events(
    isolated_config: Path, monkeypatch,
) -> None:
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod

    db = sq.db_path()
    sq.init_db(db)
    wt_dir = isolated_config / "wt-413"
    wt_dir.mkdir()
    store.record_link("wt-413", {"branch": "wt-413", "worktree": str(wt_dir), "repo": "demo"})

    tpl = {
        "label": "two_step",
        "name": "Two Step",
        "steps": [
            {"kind": "sync", "config": {}},
            {"kind": "review", "config": {}},
        ],
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {"demo": {"path": str(wt_dir)}})
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("wt-413", {"repo": "demo", "worktree": str(wt_dir)}, None))

    def _sync_ok(*a, **k):
        print("sync step output line")
        return {"status": "ok"}

    fail_once = {"flag": True}

    def _review_step(*a, **k):
        print("review step output line")
        if fail_once["flag"]:
            fail_once["flag"] = False
            from workagent.errors import HarnessError
            raise HarnessError("transient review failure", exit_code=1)
        return {"status": "ok"}

    monkeypatch.setattr(cli_mod, "_run_sync_step", _sync_ok)
    monkeypatch.setattr(cli_mod, "_run_review_step", _review_step)

    runner = CliRunner()
    res1 = runner.invoke(cli_mod.app, ["flow", "run", "two_step", "wt-413"])
    assert res1.exit_code == 1

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    fid = flows[0]["id"]
    assert flows[0]["status"] == "failed"

    # Resume the failed flow
    res2 = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(fid)])
    assert res2.exit_code == 0, res2.output

    updated_flow = sf.get_flow(db, fid, include_deleted_worktrees=True)
    assert updated_flow is not None
    assert updated_flow["status"] == "done"

    # Zero synthetic command='flow' wrapper rows; all step runs have parent_run_id=None
    runs = sq.list_runs(db, limit=50, include_deleted_worktrees=True)
    assert [r for r in runs if r["command"] == "flow"] == []
    assert len(runs) == 3  # step 0 (sync), step 1 attempt 1 (failed), step 1 attempt 2 (ok)
    for r in runs:
        assert r["flow_id"] == fid
        assert r["parent_run_id"] is None

    # Step events persisted with run_id=step_rid and flow_id=fid
    all_flow_events = sq.list_flow_events(db, fid, limit=500)
    assert any("sync step output line" in ev["payload"] for ev in all_flow_events)
    assert any("review step output line" in ev["payload"] for ev in all_flow_events)


def test_db_event_writer_routes_flow_and_step_markers_in_two_level_mode(
    isolated_config: Path,
) -> None:
    db = sq.db_path()
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t", worktree_ref="")
    fid = flow["id"]
    step_rid = sq.insert_run(db, "sync", ["wt"], None, flow_id=fid, step_index=0, state="running")

    writer = DbEventWriter(db, run_id=None, flush_interval=60.0)
    assert writer.feed_line(f"{FLOW_MARKER_PREFIX}{fid}\n") is None
    assert writer.feed_line("flow-level banner\n") == "flow-level banner"
    assert writer.feed_line(f"{STEP_MARKER_PREFIX}{step_rid}\n") is None
    assert writer.feed_line("step-level log\n") == "step-level log"
    assert writer.feed_line(f"{STEP_MARKER_PREFIX}\n") is None
    assert writer.feed_line("post-step flow note\n") == "post-step flow note"
    writer.close()

    flow_only = sq.list_flow_events(db, fid, flow_only=True)
    assert [e["payload"] for e in flow_only] == ["flow-level banner", "post-step flow note"]
    assert all(e["run_id"] is None and e["flow_id"] == fid for e in flow_only)

    step_evs = sq.list_run_events(db, step_rid)
    assert [e["payload"] for e in step_evs] == ["step-level log"]
    assert step_evs[0]["run_id"] == step_rid
    assert step_evs[0]["flow_id"] == fid
    assert step_evs[0]["step_run_id"] == step_rid


def test_migration_backfills_flow_events_and_cleans_legacy_wrapper_rows(
    isolated_config: Path,
) -> None:
    db = sq.db_path()
    sq.init_db(db)

    # Simulate a legacy pre-v33 schema for run_events (run_id NOT NULL, no flow_id)
    with sq.connect(db) as conn:
        conn.execute("DROP TABLE run_events")
        conn.execute("""
            CREATE TABLE run_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
              step_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL,
              seq INTEGER NOT NULL,
              stream TEXT NOT NULL DEFAULT 'stdout',
              kind TEXT NOT NULL DEFAULT 'log',
              payload TEXT NOT NULL,
              created_at REAL NOT NULL,
              UNIQUE (run_id, seq))
        """)

    flow1 = sf.create_flow(db, template_label="legacy_ev", worktree_ref="")
    fid1 = flow1["id"]
    wrapper1 = sq.insert_run(
        db, "flow", ["run", "legacy_ev"], 0,
        session_type="flow", flow_id=fid1, state="finished",
        metadata={"origin": "cli-flow", "flow_id": fid1},
    )
    hook1 = sq.insert_run(
        db, "flow", ["pre_execution"], 0,
        session_type="flow_pre_execution", flow_id=fid1, parent_run_id=wrapper1, state="finished",
        metadata={"origin": "flow-hook", "flow_id": fid1},
    )
    step1 = sq.insert_run(
        db, "sync", ["wt"], 0,
        session_type="sync", flow_id=fid1, parent_run_id=wrapper1, step_index=0, state="finished",
        metadata={"origin": "flow-step"},
    )
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO run_events (run_id, step_run_id, seq, stream, kind, payload, created_at)"
            " VALUES (?, NULL, 0, 'system', 'step', 'legacy flow header', 100.0)",
            (wrapper1,),
        )
        conn.execute(
            "INSERT INTO run_events (run_id, step_run_id, seq, stream, kind, payload, created_at)"
            " VALUES (?, ?, 1, 'stdout', 'log', 'legacy step line', 101.0)",
            (wrapper1, step1),
        )

    # Second legacy flow with wrapper runs.output only (no run_events rows)
    flow2 = sf.create_flow(db, template_label="legacy_out", worktree_ref="")
    fid2 = flow2["id"]
    wrapper2 = sq.insert_run(
        db, "flow", ["run", "legacy_out"], 0,
        session_type="flow", flow_id=fid2, state="finished",
        output=["legacy output line 1", "legacy output line 2"],
        metadata={"origin": "cli-flow", "flow_id": fid2},
    )

    # Clear init cache and re-run init_db to trigger _migrate_flow_two_level_model
    with sq._INIT_LOCK:
        sq._INIT_CACHE.clear()
    sq.init_db(db)

    # Wrapper rows are gone; hook and step runs remain with parent_run_id=None
    assert sq.get_run(db, wrapper1, include_deleted_worktrees=True) is None
    assert sq.get_run(db, wrapper2, include_deleted_worktrees=True) is None
    h1 = sq.get_run(db, hook1, include_deleted_worktrees=True)
    s1 = sq.get_run(db, step1, include_deleted_worktrees=True)
    assert h1 is not None and h1["parent_run_id"] is None and h1["flow_id"] == fid1
    assert s1 is not None and s1["parent_run_id"] is None and s1["flow_id"] == fid1

    # Flow 1 events survived wrapper deletion without loss
    f1_only = sq.list_flow_events(db, fid1, flow_only=True)
    assert [e["payload"] for e in f1_only] == ["legacy flow header"]
    s1_evs = sq.list_run_events(db, step1)
    assert [e["payload"] for e in s1_evs] == ["legacy step line"]
    assert s1_evs[0]["flow_id"] == fid1

    # Flow 2 legacy runs.output was preserved as flow-level run_events
    f2_only = sq.list_flow_events(db, fid2, flow_only=True)
    assert [e["payload"] for e in f2_only] == ["legacy output line 1", "legacy output line 2"]

    # Idempotent on second run
    with sq._INIT_LOCK:
        sq._INIT_CACHE.clear()
    sq.init_db(db)
    assert len(sq.list_flow_events(db, fid1, flow_only=True)) == 1
    assert len(sq.list_flow_events(db, fid2, flow_only=True)) == 2


def test_api_activity_scoping_and_flow_events_and_cancel(isolated_config: Path) -> None:
    db = sq.db_path()
    sq.init_db(db)
    wt_dir = isolated_config / "wt-act"
    repo_dir = isolated_config / "repo-alpha"
    wt_dir.mkdir()
    repo_dir.mkdir()
    from workagent import repos as _repos
    _repos.register_repo("alpha", repo_dir, tracker_key="github:ynsr/alpha")
    store.record_link("wt-act", {"branch": "wt-act", "worktree": str(wt_dir), "repo": "alpha"})

    # 1. Worktree-scoped flow + step run (should appear as 1 flow item, not 2)
    f_wt = sf.create_flow(db, template_label="dev", worktree_ref="wt-act", repo_snapshot={"repo": "alpha"})
    sf.update_flow(db, f_wt["id"], status="done")
    sq.insert_run(db, "start", ["wt-act"], 0, worktree_ref="wt-act", flow_id=f_wt["id"], step_index=0, state="finished")
    sq.append_run_events(db, None, [{"payload": "flow header", "stream": "system", "kind": "step"}], flow_id=f_wt["id"])

    # 2. Worktree-scoped standalone run
    r_wt = sq.insert_run(db, "review", ["wt-act"], 0, worktree_ref="wt-act", state="finished")

    # 3. Repo-scoped standalone run (release alpha)
    r_repo = sq.insert_run(db, "release", ["alpha"], 0, state="finished", metadata={"repo": "alpha"})

    # 4. Repo-scoped flow (install alpha)
    f_repo = sf.create_flow(db, template_label="install", worktree_ref="", repo_snapshot={"repo": "alpha"})
    sf.update_flow(db, f_repo["id"], status="done")

    # 5. Message-scoped run
    r_msg = sq.insert_run(db, "message", ["custom-prompt", "m-99"], 0, state="finished", metadata={"message_id": "m-99"})

    # 6. Global running standalone run (doctor)
    import os
    r_global = sq.insert_run(db, "doctor", [], None, state="running", metadata={"pid": os.getpid()})

    # 7. Running flow (for cancel endpoint)
    f_run = sf.create_flow(db, template_label="live", worktree_ref="wt-act", repo_snapshot={"repo": "alpha"})
    sf.update_flow(db, f_run["id"], status="running")

    client = TestClient(create_app(isolated_config, "127.0.0.1", 8000, {"127.0.0.1", "testserver"}))

    # Worktree scope: 2 flows + 1 standalone run (step run NOT duplicated)
    res_wt = client.get("/api/activity?worktree=wt-act")
    assert res_wt.status_code == 200
    wt_ids = {it["id"] for it in res_wt.json()["items"]}
    assert wt_ids == {f"flow-{f_wt['id']}", f"flow-{f_run['id']}", f"db-{r_wt}"}

    # Repo scope: repo flow + repo release run only (no worktree items)
    res_repo = client.get("/api/activity?repo=alpha")
    assert res_repo.status_code == 200
    repo_ids = {it["id"] for it in res_repo.json()["items"]}
    assert repo_ids == {f"flow-{f_repo['id']}", f"db-{r_repo}"}
    assert res_repo.json()["active_count"] == 0

    # Message scope
    res_msg = client.get("/api/activity?message=m-99")
    assert res_msg.status_code == 200
    assert [it["id"] for it in res_msg.json()["items"]] == [f"db-{r_msg}"]

    # Active scope
    res_active = client.get("/api/activity?scope=active")
    assert res_active.status_code == 200
    assert {it["id"] for it in res_active.json()["items"]} == {f"db-{r_global}", f"flow-{f_run['id']}"}
    assert res_active.json()["active_count"] == 2

    # Sidebar scope: active items + global unscoped items
    res_sidebar = client.get("/api/activity?scope=sidebar")
    assert res_sidebar.status_code == 200
    assert {it["id"] for it in res_sidebar.json()["items"]} == {f"db-{r_global}", f"flow-{f_run['id']}"}

    # Flow events endpoint
    res_ev = client.get(f"/api/flows/{f_wt['id']}/events?flow_only=true")
    assert res_ev.status_code == 200
    assert [e["payload"] for e in res_ev.json()["events"]] == ["flow header"]

    # Flow cancel endpoint
    res_cancel = client.post(f"/api/flows/{f_run['id']}/cancel")
    assert res_cancel.status_code == 200
    assert res_cancel.json()["flow_id"] == f_run["id"]
    assert sf.get_flow(db, f_run["id"], include_deleted_worktrees=True)["status"] == "failed"

    # Cancelling a non-running flow returns 409
    assert client.post(f"/api/flows/{f_wt['id']}/cancel").status_code == 409
    assert client.post("/api/flows/999999/cancel").status_code == 404


def test_cancel_flow_live_registry_run_does_not_deadlock(isolated_config: Path, monkeypatch) -> None:
    from workagent.web_runs import Registry, Run, cancel_flow

    db = sq.db_path()
    sq.init_db(db)
    flow = sf.create_flow(
        db,
        template_label="live-web",
        worktree_ref="",
        repo_snapshot={"web_run_id": "web-live-1"},
    )
    sf.update_flow(db, flow["id"], status="running")

    class _FakeProc:
        pid = 999999
        def poll(self):
            return None
        def wait(self, timeout=None):
            return -15

    monkeypatch.setattr("os.killpg", lambda pid, sig: None)
    reg = Registry()
    live = Run(id="web-live-1", command="flow", args=["run", "live-web"], target="flow:live-web", argv=["flow", "run", "live-web"])
    live.state = "running"
    live.proc = _FakeProc()
    reg.runs["web-live-1"] = live

    state = cancel_flow(flow["id"], reg)
    assert state == "cancelled"
    assert sf.get_flow(db, flow["id"], include_deleted_worktrees=True)["status"] == "failed"


def test_in_progress_flows_and_runs_visible_after_worktree_soft_delete(isolated_config: Path) -> None:
    """In-progress (running/paused) flows & runs stay visible when their worktree is soft-deleted (#436)."""
    import os

    db = sq.db_path()
    sq.init_db(db)
    wt_dir = isolated_config / "wt-436"
    wt_dir.mkdir()
    store.record_link("wt-436", {"branch": "wt-436", "worktree": str(wt_dir), "repo": "demo"})

    # 1. Running cleanup -> install flow (cleanup done, install currently running)
    f_running = sf.create_flow(
        db,
        template_label="cleanup-install",
        worktree_ref="wt-436",
        repo_snapshot={"repo": "demo"},
        effective_steps=[{"kind": "cleanup"}, {"kind": "install"}],
    )
    sf.update_flow(
        db,
        f_running["id"],
        status="running",
        current_step=1,
        step_results=[{"kind": "cleanup", "status": "ok"}],
    )
    sq.insert_run(
        db, "cleanup", ["wt-436"], 0,
        worktree_ref="wt-436", flow_id=f_running["id"], step_index=0, state="finished",
    )
    r_step_install = sq.insert_run(
        db, "install", ["demo"], None,
        worktree_ref="wt-436", flow_id=f_running["id"], step_index=1, state="running",
        metadata={"pid": os.getpid()},
    )

    # 2. Paused flow on the same worktree
    f_paused = sf.create_flow(
        db,
        template_label="cleanup-install-paused",
        worktree_ref="wt-436",
        repo_snapshot={"repo": "demo"},
        effective_steps=[{"kind": "cleanup"}, {"kind": "install"}],
    )
    sf.update_flow(db, f_paused["id"], status="paused", current_step=1)

    # 3. Terminal (done) flow on the same worktree
    f_done = sf.create_flow(
        db,
        template_label="old-done-flow",
        worktree_ref="wt-436",
        repo_snapshot={"repo": "demo"},
    )
    sf.update_flow(db, f_done["id"], status="done")

    # 4. Standalone runs on the same worktree: running, finished, failed
    r_running = sq.insert_run(
        db, "install", ["wt-436"], None,
        worktree_ref="wt-436", state="running", metadata={"pid": os.getpid()},
    )
    r_finished = sq.insert_run(
        db, "sync", ["wt-436"], 0,
        worktree_ref="wt-436", state="finished",
    )
    r_failed = sq.insert_run(
        db, "review", ["wt-436"], 1,
        worktree_ref="wt-436", state="failed",
    )
    # Child runs of r_running (one running, one finished) to exercise runs_by_parent
    r_child_running = sq.insert_run(
        db, "install", ["wt-436"], None,
        worktree_ref="wt-436", parent_run_id=r_running, state="running",
        metadata={"pid": os.getpid()},
    )
    r_child_finished = sq.insert_run(
        db, "sync", ["wt-436"], 0,
        worktree_ref="wt-436", parent_run_id=r_running, state="finished",
    )

    # Soft-delete the worktree (as cleanup does before install continues)
    store.soft_delete_worktree("wt-436")

    # Store layer: running & paused remain visible; terminal are hidden unless include_deleted_worktrees=True
    visible_flow_ids = {f["id"] for f in store.list_flows()}
    assert visible_flow_ids == {f_running["id"], f_paused["id"]}
    assert store.get_flow(f_running["id"]) is not None
    assert store.get_flow(f_paused["id"]) is not None
    assert store.get_flow(f_done["id"]) is None
    assert {f["id"] for f in store.list_flows(include_deleted_worktrees=True)} == {
        f_running["id"], f_paused["id"], f_done["id"],
    }

    visible_run_ids = {r["id"] for r in sq.list_runs(db)}
    assert r_running in visible_run_ids
    assert r_finished not in visible_run_ids
    assert r_failed not in visible_run_ids
    assert sq.get_run(db, r_running) is not None
    assert sq.get_run(db, r_finished) is None

    wt_run_ids = {r["id"] for r in sq.runs_for_worktree(db, "wt-436")}
    assert {r_step_install, r_running, r_child_running}.issubset(wt_run_ids)
    assert r_finished not in wt_run_ids
    assert r_failed not in wt_run_ids
    assert r_child_finished not in wt_run_ids
    assert {r_finished, r_failed, r_child_finished}.issubset(
        {r["id"] for r in sq.runs_for_worktree(db, "wt-436", include_deleted_worktrees=True)}
    )

    child_run_ids = {r["id"] for r in sq.runs_by_parent(db, r_running)}
    assert child_run_ids == {r_child_running}
    assert {r["id"] for r in sq.runs_by_parent(db, r_running, include_deleted_worktrees=True)} == {
        r_child_running, r_child_finished,
    }

    client = TestClient(create_app(isolated_config, "127.0.0.1", 8000, {"127.0.0.1", "testserver"}))

    expected_active = {
        f"flow-{f_running['id']}",
        f"flow-{f_paused['id']}",
        f"db-{r_running}",
    }

    # /api/activity (default, active, sidebar) all keep running + paused items visible
    for query in ("", "?scope=active", "?scope=sidebar"):
        res = client.get(f"/api/activity{query}")
        assert res.status_code == 200
        body = res.json()
        assert {it["id"] for it in body["items"]} == expected_active
        assert body["active_count"] == 3
        # Sort priority: running items before paused items
        statuses = [it["status"] for it in body["items"]]
        assert statuses == ["running", "running", "paused"]

    # With include_deleted=true while active, ordering is running > paused > terminal
    res_all_active = client.get("/api/activity?include_deleted=true")
    assert res_all_active.status_code == 200
    all_statuses = [it["status"] for it in res_all_active.json()["items"]]
    rank = {"running": 0, "paused": 1}
    assert [rank.get(s, 2) for s in all_statuses] == sorted(rank.get(s, 2) for s in all_statuses)

    # /api/flows and /api/runs also keep in-progress items visible without include_deleted
    flows_res = client.get("/api/flows")
    assert flows_res.status_code == 200
    assert {f["id"] for f in flows_res.json()["flows"]} == {f_running["id"], f_paused["id"]}

    runs_res = client.get("/api/runs")
    assert runs_res.status_code == 200
    run_api_ids = {r["id"] for r in runs_res.json()}
    assert f"db-{r_running}" in run_api_ids
    assert f"db-{r_finished}" not in run_api_ids
    assert f"db-{r_failed}" not in run_api_ids

    # Once all in-progress items reach terminal states, normal soft-deleted filtering hides them
    sf.update_flow(db, f_running["id"], status="done")
    sf.update_flow(db, f_paused["id"], status="failed")
    sq.finish_run(db, r_step_install, "finished", exit_code=0)
    sq.finish_run(db, r_running, "finished", exit_code=0)
    sq.finish_run(db, r_child_running, "finished", exit_code=0)

    res_after = client.get("/api/activity")
    assert res_after.status_code == 200
    assert res_after.json()["items"] == []
    assert res_after.json()["active_count"] == 0

    assert client.get("/api/flows").json()["flows"] == []
    assert client.get("/api/runs").json() == []

    # With include_deleted=true (or explicit worktree filter), terminal items reappear
    res_inc = client.get("/api/activity?include_deleted=true")
    assert res_inc.status_code == 200
    assert {it["id"] for it in res_inc.json()["items"]} == {
        f"flow-{f_running['id']}",
        f"flow-{f_paused['id']}",
        f"flow-{f_done['id']}",
        f"db-{r_running}",
        f"db-{r_finished}",
        f"db-{r_failed}",
    }
    assert res_inc.json()["active_count"] == 0

    res_wt = client.get("/api/activity?worktree=wt-436")
    assert res_wt.status_code == 200
    assert len(res_wt.json()["items"]) == 6
