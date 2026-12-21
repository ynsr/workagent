"""Webapp core tests: guard rails, run lifecycle, read endpoints (split from test_webapp.py)."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from workagent import cli, refs, store, trackers
from workagent.errors import HarnessError
from workagent.webapp import (
    BOOL_FLAGS,
    MAX_LINES,
    MAX_RUNS,
    VAL_FLAGS,
    Registry,
    Run,
    _build_argv,
    _target_for,
    _validate_args,
    create_app,
)
from tests.webapp_helpers import (
    FAKE_SCRIPTS,
    _app,
    _stub_spawn,
    _wait_state,
    client,
)

def test_host_header_allowlist(tmp_path, isolated_config):
    app, _ = _app(tmp_path)
    with TestClient(app) as c:
        assert c.get("/api/info", headers={"Host": "localhost:3344"}).status_code == 200
        assert c.get("/api/info", headers={"Host": "127.0.0.1:3344"}).status_code == 200
        assert c.get("/api/info", headers={"Host": "10.1.2.3:1"}).status_code == 200  # IP literal
        assert c.get("/api/info", headers={"Host": "devbox.local"}).status_code == 200
        r = c.get("/api/info", headers={"Host": "evil.example.com"})
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "bad_host"


def test_post_requires_json_content_type(client):
    r = client.post("/api/runs", data="x",
                    headers={"Content-Type": "text/plain", "Host": "localhost"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "bad_content_type"


def test_post_origin_must_match_host(client):
    r = client.post("/api/runs", json={"command": "register", "args": []},
                    headers={"Origin": "http://evil:1", "Host": "localhost"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "bad_origin"
    r = client.post("/api/runs", json={"command": "register", "args": []},
                    headers={"Origin": "http://localhost", "Host": "localhost"})
    assert r.status_code in (202, 400)  # origin ok; body validation decides


# ── validation ────────────────────────────────────────────────────────


def test_unknown_command_rejected(client):
    r = client.post("/api/runs", json={"command": "completions",
                                       "args": ["show", "bash"]})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_command"


def test_unknown_option_rejected(client):
    r = client.post("/api/runs", json={"command": "sync",
                                       "args": ["--bogus", "1"]})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_arg"


def test_value_starting_with_dash_rejected(client):
    r = client.post("/api/runs", json={"command": "start",
                                       "args": ["x", "--repo", "-evil"]})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_arg"


def test_subcommand_allowlist(client):
    r = client.post("/api/runs", json={"command": "repo",
                                       "args": ["frobnicate"]})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_subcommand"


# ── confirm / force ───────────────────────────────────────────────────


def test_destructive_requires_confirm(client):
    r = client.post("/api/runs", json={"command": "cleanup",
                                       "args": ["IPG-1"]})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "confirm_required"


def test_force_requires_confirm(client):
    r = client.post("/api/runs", json={"command": "cleanup",
                                       "args": ["IPG-1"], "force": True})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "force_needs_confirm"


def test_dry_run_needs_no_confirm(client, monkeypatch):
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={"command": "cleanup",
                                       "args": ["IPG-1", "--dry-run"]})
    assert r.status_code == 202, r.text
    rid = r.json()["run_id"]
    _wait_state(client, rid, {"succeeded"})


def test_non_destructive_runs_without_confirm(client, monkeypatch):
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={"command": "register",
                                       "args": ["/tmp/nope-wt"]})
    assert r.status_code == 202


# ── run lifecycle (fake child processes) ──────────────────────────────


def test_exit_zero_succeeds(client, monkeypatch):
    _stub_spawn(monkeypatch)
    rid = client.post("/api/runs", json={"command": "cleanup",
                                         "args": ["IPG-1", "--dry-run"]}
                      ).json()["run_id"]
    assert _wait_state(client, rid, {"succeeded"}) == "succeeded"
    detail = client.get(f"/api/runs/{rid}").json()
    assert detail["exit_code"] == 0
    assert detail["lines"][-1]["text"] == "cleanup: would remove"


def test_exit_two_is_needs_input(client, monkeypatch):
    _stub_spawn(monkeypatch)
    rid = client.post("/api/runs", json={"command": "register",
                                         "args": ["/tmp/nope-wt"]}
                      ).json()["run_id"]
    assert _wait_state(client, rid, {"needs_input"}) == "needs_input"


def test_exit_one_fails(client, monkeypatch):
    _stub_spawn(monkeypatch)
    FAKE_SCRIPTS["register"][("/tmp/nope-wt",)] = (["boom"], 1)
    try:
        rid = client.post("/api/runs", json={"command": "register",
                                             "args": ["/tmp/nope-wt"]}
                          ).json()["run_id"]
        assert _wait_state(client, rid, {"failed"}) == "failed"
    finally:
        FAKE_SCRIPTS["register"][("/tmp/nope-wt",)] = (["err"], 2)


def test_real_child_process_end_to_end(client):
    """Real spawn path: workagent register on a missing path exits 2."""
    r = client.post("/api/runs", json={"command": "register",
                                       "args": ["/nonexistent/wt"]})
    assert r.status_code == 202
    rid = r.json()["run_id"]
    assert _wait_state(client, rid, {"needs_input"}) == "needs_input"
    detail = client.get(f"/api/runs/{rid}").json()
    assert detail["exit_code"] == 2
    assert detail["lines"], "stderr output must be captured"
    assert any("error" in ln["text"] for ln in detail["lines"])


class _FakeProc:
    pid = 999999

    def poll(self) -> int | None:
        return None

    def wait(self, timeout: float | None = None) -> int:
        return 0


def test_cancel_running_run(client, monkeypatch):
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr("workagent.webapp.os.killpg",
                        lambda pid, sig: sent.append((pid, sig)))
    app_state = client.app.state.registry
    run = app_state.create("sync", ["x"], "sync:test")
    run.proc = _FakeProc()
    r = client.post(f"/api/runs/{run.id}/cancel")
    assert r.status_code == 200
    assert r.json()["state"] == "cancelled"
    r = client.post(f"/api/runs/{run.id}/cancel")
    assert r.status_code == 409

def _sq_init(db) -> None:
    from workagent import store_sqlite as sq
    sq.init_db(db)


def _seed_flow_rows(db, *, state: str = "running",
                    exit_code: int | None = None) -> tuple[int, int]:
    """Parent flow row + one running step row (issue #285 shape)."""
    from workagent import store_sqlite as sq

    parent = sq.insert_run(
        db, "flow", ["run", "tpl", "ref"], exit_code,
        metadata={"origin": "web-run", "web_run_id": "parentflow"},
        state=state)
    step = sq.insert_run(
        db, "start", ["ref"], exit_code, parent_run_id=parent,
        step_index=0, state=state if exit_code is not None else "running",
        metadata={"origin": "flow-step"})
    return parent, step


def _seed_parent_pid(run_id: int, pid: int, ticks: int | None) -> None:
    from workagent import run_store

    d = run_store.new_run_dir(f"db-{run_id}")
    run_store.write_meta(d, {"command": "flow", "args": ["run"],
                             "target": "flow:tpl:ref", "created": 0.0,
                             "db_run_id": run_id})
    run_store.write_pid(d, pid, ticks)


def test_cancel_persisted_flow_step_signals_parent_run(client, monkeypatch):
    """A flow step (no process of its own) cancels through its parent flow run."""
    import signal
    import subprocess
    from workagent import store, store_sqlite as sq

    sent: list[tuple[int, int]] = []
    monkeypatch.setattr("workagent.web_runs.os.killpg",
                        lambda pid, sig: sent.append((pid, sig)))
    monkeypatch.setattr("workagent.web_runs.CANCEL_GRACE", 0.0)

    other = subprocess.Popen(["sleep", "30"])
    try:
        db = sq.db_path()
        _sq_init(db)
        parent, step = _seed_flow_rows(db)
        _seed_parent_pid(parent, other.pid, store._proc_start_ticks(other.pid))

        r = client.post(f"/api/runs/db-{step}/cancel")
        assert r.status_code == 200, r.text
        assert r.json() == {"id": f"db-{step}", "state": "cancelled"}
        assert sent[0] == (other.pid, signal.SIGTERM)
        # killpg is stubbed, so nothing really died: the rows stay running
        # until their owner finalizes them (no force-close while live).
        assert sq.get_run(db, step, include_deleted_worktrees=True)["state"] == "running"
        assert sq.get_run(db, parent, include_deleted_worktrees=True)["state"] == "running"
    finally:
        other.kill()
        other.wait()


def test_cancel_persisted_step_with_live_registry_parent(client, monkeypatch):
    """A registry-held parent flow run is cancelled in place."""
    import signal

    from workagent import store_sqlite as sq

    sent: list[tuple[int, int]] = []
    monkeypatch.setattr("workagent.web_runs.os.killpg",
                        lambda pid, sig: sent.append((pid, sig)))
    db = sq.db_path()
    _sq_init(db)
    parent, step = _seed_flow_rows(db)
    live = client.app.state.registry.create("flow", ["run", "tpl", "ref"],
                                            "flow:tpl:ref")
    with live.lock:
        live.proc = _FakeProc()
        live.id = f"db-{parent}"
        live.db_run_id = parent
        client.app.state.registry.runs[live.id] = live
    try:
        r = client.post(f"/api/runs/db-{step}/cancel")
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "cancelled"
        assert live.state == "cancelled"
        assert sent == [(999999, signal.SIGTERM)]
    finally:
        client.app.state.registry.runs.pop(live.id, None)


def test_cancel_refuses_reused_parent_pid(client, monkeypatch):
    """Stale pid file pointing at an unrelated live process: never kill it."""
    import subprocess
    from workagent import store_sqlite as sq

    sent: list[tuple[int, int]] = []
    monkeypatch.setattr("workagent.web_runs.os.killpg",
                        lambda pid, sig: sent.append((pid, sig)))
    other = subprocess.Popen(["sleep", "30"])
    try:
        db = sq.db_path()
        _sq_init(db)
        parent, step = _seed_flow_rows(db)
        # Wrong ticks on purpose: the guard must refuse this pid.
        _seed_parent_pid(parent, other.pid, 1)
        r = client.post(f"/api/runs/db-{step}/cancel")
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "failed"
        assert sent == []
        assert other.poll() is None
        assert sq.get_run(db, step, include_deleted_worktrees=True)["state"] == "failed"
    finally:
        other.kill()
        other.wait()


def test_cancel_persisted_stale_running_row_closes_it(client):
    """A `running` row with no live process is closed, never left stuck."""
    from workagent import store_sqlite as sq

    db = sq.db_path()
    _sq_init(db)
    parent, step = _seed_flow_rows(db)

    # A run the step spawned is just as stuck, so it closes with the chain.
    spawned = sq.insert_run(db, "review", ["IPG-1"], None, parent_run_id=step,
                            state="running")

    r = client.post(f"/api/runs/db-{step}/cancel")
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "failed"
    step_row = sq.get_run(db, step, include_deleted_worktrees=True)
    parent_row = sq.get_run(db, parent, include_deleted_worktrees=True)
    spawned_row = sq.get_run(db, spawned, include_deleted_worktrees=True)
    assert step_row["state"] == "failed" and step_row["exit_code"] is None
    assert parent_row["state"] == "failed" and parent_row["exit_code"] is None
    assert spawned_row["state"] == "failed" and spawned_row["exit_code"] is None
    # The detail read reports the same state the cancel response did.
    assert client.get(f"/api/runs/db-{step}").json()["state"] == "failed"


def test_cancel_persisted_finished_row_conflicts(client):
    """An already-finalized persisted run is a 409, exactly like a live one."""
    from workagent import store_sqlite as sq

    db = sq.db_path()
    _sq_init(db)
    _parent, step = _seed_flow_rows(db, state="finished", exit_code=0)
    r = client.post(f"/api/runs/db-{step}/cancel")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "conflict"


def test_cancel_unknown_persisted_run_404(client):
    r = client.post("/api/runs/db-99999999/cancel")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_409_on_concurrent_target(client, monkeypatch):
    _stub_spawn(monkeypatch)
    client.post("/api/runs", json={"command": "register",
                                        "args": ["/tmp/a"]}
                     ).json()["run_id"]
    # registry entry exists and target 'register:/tmp/b' is held while
    # running; simulate a long-running run by creating one directly
    client.app.state.registry.targets["register:/tmp/b"] = "held"
    r2 = client.post("/api/runs", json={"command": "register",
                                        "args": ["/tmp/b"]})
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "conflict"
    client.app.state.registry.targets.pop("register:/tmp/b", None)


def test_buffer_truncation(tmp_path, isolated_config):
    _app(tmp_path)
    reg = Registry()
    run = reg.create("register", ["x"], "config")
    for i in range(MAX_LINES + 50):
        run.append(f"line-{i}\n")
    assert run.truncated is True
    assert len(run.lines) == MAX_LINES
    assert run.lines[0][1] == "line-50"


def test_eviction_never_drops_running(tmp_path, isolated_config):
    reg = Registry()
    for i in range(MAX_RUNS):
        run = reg.create("register", [f"/tmp/{i}"], f"t{i}")
        run.state = "succeeded"
    reg.create("register", ["/tmp/live"], "tlive")  # running
    reg.create("register", ["/tmp/live2"], "tlive2")
    states = [r.state for r in reg.runs.values()]
    assert "running" in states
    assert len(reg.runs) <= MAX_RUNS


# ── SSE ───────────────────────────────────────────────────────────────


def test_sse_streams_logs_and_state(client, monkeypatch):
    _stub_spawn(monkeypatch)
    rid = client.post("/api/runs", json={"command": "register",
                                         "args": ["/tmp/nope-wt"]}
                      ).json()["run_id"]
    _wait_state(client, rid, {"needs_input"})
    with client.stream("GET", f"/api/runs/{rid}/events") as resp:
        body = b"".join(resp.iter_raw()).decode()
    assert resp.status_code == 200
    assert "event: log" in body
    assert "event: state" in body
    assert '"state": "needs_input"' in body
    assert body.endswith("\n\n")


def test_sse_last_event_id_resume(client, monkeypatch):
    _stub_spawn(monkeypatch)
    rid = client.post("/api/runs", json={"command": "cleanup",
                                         "args": ["IPG-1", "--dry-run"]}
                      ).json()["run_id"]
    _wait_state(client, rid, {"succeeded"})
    with client.stream("GET", f"/api/runs/{rid}/events",
                       headers={"Last-Event-ID": "0"}) as resp:
        full = b"".join(resp.iter_raw()).decode()
    n_logs = full.count("event: log")
    with client.stream("GET", f"/api/runs/{rid}/events",
                       headers={"Last-Event-ID": str(n_logs)}) as resp:
        tail = b"".join(resp.iter_raw()).decode()
    assert "event: log" not in tail
    assert "event: state" in tail


# ── read endpoints ────────────────────────────────────────────────────


def test_info_and_static(client):
    info = client.get("/api/info").json()
    assert info["network_exposed"] is False
    assert info["port"] == 3344
    assert client.get("/").text == "<html>index</html>"
    assert client.get("/app.js").text == "console.log(1)"
    assert client.get("/deep/route").text == "<html>index</html>"
    assert client.get("/api/nope").status_code == 404


def test_status_endpoints(client):
    store.record_link("jira:IPG-1", {"issue": "IPG-1",
                                     "worktree": "/tmp/wt", "branch": "b",
                                     "repo": "/tmp/repo"})
    all_sessions = client.get("/api/status").json()
    assert "jira:IPG-1" in all_sessions
    detail = client.get("/api/status", params={"ref": "IPG-1"}).json()
    assert detail["key"] == "jira:IPG-1"
    assert detail["worktree"] == "/tmp/wt"
    missing = client.get("/api/status", params={"ref": "IPG-999"})
    assert missing.status_code == 404


def test_status_include_inactive(client):
    store.record_link("jira:IPG-9", {"issue": "IPG-9",
                                     "worktree": "/tmp/wt", "branch": "b",
                                     "repo": "/tmp/repo"})
    store.set_worktree_active("jira:IPG-9", False)
    assert "jira:IPG-9" not in client.get("/api/status").json()
    body = client.get("/api/status", params={"include_inactive": "true"}).json()
    assert "jira:IPG-9" in body

def test_api_status_carries_active_and_deleted_at(client):
    """Deactivated/deleted table filters need `active`/`deleted_at` in the payload."""
    store.record_link("jira:IPG-10", {"issue": "IPG-10",
                                      "worktree": "/tmp/wt10", "branch": "b10",
                                      "repo": "/tmp/repo"})
    store.record_link("jira:IPG-11", {"issue": "IPG-11",
                                      "worktree": "/tmp/wt11", "branch": "b11",
                                      "repo": "/tmp/repo"})
    store.set_worktree_active("jira:IPG-10", False)
    store.soft_delete_worktree("jira:IPG-11")
    body = client.get("/api/status", params={"include_inactive": "true",
                                              "include_deleted": "true"}).json()
    assert body["jira:IPG-10"]["active"] == 0
    assert not body["jira:IPG-10"]["deleted_at"]
    assert body["jira:IPG-11"]["deleted_at"]


def test_api_status_includes_harness(client):
    store.record_link("jira:IPG-1", {"issue": "IPG-1",
                                     "worktree": "/tmp/wt", "branch": "b",
                                     "repo": "/tmp/repo"})
    store.record_harness_run("jira:IPG-1", "omp", "/tmp/wt")
    all_sessions = client.get("/api/status").json()
    assert all_sessions["jira:IPG-1"]["harness"].startswith("omp ")
    detail = client.get("/api/status", params={"ref": "IPG-1"}).json()
    assert detail["harness"].startswith("omp ")


def test_api_status_includes_wt_valid(client, tmp_path):
    """Task 7 invalid-row seam: enriched entries carry wt_valid."""
    wt = tmp_path / "wt-valid"
    wt.mkdir()
    store.record_link("jira:IPG-1", {"issue": "IPG-1",
                                     "worktree": "/nonexistent/wt",
                                     "branch": "b", "repo": "/tmp/repo"})
    store.record_link("jira:IPG-2", {"issue": "IPG-2",
                                     "worktree": str(wt),
                                     "branch": "b", "repo": "/tmp/repo"})
    body = client.get("/api/status").json()
    assert body["jira:IPG-1"]["wt_valid"] is False
    assert body["jira:IPG-2"]["wt_valid"] in (True, False)
    detail = client.get("/api/status", params={"ref": "IPG-1"}).json()
    assert detail["wt_valid"] is False
    links = client.get("/api/links").json()
    assert links["worktrees"]["jira:IPG-1"]["wt_valid"] is False


def test_path_endpoint(client, tmp_path):
    wt = tmp_path / "wt2"
    wt.mkdir()
    store.record_link("jira:IPG-2", {"issue": "IPG-2",
                                     "worktree": str(wt), "branch": "b",
                                     "repo": "/tmp/repo"})
    r = client.get("/api/path", params={"ref": "IPG-2"})
    assert r.status_code == 200
    assert r.json()["worktree"] == str(wt)


def test_repos_and_links_endpoints(client):
    store.save_config({"repos": {"projectx": {"path": "/tmp/px"}},
                       "trackers": {"jira:IPG": {"repos": ["/tmp/px"]}}})
    repos = client.get("/api/repos").json()
    assert repos[0]["name"] == "projectx"
    links = client.get("/api/links").json()
    assert links["trackers"]["jira:IPG"]["repos"] == ["/tmp/px"]
    assert "worktrees" in links


def test_links_worktrees_key_launch_prefill(client):
    """Launch-page prefill validates refs against links.worktrees.

    Breaking rename (issue #7): the old "sessions" key is gone; the response
    must expose exactly {"trackers", "worktrees"} and the worktree mapping
    must contain recorded keys.
    """
    store.record_link("jira:IPG-1", {"issue": "IPG-1",
                                     "worktree": "/tmp/wt", "branch": "b",
                                     "repo": "/tmp/repo"})
    links = client.get("/api/links").json()
    assert set(links) == {"trackers", "worktrees"}
    assert "jira:IPG-1" in links["worktrees"]


def test_doctor_endpoint(client):
    r = client.get("/api/doctor").json()
    assert set(r) >= {"status", "tools", "live_hash"}


def test_service_endpoint(client, monkeypatch):
    """GET /api/service: read-only unit state, always 200, never raises."""
    from workagent import service as _svc
    monkeypatch.setattr(_svc, "_run_systemctl",
                        lambda *a: type("R", (), {"returncode": 0, "stdout": "active", "stderr": ""})())
    r = client.get("/api/service")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"installed", "active", "state"}
    assert body["active"] is True and body["state"] == "active"


