"""Lightweight stdlib-only batched writer for SQLite ``run_events``.

Used by ``run_supervised.py`` (zero heavy imports so supervisor startup stays
fast) and standalone CLI ``flow run`` to stream stdout/stderr/ACP/command lines
into ``run_events`` in real time (~250ms batches).
"""
from __future__ import annotations

import contextlib
import io
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Iterator

STEP_MARKER_PREFIX = "\x1eWORKAGENT_STEP:"
MAX_EVENTS_DEFAULT = 10_000
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def parse_step_marker(line: str) -> tuple[bool, int | None]:
    """Return ``(is_marker, step_run_id)`` for a raw line (without newline)."""
    stripped = line.rstrip("\r\n")
    if not stripped.startswith(STEP_MARKER_PREFIX):
        return False, None
    rest = stripped[len(STEP_MARKER_PREFIX):].strip()
    if not rest:
        return True, None
    try:
        val = int(rest)
        return True, (val if val > 0 else None)
    except ValueError:
        return True, None


def classify_line(clean_line: str) -> tuple[str, str]:
    """Classify an ANSI-stripped line into ``(stream, kind)``."""
    if clean_line.startswith("ACP:"):
        return "acp", "acp"
    if (clean_line.startswith("$ workagent ")
            or clean_line.startswith("harness command:")
            or clean_line.startswith("$ ")):
        return "system", "command"
    if (clean_line.startswith("validation:")
            or clean_line.startswith("--- validation:")
            or clean_line.startswith("--- end validation:")):
        return "system", "validation"
    if (clean_line.startswith("### step ")
            or clean_line.startswith("### pre-execution")
            or clean_line.startswith("### post-execution")
            or clean_line.startswith("########")
            or clean_line.startswith("--- pre-execution")
            or clean_line.startswith("--- post-execution")):
        return "system", "step"
    return "stdout", "log"


def prepare_head_truncation(
    conn: sqlite3.Connection,
    run_id: int,
    batch: list,
    max_events: int,
) -> tuple[list, int, bool]:
    """Delete oldest ``run_events`` rows if *batch* would exceed *max_events*.

    Must be called inside an active transaction. Returns
    ``(to_insert, next_seq, hit_cap)`` so callers keep ``seq`` monotonic.
    """
    row = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(seq), -1) FROM run_events WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    existing_count = int(row[0]) if row else 0
    max_seq = int(row[1]) if row else -1
    next_seq = max_seq + 1
    if len(batch) > max_events:
        dropped = len(batch) - max_events
        to_insert = batch[-max_events:]
        next_seq += dropped
        hit_cap = True
        if existing_count > 0:
            conn.execute("DELETE FROM run_events WHERE run_id = ?", (run_id,))
    else:
        to_insert = batch
        overflow = existing_count + len(to_insert) - max_events
        hit_cap = overflow > 0
        if overflow > 0:
            conn.execute(
                "DELETE FROM run_events WHERE id IN ("
                "  SELECT id FROM run_events WHERE run_id = ?"
                "  ORDER BY seq ASC LIMIT ?"
                ")",
                (run_id, overflow),
            )
    return to_insert, next_seq, hit_cap


