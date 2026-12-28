"""Server-managed PTY sessions streamed to the embedded xterm.js Web UI (#373)."""
from __future__ import annotations

import asyncio
import fcntl
import os
import pty
import secrets
import select
import signal
import struct
import subprocess
import termios
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCROLLBACK_LIMIT = 256 * 1024  # 256 KiB per PTY session
MAX_PTY_SESSIONS = 50
MIN_COLS, MAX_COLS = 20, 500
MIN_ROWS, MAX_ROWS = 5, 200


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp_size(cols: int, rows: int) -> tuple[int, int]:
    c = max(MIN_COLS, min(MAX_COLS, int(cols)))
    r = max(MIN_ROWS, min(MAX_ROWS, int(rows)))
    return c, r


def _set_winsize(fd: int, cols: int, rows: int) -> None:
    packed = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, packed)


def _pty_log_path(pty_id: str) -> Path:
    from . import store_sqlite as _sq

    log_dir = _sq.runs_dir() / "_pty"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / f"{pty_id}.log"


class PtySession:
    """One live or exited server-owned PTY backed by a POSIX master FD."""

    def __init__(
        self,
        *,
        pty_id: str,
        command: str,
        cwd: str = "",
        cols: int = 120,
        rows: int = 36,
        flow_id: int | None = None,
        step_index: int | None = None,
        run_id: int | None = None,
        worktree_ref: str = "",
        harness: str = "",
        orchestrator_uri: str = "",
        sentinel_path: str = "",
        log_path: Path | None = None,
    ) -> None:
        self.pty_id = pty_id
        self.command = command
        self.cwd = cwd
        self.cols, self.rows = _clamp_size(cols, rows)
        self.flow_id = flow_id
        self.step_index = step_index
        self.run_id = run_id
        self.worktree_ref = worktree_ref
        self.harness = harness
        self.orchestrator_uri = orchestrator_uri
        self.sentinel_path = sentinel_path
        self.log_path = log_path
        self.state = "running"
        self.pid: int | None = None
        self.exit_code: int | None = None
        self.created_at = _now_iso()
        self.finished_at: str | None = None

        self._lock = threading.RLock()
        self._scrollback = bytearray()
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[bytes | dict[str, Any]]]] = []
        self._master_fd: int | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader_thread: threading.Thread | None = None
        self._log_fh: Any = None
        self._stopping = False
        self._finishing = False

    def start(self) -> None:
        """Open the PTY, spawn the child command, and start the reader thread."""
        master_fd, slave_fd = pty.openpty()
        try:
            _set_winsize(slave_fd, self.cols, self.rows)
        except OSError:
            pass

        env = dict(os.environ)
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env.pop("NO_COLOR", None)
        env.pop("WORKAGENT_SERVICE", None)
        env.pop("WORKAGENT_PTY_INTERNAL_TOKEN", None)

        def _preexec() -> None:
            os.setsid()
            try:
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            except OSError:
                pass

        try:
            proc = subprocess.Popen(
                ["bash", "-lc", self.command],
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=self.cwd or None,
                env=env,
                preexec_fn=_preexec,
                close_fds=True,
            )
        except Exception:
            os.close(master_fd)
            raise
        finally:
            try:
                os.close(slave_fd)
            except OSError:
                pass

        if self.log_path is not None:
            try:
                self._log_fh = open(self.log_path, "ab")
            except OSError:
                self._log_fh = None

        with self._lock:
            self._master_fd = master_fd
            self._proc = proc
            self.pid = proc.pid

        t = threading.Thread(
            target=self._read_loop,
            args=(master_fd, proc),
            name=f"workagent-pty-{self.pty_id}",
            daemon=True,
        )
        self._reader_thread = t
        t.start()

    def _append_scrollback(self, chunk: bytes) -> None:
        self._scrollback.extend(chunk)
        if len(self._scrollback) > SCROLLBACK_LIMIT:
            excess = len(self._scrollback) - SCROLLBACK_LIMIT
            del self._scrollback[:excess]

    def _broadcast(self, item: bytes | dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(self._enqueue_nowait, q, item)
            except RuntimeError:
                pass

    @staticmethod
    def _enqueue_nowait(q: asyncio.Queue[bytes | dict[str, Any]], item: bytes | dict[str, Any]) -> None:
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def _read_loop(self, master_fd: int, proc: subprocess.Popen[bytes]) -> None:
        try:
            while True:
                try:
                    data = os.read(master_fd, 4096)
                except InterruptedError:
                    continue
                except OSError:
                    break
                if not data:
                    break
                with self._lock:
                    self._append_scrollback(data)
                    log_fh = self._log_fh
                if log_fh is not None:
                    try:
                        log_fh.write(data)
                        log_fh.flush()
                    except OSError:
                        pass
                self._broadcast(data)
        finally:
            try:
                rc = proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    rc = proc.wait(timeout=2.0)
                except Exception:
                    rc = -9
            except Exception:
                rc = proc.returncode if proc.returncode is not None else -1

            with self._lock:
                self.exit_code = rc
                self.state = "exited"
                self.finished_at = _now_iso()
                fd = self._master_fd
                self._master_fd = None
                log_fh = self._log_fh
                self._log_fh = None

            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if log_fh is not None:
                try:
                    log_fh.close()
                except OSError:
                    pass

            self._broadcast({"type": "exit", "exit_code": rc, "state": "exited"})

    def subscribe(
        self,
        loop: asyncio.AbstractEventLoop,
    ) -> tuple[bytes, asyncio.Queue[bytes | dict[str, Any]], str, int | None]:
        """Atomically snapshot scrollback/state and register a subscriber queue."""
        q: asyncio.Queue[bytes | dict[str, Any]] = asyncio.Queue(maxsize=256)
        with self._lock:
            scrollback = bytes(self._scrollback)
            state = self.state
            exit_code = self.exit_code
            if state == "running":
                self._subscribers.append((loop, q))
        return scrollback, q, state, exit_code

    def unsubscribe(self, q: asyncio.Queue[bytes | dict[str, Any]]) -> None:
        """Detach a subscriber queue without stopping the PTY session."""
        with self._lock:
            self._subscribers = [(lp, sq) for lp, sq in self._subscribers if sq is not q]

    def write_input(self, data: bytes, timeout_s: float = 1.0) -> None:
        """Write raw bytes to the PTY master FD in bounded non-deadlocking chunks."""
        if not data:
            return
        view = memoryview(data)
        offset = 0
        deadline = time.monotonic() + max(0.05, timeout_s)
        while offset < len(view):
            chunk = view[offset : offset + 1024]
            with self._lock:
                fd = self._master_fd
                if self.state != "running" or fd is None:
                    return
                try:
                    _, writable, _ = select.select([], [fd], [], 0.0)
                except (OSError, ValueError):
                    return
                if writable:
                    try:
                        n = os.write(fd, chunk)
                    except InterruptedError:
                        continue
                    except OSError:
                        return
                    if n <= 0:
                        return
                    offset += n
                    continue
            if time.monotonic() >= deadline:
                return
            time.sleep(0.01)

    def resize(self, cols: int, rows: int) -> None:
        """Update PTY dimensions and notify the child process group."""
        c, r = _clamp_size(cols, rows)
        with self._lock:
            self.cols, self.rows = c, r
            fd = self._master_fd
            proc = self._proc
            running = self.state == "running"
            if running and fd is not None:
                try:
                    _set_winsize(fd, c, r)
                except OSError:
                    pass
            if running and proc is not None and proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGWINCH)
                except OSError:
                    pass

    def _signal_group(self, sig: int) -> bool:
        with self._lock:
            proc = self._proc
            running = self.state == "running"
        if not running or proc is None or proc.poll() is not None:
            return False
        try:
            os.killpg(proc.pid, sig)
            return True
        except OSError:
            return False

    def _escalate_stop(self, proc: subprocess.Popen[bytes], timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return
            time.sleep(0.1)
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass

    def _write_finish_marker(self) -> None:
        if not self.sentinel_path:
            return
        try:
            sp = Path(self.sentinel_path)
            sp.parent.mkdir(parents=True, exist_ok=True)
            marker = sp.with_name(sp.name + ".finish")
            tmp = marker.with_name(f".{marker.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
            tmp.write_text("finish\n", encoding="utf-8")
            os.replace(tmp, marker)
        except OSError:
            pass

    def finish(self) -> None:
        """Finish planning cleanly and signal #372 wrapper to continue the flow."""
        self._write_finish_marker()
        with self._lock:
            if self._finishing:
                return
            self._finishing = True
            proc = self._proc
            running = self.state == "running"
            exit_code = self.exit_code
        if running and proc is not None and proc.poll() is None:
            sig_usr1 = getattr(signal, "SIGUSR1", signal.SIGTERM)
            if not self._signal_group(sig_usr1):
                self._signal_group(signal.SIGTERM)
            threading.Thread(
                target=self._escalate_stop,
                args=(proc, 5.0),
                name=f"workagent-pty-finish-{self.pty_id}",
                daemon=True,
            ).start()
            return
        if self.sentinel_path and exit_code == 0:
            try:
                from . import flow_terminal as _ft

                sp = Path(self.sentinel_path)
                cur = _ft.read_sentinel(sp) or {}
                if cur.get("state") != "ok":
                    cur.update(
                        {
                            "state": "ok",
                            "continue": True,
                            "exit_code": 0,
                            "reason": "web_finish",
                            "finished_at": _now_iso(),
                        }
                    )
                    _ft.write_sentinel(sp, cur)
            except Exception:
                pass

    def stop(self) -> None:
        """Terminate the PTY process group without marking the step done."""
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
            proc = self._proc
            running = self.state == "running"
        if not running or proc is None or proc.poll() is not None:
            return
        self._signal_group(signal.SIGTERM)
        threading.Thread(
            target=self._escalate_stop,
            args=(proc, 3.0),
            name=f"workagent-pty-stop-{self.pty_id}",
            daemon=True,
        ).start()

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "pty_id": self.pty_id,
                "state": self.state,
                "pid": self.pid,
                "exit_code": self.exit_code,
                "cols": self.cols,
                "rows": self.rows,
                "cwd": self.cwd,
                "flow_id": self.flow_id,
                "step_index": self.step_index,
                "run_id": self.run_id,
                "worktree_ref": self.worktree_ref,
                "harness": self.harness,
                "orchestrator_uri": self.orchestrator_uri,
                "created_at": self.created_at,
                "finished_at": self.finished_at,
                "subscriber_count": len(self._subscribers),
            }


class PtyManager:
    """In-memory registry of active and recent exited PTY sessions."""

    def __init__(self, *, max_sessions: int = MAX_PTY_SESSIONS) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, PtySession] = {}
        self._max_sessions = max_sessions

    def _evict_locked(self) -> None:
        if len(self._sessions) <= self._max_sessions:
            return
        exited = [
            s for s in self._sessions.values()
            if s.state == "exited"
        ]
        exited.sort(key=lambda s: s.finished_at or s.created_at)
        while len(self._sessions) > self._max_sessions and exited:
            victim = exited.pop(0)
            self._sessions.pop(victim.pty_id, None)

    def create_session(
        self,
        *,
        command: str,
        cwd: str = "",
        cols: int = 120,
        rows: int = 36,
        flow_id: int | None = None,
        step_index: int | None = None,
        run_id: int | None = None,
        worktree_ref: str = "",
        harness: str = "",
        orchestrator_uri: str = "",
        sentinel_path: str = "",
    ) -> PtySession:
        pty_id = secrets.token_hex(6)
        try:
            log_path = _pty_log_path(pty_id)
        except Exception:
            log_path = None
        session = PtySession(
            pty_id=pty_id,
            command=command,
            cwd=cwd,
            cols=cols,
            rows=rows,
            flow_id=flow_id,
            step_index=step_index,
            run_id=run_id,
            worktree_ref=worktree_ref,
            harness=harness,
            orchestrator_uri=orchestrator_uri,
            sentinel_path=sentinel_path,
            log_path=log_path,
        )
        session.start()
        with self._lock:
            self._sessions[pty_id] = session
            self._evict_locked()
        return session

    def get(self, pty_id: str) -> PtySession | None:
        with self._lock:
            return self._sessions.get(pty_id)

    def find_running_by_orchestrator_uri(self, uri: str) -> PtySession | None:
        target = (uri or "").strip()
        if not target:
            return None
        with self._lock:
            matches = [
                s
                for s in self._sessions.values()
                if s.state == "running" and s.orchestrator_uri == target
            ]
        if not matches:
            return None
        matches.sort(key=lambda s: s.created_at, reverse=True)
        return matches[0]

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            sessions = list(self._sessions.values())
        sessions.sort(key=lambda s: s.created_at, reverse=True)
        return [s.to_dict() for s in sessions]

    def shutdown(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            if session.state == "running":
                session.stop()
