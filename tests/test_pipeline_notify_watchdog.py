# tests/test_pipeline_notify_watchdog.py
from __future__ import annotations

import os
import time

from workagent import pipeline_controls as pc
from workagent import pipeline_engine as pe
from workagent import pipeline_preflight as pf
from workagent import store


def test_preflight_rejects_invalid_notify_uri_and_timeout():
    raw = {
        "name": "bad",
        "notify_orchestrator": "bogus://nope",
        "idle_timeout": "not-a-duration",
        "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "o/r#1"}]}],
    }
    report = pf.run_preflight(raw, skip_remote_check=True)
    assert report["ok"] is False
    assert any("uri" in e.lower() or "bogus" in e.lower() or "scheme" in e.lower() for e in report["errors"])


def test_circuit_breaker_trips_and_fresh_retry_resets(monkeypatch):
    events = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": len(events), "status": "pending"},
    )
    p = store.create_pipeline(
        name="cb",
        spec={"name": "cb", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "a",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#1",
                "canonical_target": "github:o/r#1",
                "repo_key": "",
                "spec": {"id": "a", "kind": "action", "action": "sync", "ref": "o/r#1"},
            }
        ],
        edges=[],
        notify_orchestrator_uri="omp://session/orch-1",
    )

    class FailProc:
        pid = 12345

        def poll(self):
            return 1

    # First failure
    pe.run_coordinator(p["id"], spawner=lambda *a, **k: FailProc(), poll_interval=0)
    i1 = store.get_pipeline(p["id"])["items"][0]
    assert i1["recovery_attempts"] == 1
    assert i1["consecutive_same_fingerprint"] == 1
    assert i1["circuit_open"] is False
    assert any(e["event"] == "failed" for e in events)

    # Second identical failure trips circuit breaker
    store.update_pipeline(p["id"], status="running")
    store.update_pipeline_wave(p["id"], 0, status="running")
    store.update_pipeline_item(p["id"], "a", status="pending")
    pe.run_coordinator(p["id"], spawner=lambda *a, **k: FailProc(), poll_interval=0)
    i2 = store.get_pipeline(p["id"])["items"][0]
    assert i2["recovery_attempts"] == 2
    assert i2["consecutive_same_fingerprint"] == 2
    assert i2["circuit_open"] is True

    # --fresh-retry resets recovery_attempts, consecutive_same_fingerprint, and circuit_open
    pc.retry_pipeline(p["id"], item_id="a", fresh_retry=True, spawn=False)
    i3 = store.get_pipeline(p["id"])["items"][0]
    assert i3["consecutive_same_fingerprint"] == 0
    assert i3["circuit_open"] is False
    assert i3["recovery_attempts"] == 0


def test_watchdog_idle_timeout_terminates_and_notifies(monkeypatch):
    events = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": len(events), "status": "pending"},
    )
    killed = []
    monkeypatch.setattr(
        "workagent.pipeline_watchdog.terminate_process_group",
        lambda proc, **kw: killed.append(proc.pid),
    )
    p = store.create_pipeline(
        name="wd",
        spec={"name": "wd", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "slow",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#2",
                "canonical_target": "github:o/r#2",
                "repo_key": "",
                "spec": {"id": "slow", "kind": "action", "action": "sync", "ref": "o/r#2"},
            }
        ],
        edges=[],
        notify_orchestrator_uri="omp://session/orch-wd",
        idle_timeout_s=1,
        step_timeout_s=60,
        wave_timeout_s=120,
    )

    class HungProc:
        pid = 54321

        def poll(self):
            return None

    # First tick spawns; advance clock past idle timeout on next poll check
    base = time.time()
    clock = [base]
    monkeypatch.setattr("workagent.pipeline_engine.time.time", lambda: clock[0])

    def spawner(*a, **k):
        clock[0] = base + 5.0
        return HungProc()

    status = pe.run_coordinator(p["id"], spawner=spawner, poll_interval=0)
    assert status == "failed"
    assert killed == [54321]
    it = store.get_pipeline(p["id"])["items"][0]
    assert it["timeout_kind"] == "idle"
    assert any(e["event"] == "timeout" for e in events)


def test_watchdog_stderr_activity_prevents_idle_timeout(monkeypatch, tmp_path):
    killed = []
    monkeypatch.setattr(
        "workagent.pipeline_watchdog.terminate_process_group",
        lambda proc, **kw: killed.append(proc.pid),
    )
    p = store.create_pipeline(
        name="wd-active",
        spec={"name": "wd-active", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "active",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#3",
                "canonical_target": "github:o/r#3",
                "repo_key": "",
                "spec": {"id": "active", "kind": "action", "action": "sync", "ref": "o/r#3"},
            }
        ],
        edges=[],
        idle_timeout_s=5,
        step_timeout_s=60,
        wave_timeout_s=120,
    )

    err_file = tmp_path / "item-active.stderr.log"
    err_file.write_text("starting\n", encoding="utf-8")
    base = time.time()
    clock = [base]
    monkeypatch.setattr("workagent.pipeline_engine.time.time", lambda: clock[0])

    class ActiveProc:
        pid = 65432
        _stderr_path = err_file

        def __init__(self):
            self.ticks = 0

        def poll(self):
            self.ticks += 1
            if self.ticks == 1:
                clock[0] = base + 8.0
                os.utime(err_file, (base + 7.0, base + 7.0))
                return None
            return 0

    status = pe.run_coordinator(p["id"], spawner=lambda *a, **k: ActiveProc(), poll_interval=0)
    assert status == "done"
    assert killed == []


def test_api_pipelines_resolves_notify_uri_from_parent_run_id(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from workagent import store_sqlite as sq
    from workagent.web_pipelines_routes import register_pipelines_routes

    db = sq.init_db(sq.db_path())
    parent_rid = sq.insert_run(
        db,
        "orchestrate",
        [],
        None,
        harness_name="agy",
        metadata={"conversation_id": "conv-parent-1"},
        state="running",
    )
    monkeypatch.setattr("workagent.pipeline_engine.spawn_coordinator", lambda pid: 9999)
    api = FastAPI()
    register_pipelines_routes(api)
    client = TestClient(api)
    resp = client.post(
        "/api/pipelines",
        json={
            "spec": {
                "name": "from-parent",
                "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "o/r#1"}]}],
            },
            "parent_run_id": parent_rid,
            "skip_remote_check": True,
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["pipeline"]["notify_orchestrator_uri"] == "agy://conversation/conv-parent-1"
