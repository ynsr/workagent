"""Supervisor shim: detach the real child so it survives serve restarts."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

LOG_CAP_BYTES = 1_048_576


def supervisor_argv(run_dir: Path, child_argv: list[str], *,
                    run_id: int = 0) -> list[str]:
    cmd = [sys.executable, "-m", "workagent", "_run-supervised",
           "--run-dir", str(run_dir)]
    if run_id and run_id > 0:
        cmd += ["--run-id", str(run_id)]
    cmd += child_argv
    return cmd


def _finalize_db_run(
    db_path: Path,
    run_id: int,
    exit_code: int,
    *,
    flow_id: int | None = None,
) -> None:
    """Finalize the runs row (or flow on failure) directly from the supervisor on child exit."""
    if not db_path.exists():
        return
    try:
        from . import store_sqlite as _sq
        state = "finished" if exit_code in (0, 2) else "failed"
        if run_id and run_id > 0:
            _sq.finish_run(db_path, run_id, state, exit_code=exit_code)
            if state == "failed":
                _sq.reconcile_failed_flow_run(db_path, run_id, exit_code)
        elif flow_id and flow_id > 0 and state == "failed":
            _sq.reconcile_failed_flow(db_path, flow_id, exit_code)
    except Exception:
        pass


def run_supervised(run_dir: Path, child_argv: list[str], *,
                   run_id: int = 0) -> int:
    """Detach *child_argv*, log its output, record pid + exit code.

    Returns 0 when the supervisor itself worked (child exit goes to the
    `exit_code` file); 127 when the child could not even spawn.
    """
    from . import run_store as _rs
    from . import store as _store
    from .run_events_writer import DbEventWriter, parse_flow_marker, parse_step_marker
    run_dir = Path(run_dir)
    log_path = run_dir / "output.log"
    run_dir.mkdir(parents=True, exist_ok=True)
    if not run_id:
        try:
            run_id = int(os.environ.get("WORKAGENT_RUN_ID") or "0")
        except ValueError:
            run_id = 0
    flow_id_env = 0
    try:
        flow_id_env = int(os.environ.get("WORKAGENT_FLOW_ID") or "0")
    except ValueError:
        flow_id_env = 0
    db_path: Path | None = None
    writer: DbEventWriter | None = None
    try:
        from . import store_sqlite as _sq
        cand = _sq.db_path()
        if cand.exists():
            db_path = cand
            writer = DbEventWriter(
                db_path,
                run_id if run_id > 0 else None,
                flow_id=flow_id_env if flow_id_env > 0 else None,
            )
    except Exception:
        writer = None
    log_fh = open(log_path, "ab", buffering=0)
    try:
        os.setsid()
    except OSError:
        pass
    child_env = {**os.environ, "WORKAGENT_RUN_DIR": str(run_dir),
                 "PYTHONUNBUFFERED": "1"}
    try:
        proc = subprocess.Popen(child_argv, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                env=child_env,
                                start_new_session=True, close_fds=True)
    except OSError as e:
        msg = f"[supervisor] spawn failed: {e}"
        try:
            log_fh.write((msg + "\n").encode())
        except OSError:
            pass
        if writer is not None:
            writer.write_event(msg, stream="stderr", kind="log")
            writer.close()
        log_fh.close()
        _rs.write_exit(run_dir, 127)
        if db_path is not None and run_id > 0:
            _finalize_db_run(db_path, run_id, 127)
        return 127
    _rs.write_pid(run_dir, proc.pid, _store._proc_start_ticks(proc.pid))
    assert proc.stdout is not None
    try:
        for raw in proc.stdout:
            line_str = raw.decode("utf-8", errors="replace")
            if writer is not None:
                clean = writer.feed_line(line_str)
                if clean is None:
                    continue
                try:
                    log_fh.write((clean + "\n").encode("utf-8", errors="replace"))
                except OSError:
                    pass
            else:
                is_fmarker, _ = parse_flow_marker(line_str)
                is_marker, _ = parse_step_marker(line_str)
                if is_fmarker or is_marker:
                    continue
                try:
                    log_fh.write(raw)
                except OSError:
                    pass
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
    code = proc.wait()
    if writer is not None:
        writer.close()
    log_fh.close()
    # Head-truncate past the cap (keep tail); mark truncated.
    try:
        if log_path.stat().st_size > LOG_CAP_BYTES:
            text = log_path.read_bytes()
            log_path.write_bytes(text[-LOG_CAP_BYTES * 3 // 4:])
            (run_dir / "truncated").touch()
    except OSError:
        pass
    _rs.write_exit(run_dir, int(code))
    resolved_flow_id = (writer.flow_id if writer is not None else None) or (flow_id_env if flow_id_env > 0 else None)
    if db_path is not None and (run_id > 0 or resolved_flow_id):
        _finalize_db_run(db_path, run_id, int(code), flow_id=resolved_flow_id)
    return 0