def test_service_endpoint_no_unit_no_bus(client, monkeypatch, tmp_path):
    import os
    from workagent import service as _svc
    monkeypatch.setenv("HOME", str(tmp_path))
    def _boom(*a):
        raise FileNotFoundError("systemctl")
    monkeypatch.setattr(_svc, "_run_systemctl", _boom)
    body = client.get("/api/service").json()
    assert body == {"installed": False, "active": False,
                    "state": "unknown: systemctl"}


def test_api_status_enrichment_no_registry_or_store_errors(client, caplog):
    """GET /api/status must enrich runs/flows without AttributeError warnings."""
    import logging
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    store.record_link("jira:IPG-1", {"issue": "IPG-1",
                                     "worktree": "/tmp/wt", "branch": "b",
                                     "repo": "/tmp/repo"})
    store.record_link("jira:IPG-2", {"issue": "IPG-2",
                                     "worktree": "/tmp/wt2", "branch": "b2",
                                     "repo": "/tmp/repo"})
    sq.insert_run(db, "review", ["IPG-1"], exit_code=1, worktree_ref="jira:IPG-1", state="failed")
    store.create_template(name="Quick", label="quick", steps='[{"kind": "start"}, {"kind": "review"}]')
    flow = store.create_flow(template_label="quick", worktree_ref="jira:IPG-2")
    store.update_flow(flow["id"], status="running")
    with caplog.at_level(logging.WARNING, logger="workagent.webapp"):
        resp = client.get("/api/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["jira:IPG-1"]["kanban_column"] == "needs_you"
    assert body["jira:IPG-1"]["attention_reason"] == "run_failed"
    assert body["jira:IPG-2"]["kanban_column"] == "working"
    assert "Failed to list runs for status enrichment" not in caplog.text
    assert "Failed to list flows for status enrichment" not in caplog.text


def test_api_status_unknown_stale_run_and_post_release_prodtest_failure(client):
    """Issue #307: stale DB run -> unknown; prodtest failed after release -> needs_you."""
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    store.record_link("jira:IPG-10", {"issue": "IPG-10",
                                      "worktree": "/tmp/wt10", "branch": "b10",
                                      "repo": "/tmp/repo"})
    store.record_link("jira:IPG-11", {"issue": "IPG-11",
                                      "worktree": "/tmp/wt11", "branch": "b11",
                                      "repo": "/tmp/repo"})
    store.record_link("jira:IPG-12", {"issue": "IPG-12",
                                      "worktree": "/tmp/wt12", "branch": "b12",
                                      "repo": "/tmp/repo"})
    # Stale running DB row with exit_code=None and not in live registry
    sq.insert_run(db, "sync", ["IPG-10"], exit_code=None, worktree_ref="jira:IPG-10", state="running")
    # Failed run on IPG-11 with open PR
    sq.insert_run(db, "review", ["IPG-11"], exit_code=1, worktree_ref="jira:IPG-11", state="failed")
    # Post-release merged PR with failed prodtest on IPG-12
    store.save_pr_cache({
        "b11": {"pr": {"number": 11, "state": "open", "url": "https://x/11"}, "checked_at": "2099-01-01T00:00:00+00:00"},
        "b12": {"pr": {"number": 12, "state": "merged", "url": "https://x/12"}, "checked_at": "2099-01-01T00:00:00+00:00"},
    })
    sq.upsert_prodtest(db, "IPG-12", worktree_ref="jira:IPG-12", status="failed")

    resp = client.get("/api/status")
    assert resp.status_code == 200
    body = resp.json()

    assert body["jira:IPG-10"]["kanban_column"] == "in_review"
    assert body["jira:IPG-10"]["display_status"] == "Run state unknown"
    assert body["jira:IPG-10"]["attention_reason"] is None

    assert body["jira:IPG-11"]["kanban_column"] == "needs_you"
    assert body["jira:IPG-11"]["attention_reason"] == "run_failed"

    assert body["jira:IPG-12"]["kanban_column"] == "needs_you"
    assert body["jira:IPG-12"]["attention_reason"] == "prodtest_failed"
    assert body["jira:IPG-12"]["display_status"] == "Prodtest failed"


# ── argv building (same-code child) ──────────────────────────────────


def test_build_argv_uses_same_interpreter():
    argv = _build_argv("start", ["-v", "IPG-1", "--no-tty"])
    assert argv[0].endswith("python") or argv[0].endswith("python3")
    assert argv[1:3] == ["-m", "workagent"]
    assert argv[3] == "-v"
    assert argv[4:] == ["start", "IPG-1", "--no-tty"]


def test_error_shape_on_404(client):
    r = client.get("/api/runs/nope")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "not_found",
                                  "message": "no such run: nope"}}


