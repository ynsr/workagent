"""Tests for server-managed PTY sessions, WebSocket streaming, security, and #372 integration (#373)."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from workagent import flow_terminal as ft
from workagent import store, web_auth
from workagent.cli_flow_util import spawn_terminal_step
from workagent.web_pty import PtyManager
from workagent.webapp import create_app


def _make_app(tmp_path: Path):
    static = tmp_path / "dist"
    static.mkdir(parents=True, exist_ok=True)
    (static / "index.html").write_text("<html></html>", encoding="utf-8")
    return create_app(
        static,
        "127.0.0.1",
        0,
        [],
        enable_watcher=False,
        enable_cache_scheduler=False,
    )


def _wait_for_exit(
    client: TestClient,
    pty_id: str,
    timeout_s: float = 5.0,
    headers: dict[str, str] | None = None,
) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/pty/sessions/{pty_id}", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        if data["state"] == "exited":
            return data
        time.sleep(0.05)
    raise AssertionError(f"PTY session {pty_id} did not exit within {timeout_s}s")


def test_pty_lifecycle_io_resize_scrollback_and_detach(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post(
            "/api/pty/sessions",
            json={
                "command": "echo READY_LINE; read line; echo GOT:$line; exit 0",
                "cwd": str(tmp_path),
                "cols": 100,
                "rows": 30,
                "flow_id": 42,
                "step_index": 1,
                "harness": "agy",
            },
        )
        assert resp.status_code == 200
        session = resp.json()
        pty_id = session["pty_id"]
        assert session["state"] == "running"
        assert session["cols"] == 100
        assert session["rows"] == 30

        # Attach first WS client, verify ready + output, resize, detach without killing.
        with client.websocket_connect(
            f"/api/pty/sessions/{pty_id}/ws",
            headers={"Host": "localhost"},
        ) as ws:
            ready = json.loads(ws.receive_text())
            assert ready["type"] == "ready"
            assert ready["pty_id"] == pty_id
            ws.send_text(json.dumps({"type": "resize", "cols": 132, "rows": 40}))
            collected = bytearray()
            deadline = time.monotonic() + 3.0
            while b"READY_LINE" not in collected and time.monotonic() < deadline:
                msg = ws.receive()
                if msg.get("bytes"):
                    collected.extend(msg["bytes"])
            assert b"READY_LINE" in collected

        # Detach must NOT kill the running PTY session.
        time.sleep(0.1)
        info = client.get(f"/api/pty/sessions/{pty_id}").json()
        assert info["state"] == "running"
        assert info["cols"] == 132
        assert info["rows"] == 40

        # Reconnect, verify scrollback replay, send input, observe exit.
        with client.websocket_connect(
            f"/api/pty/sessions/{pty_id}/ws",
            headers={"Host": "localhost"},
        ) as ws2:
            ready2 = json.loads(ws2.receive_text())
            assert ready2["type"] == "ready"
            replay = ws2.receive_bytes()
            assert b"READY_LINE" in replay
            ws2.send_text(json.dumps({"type": "input", "data": "hello-pty\n"}))
            collected2 = bytearray()
            exit_msg = None
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and exit_msg is None:
                msg = ws2.receive()
                if msg.get("bytes"):
                    collected2.extend(msg["bytes"])
                elif msg.get("text"):
                    parsed = json.loads(msg["text"])
                    if parsed.get("type") == "exit":
                        exit_msg = parsed
            assert b"GOT:hello-pty" in collected2
            assert exit_msg is not None
            assert exit_msg["exit_code"] == 0

        final = _wait_for_exit(client, pty_id)
        assert final["exit_code"] == 0

        log_file = Path(os.environ["WORKAGENT_CONFIG_DIR"]) / "runs" / "_pty" / f"{pty_id}.log"
        assert log_file.is_file()
        assert b"READY_LINE" in log_file.read_bytes()


def test_pty_ws_security_and_internal_token(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    cfg = store.load_config()
    cfg["auth"] = {
        "username": "admin",
        "password_hash": web_auth.hash_password("secret-pw"),
    }
    store.save_config(cfg)
    token, _ = web_auth.create_token("admin")

    with TestClient(app, base_url="http://localhost") as client:
        # Unauthenticated POST without internal token is rejected.
        r_unauth = client.post("/api/pty/sessions", json={"command": "echo nope"})
        assert r_unauth.status_code == 401

        # Internal token allows local child flow run to create PTY session.
        internal_tok = app.state.pty_internal_token
        r_internal = client.post(
            "/api/pty/sessions",
            json={"command": "echo internal-ok; sleep 5"},
            headers={"X-Workagent-Internal-Token": internal_tok},
        )
        assert r_internal.status_code == 200
        pty_id = r_internal.json()["pty_id"]

        # WS without token rejected with 4401.
        try:
            with client.websocket_connect(
                f"/api/pty/sessions/{pty_id}/ws",
                headers={"Host": "localhost"},
            ):
                raise AssertionError("expected WS close 4401")
        except Exception as exc:
            assert getattr(exc, "code", None) == 4401

        # WS with mismatched Origin rejected with 4403.
        try:
            with client.websocket_connect(
                f"/api/pty/sessions/{pty_id}/ws?token={token}",
                headers={"Host": "localhost", "Origin": "https://evil.example"},
            ):
                raise AssertionError("expected WS close 4403")
        except Exception as exc:
            assert getattr(exc, "code", None) == 4403

        # WS with bad Host rejected with 4403.
        try:
            with client.websocket_connect(
                f"/api/pty/sessions/{pty_id}/ws?token={token}",
                headers={"Host": "evil.example"},
            ):
                raise AssertionError("expected WS close 4403")
        except Exception as exc:
            assert getattr(exc, "code", None) == 4403

        # WS with valid ?token= accepted.
        with client.websocket_connect(
            f"/api/pty/sessions/{pty_id}/ws?token={token}",
            headers={"Host": "localhost"},
        ) as ws:
            ready = json.loads(ws.receive_text())
            assert ready["type"] == "ready"
            assert ready["pty_id"] == pty_id

        # Stop cleanly.
        r_stop = client.post(
            f"/api/pty/sessions/{pty_id}/stop",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r_stop.status_code == 200
        _wait_for_exit(client, pty_id, headers={"Authorization": f"Bearer {token}"})


def test_pty_finish_and_stop_integrate_with_terminal_wrap(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        # Bad flow_id and outside sentinel_path are rejected with 400.
        assert client.post("/api/pty/sessions", json={"command": "echo x", "flow_id": "abc"}).status_code == 400
        assert (
            client.post(
                "/api/pty/sessions",
                json={"command": "echo x", "sentinel_path": str(tmp_path / "escape.json")},
            ).status_code
            == 400
        )
        # Finish -> SIGUSR1 + .finish marker -> sentinel state="ok", continue=True, reason="web_finish".
        sentinel_ok = ft.sentinel_path_for(1, 0)
        cmd_ok = ft.build_wrapper_command(
            flow_id=1,
            step_index=0,
            run_id=0,
            sentinel=sentinel_ok,
            parent_pid=os.getpid(),
            inner_cmd=f"{sys.executable} -c 'import time; time.sleep(30)'",
            total_steps=2,
            auto_continue=True,
        )
        resp_ok = client.post(
            "/api/pty/sessions",
            json={
                "command": cmd_ok,
                "cwd": str(tmp_path),
                "flow_id": 1,
                "step_index": 0,
                "sentinel_path": str(sentinel_ok),
            },
        )
        assert resp_ok.status_code == 200
        pty_ok = resp_ok.json()["pty_id"]

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = ft.read_sentinel(sentinel_ok)
            if cur and cur.get("state") == "running" and cur.get("child_pid"):
                break
            time.sleep(0.05)

        r_fin = client.post(f"/api/pty/sessions/{pty_ok}/finish")
        assert r_fin.status_code == 200
        final_ok = _wait_for_exit(client, pty_ok)
        assert final_ok["exit_code"] == 0
        s_ok = ft.read_sentinel(sentinel_ok)
        assert s_ok is not None
        assert s_ok["state"] == "ok"
        assert s_ok["continue"] is True
        assert s_ok["reason"] == "web_finish"

        # Stop -> SIGTERM without marker -> sentinel state="paused", continue=False.
        sentinel_stop = ft.sentinel_path_for(2, 0)
        cmd_stop = ft.build_wrapper_command(
            flow_id=2,
            step_index=0,
            run_id=0,
            sentinel=sentinel_stop,
            parent_pid=os.getpid(),
            inner_cmd=f"{sys.executable} -c 'import time; time.sleep(30)'",
            total_steps=2,
            auto_continue=True,
        )
        resp_stop = client.post(
            "/api/pty/sessions",
            json={
                "command": cmd_stop,
                "cwd": str(tmp_path),
                "flow_id": 2,
                "step_index": 0,
                "sentinel_path": str(sentinel_stop),
            },
        )
        assert resp_stop.status_code == 200
        pty_stop = resp_stop.json()["pty_id"]

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = ft.read_sentinel(sentinel_stop)
            if cur and cur.get("state") == "running" and cur.get("child_pid"):
                break
            time.sleep(0.05)

        r_stop = client.post(f"/api/pty/sessions/{pty_stop}/stop")
        assert r_stop.status_code == 200
        _wait_for_exit(client, pty_stop)
        s_stop = ft.read_sentinel(sentinel_stop)
        assert s_stop is not None
        assert s_stop["state"] == "paused"
        assert s_stop["continue"] is False


def test_spawn_terminal_step_routes_headless_to_web_pty(monkeypatch, tmp_path: Path) -> None:
    captured: dict = {}

    def _fake_spawn_via_web_pty(serve_url: str, internal_token: str = "", **kwargs):
        captured["serve_url"] = serve_url
        captured["internal_token"] = internal_token
        captured.update(kwargs)
        return {"pty_id": "abc123def456", "pid": 4321, "state": "running"}

    os_called: list[str] = []

    monkeypatch.setenv("WORKAGENT_SERVE_URL", "http://127.0.0.1:3344")
    monkeypatch.setenv("WORKAGENT_PTY_INTERNAL_TOKEN", "tok-xyz")
    monkeypatch.delenv("WORKAGENT_TERMINAL_BACKEND", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(ft, "spawn_via_web_pty", _fake_spawn_via_web_pty)
    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal", lambda cmd, cwd="": os_called.append(cmd) or 999)

    res = spawn_terminal_step("start", ["github:o/r#1"], cwd=str(tmp_path), harness="agy")
    assert res["terminal_backend"] == "web_pty"
    assert res["pty_id"] == "abc123def456"
    assert res["terminal_pid"] == 4321
    assert captured["serve_url"] == "http://127.0.0.1:3344"
    assert captured["internal_token"] == "tok-xyz"
    assert os_called == []

    # Opt out to OS terminal via WORKAGENT_TERMINAL_BACKEND=os.
    monkeypatch.setenv("WORKAGENT_TERMINAL_BACKEND", "os")
    res_os = spawn_terminal_step("start", ["github:o/r#1"], cwd=str(tmp_path), harness="agy")
    assert res_os.get("terminal_backend") is None
    assert res_os["terminal_pid"] == 999
    assert len(os_called) == 1


def test_pty_manager_shutdown_stops_active_sessions(tmp_path: Path) -> None:
    mgr = PtyManager()
    session = mgr.create_session(command="sleep 30", cwd=str(tmp_path))
    assert session.state == "running"
    mgr.shutdown()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and session.state != "exited":
        time.sleep(0.05)
    assert session.state == "exited"


def test_pty_subscribe_exited_sends_single_exit_frame(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post(
            "/api/pty/sessions",
            json={"command": "echo DONE; exit 7", "cwd": str(tmp_path)},
        )
        assert resp.status_code == 200
        pty_id = resp.json()["pty_id"]
        final = _wait_for_exit(client, pty_id)
        assert final["exit_code"] == 7

        with client.websocket_connect(
            f"/api/pty/sessions/{pty_id}/ws",
            headers={"Host": "localhost"},
        ) as ws:
            ready = json.loads(ws.receive_text())
            assert ready["type"] == "ready"
            assert ready["state"] == "exited"
            assert ready["exit_code"] == 7
            replay = ws.receive_bytes()
            assert b"DONE" in replay
            exit_msg = json.loads(ws.receive_text())
            assert exit_msg == {"type": "exit", "exit_code": 7, "state": "exited"}
            # Confirm no duplicate exit frame follows.
            try:
                extra = ws.receive_text()
            except Exception:
                extra = None
            assert extra is None


def test_pty_finish_is_idempotent(monkeypatch, tmp_path: Path) -> None:
    mgr = PtyManager()
    session = mgr.create_session(command="sleep 30", cwd=str(tmp_path))
    started_threads: list[str] = []
    real_thread_cls = __import__("threading").Thread

    class _SpyThread(real_thread_cls):
        def start(self) -> None:
            started_threads.append(self.name)
            return super().start()

    monkeypatch.setattr("workagent.web_pty.threading.Thread", _SpyThread)
    try:
        session.finish()
        session.finish()
        finish_threads = [n for n in started_threads if "workagent-pty-finish-" in n]
        assert len(finish_threads) == 1
    finally:
        mgr.shutdown()


def test_spawn_via_web_pty_bypasses_ambient_proxy(monkeypatch) -> None:
    import urllib.request

    captured: dict = {}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return json.dumps({"pty_id": "p-123", "state": "running"}).encode("utf-8")

    class _FakeOpener:
        def open(self, req, timeout=None):
            captured["url"] = req.full_url
            captured["timeout"] = timeout
            return _FakeResp()

    def _fake_build_opener(*handlers):
        captured["handlers"] = handlers
        return _FakeOpener()

    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setattr(urllib.request, "build_opener", _fake_build_opener)

    res = ft.spawn_via_web_pty("http://127.0.0.1:3344", "tok", command="echo hi")
    assert res["pty_id"] == "p-123"
    assert len(captured["handlers"]) == 1
    assert isinstance(captured["handlers"][0], urllib.request.ProxyHandler)
    assert captured["handlers"][0].proxies == {}


def test_run_terminal_wrap_kills_tmux_session_on_web_finish(monkeypatch, tmp_path: Path) -> None:
    sentinel = tmp_path / "flow-1-step-0.json"
    sentinel.with_name(sentinel.name + ".finish").write_text("finish\n", encoding="utf-8")
    killed: list[list[str]] = []

    monkeypatch.setattr(ft.shutil, "which", lambda name: "/usr/bin/tmux" if name == "tmux" else None)
    monkeypatch.setattr(ft, "_run_via_tmux", lambda **kwargs: (0, True))
    monkeypatch.setattr(
        ft.subprocess,
        "run",
        lambda argv, **kwargs: killed.append(argv) or __import__("types").SimpleNamespace(returncode=0),
    )

    rc = ft.run_terminal_wrap(
        flow_id=1,
        step_index=0,
        run_id=0,
        sentinel=sentinel,
        parent_pid=os.getpid(),
        inner_argv=["echo", "hi"],
        use_tmux=True,
    )
    assert rc == 0
    assert ["tmux", "kill-session", "-t", "wa-flow-1-step-0"] in killed
    data = ft.read_sentinel(sentinel)
    assert data is not None
    assert data["state"] == "ok"
    assert data["reason"] == "web_finish"


def test_web_runs_spawn_scopes_pty_token_to_flow(monkeypatch, tmp_path: Path) -> None:
    from workagent import run_store, run_supervised, web_runs

    seen_envs: dict[str, dict[str, str]] = {}

    def _fake_popen(argv, **kwargs):
        cmd_key = kwargs.get("env", {}).get("TEST_CMD", "")
        seen_envs[cmd_key] = dict(kwargs.get("env") or {})
        return __import__("types").SimpleNamespace(pid=12345)

    monkeypatch.setattr(web_runs.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(web_runs, "_precreate_run_row", lambda *a, **kw: None)
    monkeypatch.setattr(run_store, "new_run_dir", lambda rid: tmp_path / rid)
    monkeypatch.setattr(run_store, "write_meta", lambda *a, **kw: None)
    monkeypatch.setattr(run_supervised, "supervisor_argv", lambda d, argv, run_id=0: argv)
    monkeypatch.setattr(web_runs, "_start_tailer", lambda *a, **kw: None)

    reg = web_runs.Registry()
    reg.serve_url = "http://127.0.0.1:3344"
    reg.pty_internal_token = "secret-internal-token"

    for cmd in ("start", "flow"):
        monkeypatch.setenv("TEST_CMD", cmd)
        run = web_runs.Run(
            id=f"r-{cmd}",
            command=cmd,
            args=[],
            target=f"{cmd}:target",
            argv=["echo", cmd],
        )
        web_runs._spawn(run, reg)

    assert "WORKAGENT_PTY_INTERNAL_TOKEN" not in seen_envs["start"]
    assert "WORKAGENT_SERVE_URL" not in seen_envs["start"]
    assert seen_envs["flow"]["WORKAGENT_PTY_INTERNAL_TOKEN"] == "secret-internal-token"
    assert seen_envs["flow"]["WORKAGENT_SERVE_URL"] == "http://127.0.0.1:3344"


def test_pty_orchestrator_resume_spawns_reuses_and_validates(monkeypatch, tmp_path: Path) -> None:
    from workagent import orchestrator_uri as ou

    orig_build = ou.build_orchestrator_resume_argv

    def _fake_build(parsed):
        orig_build(parsed)  # exercise real validation (rejects gmd:// etc.)
        return ["bash", "-lc", f"echo RESUMED:{parsed.scheme}:{parsed.target}; sleep 5"]

    monkeypatch.setattr(ou, "build_orchestrator_resume_argv", _fake_build)

    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        # Reject missing / invalid / non-TUI web URIs
        assert client.post("/api/pty/orchestrator-resume", json={}).status_code == 400
        assert (
            client.post(
                "/api/pty/orchestrator-resume",
                json={"uri": "gmd://chat/https://gemini.google.com/app/abc"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/pty/orchestrator-resume",
                json={"uri": "gmd://chat/http://insecure.example/x"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/pty/orchestrator-resume",
                json={"uri": "omp://file//tmp/bad\x00path.jsonl"},
            ).status_code
            == 400
        )

        # Spawn agy orchestrator resume PTY
        r1 = client.post(
            "/api/pty/orchestrator-resume",
            json={
                "uri": "agy://conversation/conv-123",
                "cwd": str(tmp_path),
                "flow_id": 7,
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["reused"] is False
        assert d1["state"] == "running"
        assert d1["harness"] == "agy"
        assert d1["flow_id"] == 7
        assert d1["orchestrator_uri"] == "agy://conversation/conv-123"

        # Second call for same running URI attaches/reuses existing PTY
        r2 = client.post(
            "/api/pty/orchestrator-resume",
            json={"uri": "agy://conversation/conv-123"},
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["reused"] is True
        assert d2["pty_id"] == d1["pty_id"]

        # Spawn omp://session PTY
        r3 = client.post(
            "/api/pty/orchestrator-resume",
            json={"uri": "omp://session/sess-99", "cwd": str(tmp_path)},
        )
        assert r3.status_code == 200
        d3 = r3.json()
        assert d3["reused"] is False
        assert d3["harness"] == "omp"
        assert d3["orchestrator_uri"] == "omp://session/sess-99"

        # Stop spawned PTYs cleanly
        client.post(f"/api/pty/sessions/{d1['pty_id']}/stop")
        client.post(f"/api/pty/sessions/{d3['pty_id']}/stop")
