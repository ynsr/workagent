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


def test_watchdog_flow_child_jsonl_activity_prevents_idle_timeout(monkeypatch, tmp_path):
    from datetime import datetime, timezone

    from workagent import store_sqlite as sq

    killed = []
    monkeypatch.setattr(
        "workagent.pipeline_watchdog.terminate_process_group",
        lambda proc, **kw: killed.append(proc.pid),
    )
    db = sq.init_db(sq.db_path())
    p = store.create_pipeline(
        name="wd-flow-jsonl",
        spec={"name": "wd-flow-jsonl", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "flow_item",
                "wave_index": 0,
                "kind": "flow",
                "ref": "o/r#4",
                "canonical_target": "github:o/r#4",
                "repo_key": "",
                "spec": {"id": "flow_item", "kind": "flow", "template": "impl", "ref": "o/r#4"},
            }
        ],
        edges=[],
        idle_timeout_s=5,
        step_timeout_s=60,
        wave_timeout_s=120,
    )

    fl = store.create_flow(template_label="impl", worktree_ref="", repo_snapshot={}, effective_steps=[])
    fid = int(fl["id"])
    child_jsonl = tmp_path / "step-0.jsonl"
    child_jsonl.write_text('{"event":"start"}\n', encoding="utf-8")
    stale_out = tmp_path / "item-flow_item.stdout.json"
    stale_err = tmp_path / "item-flow_item.stderr.log"
    stale_out.write_text("", encoding="utf-8")
    stale_err.write_text("", encoding="utf-8")

    base = time.time()
    old_iso = datetime.fromtimestamp(base - 60, tz=timezone.utc).isoformat()
    os.utime(stale_out, (base - 60, base - 60))
    os.utime(stale_err, (base - 60, base - 60))
    os.utime(child_jsonl, (base, base))
    with sq.connect(db) as conn:
        conn.execute("UPDATE flows SET created_at = ?, modified_at = ? WHERE id = ?", (old_iso, old_iso, fid))
        conn.commit()
    child_rid = sq.insert_run(db, "start", ["o/r#4"], None, file_path=str(child_jsonl), flow_id=fid, state="running")
    with sq.connect(db) as conn:
        conn.execute("UPDATE runs SET created_at = ?, finished_at = '' WHERE id = ?", (old_iso, child_rid))
        conn.commit()

    clock = [base]
    monkeypatch.setattr("workagent.pipeline_engine.time.time", lambda: clock[0])

    class ActiveFlowProc:
        pid = 76543
        _stdout_path = stale_out
        _stderr_path = stale_err

        def __init__(self):
            self.ticks = 0

        def poll(self):
            self.ticks += 1
            if self.ticks == 1:
                clock[0] = base + 8.0
                os.utime(child_jsonl, (base + 7.0, base + 7.0))
                return None
            return 0

    def spawner(item, cmd, env, log_fh):
        monkeypatch.setenv("WORKAGENT_PIPELINE_ID", env["WORKAGENT_PIPELINE_ID"])
        monkeypatch.setenv("WORKAGENT_PIPELINE_ITEM_ID", env["WORKAGENT_PIPELINE_ITEM_ID"])
        assert store.link_active_pipeline_item(flow_id=fid) is True
        return ActiveFlowProc()

    status = pe.run_coordinator(p["id"], spawner=spawner, poll_interval=0)
    assert status == "done"
    assert killed == []