# ── static-dir resolution ────────────────────────────────────────────


def test_default_static_dir_prefers_source_tree(monkeypatch, tmp_path):
    from workagent import cli
    fake_src = tmp_path / "src"
    (fake_src / "web" / "dist").mkdir(parents=True)
    (fake_src / "web" / "dist" / "index.html").write_text("x")
    monkeypatch.setattr(cli.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        cli, "__file__", str(fake_src / "src" / "workagent" / "cli.py"))
    assert cli._default_static_dir() == fake_src / "web" / "dist"


def test_default_static_dir_falls_back_to_receipt(monkeypatch, tmp_path):
    from workagent import cli
    installed_src = tmp_path / "installed"
    (installed_src / "web" / "dist").mkdir(parents=True)
    (installed_src / "web" / "dist" / "index.html").write_text("x")
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(
        {"source_dir": str(installed_src), "source_hash": "abc"}))
    # cli.py lives outside any source tree with a built UI (site-packages),
    # home has no receipt at the default path -> point home at tmp and
    # write the receipt there.
    monkeypatch.setattr(cli.Path, "home", lambda: tmp_path)
    receipt_dir = tmp_path / ".local" / "share" / "workagent"
    receipt_dir.mkdir(parents=True)
    receipt_dir.joinpath("install-receipt.json").write_text(
        json.dumps({"source_dir": str(installed_src)}))
    monkeypatch.setattr(
        cli, "__file__", str(tmp_path / "site-packages" / "workagent" / "cli.py"))
    assert cli._default_static_dir() == installed_src / "web" / "dist"