class DbEventWriter:
    """Thread-safe batched writer into ``run_events`` with 250ms background flush."""

    def __init__(
        self,
        db_path: Path,
        run_id: int,
        *,
        max_events: int = MAX_EVENTS_DEFAULT,
        flush_interval: float = 0.25,
        batch_size: int = 50,
    ) -> None:
        self.db_path = Path(db_path)
        self.run_id = int(run_id)
        self.max_events = int(max_events)
        self.flush_interval = float(flush_interval)
        self.batch_size = int(batch_size)
        self.current_step_run_id: int | None = None
        self._lock = threading.Lock()
        self._flush_lock = threading.Lock()
        self._buf: list[tuple[int | None, str, str, str, float]] = []
        self._closed = False
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        if self.run_id > 0 and self.db_path.exists():
            self._thread = threading.Thread(
                target=self._loop, name=f"run-events-{self.run_id}", daemon=True
            )
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop_evt.wait(self.flush_interval):
            self.flush()

    def feed_line(self, raw_line: str) -> str | None:
        """Process one line.

        Returns ``None`` if the line was a step-attribution control marker
        (updating ``current_step_run_id``); otherwise queues the event and
        returns the line (with trailing newline stripped).
        """
        is_marker, step_id = parse_step_marker(raw_line)
        if is_marker:
            with self._lock:
                self.current_step_run_id = step_id
            return None
        line_no_nl = raw_line.rstrip("\r\n")
        clean = strip_ansi(line_no_nl)
        stream, kind = classify_line(clean)
        self.write_event(clean, stream=stream, kind=kind)
        return line_no_nl

    def write_event(
        self,
        payload: str,
        *,
        stream: str = "stdout",
        kind: str = "log",
        step_run_id: int | None = None,
    ) -> None:
        if self.run_id <= 0 or not self.db_path.exists():
            return
        should_flush = False
        with self._lock:
            if self._closed:
                return
            sid = step_run_id if step_run_id is not None else self.current_step_run_id
            self._buf.append((sid, stream, kind, payload, time.time()))
            if len(self._buf) >= self.batch_size:
                should_flush = True
        if should_flush:
            self.flush()

    def flush(self) -> int:
        if self.run_id <= 0 or not self.db_path.exists():
            return 0
        with self._flush_lock:
            with self._lock:
                if not self._buf:
                    return 0
                batch = self._buf
                self._buf = []
            return self._insert_batch(batch)

    def _insert_batch(self, batch: list[tuple[int | None, str, str, str, float]]) -> int:
        if not batch or self.max_events <= 0:
            return 0
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=10.0)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            to_insert, next_seq, hit_cap = prepare_head_truncation(
                conn, self.run_id, batch, self.max_events
            )
            rows_data = []
            for sid, stream, kind, payload, ts in to_insert:
                rows_data.append((self.run_id, sid, next_seq, stream, kind, payload, ts))
                next_seq += 1
            conn.executemany(
                "INSERT INTO run_events"
                " (run_id, step_run_id, seq, stream, kind, payload, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows_data,
            )
            if hit_cap:
                conn.execute(
                    "UPDATE runs SET truncated = 1 WHERE id = ? AND truncated = 0",
                    (self.run_id,),
                )
            conn.commit()
            return len(rows_data)
        except Exception:
            return 0
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._stop_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.flush()


class _TeeTextStream(io.TextIOBase):
    """Wraps a text stream, forwarding writes to both the original stream and DbEventWriter."""

    def __init__(self, wrapped, writer: DbEventWriter) -> None:
        self._wrapped = wrapped
        self._writer = writer
        self._partial = ""
        self._lock = threading.Lock()

    @property
    def encoding(self) -> str:  # type: ignore[override]
        return getattr(self._wrapped, "encoding", "utf-8") or "utf-8"

    def isatty(self) -> bool:
        return bool(getattr(self._wrapped, "isatty", lambda: False)())

    def fileno(self) -> int:
        return self._wrapped.fileno()

    def write(self, s: str) -> int:
        if not s:
            return 0
        with self._lock:
            self._partial += s
            while "\n" in self._partial:
                line, self._partial = self._partial.split("\n", 1)
                clean = self._writer.feed_line(line + "\n")
                if clean is not None:
                    self._wrapped.write(clean + "\n")
        return len(s)

    def flush(self) -> None:
        with self._lock:
            if self._partial:
                clean = self._writer.feed_line(self._partial)
                if clean is not None:
                    self._wrapped.write(clean)
                self._partial = ""
        try:
            self._wrapped.flush()
        except Exception:
            pass


@contextlib.contextmanager
def tee_stdio_to_db(db_path: Path, run_id: int) -> Iterator[DbEventWriter]:
    """Tee sys.stdout and sys.stderr into ``run_events`` for standalone CLI flows."""
    writer = DbEventWriter(db_path, run_id)
    orig_out, orig_err = sys.stdout, sys.stderr
    tee_out = _TeeTextStream(orig_out, writer)
    tee_err = _TeeTextStream(orig_err, writer)
    sys.stdout = tee_out  # type: ignore[assignment]
    sys.stderr = tee_err  # type: ignore[assignment]
    try:
        yield writer
    finally:
        try:
            tee_out.flush()
            tee_err.flush()
        finally:
            sys.stdout = orig_out
            sys.stderr = orig_err
            writer.close()
