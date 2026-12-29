"""Unit and API tests for owner-aware orchestrator attach (issue #424)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from workagent import notify_service, store, store_flows, store_pipelines, store_sqlite as sq
from workagent.orchestrator_attach import initiate_and_attach_orchestrator, resolve_biggest_owner
from workagent.webapp import create_app


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("WORKAGENT_WEB_AUTH", raising=False)
    monkeypatch.delenv("WORKAGENT_WEB_TOKEN", raising=False)
    db = sq.db_path()
    sq.init_db(db)
    return db


def _seed_pipeline(db, *, notify_uri: str = "", flow_id: int | None = None, run_id: int | None = None, item_status: str = "failed", item_error: str = "pytest failed with exit code 1"):
    p = store_pipelines.create_pipeline(
        name="Release Pipe",
        spec={"name": "Release Pipe", "waves": [{"name": "w1", "items": [{"id": "item-a", "kind": "flow", "ref": "github:o/r#1"}]}]},
        waves=[{"wave_index": 0, "name": "w1"}],
        items=[{
            "item_id": "item-a",
            "wave_index": 0,
            "kind": "flow" if flow_id is not None else "action",
            "ref": "github:o/r#1",
            "repo_key": "repo-a",
            "spec": {"id": "item-a"},
        }],
        edges=[],
        notify_orchestrator_uri=notify_uri,
        db=db,
    )
    store_pipelines.update_pipeline(p["id"], db=db, status="failed")
    store_pipelines.update_pipeline_item(
        p["id"],
        "item-a",
        db=db,
        status=item_status,
        flow_id=flow_id,
        run_id=run_id,
        error=item_error,
    )
    return store_pipelines.get_pipeline(p["id"], db=db)


def test_biggest_owner_resolution_run_to_flow_to_pipeline(isolated_env):
    db = isolated_env
    flow = store_flows.create_flow(db, template_label="dev-flow", worktree_ref="", repo_snapshot={"repo": "repo-a"})
    store_flows.update_flow(db, flow["id"], status="failed")
    run_id = sq.insert_run(
        db,
        command="review",
        args=["github:o/r#1"],
        exit_code=1,
        output=["AssertionError: expected 200 got 500"],
        flow_id=flow["id"],
        step_index=0,
        state="failed",
    )
    pipe = _seed_pipeline(db, flow_id=flow["id"], run_id=run_id)

    res = resolve_biggest_owner("run", f"db-{run_id}", db=db)
    assert res["resolved_owner_type"] == "pipeline"
    assert res["resolved_owner_id"] == pipe["id"]
    assert res["flow"]["id"] == flow["id"]
    assert res["run"]["id"] == run_id

    res_flow = resolve_biggest_owner("flow", str(flow["id"]), db=db)
    assert res_flow["resolved_owner_type"] == "pipeline"
    assert res_flow["resolved_owner_id"] == pipe["id"]


def test_biggest_owner_resolution_run_to_standalone_flow_and_standalone_run(isolated_env):
    db = isolated_env
    flow = store_flows.create_flow(db, template_label="standalone-flow", worktree_ref="", repo_snapshot={"repo": "repo-a"})
    store_flows.update_flow(db, flow["id"], status="failed")
    step_run_id = sq.insert_run(
        db,
        command="start",
        args=["github:o/r#2"],
        exit_code=1,
        output=["boom"],
        flow_id=flow["id"],
        step_index=1,
        state="failed",
    )
    standalone_run_id = sq.insert_run(
        db,
        command="sync",
        args=["github:o/r#3"],
        exit_code=1,
        output=["merge conflict in README.md"],
        state="failed",
    )

    res_step = resolve_biggest_owner("run", f"db-{step_run_id}", db=db)
    assert res_step["resolved_owner_type"] == "flow"
    assert res_step["resolved_owner_id"] == str(flow["id"])

    res_run = resolve_biggest_owner("run", f"db-{standalone_run_id}", db=db)
    assert res_run["resolved_owner_type"] == "run"
    assert res_run["resolved_owner_id"] == f"db-{standalone_run_id}"


def test_initiate_and_attach_persists_idempotently_and_seeds_prompt(isolated_env, monkeypatch):
    db = isolated_env
    flow = store_flows.create_flow(db, template_label="ci-flow", worktree_ref="", repo_snapshot={"repo": "repo-a"})
    store_flows.update_flow(db, flow["id"], status="failed")
    run_id = sq.insert_run(
        db,
        command="review",
        args=["github:o/r#9"],
        exit_code=1,
        output=["line 1", "FAILED tests/test_x.py::test_boom"],
        flow_id=flow["id"],
        step_index=0,
        state="failed",
    )
    pipe = _seed_pipeline(db, flow_id=flow["id"], run_id=run_id)

    calls: list[dict] = []

    def fake_mint(harness, **kwargs):
        calls.append({"harness": harness, **kwargs})
        return "gmd://chat/https://gemini.google.com/app/pipe-orch-1"

    monkeypatch.setattr(store, "auto_orchestrator_harness", lambda: "gmd")
    monkeypatch.setattr(notify_service, "mint_orchestrator_uri", fake_mint)

    # First attach from leaf run -> walks up to pipeline and persists there
    out1 = initiate_and_attach_orchestrator("run", f"db-{run_id}", db=db)
    assert out1["already_existed"] is False
    assert out1["resolved_owner_type"] == "pipeline"
    assert out1["resolved_owner_id"] == pipe["id"]
    assert out1["uri"] == "gmd://chat/https://gemini.google.com/app/pipe-orch-1"
    assert out1["orchestrator"]["mode"] == "web"
    assert out1["orchestrator"]["url"] == "https://gemini.google.com/app/pipe-orch-1"
    assert len(calls) == 1
    assert calls[0]["harness"] == "gmd"
    prompt = calls[0]["bootstrap_prompt"]
    assert "@Gembridge" in prompt
    assert "workagent-orchestrate" in prompt
    assert pipe["id"] in prompt
    assert "item-a" in prompt
    assert "exit_code=1" in prompt
    assert "FAILED tests/test_x.py::test_boom" in prompt

    # Verify persisted on pipeline
    reloaded = store_pipelines.get_pipeline(pipe["id"], db=db)
    assert reloaded["notify_orchestrator_uri"] == "gmd://chat/https://gemini.google.com/app/pipe-orch-1"

    # Second attach from flow -> idempotent, no duplicate mint
    out2 = initiate_and_attach_orchestrator("flow", str(flow["id"]), db=db)
    assert out2["already_existed"] is True
    assert out2["resolved_owner_type"] == "pipeline"
    assert out2["resolved_owner_id"] == pipe["id"]
    assert out2["uri"] == "gmd://chat/https://gemini.google.com/app/pipe-orch-1"
    assert len(calls) == 1


def test_api_attach_and_read_endpoints_expose_inherited_orchestrator(isolated_env, tmp_path, monkeypatch):
    db = isolated_env
    flow = store_flows.create_flow(db, template_label="feature-flow", worktree_ref="", repo_snapshot={"repo": "repo-a"})
    store_flows.update_flow(db, flow["id"], status="failed")
    step_run_id = sq.insert_run(
        db,
        command="start",
        args=["github:o/r#42"],
        exit_code=1,
        output=["fatal: lint error"],
        flow_id=flow["id"],
        step_index=0,
        state="failed",
    )
    pipe = _seed_pipeline(db, flow_id=flow["id"], run_id=step_run_id)
    standalone_run_id = sq.insert_run(
        db,
        command="sync",
        args=["github:o/r#43"],
        exit_code=1,
        output=["rebase failed"],
        state="failed",
    )

    minted: list[tuple[str, str]] = []

    def fake_mint(harness, **kwargs):
        minted.append((harness, kwargs.get("bootstrap_prompt", "")))
        if harness == "agy":
            return "agy://conversation/conv-attach-99"
        return "gmd://chat/https://gemini.google.com/app/attached-chat"

    monkeypatch.setattr(notify_service, "mint_orchestrator_uri", fake_mint)

    app = create_app(tmp_path, "127.0.0.1", 3344, {"127.0.0.1", "testserver"})
    client = TestClient(app)

    # 1. Attach via API from step run -> resolves to pipeline with harness override 'agy'
    resp = client.post(
        "/api/orchestrator/attach",
        json={"owner_type": "run", "owner_id": f"db-{step_run_id}", "harness": "agy"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["resolved_owner_type"] == "pipeline"
    assert data["resolved_owner_id"] == pipe["id"]
    assert data["already_existed"] is False
    assert data["uri"] == "agy://conversation/conv-attach-99"
    assert data["orchestrator"]["mode"] == "pty"
    assert "@Gembridge" not in minted[0][1]
    assert "workagent-orchestrate" in minted[0][1]

    # 2. Read endpoints expose inherited orchestrator URI & pipeline_id
    run_resp = client.get(f"/api/runs/db-{step_run_id}")
    assert run_resp.status_code == 200
    run_data = run_resp.json()
    assert run_data["pipeline_id"] == pipe["id"]
    assert run_data["flow_id"] == flow["id"]
    assert run_data["notify_orchestrator_uri"] == "agy://conversation/conv-attach-99"
    assert run_data["orchestrator"]["uri"] == "agy://conversation/conv-attach-99"

    flows_resp = client.get("/api/flows")
    assert flows_resp.status_code == 200
    flow_row = next(f for f in flows_resp.json()["flows"] if f["id"] == flow["id"])
    assert flow_row["pipeline_id"] == pipe["id"]
    assert flow_row["notify_orchestrator_uri"] == "agy://conversation/conv-attach-99"
    assert flow_row["orchestrator"]["uri"] == "agy://conversation/conv-attach-99"

    # 3. Attach standalone run -> persists on run metadata and shows in /api/runs/{id} & /api/activity
    resp_sa = client.post(
        "/api/orchestrator/attach",
        json={"owner_type": "run", "owner_id": f"db-{standalone_run_id}"},
    )
    assert resp_sa.status_code == 200
    sa_data = resp_sa.json()
    assert sa_data["resolved_owner_type"] == "run"
    assert sa_data["resolved_owner_id"] == f"db-{standalone_run_id}"
    assert sa_data["already_existed"] is False
    assert sa_data["uri"] == "gmd://chat/https://gemini.google.com/app/attached-chat"

    sa_get = client.get(f"/api/runs/db-{standalone_run_id}").json()
    assert sa_get["notify_orchestrator_uri"] == "gmd://chat/https://gemini.google.com/app/attached-chat"
    assert sa_get["orchestrator"]["mode"] == "web"

    act = client.get("/api/activity").json()
    sa_act = next(it for it in act["items"] if it["kind"] == "run" and it["run_id"] == f"db-{standalone_run_id}")
    assert sa_act["run"]["notify_orchestrator_uri"] == "gmd://chat/https://gemini.google.com/app/attached-chat"

    # 4. Error handling: invalid owner_type, invalid harness, unknown ID
    assert client.post("/api/orchestrator/attach", json={"owner_type": "bogus", "owner_id": "1"}).status_code == 400
    assert client.post("/api/orchestrator/attach", json={"owner_type": "run", "owner_id": "db-99999"}).status_code == 404
    assert client.post("/api/orchestrator/attach", json={"owner_type": "flow", "owner_id": "99999"}).status_code == 404
    assert client.post("/api/orchestrator/attach", json={"owner_type": "pipeline", "owner_id": "pipe_missing"}).status_code == 404
    assert client.post(
        "/api/orchestrator/attach",
        json={"owner_type": "run", "owner_id": f"db-{standalone_run_id}", "harness": "invalid"},
    ).status_code == 200  # already_existed short-circuits before harness check


def test_concurrent_attach_same_owner_mints_only_once(isolated_env, monkeypatch):
    import threading

    db = isolated_env
    flow = store_flows.create_flow(db, template_label="race-flow", worktree_ref="", repo_snapshot={"repo": "repo-a"})
    store_flows.update_flow(db, flow["id"], status="failed")
    run_id = sq.insert_run(
        db,
        command="review",
        args=["github:o/r#77"],
        exit_code=1,
        output=["boom"],
        flow_id=flow["id"],
        step_index=0,
        state="failed",
    )
    pipe = _seed_pipeline(db, flow_id=flow["id"], run_id=run_id)

    mint_started = threading.Event()
    release_mint = threading.Event()
    mint_calls = 0

    def slow_mint(harness, **kwargs):
        nonlocal mint_calls
        mint_calls += 1
        mint_started.set()
        release_mint.wait(timeout=5)
        return "gmd://chat/https://gemini.google.com/app/concurrent-once"

    monkeypatch.setattr(store, "auto_orchestrator_harness", lambda: "gmd")
    monkeypatch.setattr(notify_service, "mint_orchestrator_uri", slow_mint)

    results: list[dict] = []
    errors: list[BaseException] = []

    def worker(otype: str, oid: str):
        try:
            results.append(initiate_and_attach_orchestrator(otype, oid, db=db))
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=("run", f"db-{run_id}"))
    t2 = threading.Thread(target=worker, args=("flow", str(flow["id"])))
    t1.start()
    assert mint_started.wait(timeout=5)
    t2.start()
    # Give t2 time to block on the per-owner lock before releasing t1.
    threading.Event().wait(0.05)
    release_mint.set()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert not errors
    assert mint_calls == 1
    assert len(results) == 2
    assert {r["already_existed"] for r in results} == {False, True}
    assert all(r["resolved_owner_type"] == "pipeline" for r in results)
    assert all(r["resolved_owner_id"] == pipe["id"] for r in results)
    assert all(r["uri"] == "gmd://chat/https://gemini.google.com/app/concurrent-once" for r in results)


def test_persist_flow_uri_preserves_concurrent_repo_snapshot_updates(isolated_env, monkeypatch):
    db = isolated_env
    flow = store_flows.create_flow(db, template_label="snap-flow", worktree_ref="", repo_snapshot={"repo": "repo-a"})
    store_flows.update_flow(db, flow["id"], status="failed")

    def mint_with_concurrent_snapshot_update(harness, **kwargs):
        # Simulate another writer updating repo_snapshot while minting is in flight.
        fresh = store_flows.get_flow(db, flow["id"], include_deleted_worktrees=True)
        snap = dict(fresh["repo_snapshot"])
        snap["concurrent_marker"] = "preserved"
        store_flows.update_flow(db, flow["id"], repo_snapshot=snap)
        return "gmd://chat/https://gemini.google.com/app/snap-safe"

    monkeypatch.setattr(store, "auto_orchestrator_harness", lambda: "gmd")
    monkeypatch.setattr(notify_service, "mint_orchestrator_uri", mint_with_concurrent_snapshot_update)

    res = initiate_and_attach_orchestrator("flow", str(flow["id"]), db=db)
    assert res["uri"] == "gmd://chat/https://gemini.google.com/app/snap-safe"
    reloaded = store_flows.get_flow(db, flow["id"], include_deleted_worktrees=True)
    assert reloaded["repo_snapshot"]["concurrent_marker"] == "preserved"
    assert reloaded["repo_snapshot"]["notify_orchestrator_uri"] == "gmd://chat/https://gemini.google.com/app/snap-safe"


def test_attach_streaming_mint_persists_uri_without_waiting_for_turn_exit(isolated_env, monkeypatch):
    import json
    import subprocess
    import threading

    db = isolated_env
    flow = store_flows.create_flow(db, template_label="triage-flow", worktree_ref="", repo_snapshot={"repo": "repo-a"})
    store_flows.update_flow(db, flow["id"], status="failed")
    run_id = sq.insert_run(
        db,
        command="review",
        args=["github:o/r#433"],
        exit_code=1,
        output=["AssertionError: boom"],
        flow_id=flow["id"],
        step_index=0,
        state="failed",
    )

    release = threading.Event()
    terminated = False
    waited = threading.Event()

    class _FakeStreamingGmd:
        pid = None
        returncode = None

        def __init__(self) -> None:
            class _Out:
                def __iter__(self_s):
                    yield json.dumps({"type": "start"}) + "\n"
                    yield json.dumps({"type": "session", "chat_url": "https://gemini.google.com/app/triage-live-433"}) + "\n"
                    release.wait(timeout=5.0)
                    yield json.dumps({"type": "done", "chat_url": "https://gemini.google.com/app/triage-live-433"}) + "\n"

                def close(self_s):
                    pass

            class _Err:
                def __iter__(self_s):
                    return iter(())

                def close(self_s):
                    pass

            self.stdout = _Out()
            self.stderr = _Err()

        def poll(self):
            return self.returncode

        def terminate(self):
            nonlocal terminated
            terminated = True
            release.set()

        def kill(self):
            self.terminate()

        def wait(self, timeout=None):
            release.wait(timeout=timeout if timeout is not None else 5.0)
            self.returncode = 0
            waited.set()
            return 0

    monkeypatch.setattr(store, "auto_orchestrator_harness", lambda: "gmd")
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: _FakeStreamingGmd())

    res = initiate_and_attach_orchestrator("run", f"db-{run_id}", db=db)
    assert res["resolved_owner_type"] == "flow"
    assert res["resolved_owner_id"] == str(flow["id"])
    assert res["uri"] == "gmd://chat/https://gemini.google.com/app/triage-live-433"
    assert res["already_existed"] is False
    assert not terminated

    # Verify URI was persisted on the flow immediately while the triage turn is still running
    reloaded = store_flows.get_flow(db, flow["id"], include_deleted_worktrees=True)
    assert reloaded["repo_snapshot"]["notify_orchestrator_uri"] == "gmd://chat/https://gemini.google.com/app/triage-live-433"

    # Let the background triage turn finish and confirm clean reaping
    release.set()
    assert waited.wait(timeout=2.0)


def test_api_attach_mint_failed_propagates_underlying_error_details(isolated_env, tmp_path, monkeypatch):
    import subprocess

    db = isolated_env
    flow = store_flows.create_flow(db, template_label="fail-flow", worktree_ref="", repo_snapshot={"repo": "repo-a"})
    store_flows.update_flow(db, flow["id"], status="failed")
    run_id = sq.insert_run(
        db,
        command="start",
        args=["github:o/r#433"],
        exit_code=1,
        output=["boom"],
        flow_id=flow["id"],
        step_index=0,
        state="failed",
    )

    class _FakeFailingGmd:
        pid = None
        returncode = 5

        def __init__(self) -> None:
            class _Out:
                def __iter__(self_s):
                    return iter(())

                def close(self_s):
                    pass

            class _Err:
                def __iter__(self_s):
                    yield "error: Gemini session expired (needs_human)\n"

                def close(self_s):
                    pass

            self.stdout = _Out()
            self.stderr = _Err()

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(store, "auto_orchestrator_harness", lambda: "gmd")
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: _FakeFailingGmd())

    app = create_app(tmp_path, "127.0.0.1", 3344, {"127.0.0.1", "testserver"})
    client = TestClient(app)

    resp = client.post(
        "/api/orchestrator/attach",
        json={"owner_type": "run", "owner_id": f"db-{run_id}"},
    )
    assert resp.status_code == 502, resp.text
    err = resp.json()["error"]
    assert err["code"] == "mint_failed"
    assert f"flow {flow['id']}" in err["message"]
    assert "exit=5" in err["message"]
    assert "Gemini session expired" in err["message"]

    # Ensure no URI was persisted on failure
    reloaded = store_flows.get_flow(db, flow["id"], include_deleted_worktrees=True)
    assert not reloaded["repo_snapshot"].get("notify_orchestrator_uri")
