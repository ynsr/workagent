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