def test_watchdog_hung_flow_with_stale_child_jsonl_still_times_out(monkeypatch, tmp_path):
    from datetime import datetime, timezone

    from workagent import store_sqlite as sq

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
    db = sq.init_db(sq.db_path())
    p = store.create_pipeline(
        name="wd-flow-hung",
        spec={"name": "wd-flow-hung", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "hung_flow",
                "wave_index": 0,
                "kind": "flow",
                "ref": "o/r#5",
                "canonical_target": "github:o/r#5",
                "repo_key": "",
                "spec": {"id": "hung_flow", "kind": "flow", "template": "impl", "ref": "o/r#5"},
            }
        ],
        edges=[],
        notify_orchestrator_uri="omp://session/orch-hung",
        idle_timeout_s=5,
        step_timeout_s=60,
        wave_timeout_s=120,
    )

    fl = store.create_flow(template_label="impl", worktree_ref="", repo_snapshot={}, effective_steps=[])
    fid = int(fl["id"])
    child_jsonl = tmp_path / "hung-step-0.jsonl"
    child_jsonl.write_text('{"event":"start"}\n', encoding="utf-8")
    base = time.time()
    old_iso = datetime.fromtimestamp(base - 60, tz=timezone.utc).isoformat()
    os.utime(child_jsonl, (base - 60, base - 60))
    with sq.connect(db) as conn:
        conn.execute("UPDATE flows SET created_at = ?, modified_at = ? WHERE id = ?", (old_iso, old_iso, fid))
        conn.commit()
    child_rid = sq.insert_run(db, "start", ["o/r#5"], None, file_path=str(child_jsonl), flow_id=fid, state="running")
    with sq.connect(db) as conn:
        conn.execute("UPDATE runs SET created_at = ?, finished_at = '' WHERE id = ?", (old_iso, child_rid))
        conn.commit()

    clock = [base]
    monkeypatch.setattr("workagent.pipeline_engine.time.time", lambda: clock[0])

    class HungFlowProc:
        pid = 87654

        def poll(self):
            return None

    def spawner(item, cmd, env, log_fh):
        monkeypatch.setenv("WORKAGENT_PIPELINE_ID", env["WORKAGENT_PIPELINE_ID"])
        monkeypatch.setenv("WORKAGENT_PIPELINE_ITEM_ID", env["WORKAGENT_PIPELINE_ITEM_ID"])
        assert store.link_active_pipeline_item(flow_id=fid) is True
        clock[0] = base + 10.0
        return HungFlowProc()

    status = pe.run_coordinator(p["id"], spawner=spawner, poll_interval=0)
    assert status == "failed"
    assert killed == [87654]
    it = store.get_pipeline(p["id"])["items"][0]
    assert it["timeout_kind"] == "idle"
    assert any(e["event"] == "timeout" for e in events)


def test_watchdog_skips_db_probe_when_idle_disabled_or_within_window(monkeypatch):
    import workagent.pipeline_watchdog as pw

    calls = []
    monkeypatch.setattr(
        pw,
        "probe_item_activity_epoch",
        lambda *a, **kw: calls.append((a, kw)) or time.time(),
    )

    # Case 1: idle_timeout_s == 0 never probes.
    p_off = store.create_pipeline(
        name="wd-probe-off",
        spec={"name": "wd-probe-off", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "a",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#10",
                "canonical_target": "github:o/r#10",
                "repo_key": "",
                "spec": {"id": "a", "kind": "action", "action": "sync", "ref": "o/r#10"},
            }
        ],
        edges=[],
        idle_timeout_s=0,
        step_timeout_s=60,
        wave_timeout_s=120,
    )
    base = time.time()
    clock = [base]
    monkeypatch.setattr("workagent.pipeline_engine.time.time", lambda: clock[0])

    class QuickProc:
        pid = 11111

        def __init__(self):
            self.ticks = 0

        def poll(self):
            self.ticks += 1
            if self.ticks == 1:
                clock[0] = base + 30.0
                return None
            return 0

    assert pe.run_coordinator(p_off["id"], spawner=lambda *a, **k: QuickProc(), poll_interval=0) == "done"
    assert calls == []

    # Case 2: within idle window never probes.
    p_within = store.create_pipeline(
        name="wd-probe-within",
        spec={"name": "wd-probe-within", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "a",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#11",
                "canonical_target": "github:o/r#11",
                "repo_key": "",
                "spec": {"id": "a", "kind": "action", "action": "sync", "ref": "o/r#11"},
            }
        ],
        edges=[],
        idle_timeout_s=10,
        step_timeout_s=60,
        wave_timeout_s=120,
    )
    clock[0] = base

    class WithinWindowProc:
        pid = 22222

        def __init__(self):
            self.ticks = 0

        def poll(self):
            self.ticks += 1
            if self.ticks == 1:
                clock[0] = base + 3.0
                return None
            return 0

    assert pe.run_coordinator(p_within["id"], spawner=lambda *a, **k: WithinWindowProc(), poll_interval=0) == "done"
    assert calls == []


