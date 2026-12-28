"""HTTP and WebSocket routes for server-managed PTY sessions (#373)."""
from __future__ import annotations

import asyncio
import ipaddress
import json
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from . import web_auth
from .web_args import ApiError
from .web_pty import PtyManager


def _extract_hostname(host_header: str) -> str:
    if host_header.startswith("["):
        return host_header.split("]")[0].lstrip("[").lower()
    return host_header.rsplit(":", 1)[0].lower()


def _is_ip_literal(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return False


def _ws_token(websocket: WebSocket) -> str | None:
    cookie_val = websocket.cookies.get(web_auth.COOKIE_NAME)
    if cookie_val:
        return str(cookie_val)
    auth_header = str(websocket.headers.get("authorization") or "")
    if auth_header.lower().startswith("bearer "):
        tok = auth_header[7:].strip()
        if tok:
            return tok
    qtok = (websocket.query_params.get("token") or "").strip()
    return qtok or None


def register_pty_routes(
    app: FastAPI,
    pty_manager: PtyManager,
    *,
    allowed_hosts: set[str],
    network_exposed: bool = False,
) -> None:
    """Mount `/api/pty/sessions*` REST and WebSocket endpoints on *app*."""
    del network_exposed  # Host/Origin/auth checks apply uniformly.

    @app.get("/api/pty/sessions")
    async def list_pty_sessions() -> dict[str, Any]:
        return {"sessions": pty_manager.list_sessions()}

    @app.get("/api/pty/sessions/{pty_id}")
    async def get_pty_session(pty_id: str) -> dict[str, Any]:
        session = pty_manager.get(pty_id)
        if session is None:
            raise ApiError("not_found", f"unknown PTY session: {pty_id}", 404)
        return session.to_dict()

    @app.post("/api/pty/sessions")
    async def create_pty_session(body: dict[str, Any]) -> dict[str, Any]:
        command = str(body.get("command") or "").strip()
        if not command:
            raise ApiError("bad_arg", "command is required", 400)
        cwd = str(body.get("cwd") or "").strip()
        cols_raw = body.get("cols", 120)
        rows_raw = body.get("rows", 36)
        try:
            cols = int(cols_raw)
            rows = int(rows_raw)
            flow_id = int(body["flow_id"]) if body.get("flow_id") is not None else None
            step_index = int(body["step_index"]) if body.get("step_index") is not None else None
            run_id = int(body["run_id"]) if body.get("run_id") is not None else None
        except (TypeError, ValueError):
            raise ApiError("bad_arg", "cols, rows, flow_id, step_index, and run_id must be integers", 400)
        sentinel_path = str(body.get("sentinel_path") or "").strip()
        if sentinel_path:
            from pathlib import Path
            from . import store_sqlite as _sq

            allowed_dir = (_sq.runs_dir() / "_terminal").resolve()
            resolved_sentinel = Path(sentinel_path).resolve()
            if not resolved_sentinel.is_relative_to(allowed_dir):
                raise ApiError("bad_arg", "sentinel_path must reside inside runs/_terminal", 400)
            sentinel_path = str(resolved_sentinel)
        try:
            session = pty_manager.create_session(
                command=command,
                cwd=cwd,
                cols=cols,
                rows=rows,
                flow_id=flow_id,
                step_index=step_index,
                run_id=run_id,
                worktree_ref=str(body.get("worktree_ref") or ""),
                harness=str(body.get("harness") or ""),
                orchestrator_uri=str(body.get("orchestrator_uri") or ""),
                sentinel_path=sentinel_path,
            )
        except OSError as exc:
            raise ApiError("spawn_failed", f"failed to open PTY: {exc}", 500)
        return session.to_dict()

    @app.post("/api/pty/orchestrator-resume")
    async def resume_orchestrator_pty(body: dict[str, Any]) -> dict[str, Any]:
        """Spawn or attach a server-managed PTY resuming a TUI orchestrator URI."""
        from pathlib import Path
        from . import store as _store
        from .orchestrator_uri import (
            OrchestratorUriError,
            build_orchestrator_resume_command,
            parse_orchestrator_uri,
        )

        raw_uri = str(body.get("uri") or "").strip()
        if not raw_uri:
            raise ApiError("bad_arg", "uri is required", 400)
        try:
            parsed = parse_orchestrator_uri(raw_uri)
            command = build_orchestrator_resume_command(parsed)
        except OrchestratorUriError as exc:
            raise ApiError("bad_arg", str(exc), 400) from exc

        cols_raw = body.get("cols", 120)
        rows_raw = body.get("rows", 36)
        try:
            cols = int(cols_raw)
            rows = int(rows_raw)
            flow_id = int(body["flow_id"]) if body.get("flow_id") is not None else None
        except (TypeError, ValueError):
            raise ApiError("bad_arg", "cols, rows, and flow_id must be integers", 400)

        existing = pty_manager.find_running_by_orchestrator_uri(parsed.canonical)
        if existing is not None:
            return {**existing.to_dict(), "reused": True}

        worktree_ref = str(body.get("worktree_ref") or "").strip()
        cwd = str(body.get("cwd") or "").strip()
        if cwd and not Path(cwd).is_dir():
            cwd = ""
        if not cwd and worktree_ref:
            try:
                entry = (_store.load_links() or {}).get(worktree_ref)
                wt_path = str(entry.get("worktree") or "").strip() if isinstance(entry, dict) else ""
                if wt_path and Path(wt_path).is_dir():
                    cwd = wt_path
            except Exception:
                cwd = ""

        try:
            session = pty_manager.create_session(
                command=command,
                cwd=cwd,
                cols=cols,
                rows=rows,
                flow_id=flow_id,
                worktree_ref=worktree_ref,
                harness=parsed.scheme,
                orchestrator_uri=parsed.canonical,
            )
        except OSError as exc:
            raise ApiError("spawn_failed", f"failed to open PTY: {exc}", 500)
        return {**session.to_dict(), "reused": False}

    @app.post("/api/pty/sessions/{pty_id}/resize")
    async def resize_pty_session(pty_id: str, body: dict[str, Any]) -> dict[str, Any]:
        session = pty_manager.get(pty_id)
        if session is None:
            raise ApiError("not_found", f"unknown PTY session: {pty_id}", 404)
        try:
            cols = int(body["cols"])
            rows = int(body["rows"])
        except (KeyError, TypeError, ValueError):
            raise ApiError("bad_arg", "cols and rows integers are required", 400)
        session.resize(cols, rows)
        return {"ok": True, "pty_id": pty_id, "cols": session.cols, "rows": session.rows}

    @app.post("/api/pty/sessions/{pty_id}/finish")
    async def finish_pty_session(pty_id: str) -> dict[str, Any]:
        session = pty_manager.get(pty_id)
        if session is None:
            raise ApiError("not_found", f"unknown PTY session: {pty_id}", 404)
        session.finish()
        return {"ok": True, "pty_id": pty_id, "state": session.state}

    @app.post("/api/pty/sessions/{pty_id}/stop")
    async def stop_pty_session(pty_id: str) -> dict[str, Any]:
        session = pty_manager.get(pty_id)
        if session is None:
            raise ApiError("not_found", f"unknown PTY session: {pty_id}", 404)
        session.stop()
        return {"ok": True, "pty_id": pty_id, "state": session.state}

    @app.websocket("/api/pty/sessions/{pty_id}/ws")
    async def pty_websocket(websocket: WebSocket, pty_id: str) -> None:
        host_header = websocket.headers.get("host", "")
        hostname = _extract_hostname(host_header)
        if hostname != "localhost" and not _is_ip_literal(hostname) and hostname not in allowed_hosts:
            await websocket.close(code=4403, reason="host not allowed")
            return
        origin = websocket.headers.get("origin")
        if origin:
            origin_host = urlparse(origin).netloc.lower()
            if origin_host != host_header.lower():
                await websocket.close(code=4403, reason="origin does not match host")
                return
        if web_auth.is_auth_enabled():
            token = _ws_token(websocket)
            if not token or web_auth.verify_token(token) is None:
                await websocket.close(code=4401, reason="unauthorized")
                return
        session = pty_manager.get(pty_id)
        if session is None:
            await websocket.close(code=4404, reason="session not found")
            return

        await websocket.accept()
        loop = asyncio.get_running_loop()
        scrollback, queue, snap_state, snap_exit_code = session.subscribe(loop)
        try:
            ready_payload = session.to_dict()
            ready_payload["state"] = snap_state
            ready_payload["exit_code"] = snap_exit_code
            await websocket.send_text(json.dumps({"type": "ready", **ready_payload}))
            if scrollback:
                await websocket.send_bytes(scrollback)
            if snap_state == "exited":
                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "exit",
                            "exit_code": snap_exit_code,
                            "state": "exited",
                        }
                    )
                )
                await websocket.close(code=1000)
                return

            async def _writer() -> None:
                while True:
                    item = await queue.get()
                    if isinstance(item, bytes):
                        await websocket.send_bytes(item)
                    else:
                        await websocket.send_text(json.dumps(item))

            async def _reader() -> None:
                while True:
                    msg = await websocket.receive()
                    if msg.get("type") == "websocket.disconnect":
                        break
                    raw_bytes = msg.get("bytes")
                    if raw_bytes is not None:
                        await asyncio.to_thread(session.write_input, raw_bytes)
                        continue
                    raw_text = msg.get("text")
                    if raw_text is None:
                        continue
                    try:
                        payload = json.loads(raw_text)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(payload, dict):
                        continue
                    mtype = payload.get("type")
                    if mtype == "input":
                        data = payload.get("data")
                        if isinstance(data, str) and data:
                            await asyncio.to_thread(session.write_input, data.encode("utf-8"))
                    elif mtype == "resize":
                        try:
                            session.resize(int(payload["cols"]), int(payload["rows"]))
                        except (KeyError, TypeError, ValueError):
                            pass
                    elif mtype == "ping":
                        try:
                            queue.put_nowait({"type": "pong"})
                        except asyncio.QueueFull:
                            pass

            writer_task = asyncio.create_task(_writer())
            reader_task = asyncio.create_task(_reader())
            done, pending = await asyncio.wait(
                {writer_task, reader_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            for task in done:
                exc = task.exception()
                if exc is not None and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                    raise exc
        except WebSocketDisconnect:
            pass
        finally:
            session.unsubscribe(queue)
