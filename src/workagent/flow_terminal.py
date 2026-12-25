"""Inner-process wrapper shim and sentinel helpers for terminal flow steps (#372)."""
from __future__ import annotations

import json
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TERMINAL_WRAP_ENV = "WORKAGENT_IN_TERMINAL_WRAP"
_FINAL_STATES = ("ok", "paused")


def _finish_marker(sentinel: Path) -> Path:
    return sentinel.with_name(sentinel.name + ".finish")


def spawn_via_web_pty(
    serve_url: str,
    internal_token: str = "",
    *,
    command: str,
    cwd: str = "",
    flow_id: int | None = None,
    step_index: int | None = None,
    run_id: int | None = None,
    worktree_ref: str = "",
    harness: str = "",
    sentinel_path: str = "",
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Create a server-managed PTY session via ``POST {serve_url}/api/pty/sessions``."""
    import urllib.request

    url = f"{serve_url.rstrip('/')}/api/pty/sessions"
    payload = {
        "command": command,
        "cwd": cwd,
        "flow_id": flow_id,
        "step_index": step_index,
        "run_id": run_id,
        "worktree_ref": worktree_ref,
        "harness": harness,
        "sentinel_path": sentinel_path,
    }
    headers = {"Content-Type": "application/json"}
    if internal_token:
        headers["X-Workagent-Internal-Token"] = internal_token
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict) or not data.get("pty_id"):
        raise RuntimeError(f"invalid PTY response from {url}")
    return data


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sentinel_path_for(flow_id: int, step_index: int) -> Path:
    """Allocate a unique sentinel JSON path under ``runs/_terminal/``."""
    from . import store_sqlite as _sq

    tdir = _sq.runs_dir() / "_terminal"
    tdir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(4)
    return tdir / f"flow-{int(flow_id)}-step-{int(step_index)}-{token}.json"


def write_sentinel(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write *payload* as JSON to *path*."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    data = json.dumps(payload, sort_keys=True)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_sentinel(path: Path) -> dict[str, Any] | None:
    """Read sentinel JSON from *path*, or None if missing/unreadable."""
    try:
        if not path.is_file():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _update_step_run_meta(run_id: int, patch: dict[str, Any]) -> None:
    if not run_id or run_id <= 0:
        return
    try:
        from . import store_sqlite as _sq

        db = _sq.db_path()
        if db.exists():
            _sq.set_run_metadata(db, int(run_id), patch)
    except Exception:
        pass


def build_wrapper_command(
    *,
    flow_id: int,
    step_index: int,
    run_id: int,
    sentinel: Path,
    parent_pid: int,
    inner_cmd: str,
    next_step_kind: str = "",
    total_steps: int = 0,
    auto_continue: bool = False,
    use_tmux: bool = False,
    harness: str = "",
    key: str = "",
    ref: str = "",
    parent_ticks: int | None = None,
) -> str:
    """Build a shell-quoted ``workagent _terminal-wrap ... -- bash -lc <inner>`` command."""
    argv: list[str] = [
        sys.executable,
        "-m",
        "workagent",
        "_terminal-wrap",
        "--flow-id",
        str(int(flow_id)),
        "--step",
        str(int(step_index)),
        "--run-id",
        str(int(run_id or 0)),
        "--sentinel",
        str(sentinel),
        "--parent-pid",
        str(int(parent_pid or 0)),
        "--total-steps",
        str(int(total_steps or 0)),
    ]
    if parent_ticks is not None:
        argv += ["--parent-ticks", str(int(parent_ticks))]
    if next_step_kind:
        argv += ["--next-step-kind", next_step_kind]
    if auto_continue:
        argv.append("--auto-continue")
    if use_tmux:
        argv.append("--tmux")
    if harness:
        argv += ["--harness", harness]
    if key:
        argv += ["--key", key]
    if ref:
        argv += ["--ref", ref]
    argv += ["--", "bash", "-lc", inner_cmd]
    return " ".join(shlex.quote(a) for a in argv)


def _prompt_continue(flow_id: int, next_step: int, next_step_kind: str) -> bool:
    """Inline default-Yes continuation prompt on an interactive TTY."""
    label = f" ({next_step_kind})" if next_step_kind else ""
    try:
        sys.stderr.write(
            f"\nContinue flow #{flow_id} to step {next_step}{label}? [Y/n] "
        )
        sys.stderr.flush()
        answer = sys.stdin.readline()
    except (KeyboardInterrupt, EOFError, OSError):
        sys.stderr.write("\n")
        sys.stderr.flush()
        return False
    cleaned = (answer or "").strip().lower()
    return cleaned in ("", "y", "yes")


def _fallback_continue_flow(
    flow_id: int,
    step_index: int,
    run_id: int,
    key: str,
    ref: str,
    total_steps: int,
) -> None:
    """Fallback continuation when the waiting parent ``flow run`` died."""
    from . import cli_flow_util as _futil
    from . import store as _store
    from . import store_sqlite as _sq

    eff_key = key
    if not eff_key and ref:
        try:
            from . import cli_flow as _cf

            eff_key, _ = _futil.adopt_skipped_start_key(_cf._resolve_ref, ref, key)
        except Exception:
            eff_key = key

    try:
        _futil.backfill_terminal_transcripts(flow_id, eff_key, ref)
    except Exception:
        pass

    try:
        db = _sq.db_path()
        if run_id and run_id > 0 and db.exists():
            _sq.finish_run(db, int(run_id), "finished", exit_code=0)
    except Exception:
        pass

    try:
        flow = _store.get_flow(flow_id, include_deleted_worktrees=True)
        if flow is not None:
            raw = list(flow.get("step_results") or [])
            non_hook = [
                r for r in raw if r.get("kind") not in ("pre_execution", "post_execution")
            ]
            eff_steps = list(flow.get("effective_steps") or [])
            step_kind = (
                str(eff_steps[step_index].get("kind") or "")
                if step_index < len(eff_steps)
                else (str(non_hook[step_index].get("kind") or "") if step_index < len(non_hook) else "")
            )
            ok_entry: dict[str, Any] = {
                "kind": step_kind,
                "status": "ok",
                "detail": "terminal exited cleanly",
            }
            if run_id and run_id > 0:
                ok_entry["run_id"] = f"db-{int(run_id)}"
            results = list(non_hook[:step_index])
            while len(results) < step_index:
                k = str(eff_steps[len(results)].get("kind") or "") if len(results) < len(eff_steps) else ""
                results.append({"kind": k, "status": "skipped", "detail": ""})
            results.append(ok_entry)
            eff_total = total_steps or len(eff_steps)
            upd: dict[str, Any] = {"step_results": results, "current_step": step_index + 1}
            if eff_key and eff_key != (flow.get("worktree_ref") or ""):
                upd["worktree_ref"] = eff_key
            if eff_total and step_index + 1 >= eff_total:
                upd["status"] = "done"
            else:
                upd["status"] = "paused"
            _store.update_flow(flow_id, **upd)
            if eff_total and step_index + 1 >= eff_total:
                return
    except Exception:
        pass

    resume_argv = [
        sys.executable,
        "-m",
        "workagent",
        "flow",
        "run",
        "--resume",
        str(int(flow_id)),
        "--from-step",
        str(int(step_index) + 1),
    ]
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "posix":
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(resume_argv, **kwargs)
    except OSError as exc:
        print(f"warning: failed to spawn flow resume for #{flow_id}: {exc}", file=sys.stderr)


def _run_via_tmux(
    *,
    session_name: str,
    inner_argv: list[str],
    child_env: dict[str, str],
    sentinel: Path,
    base_state: dict[str, Any],
    run_id: int,
    proc_holder: list[subprocess.Popen[Any] | None] | None = None,
) -> tuple[int, bool]:
    """Run *inner_argv* inside a named tmux session.

    Returns ``(exit_code, detached)``. When the OS terminal closes or the
    user detaches while the session is still alive, ``detached`` is ``True``.
    """
    rc_file = sentinel.parent / f"{session_name}.rc"
    has_existing = (
        subprocess.run(
            ["tmux", "has-session", "-t", session_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
    )
    if not has_existing:
        try:
            rc_file.unlink(missing_ok=True)
        except OSError:
            pass
        export_keys = (
            "WORKAGENT_IN_TERMINAL_WRAP",
            "WORKAGENT_FLOW_ID",
            "WORKAGENT_STEP_INDEX",
            "WORKAGENT_STEP_RUN_ID",
            "WORKAGENT_CONFIG_DIR",
        )
        exports = " ".join(
            f"export {ek}={shlex.quote(child_env[ek])};"
            for ek in export_keys
            if ek in child_env
        )
        quoted_cmd = " ".join(shlex.quote(a) for a in inner_argv)
        prefix = f"{exports} " if exports else ""
        inner_shell = f"{prefix}{quoted_cmd}; _wa_rc=$?; printf '%s' \"$_wa_rc\" > {shlex.quote(str(rc_file))}; exit \"$_wa_rc\""
        create = subprocess.run(
            ["tmux", "new-session", "-d", "-s", session_name, "bash", "-lc", inner_shell],
            env=child_env,
            check=False,
        )
        if create.returncode != 0:
            return create.returncode, False
    base_state["tmux_session"] = session_name
    write_sentinel(sentinel, base_state)
    _update_step_run_meta(run_id, {"tmux_session": session_name})

    attach_proc = subprocess.Popen(
        ["tmux", "attach-session", "-t", session_name],
        env=child_env,
    )
    if proc_holder is not None:
        proc_holder[0] = attach_proc
    while True:
        try:
            attach_proc.wait()
            break
        except InterruptedError:
            continue

    still_alive = (
        subprocess.run(
            ["tmux", "has-session", "-t", session_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
    )
    if still_alive:
        return 0, True

    if rc_file.is_file():
        try:
            raw = rc_file.read_text(encoding="utf-8").strip()
            rc_file.unlink(missing_ok=True)
            return int(raw), False
        except (OSError, ValueError):
            return 1, False
    return 1, False


def run_terminal_wrap(
    *,
    flow_id: int,
    step_index: int,
    run_id: int,
    sentinel: Path,
    parent_pid: int,
    inner_argv: list[str],
    next_step_kind: str = "",
    total_steps: int = 0,
    auto_continue: bool = False,
    use_tmux: bool = False,
    harness: str = "",
    key: str = "",
    ref: str = "",
    parent_ticks: int | None = None,
) -> int:
    """Execute *inner_argv* inside the spawned terminal and emit a completion sentinel."""
    from . import store as _store

    if not inner_argv:
        print("error: _terminal-wrap requires a command after --", file=sys.stderr)
        return 2

    wrapper_pid = os.getpid()
    wrapper_ticks = _store._proc_start_ticks(wrapper_pid)
    tmux_session = f"wa-flow-{int(flow_id)}-step-{int(step_index)}"
    base_state: dict[str, Any] = {
        "state": "running",
        "flow_id": int(flow_id),
        "step_index": int(step_index),
        "run_id": int(run_id or 0),
        "wrapper_pid": wrapper_pid,
        "wrapper_ticks": wrapper_ticks,
        "started_at": _now_iso(),
    }
    write_sentinel(sentinel, base_state)
    _update_step_run_meta(
        run_id,
        {
            "terminal_mode": "interactive",
            "terminal_wrapper_pid": wrapper_pid,
            "terminal_wrapper_ticks": wrapper_ticks,
            "terminal_sentinel": str(sentinel),
        },
    )

    captured_signal: list[tuple[int, str]] = []
    proc_holder: list[subprocess.Popen[bytes] | None] = [None]
    using_tmux = bool(use_tmux and shutil.which("tmux"))
    if use_tmux and not using_tmux:
        print("warning: tmux not found on PATH; running without tmux detach resilience", file=sys.stderr)

    def _handle_sig(signum: int, _frame: Any) -> None:
        if captured_signal:
            return
        try:
            sname = signal.Signals(signum).name
        except ValueError:
            sname = str(signum)
        captured_signal.append((signum, sname))
        child = proc_holder[0]
        if child is not None and child.poll() is None:
            try:
                # Under tmux, proc_holder[0] is the attach client, so terminating
                # it detaches cleanly without killing the inner tmux session.
                child.terminate()
            except OSError:
                pass

    prev_handlers: dict[int, Any] = {}
    for sig_name in ("SIGHUP", "SIGINT", "SIGTERM", "SIGUSR1"):
        sig_obj = getattr(signal, sig_name, None)
        if sig_obj is None:
            continue
        try:
            prev_handlers[sig_obj] = signal.signal(sig_obj, _handle_sig)
        except (ValueError, OSError):
            pass

    child_env = dict(os.environ)
    child_env[TERMINAL_WRAP_ENV] = "1"
    child_env["WORKAGENT_FLOW_ID"] = str(int(flow_id))
    child_env["WORKAGENT_STEP_INDEX"] = str(int(step_index))
    if run_id and run_id > 0:
        child_env["WORKAGENT_STEP_RUN_ID"] = str(int(run_id))

    rc = 1
    detached = False
    try:
        if using_tmux:
            rc, detached = _run_via_tmux(
                session_name=tmux_session,
                inner_argv=inner_argv,
                child_env=child_env,
                sentinel=sentinel,
                base_state=base_state,
                run_id=run_id,
                proc_holder=proc_holder,
            )
        else:
            proc = subprocess.Popen(inner_argv, env=child_env)
            proc_holder[0] = proc
            base_state["child_pid"] = proc.pid
            write_sentinel(sentinel, base_state)
            _update_step_run_meta(run_id, {"terminal_child_pid": proc.pid})
            while True:
                try:
                    rc = proc.wait()
                    break
                except InterruptedError:
                    continue
    except OSError as exc:
        rc = 1
        base_state.update(
            state="paused",
            **{
                "continue": False,
                "exit_code": 1,
                "reason": f"spawn_error:{exc}",
                "finished_at": _now_iso(),
            },
        )
        write_sentinel(sentinel, base_state)
        print(f"error: failed to launch terminal command: {exc}", file=sys.stderr)
        return 1
    finally:
        for sig_obj, prev in prev_handlers.items():
            try:
                signal.signal(sig_obj, prev)
            except (ValueError, OSError):
                pass

    finish_marker = _finish_marker(sentinel)
    web_finish = finish_marker.is_file()
    if (captured_signal and captured_signal[0][1] == "SIGUSR1") or web_finish:
        try:
            finish_marker.unlink(missing_ok=True)
        except OSError:
            pass
        if using_tmux and detached:
            subprocess.run(
                ["tmux", "kill-session", "-t", tmux_session],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        base_state.update(
            state="ok",
            **{
                "continue": True,
                "exit_code": 0,
                "reason": "web_finish",
                "finished_at": _now_iso(),
            },
        )
        write_sentinel(sentinel, base_state)
        parent_alive = parent_pid > 0 and _store._pid_alive(parent_pid) and (
            parent_ticks is None or _store._proc_start_ticks(parent_pid) in (None, parent_ticks)
        )
        if not parent_alive:
            _fallback_continue_flow(flow_id, step_index, run_id, key, ref, total_steps)
        return 0

    if detached:
        base_state.update(
            state="paused",
            **{
                "continue": False,
                "exit_code": 0,
                "reason": "tmux_detached",
                "tmux_session": tmux_session,
                "finished_at": _now_iso(),
            },
        )
        write_sentinel(sentinel, base_state)
        print(
            f"\nDetached from tmux session {tmux_session}. "
            f"Re-attach with: tmux attach -t {tmux_session}",
            file=sys.stderr,
        )
        return 2

    if captured_signal:
        signum, sname = captured_signal[0]
        base_state.update(
            state="paused",
            **{
                "continue": False,
                "signal": sname,
                "exit_code": 128 + signum,
                "reason": f"signal:{sname}",
                "finished_at": _now_iso(),
            },
        )
        write_sentinel(sentinel, base_state)
        return 128 + signum

    if rc != 0:
        base_state.update(
            state="paused",
            **{
                "continue": False,
                "exit_code": rc,
                "reason": f"exit_code:{rc}",
                "finished_at": _now_iso(),
            },
        )
        write_sentinel(sentinel, base_state)
        return rc

    has_next = total_steps > 0 and (step_index + 1) < total_steps
    if has_next and not auto_continue and sys.stdin.isatty():
        should_continue = _prompt_continue(flow_id, step_index + 1, next_step_kind)
    else:
        should_continue = True

    if not should_continue:
        base_state.update(
            state="paused",
            **{
                "continue": False,
                "exit_code": 0,
                "reason": "user_declined",
                "finished_at": _now_iso(),
            },
        )
        write_sentinel(sentinel, base_state)
        return 2

    base_state.update(
        state="ok",
        **{
            "continue": True,
            "exit_code": 0,
            "finished_at": _now_iso(),
        },
    )
    write_sentinel(sentinel, base_state)

    parent_alive = parent_pid > 0 and _store._pid_alive(parent_pid) and (
        parent_ticks is None or _store._proc_start_ticks(parent_pid) in (None, parent_ticks)
    )
    if not parent_alive:
        _fallback_continue_flow(flow_id, step_index, run_id, key, ref, total_steps)
    return 0


def wait_for_terminal_step(
    sentinel: Path,
    *,
    poll_interval: float = 0.25,
    startup_grace_s: float = 30.0,
) -> dict[str, Any]:
    """Wait until *sentinel* reaches a final state or the wrapper dies."""
    from . import store as _store

    env_poll = (os.environ.get("WORKAGENT_TERMINAL_POLL_S") or "").strip()
    if env_poll:
        try:
            poll_interval = max(0.01, float(env_poll))
        except ValueError:
            pass
    env_grace = (os.environ.get("WORKAGENT_TERMINAL_STARTUP_GRACE_S") or "").strip()
    if env_grace:
        try:
            startup_grace_s = max(0.05, float(env_grace))
        except ValueError:
            pass

    started = time.monotonic()
    while True:
        data = read_sentinel(sentinel)
        if data is not None:
            state = str(data.get("state") or "")
            if state in _FINAL_STATES:
                return data
            wpid = data.get("wrapper_pid")
            wticks = data.get("wrapper_ticks")
            if isinstance(wpid, int) and wpid > 0:
                alive = _store._pid_alive(wpid) and (
                    wticks is None or _store._proc_start_ticks(wpid) in (None, wticks)
                )
                if not alive:
                    # One final re-read in case the wrapper wrote the sentinel just before exiting.
                    final_data = read_sentinel(sentinel)
                    if final_data is not None and str(final_data.get("state") or "") in _FINAL_STATES:
                        return final_data
                    return {
                        "state": "paused",
                        "continue": False,
                        "reason": "wrapper_exited_unexpectedly",
                    }
        elif time.monotonic() - started > startup_grace_s:
            return {
                "state": "paused",
                "continue": False,
                "reason": "terminal_startup_timeout",
            }
        time.sleep(poll_interval)