def test_bare_action_retry_clears_stale_run_id_before_spawn(monkeypatch):
    p = store.create_pipeline(
        name="wd-retry-clear",
        spec={"name": "wd-retry-clear", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "act1",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#12",
                "canonical_target": "github:o/r#12",
                "repo_key": "",
                "spec": {"id": "act1", "kind": "action", "action": "sync", "ref": "o/r#12"},
            }
        ],
        edges=[],
    )
    store.update_pipeline_item(p["id"], "act1", run_id=101)

    seen_run_id_before_link = []

    class DoneProc:
        pid = 33333

        def poll(self):
            return 0

    def spawner(item, cmd, env, log_fh):
        cur = store.get_pipeline(p["id"])["items"][0]
        seen_run_id_before_link.append(cur["run_id"])
        monkeypatch.setenv("WORKAGENT_PIPELINE_ID", env["WORKAGENT_PIPELINE_ID"])
        monkeypatch.setenv("WORKAGENT_PIPELINE_ITEM_ID", env["WORKAGENT_PIPELINE_ITEM_ID"])
        assert store.link_active_pipeline_item(run_id=202, only_if_unset=True) is True
        return DoneProc()

    assert pe.run_coordinator(p["id"], spawner=spawner, poll_interval=0) == "done"
    assert seen_run_id_before_link == [None]
    assert store.get_pipeline(p["id"])["items"][0]["run_id"] == 202


def test_coordinator_auto_mints_uri_on_failure_and_gate(monkeypatch):
    events = []
    mint_calls = []
    monkeypatch.setenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", "omp")
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": len(events), "status": "pending"},
    )
    monkeypatch.setattr(
        "workagent.notify_service.mint_orchestrator_uri",
        lambda harness, *, scope: mint_calls.append((harness, scope)) or f"omp://session/mint-{scope}",
    )

    # Failure case
    p_fail = store.create_pipeline(
        name="auto-fail",
        spec={"name": "auto-fail", "waves": []},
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
    )

    class FailProc:
        pid = 11111

        def poll(self):
            return 1

    assert pe.run_coordinator(p_fail["id"], spawner=lambda *a, **k: FailProc(), poll_interval=0) == "failed"
    expected_fail_uri = f"omp://session/mint-pipeline-{p_fail['id']}"
    assert store.get_pipeline(p_fail["id"])["notify_orchestrator_uri"] == expected_fail_uri
    assert len(mint_calls) == 1
    assert any(e["event"] == "failed" and e["uri"] == expected_fail_uri for e in events)

    # Gate waiting_approval case
    events.clear()
    mint_calls.clear()
    p_gate = store.create_pipeline(
        name="auto-gate",
        spec={"name": "auto-gate", "waves": []},
        waves=[{"wave_index": 0, "name": "w0", "approval_gate": {"type": "manual"}}],
        items=[
            {
                "item_id": "b",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#2",
                "canonical_target": "github:o/r#2",
                "repo_key": "",
                "spec": {"id": "b", "kind": "action", "action": "sync", "ref": "o/r#2"},
            }
        ],
        edges=[],
    )
    assert pe.run_coordinator(p_gate["id"], poll_interval=0) == "waiting_approval"
    expected_gate_uri = f"omp://session/mint-pipeline-{p_gate['id']}"
    assert store.get_pipeline(p_gate["id"])["notify_orchestrator_uri"] == expected_gate_uri
    assert len(mint_calls) == 1
    assert any(e["event"] == "waiting_approval" and e["uri"] == expected_gate_uri for e in events)