def test_default_static_dir_no_receipt_returns_source_default(
        monkeypatch, tmp_path):
    from workagent import cli
    monkeypatch.setattr(cli.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        cli, "__file__", str(tmp_path / "site-packages" / "workagent" / "cli.py"))
    assert cli._default_static_dir() == \
        tmp_path / "web" / "dist"


def test_get_config_lists_harnesses(client, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda b: f"/usr/bin/{b}" if b == "agy-guard" else None)
    r = client.get("/api/config")
    assert r.status_code == 200
    body = r.json()
    assert body["default_harness"] == "agy"
    assert body["supported_harnesses"] == ["agy", "gmd", "omp"]
    by_name = {h["name"]: h for h in body["harnesses"]}
    assert by_name["agy"]["available"] is True and by_name["agy"]["binary"] == "agy-guard"
    assert by_name["gmd"]["available"] is False and by_name["gmd"]["binary"] == "gmd"
    assert by_name["omp"]["available"] is False and by_name["omp"]["binary"] == "omp"


def test_post_runs_config_set(client, isolated_config):
    r = client.post("/api/runs", json={
        "command": "config",
        "args": ["set", "default-harness", "omp"],
        "confirm": False,
    })
    assert r.status_code == 202
    body = r.json()
    assert "run_id" in body
    rid = body["run_id"]
    assert _wait_state(client, rid, {"succeeded"}) == "succeeded"
    run_detail = client.get(f"/api/runs/{rid}").json()
    assert run_detail["command"] == "config"
    assert run_detail["target"] == "config"
    assert run_detail["exit_code"] == 0
    assert store.default_harness() == "omp"
    assert client.get("/api/config").json()["default_harness"] == "omp"



# ── /api/issues + /api/candidates (candidates listing) ────────────────