def test_coordinator_late_resolves_parent_run_uri_before_minting(monkeypatch):
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    parent_rid = sq.insert_run(
        db, "orchestrate", [], None, harness_name="gmd",
        metadata={"chat_url": "https://gemini.google.com/app/late-parent"}, state="running",
    )
    events = []
    monkeypatch.setenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", "omp")
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": len(events), "status": "pending"},
    )
    monkeypatch.setattr(
        "workagent.notify_service.mint_orchestrator_uri",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should resolve parent URI instead of minting")),
    )

    p = store.create_pipeline(
        name="late-parent",
        spec={"name": "late-parent", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "a",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#3",
                "canonical_target": "github:o/r#3",
                "repo_key": "",
                "spec": {"id": "a", "kind": "action", "action": "sync", "ref": "o/r#3"},
            }
        ],
        edges=[],
        parent_run_id=parent_rid,
    )

    class DoneProc:
        pid = 22222

        def poll(self):
            return 0

    assert pe.run_coordinator(p["id"], spawner=lambda *a, **k: DoneProc(), poll_interval=0) == "done"
    expected_uri = "gmd://chat/https://gemini.google.com/app/late-parent"
    assert store.get_pipeline(p["id"])["notify_orchestrator_uri"] == expected_uri
    assert any(e["event"] == "done" and e["uri"] == expected_uri for e in events)


def test_coordinator_threads_repo_and_workspace_to_auto_mint(monkeypatch, tmp_path):
    repo_dir = tmp_path / "repo-pipe"
    repo_dir.mkdir()
    monkeypatch.setattr(store, "load_repos", lambda: {"repo-pipe": {"path": str(repo_dir), "tool": "gh"}})

    seen_mint: list[dict] = []
    monkeypatch.setenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", "gmd")
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: {"id": 1, "status": "pending"},
    )
    monkeypatch.setattr(
        "workagent.notify_service.mint_orchestrator_uri",
        lambda harness, *, scope, repo_entries=None, workspace="": (
            seen_mint.append({
                "harness": harness,
                "scope": scope,
                "repo_entries": repo_entries,
                "workspace": workspace,
            })
            or f"gmd://chat/https://gemini.google.com/app/{scope}"
        ),
    )

    p = store.create_pipeline(
        name="auto-ctx",
        spec={"name": "auto-ctx", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "a",
                "wave_index": 0,
                "kind": "action",
                "ref": "o/r#9",
                "canonical_target": "github:o/r#9",
                "repo_key": "repo-pipe",
                "spec": {"id": "a", "kind": "action", "action": "sync", "ref": "o/r#9"},
            }
        ],
        edges=[],
    )

    class FailProc:
        pid = 33333

        def poll(self):
            return 1

    assert pe.run_coordinator(p["id"], spawner=lambda *a, **k: FailProc(), poll_interval=0) == "failed"
    assert seen_mint == [{
        "harness": "gmd",
        "scope": f"pipeline-{p['id']}",
        "repo_entries": [("repo-pipe", str(repo_dir))],
        "workspace": str(repo_dir),
    }]


def test_mid_wave_item_failed_notifies_immediately_by_default_and_respects_opt_out(monkeypatch):
    def _make_wave_pipeline(name: str, *, notify_on=None):
        return store.create_pipeline(
            name=name,
            spec={"name": name, "waves": []},
            waves=[{"wave_index": 0, "name": "w0"}],
            items=[
                {
                    "item_id": "fast_fail",
                    "wave_index": 0,
                    "kind": "action",
                    "ref": "o/r#101",
                    "canonical_target": "github:o/r#101",
                    "repo_key": "",
                    "spec": {"id": "fast_fail", "kind": "action", "action": "sync", "ref": "o/r#101"},
                },
                {
                    "item_id": "slow_ok",
                    "wave_index": 0,
                    "kind": "action",
                    "ref": "o/r#102",
                    "canonical_target": "github:o/r#102",
                    "repo_key": "",
                    "spec": {"id": "slow_ok", "kind": "action", "action": "sync", "ref": "o/r#102"},
                },
            ],
            edges=[],
            on_failure="continue-independent",
            notify_orchestrator_uri="omp://session/orch-midwave",
            notify_on=notify_on,
        )

    def _run_scenario(p):
        events: list[dict] = []
        observed_before_slow_done: list[str] = []

        monkeypatch.setattr(
            "workagent.notify_service.dispatch_notification_async",
            lambda **kw: events.append(kw) or {"id": len(events), "status": "pending"},
        )

        class FastFailProc:
            pid = 40001

            def poll(self):
                return 1

        class SlowOkProc:
            pid = 40002

            def __init__(self):
                self.ticks = 0

            def poll(self):
                self.ticks += 1
                if self.ticks == 1:
                    return None
                if self.ticks == 2:
                    # Capture events already emitted while slow_ok is still running.
                    observed_before_slow_done.extend(e["event"] for e in events)
                    return None
                return 0

        def spawner(item, cmd, env, log_fh):
            return FastFailProc() if item["item_id"] == "fast_fail" else SlowOkProc()

        status = pe.run_coordinator(p["id"], spawner=spawner, poll_interval=0)
        return status, observed_before_slow_done, events

    # Default notify_on includes item_failed: notifies mid-wave before slow sibling finishes.
    p_default = _make_wave_pipeline("midwave-default")
    assert "item_failed" in p_default["notify_on"]
    status, mid_events, all_events = _run_scenario(p_default)
    assert status == "failed"
    assert "item_failed" in mid_events
    assert [e["event"] for e in all_events] == ["item_failed", "failed"]

    # Explicit opt-out omits item_failed: silent mid-wave, terminal failed fires at wave end.
    p_opt_out = _make_wave_pipeline(
        "midwave-opt-out",
        notify_on=["done", "waiting_approval", "failed", "timeout"],
    )
    assert "item_failed" not in p_opt_out["notify_on"]
    status2, mid_events2, all_events2 = _run_scenario(p_opt_out)
    assert status2 == "failed"
    assert mid_events2 == []
    assert [e["event"] for e in all_events2] == ["failed"]


def test_api_pipelines_default_notify_on_and_opt_out(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from workagent.web_pipelines_routes import register_pipelines_routes

    monkeypatch.setattr("workagent.pipeline_engine.spawn_coordinator", lambda pid: 9999)
    api = FastAPI()
    register_pipelines_routes(api)
    client = TestClient(api)

    # Default includes item_failed
    r_def = client.post(
        "/api/pipelines",
        json={
            "spec": {
                "name": "api-default-notify",
                "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "o/r#1"}]}],
            },
            "skip_remote_check": True,
        },
    )
    assert r_def.status_code == 201, r_def.text
    assert r_def.json()["pipeline"]["notify_on"] == [
        "done",
        "waiting_approval",
        "failed",
        "timeout",
        "item_failed",
    ]

    # Explicit opt-out via top-level notify_on override
    r_opt = client.post(
        "/api/pipelines",
        json={
            "spec": {
                "name": "api-opt-out-notify",
                "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "o/r#2"}]}],
            },
            "notify_on": ["done", "waiting_approval", "failed", "timeout"],
            "skip_remote_check": True,
        },
    )
    assert r_opt.status_code == 201, r_opt.text
    assert r_opt.json()["pipeline"]["notify_on"] == [
        "done",
        "waiting_approval",
        "failed",
        "timeout",
    ]
