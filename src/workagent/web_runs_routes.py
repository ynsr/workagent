"""runs API routes (split from webapp; mounted by create_app)."""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from .web_args import (
    SPECS,
    VAL_FLAGS,
    ApiError,
    RunIn,
    _build_argv,
    _first_positional,
    _has_session_file,
    _needs_confirm,
    _session_file_arg,
    _session_file_for,
    _target_for,
    _validate_args,
)
from .web_runs import (
    _WORKTREE_PREFIXES,
    _cancel,
    _db_row_target,
    _harness_arg,
    _pending_question_from_texts,
    _persisted_lines,
    _persisted_row,
    _persisted_summary,
    _spawned_runs_for,
    _summary,
    _transcript_ready,
    _worktree_for_target,
    active_web_run_ids,
    cancel_flow,
    cancel_persisted_run,
)


def _message_needs_yes(args: list[str]) -> bool:
    """True when a `message` child accepts --yes (agent-spawning subcommands).

    remove prompts only on TTY with --yes, so only custom-prompt/verify-jira/
    draft-reply/resume/action run/flow run forward the web confirm.
    """
    return bool(args) and args[0] in ("custom-prompt", "verify-jira", "draft-reply", "resume", "action", "flow")


def _needs_no_tty(command: str, args: list[str]) -> bool:
    """True when a web-spawned headless launch accepts --no-tty and lacks it.

    Web runs always spawn detached (stdin=DEVNULL, start_new_session=True),
    so there is never a controlling TTY (/dev/tty). Without --no-tty, commands
    that default --launch to interactive exec_tty (start, review, prodtest
    plan/run) crash inside bubbletea with 'open /dev/tty: no such device'.
    """
    if "--no-tty" in args or "--terminal" in args or "--dry-run" in args:
        return False
    is_headless = (
        "--launch" in args
        or "-L" in args
        or "--run-mode=headless" in args
        or any(
            args[i] == "--run-mode" and i + 1 < len(args) and args[i + 1] == "headless"
            for i in range(len(args))
        )
    )
    if not is_headless:
        return False
    if command in ("start", "review"):
        return True
    rest = [a for a in args if a not in ("-v", "--verbose")]
    if command == "prodtest" and rest[:1] in (["plan"], ["run"]):
        return True
    return False

def _stored_transcript(file_path: str) -> str:
    """Stored transcript path → the readable file (new tree first, old as fallback).

    A restored backup, or a row the transcripts fold could not rewrite,
    still names the pre-rename ``sessions/`` tree while the file lives under
    ``runs/``. Readers resolve that mirror (and the reverse direction for a
    row naming a moved-away ``runs/`` path) before any readiness check, so
    resume works instead of 404ing on a directory that no longer exists.
    Empty stays empty; an unresolvable path is returned unchanged.
    """
    if not file_path:
        return ""
    try:
        from . import store_sqlite as _sq
        return str(_sq.resolve_transcript_path(file_path))
    except Exception:
        return file_path

def _child_session_file(db, stem: str) -> str:
    """Ready transcript file of the CLI child's rescoped row (stem match).

    The review child rescopes the web-minted branch-less path under
    runs/<harness>/<branch>/<action>/ and records its own row naming the
    same stem — the web row keeps the stale branch-less path. Match by
    filename stem so resume finds the real transcript ("" when none).
    """
    if not stem:
        return ""
    try:
        from . import store_sqlite as _sq
        row = _sq.run_by_file_stem(db, stem, include_deleted_worktrees=True)
        file_path = _stored_transcript(str((row or {}).get("file_path") or ""))
        if row and _transcript_ready(file_path):
            return file_path
    except Exception:
        pass
    return ""

def _newest_under(scope, created_ts: float) -> str:
    """Newest non-empty .jsonl directly under scope, newest-first ("" when none)."""
    from pathlib import Path as _Path
    best = ""
    best_mtime = -1.0
    try:
        entries = list(scope.iterdir())
    except OSError:
        return ""
    for p in entries:
        try:
            if not (p.is_file() and p.suffix == ".jsonl" and p.stat().st_size > 0):
                continue
            mt = p.stat().st_mtime
        except OSError:
            continue
        if mt < created_ts:
            continue
        if mt > best_mtime:
            best_mtime = mt
            best = str(p)
    return best

def _resolve_session_file(session_file: str, run_id: int | str = "") -> str:
    """Best-effort transcript file: DB row wins, else adopt the minted one.

    omp mints its own filename: the pinned --session-file path (web-minted
    id) is only the scope hint — after the user runs the printed command
    manually the real .jsonl lands nearby. Stored paths are first resolved
    through the transcript roots (a legacy `sessions/` path maps to its
    `runs/` sibling — spec §4.1 readers try the new tree first), then the
    order is:
    1. the run row's `file_path` when it is a ready transcript (covers the
       child CLI rescoping a branch-less pinned path under
       `runs/omp/<branch>/<action>/` — the registry still holds the stale
       branch-less path);
    2. child row matched by filename stem (the child records its own row
       under the same stem after rescope; the web row keeps the stale path)
       when it holds a ready transcript;
    3. pinned path itself when ready;
    4. newest non-empty .jsonl under the scope dir (pinned parent, falling
       back to the row's parent), then one level of branch/action
       subdirectories (the child rescopes the path but the registry/web row
       still point at the branch-less parent — the minted transcript lands
       one level down), created after the run row — persisted on that row
       so future runs reuse the full path.
    Returns "" when nothing resumable is found.
    """
    from pathlib import Path as _Path
    session_file = _stored_transcript(session_file)
    if _transcript_ready(session_file):
        try:
            from . import agy_harness as _agy
            _agy.refresh_if_meta_stub(session_file)
        except Exception:
            pass
        return session_file
    try:
        from . import store_sqlite as _sq
        from datetime import datetime
        db = _sq.db_path()
        row_id = 0
        try:
            row_id = int(run_id)
        except (TypeError, ValueError):
            row_id = 0
        db_file = ""
        created = ""
        hname = ""
        row = None
        if row_id and db.exists():
            try:
                row = _sq.get_run(db, row_id, include_deleted_worktrees=True)
                db_file = _stored_transcript(str((row or {}).get("file_path") or ""))
                created = str((row or {}).get("created_at") or "")
                hname = str((row or {}).get("harness_name") or "")
            except Exception:
                db_file = ""
                created = ""
                hname = ""
        if db_file and db_file != session_file and _transcript_ready(db_file):
            try:
                from . import agy_harness as _agy
                meta = (row or {}).get("metadata")
                _agy.refresh_if_meta_stub(
                    db_file, meta if isinstance(meta, dict) else None)
            except Exception:
                pass
            return db_file
        if not hname:
            try:
                from . import store as _store
                hname = _store.default_harness()
            except Exception:
                hname = ""
        from . import agy_harness as _agy
        if hname == _agy.AgyAcpHarness.name and row:
            try:
                meta = row.get("metadata") or {}
                if not isinstance(meta, dict):
                    meta = {}
                dest = session_file or db_file
                if not dest:
                    dest = str(_sq.session_file_path(_sq.gen_session_id(), _agy.AgyAcpHarness.name, session_type=row.get("session_type")))
                cid = str(meta.get("conversation_id") or "")
                if cid:
                    if _agy.mirror_brain_transcript(cid, dest) and _transcript_ready(dest):
                        if row_id and db.exists():
                            _sq.set_run_file_path(db, row_id, dest)
                            _sq.set_run_metadata(db, row_id, meta)
                        return dest
                args = row.get("args") if isinstance(row.get("args"), list) else []
                cmd = str(row.get("command") or "")
                extra_cand = ""
                if cmd in ("start", "review"):
                    pos = _first_positional(list(args), VAL_FLAGS.get(cmd, ()))
                    if pos:
                        extra_cand = pos
                worktree = _agy.resolve_worktree_for_run(row, extra_cand)
                if not worktree and cmd in ("start", "review") and extra_cand:
                    worktree = _worktree_for_target(f"{cmd}:{extra_cand}") or ""
                if worktree:
                    created_ts = 0.0
                    if created:
                        try:
                            created_ts = datetime.fromisoformat(created).timestamp()
                        except Exception:
                            created_ts = 0.0
                    adopted_cid, adopted_path = _agy.adopt_from_workspace(worktree, created_ts, dest)
                    if adopted_cid:
                        meta["conversation_id"] = adopted_cid
                        if adopted_path and _transcript_ready(adopted_path):
                            if row_id and db.exists():
                                _sq.set_run_file_path(db, row_id, adopted_path)
                                _sq.set_run_metadata(db, row_id, meta)
                            return adopted_path
                        else:
                            if row_id and db.exists():
                                _sq.set_run_metadata(db, row_id, meta)
            except Exception:
                pass
        from . import gmd_harness as _gmd
        if hname == _gmd.GmdHarness.name and row:
            try:
                from . import gmd_helpers as _gmd_h
                meta = row.get("metadata") or {}
                if not isinstance(meta, dict):
                    meta = {}
                chat_url = _gmd_h.resolve_chat_url(session_file or db_file, meta)
                if chat_url:
                    dest = session_file or db_file
                    if not dest:
                        dest = str(_sq.session_file_path(
                            _sq.gen_session_id(), _gmd.GmdHarness.name,
                            session_type=row.get("session_type"),
                        ))
                    if _gmd_h.write_gmd_session_event(dest, {"chat_url": chat_url}) and _transcript_ready(dest):
                        if row_id and db.exists():
                            _sq.set_run_file_path(db, row_id, dest)
                            _sq.set_run_metadata(db, row_id, {"chat_url": chat_url, "conversation_id": chat_url})
                        return dest
            except Exception:
                pass
        # Stem fallback: the CLI child recorded its own row under the same
        # stem after rescoping to the branch dir; point the web row at it.
        stem = _Path(session_file).stem if session_file else ""
        child_file = _child_session_file(db, stem) if db.exists() else ""
        if child_file:
            if row_id and db.exists():
                try:
                    _sq.set_run_file_path(db, row_id, child_file)
                except Exception:
                    pass
            return child_file
        scope = _Path(session_file).parent if session_file else None
        if (scope is None or not scope.is_dir()) and db_file:
            scope = _Path(db_file).parent
        if scope is not None and not scope.is_dir():
            # Legacy tree: the payload directory moved with the transcripts —
            # search the mirrored one rather than giving up on a missing dir.
            mirrored = _stored_transcript(str(scope))
            scope = _Path(mirrored) if mirrored else scope
        if scope is None or not scope.is_dir():
            return ""
        try:
            created_ts = datetime.fromisoformat(created).timestamp() if created else 0.0
        except Exception:
            created_ts = 0.0
        best = _newest_under(scope, created_ts)
        if not best:
            # Rescoped layout: the child moves the path from
            # runs/omp/<action>/<stem>.jsonl to
            # runs/omp/<branch-slug>/<action>/<stem>.jsonl — the branch
            # dir is a SIBLING of the pinned parent, not a child. Search the
            # grandparent tree for the same stem first, then any newest .jsonl.
            stem = _Path(session_file).stem if session_file else ""
            roots = [scope]
            try:
                if scope.parent != scope:
                    roots.append(scope.parent)
            except Exception:
                pass
            same: list[tuple[float, str]] = []
            any_: list[tuple[float, str]] = []
            for root in roots:
                try:
                    nested = [p for p in root.rglob("*.jsonl") if p.is_file()]
                except OSError:
                    continue
                for p in nested:
                    try:
                        if p.suffix != ".jsonl" or p.stat().st_size == 0:
                            continue
                        mt = p.stat().st_mtime
                    except OSError:
                        continue
                    if mt < created_ts:
                        continue
                    any_.append((mt, str(p)))
                    if stem and p.stem == stem:
                        same.append((mt, str(p)))
            pool = same or any_
            if pool:
                pool.sort()
                best = pool[-1][1]
        if best and row_id and db.exists():
            try:
                _sq.set_run_file_path(db, row_id, best)
            except Exception:
                pass
        return best
    except Exception:
        return ""


def _ref_key_for_worktree(worktree: str) -> str:
    """Link ref_key owning a worktree path ("" when unlinked)."""
    try:
        from . import store as _store
        for key, entry in _store.load_links().items():
            if isinstance(entry, dict) and entry.get("worktree") == worktree:
                return key
    except Exception:
        pass
    return ""


def _target_ref_key(run) -> str:
    """Link ref_key behind a live run's target ("" when not link-shaped)."""
    try:
        db_ref = str(getattr(run, "db_worktree_ref", "") or "")
        if db_ref:
            return db_ref
        target = str(getattr(run, "target", "") or "")
        command = str(getattr(run, "command", "") or "")
        args = list(getattr(run, "args", []) or [])
        resolved = _db_row_target(command, args)
        if resolved:
            return resolved
        for prefix in _WORKTREE_PREFIXES:
            if target.startswith(prefix):
                ref = target[len(prefix):]
                if ref and ref != "all":
                    return ref
        if command in ("start", "review", "sync", "cleanup", "open", "adhoc", "fix-ci"):
            ref = _first_positional(args, VAL_FLAGS.get(command, ()))
            if ref and ref != "all":
                return ref
    except Exception:
        pass
    return ""

def _live_terminal_blocker(worktree: str, ref_key: str = "") -> dict | None:
    """Live harness record blocking a terminal spawn (None when free)."""
    from . import store as _store
    key = ref_key or _ref_key_for_worktree(worktree) or worktree
    rec = _store.active_harness(key)
    if rec is None and worktree:
        for v in _store.load_harnesses().values():
            if isinstance(v, dict) and v.get("worktree") == worktree:
                rec = v
                break
    return rec


def _conflict_msg(worktree: str, blocker: dict) -> str:
    return (f"worktree {worktree} already has a live harness "
            f"({blocker.get('harness')}, pid {blocker.get('pid')})"
            " — wait for it to finish or kill it")


def _claim_terminal_lock(worktree: str, ref_key: str = "",
                         pid: int | None = None, overwrite: bool = False,
                         harness_name: str = "") -> None:
    """Claim the terminal harness lock; 409 when a live harness holds it.

    *overwrite* replaces this key's own pre-claim with the spawned terminal
    pid (the spawner claims a slot before spawning, then records the real
    pid so `/api/terminal/stop` kills the terminal, not the server).
    """
    from . import store as _store
    key = ref_key or _ref_key_for_worktree(worktree) or worktree
    hname = harness_name or _store.default_harness()
    blocker = _store.record_harness_run(key, hname, worktree,
                                        origin="terminal", pid=pid,
                                        overwrite=overwrite)
    if blocker is not None:
        raise ApiError("conflict", _conflict_msg(worktree, blocker), 409)


def _open_terminal(worktree: str, session_file: str,
                   env_file: str | None = None,
                   harness_name: str = "",
                   metadata: dict | None = None) -> int | None:
    from . import webapp as _w
    try:
        return _w._open_terminal(worktree, session_file, env_file,
                                 harness_name=harness_name, metadata=metadata)
    except TypeError:
        return _w._open_terminal(worktree, session_file, env_file)


def _open_terminal_watch(worktree: str, session_file: str, run_id: int | None,
                         scope_dir: str, before: str,
                         env_file: str | None = None,
                         harness_name: str = "",
                         model: str | None = None,
                         effort: str | None = None) -> int | None:
    """Spawn the OS terminal on a bare session file via the watch shim.

    A bare terminal launch has no prompt/command for the harness: build the
    bare harness command through Harness.bare_terminal_argv and spawn the
    terminal on it through `cli_harness.spawn_in_terminal` with the
    `watch-and-exec` watcher encoded in the shell command.
    Without a row (no DB) the plain command is spawned: nothing to record.
    Best effort on the watch encoding — the spawn must succeed even when
    the shim argv cannot be built.
    """
    import shlex as _shlex
    from pathlib import Path as _Path
    from . import backend as _backend
    from . import env as _env
    from . import store as _store
    from .cli_harness import spawn_in_terminal as _spawn_term
    hname = harness_name or _store.default_harness()
    model, effort = _backend.resolve_model_effort(hname, model, effort)
    scope = scope_dir or (str(_Path(session_file).parent) if session_file else "")
    harness_argv = _backend.get_harness(hname).bare_terminal_argv(
        scope, model=model, effort=effort)
    harness_cmd = " ".join(_shlex.quote(a) for a in harness_argv)
    full_cmd = _env.wrap_command(f"cd {_shlex.quote(worktree)} && {harness_cmd}",
                                 _env.ensure_env_file(env_file))
    if not run_id:
        return _spawn_term(full_cmd, worktree)
    shim_argv = [sys.executable, "-m", "workagent", "watch-and-exec",
                 "--run-id", str(run_id),
                 "--harness", hname,
                 "--workdir", worktree,
                 "--session-file", session_file or "",
                 "--scope-dir", scope or worktree,
                 "--before", before or "",
                 "--", "bash", "-lc", full_cmd]
    shim_cmd = " ".join(_shlex.quote(a) for a in shim_argv)
    try:
        return _spawn_term(shim_cmd, worktree)
    except ApiError:
        raise
    except Exception:
        return _spawn_term(full_cmd, worktree)

def _env_file_arg(args: list[str]) -> str:
    """Explicit --env-file passthrough from run args ("" when absent)."""
    for i, a in enumerate(args):
        if a == "--env-file" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--env-file="):
            return a.split("=", 1)[1]
    return ""


def _session_file_env(run) -> str | None:
    """Explicit --env-file from a live run's args (None when absent)."""
    try:
        explicit = _env_file_arg(list(getattr(run, "args", []) or []))
    except Exception:
        return None
    return explicit or None

def _spawn(run, registry) -> None:
    """Spawn via the webapp namespace so tests patching workagent.webapp._spawn apply."""
    from . import webapp as _w
    return _w._spawn(run, registry)

_OPTIONS_LOCK = threading.Lock()
_OPTIONS_KEY_LOCKS: dict[str, threading.Lock] = {}
_OPTIONS_CACHE: dict[str, tuple[float, dict]] = {}


def _options_ttl_s() -> float:
    from . import store as _store
    return float(_store.harness_options_ttl_s())


def _options_to_body(name: str, opts) -> dict:
    model_efforts = {
        str(mid): [{"id": str(e.get("id", "")), "name": str(e.get("name", e.get("id", "")))}
                   for e in (elist or [])]
        for mid, elist in (getattr(opts, "model_efforts", None) or {}).items()
    }
    return {
        "harness": name,
        "supported": True,
        "models": [{"id": str(m.get("id", "")), "name": str(m.get("name", m.get("id", "")))}
                   for m in (getattr(opts, "models", None) or [])],
        "efforts": [{"id": str(e.get("id", "")), "name": str(e.get("name", e.get("id", "")))}
                    for e in (getattr(opts, "efforts", None) or [])],
        "model_efforts": model_efforts,
        "current_model": str(getattr(opts, "current_model", "") or ""),
        "current_effort": str(getattr(opts, "current_effort", "") or ""),
    }


def _fallback_options_body(name: str, harness, warning: str) -> dict | None:
    fb_fn = getattr(harness, "fallback_options", None)
    if not callable(fb_fn):
        return None
    fb = fb_fn()
    if not fb or (not getattr(fb, "models", None) and not getattr(fb, "efforts", None)):
        return None
    body = _options_to_body(name, fb)
    body["warning"] = warning
    body["fallback"] = True
    return body


def refresh_harness_options_to_db(name: str) -> dict:
    """Probe harness options via ACP/CLI and persist to SQLite ``harness_options``.

    Never overwrites valid cached rows with empty models on error or empty discovery.
    Raises RuntimeError on probe failure so CacheScheduler can record ``last_error``.
    """
    import copy
    from . import backend as _backend
    from . import store_cache as _sc
    from . import store_sqlite as _sq

    _backend._load_harnesses()
    harness = _backend.HARNESSES.get(name)
    if harness is None:
        raise ApiError("not_found", f"unknown harness: {name!r}", 404)
    if not (getattr(harness, "supports_model_options", False) or getattr(harness, "supports_acp", False)):
        return {
            "harness": name, "supported": False,
            "models": [], "efforts": [], "model_efforts": {},
            "current_model": "", "current_effort": "",
        }
    with _OPTIONS_LOCK:
        key_lock = _OPTIONS_KEY_LOCKS.setdefault(name, threading.Lock())
    with key_lock:
        opts = harness.discover_options()
        body = _options_to_body(name, opts)
        if not body["models"]:
            raise RuntimeError("option probe returned no models")
        _sc.set_harness_options_entry(_sq.db_path(), name, body)
        return copy.deepcopy(body)


def _cached_harness_options(name: str, refresh: bool = False) -> tuple[dict, bool, str | None]:
    """Read-only harness options from SQLite ``harness_options`` (zero sync probes).

    Returns ``(body, cached, warning)`` with ``updated_at``, ``stale``, and
    ``refreshing`` metadata. On cold miss or ``refresh=True``, enqueues a
    single-flight background probe via ``CacheScheduler`` and returns immediately.
    """
    import copy
    from . import backend as _backend
    from . import cache_scheduler as _cs_mod
    from . import store_cache as _sc
    from . import store_sqlite as _sq

    _backend._load_harnesses()
    harness = _backend.HARNESSES.get(name)
    if harness is None:
        raise ApiError("not_found", f"unknown harness: {name!r}", 404)
    if not (getattr(harness, "supports_model_options", False) or getattr(harness, "supports_acp", False)):
        return (
            {
                "harness": name, "supported": False,
                "models": [], "efforts": [], "model_efforts": {},
                "current_model": "", "current_effort": "",
                "updated_at": None, "stale": False, "refreshing": False,
            },
            False,
            None,
        )

    db = _sq.db_path()
    payload, updated_at = _sc.get_harness_options_entry(db, name) if db.exists() else (None, None)
    ttl = int(_options_ttl_s())
    sched = _cs_mod.get_active_scheduler()
    is_refreshing = bool(sched and sched.is_refreshing("harness_options", name))
    force_stale = bool(sched and sched.is_force_stale("harness_options"))

    def _enqueue() -> None:
        if sched is not None:
            sched.enqueue_key_refresh(
                "harness_options",
                name,
                lambda: refresh_harness_options_to_db(name),
            )

    if payload is not None:
        body = copy.deepcopy(payload)
        stale = bool(force_stale or not _sc.is_fresh(updated_at, ttl))
        if refresh:
            _enqueue()
            is_refreshing = True
            stale = True
        body["updated_at"] = updated_at
        body["stale"] = stale
        body["refreshing"] = is_refreshing
        return (body, True, None)

    # Cold miss: enqueue background probe, return fallback or empty immediately
    _enqueue()
    fb_body = _fallback_options_body(name, harness, "refreshing harness options in background")
    if fb_body is not None:
        fb_body["updated_at"] = None
        fb_body["stale"] = True
        fb_body["refreshing"] = True
        return (fb_body, False, fb_body.get("warning"))
    body = {
        "harness": name, "supported": True,
        "models": [], "efforts": [], "model_efforts": {},
        "current_model": "", "current_effort": "",
        "updated_at": None, "stale": True, "refreshing": True,
    }
    return (body, False, None)



def register_runs_routes(app, registry) -> None:
    # ── runs ──────────────────────────────────────────────────────────
    @app.post("/api/runs", status_code=202)
    async def create_run(body: RunIn) -> dict:
        if body.force and not body.confirm:
            raise ApiError("force_needs_confirm",
                           "force requires confirm: true", 400)
        _validate_args(body.command, body.args, body_force=body.force)
        spec = SPECS[body.command]
        if _needs_confirm(body.command, body.args) and not body.confirm:
            raise ApiError(
                "confirm_required",
                f"{body.command} is destructive — pass confirm: true", 400)
        target = _target_for(body.command, body.args)
        run = registry.create(body.command, body.args, target)
        argv = _build_argv(body.command, body.args)
        tail: list[str] = []
        # Confirmed web runs are non-interactive children: the CLI's TTY
        # confirms would exit 2 without --yes. release joins the list
        # because `release`/`release fix-default` hard-fail non-TTY
        # without --yes (issue #68); --dry-run previews need no confirm.
        # sync spells --yes also as -y/--force (same Typer flag), so any
        # of the three suppresses the append.
        _sync_yes = {"--yes", "-y", "--force"}
        _has_yes = ("--yes" in body.args
                    or (body.command == "sync" and not _sync_yes.isdisjoint(body.args))
                    or (body.command in ("rollback", "install") and "-y" in body.args))
        if body.confirm and "--dry-run" not in body.args and not _has_yes \
                and (body.command in ("start", "review", "cleanup", "sync",
                                      "release", "install", "orchestrate")
                     or (body.command == "rollback" and body.args[:1] == ["apply"])
                     or (body.command == "message"
                         and _message_needs_yes(body.args))):
            tail.append("--yes")
        if body.force and spec["force"]:
            tail.append("--force")
        if _needs_no_tty(body.command, body.args):
            tail.append("--no-tty")
        if body.command in ("start", "review", "sync", "orchestrate") \
                and "--dry-run" not in body.args \
                and not _has_session_file(body.command, body.args):
            # Preview (no --launch) gets a path too: the CLI preview carries it as
            # --resume (creating nothing), so resume/copy buttons work once
            # the user runs the printed command manually. Fix runs default to
            # a fresh minted path (the child links back via
            # fixed_from_run_id); --use-review-session reuses the latest
            # finished review transcript instead (explicit --session-file
            # always wins in the CLI).
            from . import store as _store
            from . import store_sqlite as _sq
            from . import worktrees as _worktrees_mod
            session_file = ""
            if body.command == "review" and "--fix-comments" in body.args \
                    and "--use-review-session" in body.args:
                ref = _first_positional(body.args, VAL_FLAGS["review"])
                links = _store.load_links()
                resolved = _worktrees_mod.resolve_worktree(ref, links)
                if isinstance(resolved, list):
                    resolved = _worktrees_mod.pick_worktree(ref, resolved, links)
                if isinstance(resolved, str):
                    db = _sq.db_path()
                    latest = _sq.latest_review_run(db, resolved) if db.exists() else None
                    if latest and latest.get("file_path"):
                        # Keep the ROW's path verbatim: a restored/legacy row
                        # may still say sessions/… while the transcript lives
                        # under runs/…. The child CLI adopts such a path
                        # itself (cli_review._adopt_fix_reuse re-resolves by
                        # stem), so pre-resolving here would make the
                        # precreated fix row shadow the review row and break
                        # the fixed_at stamp lookup.
                        session_file = str(latest["file_path"])
            if not session_file:
                session_file = _session_file_for(_sq.gen_session_id(), body.command, body.args)
            tail += ["--session-file", session_file]
            run.session_file = session_file
        else:
            run.session_file = _session_file_arg(body.command, body.args) or ""
        if body.command in ("start", "review", "sync"):
            run.worktree = _worktree_for_target(target) or ""
        run.argv = argv + tail
        _spawn(run, registry)
        return {"run_id": run.id}

    @app.get("/api/runs")
    def list_runs(
        worktree: str | None = None,
        message: str | None = None,
        include_deleted: bool = False,
    ) -> list[dict]:
        wt_filter = (worktree or "").strip() or None
        msg_filter = (message or "").strip() or None
        if wt_filter and wt_filter.startswith("msg:") and not msg_filter:
            msg_filter = wt_filter[4:].strip() or None
            wt_filter = None
        if msg_filter:
            from .store_messages import extract_message_id
            msg_filter = extract_message_id(msg_filter)
        show_deleted = bool(include_deleted or wt_filter)
        runs = sorted(registry.runs.values(), key=lambda r: r.created)
        retried_map: dict[int, int] = {}
        orch_ctx: dict[int, dict[str, Any]] = {}
        live_db_rows_by_id: dict[int, dict[str, Any]] = {}
        try:
            from . import store_sqlite as _sq
            from . import store_messages as _sm
            from .orchestrator_attach import resolve_runs_orchestrator_context
            db = _sq.db_path()
            if msg_filter:
                db_rows = _sm.runs_for_message(db, msg_filter, limit=200)
            else:
                db_rows = _sq.list_runs(
                    db,
                    include_deleted_worktrees=show_deleted,
                    worktree_ref=wt_filter,
                )
            all_ids = [int(r.db_run_id) for r in runs if r.db_run_id] + [int(r["id"]) for r in db_rows]
            retried_map = _sq.retried_by_map(db, all_ids)
            for dr in db_rows:
                live_db_rows_by_id[int(dr["id"])] = dr
            orch_rows = list(db_rows)
            for r_obj in runs:
                if r_obj.db_run_id:
                    did = int(r_obj.db_run_id)
                    if did not in live_db_rows_by_id:
                        extra = _sq.get_run(db, did, include_deleted_worktrees=True)
                        if isinstance(extra, dict):
                            live_db_rows_by_id[did] = extra
                            orch_rows.append(extra)
            orch_ctx = resolve_runs_orchestrator_context(db, orch_rows)
        except Exception:
            db_rows = []
            retried_map = {}
            orch_ctx = {}
            live_db_rows_by_id = {}
        live = [_summary(r, retried_by=retried_map) for r in runs]
        for r_obj, r_sum in zip(runs, live):
            if r_obj.db_run_id:
                did = int(r_obj.db_run_id)
                dr = live_db_rows_by_id.get(did)
                if dr is not None and r_sum.get("flow_id") is None:
                    r_sum["flow_id"] = dr.get("flow_id")
                oi = orch_ctx.get(did)
                if oi:
                    r_sum["pipeline_id"] = oi.get("pipeline_id")
                    r_sum["notify_orchestrator_uri"] = str(oi.get("notify_orchestrator_uri") or "")
                    r_sum["orchestrator"] = oi.get("orchestrator")
        if wt_filter:
            live = [r for r in live if r.get("worktree_ref") == wt_filter]
        if msg_filter:
            live = [r for r in live if r.get("message_id") == msg_filter]
        live_ids = {str(r["id"]) for r in live}
        live_db_ids = {r.db_run_id for r in runs if r.db_run_id}
        live_running_db_ids = {
            int(r.db_run_id) for r in runs if r.db_run_id and r.state == "running"
        }
        live_by_db_id = {f"db-{r.db_run_id}": r.id for r in runs if r.db_run_id}
        persisted: list[dict] = []
        for row in db_rows:
            if int(row["id"]) in live_db_ids or f"db-{row['id']}" in live_ids:
                continue
            summary = _persisted_summary(
                row,
                live_running_db_ids=live_running_db_ids,
                retried_by=retried_map,
                orch_context=orch_ctx,
            )
            pid = summary.get("parent_run_id")
            if pid and pid in live_by_db_id:
                summary["parent_run_id"] = live_by_db_id[pid]
            persisted.append(summary)
        return live + persisted

    @app.get("/api/activity")
    def list_activity(
        worktree: str = "",
        message: str = "",
        repo: str = "",
        scope: str = "",
        include_deleted: bool = False,
        limit: int = 50,
    ) -> dict:
        """Unified 2-level Activity projection: merged flows + standalone runs.

        Scoped by ``worktree``, ``message``, ``repo``, or ``scope``
        (``active`` | ``global`` | ``sidebar`` | ``all``).
        """
        from datetime import datetime, timezone
        from . import store as _store
        from . import store_flows as _sf
        from . import store_messages as _sm
        from . import store_sqlite as _sq

        wt_filter = (worktree or "").strip()
        msg_filter = (message or "").strip()
        repo_filter = (repo or "").strip()
        scope_val = (scope or "").strip().lower()
        if wt_filter.startswith("msg:") and not msg_filter:
            msg_filter = wt_filter[4:].strip()
            wt_filter = ""
        if msg_filter:
            msg_filter = _sm.extract_message_id(msg_filter)
        show_deleted = bool(include_deleted or wt_filter)
        max_items = max(1, min(int(limit or 50), 200))

        db = _sq.db_path()
        active_ids = active_web_run_ids(registry)
        try:
            _sq.reconcile_stale_flows(db, active_web_ids=active_ids)
        except Exception:
            pass

        repos_map = _store.load_repos()
        repo_path = str((repos_map.get(repo_filter) or {}).get("path") or "") if repo_filter else ""
        links_map = _store.load_links(include_inactive=True, include_deleted=True)

        # 1. Load enriched flows
        raw_flows: list[dict] = []
        if not msg_filter:
            try:
                raw_flows = _sf.enrich_flows_with_runs(
                    db,
                    _store.list_flows(
                        worktree=wt_filter,
                        include_deleted_worktrees=show_deleted,
                    ),
                )
            except Exception:
                raw_flows = []

        # 2. Load runs (live + persisted) and keep standalone runs only (flow_id IS NULL)
        all_runs = list_runs(
            worktree=wt_filter or None,
            message=msg_filter or None,
            include_deleted=show_deleted,
        )
        # Filter out flow step runs (flow_id set) and synthetic/live command='flow' wrappers
        # when a flow row already represents them; also filter child runs of standalone parents
        # unless message-scoped (message runs are surfaced directly).
        live_flow_web_ids = {
            str((f.get("repo_snapshot") or {}).get("web_run_id") or "")
            for f in raw_flows
            if isinstance(f.get("repo_snapshot"), dict)
        }
        standalone_runs: list[dict] = []
        for r in all_runs:
            if r.get("flow_id") is not None:
                continue
            if r.get("command") == "flow":
                rid_s = str(r.get("id") or "")
                if rid_s in live_flow_web_ids or r.get("session_type") in ("flow", "flow_pre_execution", "flow_post_execution"):
                    continue
            if not msg_filter and r.get("parent_run_id"):
                continue
            standalone_runs.append(r)

        def _iso_from_created(val: object) -> str:
            if isinstance(val, (int, float)) and val > 0:
                return datetime.fromtimestamp(float(val), tz=timezone.utc).isoformat()
            return str(val or "")

        def _run_repo(r: dict) -> str:
            wt_ref = str(r.get("worktree_ref") or "")
            if wt_ref and wt_ref in links_map:
                rp = str((links_map[wt_ref] or {}).get("repo") or "")
                if rp:
                    return rp
            meta = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
            if meta.get("repo"):
                return str(meta["repo"])
            target = str(r.get("target") or "")
            args = r.get("args") if isinstance(r.get("args"), list) else []
            for rname, rinfo in repos_map.items():
                if target == rname or target.endswith(f":{rname}") or rname in args:
                    return rname
                rpath = str((rinfo or {}).get("path") or "")
                if rpath and str(r.get("worktree") or "") == rpath:
                    return rname
            return ""

        def _matches_repo_run(r: dict) -> bool:
            if not repo_filter:
                return True
            if str(r.get("worktree_ref") or ""):
                return False
            if _run_repo(r) == repo_filter:
                return True
            if repo_path and str(r.get("worktree") or "") == repo_path:
                return True
            return False

        def _matches_repo_flow(f: dict) -> bool:
            if not repo_filter:
                return True
            if str(f.get("worktree_ref") or ""):
                return False
            snap = f.get("repo_snapshot") if isinstance(f.get("repo_snapshot"), dict) else {}
            return str(snap.get("repo") or "") == repo_filter

        def _is_global_flow(f: dict) -> bool:
            if str(f.get("worktree_ref") or ""):
                return False
            snap = f.get("repo_snapshot") if isinstance(f.get("repo_snapshot"), dict) else {}
            if str(snap.get("repo") or ""):
                return False
            return True

        def _is_global_run(r: dict) -> bool:
            if str(r.get("worktree_ref") or ""):
                return False
            if str(r.get("message_id") or ""):
                return False
            if r.get("command") in ("release", "install", "rollback", "prodtest") and _run_repo(r):
                return False
            return True

        items: list[dict] = []
        active_count = 0
        in_progress_statuses = _sf.IN_PROGRESS_FLOW_STATUSES

        for f in raw_flows:
            f_status = str(f.get("status") or "")
            is_active = f_status in in_progress_statuses
            if repo_filter and not _matches_repo_flow(f):
                continue
            if scope_val == "active" and not is_active:
                continue
            if scope_val == "global" and not _is_global_flow(f):
                continue
            if scope_val == "sidebar" and not (is_active or _is_global_flow(f)):
                continue
            if is_active:
                active_count += 1
            snap = f.get("repo_snapshot") if isinstance(f.get("repo_snapshot"), dict) else {}
            sort_at = str(f.get("latest_run_at") or f.get("modified_at") or f.get("created_at") or "")
            items.append({
                "kind": "flow",
                "id": f"flow-{f['id']}",
                "flow_id": int(f["id"]),
                "status": f_status,
                "created_at": str(f.get("created_at") or ""),
                "updated_at": str(f.get("modified_at") or f.get("created_at") or ""),
                "sort_at": sort_at,
                "worktree_ref": str(f.get("worktree_ref") or ""),
                "repo": str(snap.get("repo") or ""),
                "title": str(f.get("template_label") or f"Flow #{f['id']}"),
                "flow": f,
            })

        for r in standalone_runs:
            r_state = str(r.get("state") or "")
            is_active = r_state in in_progress_statuses
            if repo_filter and not _matches_repo_run(r):
                continue
            if scope_val == "active" and not is_active:
                continue
            if scope_val == "global" and not _is_global_run(r):
                continue
            if scope_val == "sidebar" and not (is_active or _is_global_run(r)):
                continue
            if is_active:
                active_count += 1
            created_iso = _iso_from_created(r.get("created"))
            updated_iso = str(r.get("finished_at") or created_iso)
            items.append({
                "kind": "run",
                "id": str(r.get("id") or ""),
                "run_id": str(r.get("id") or ""),
                "status": r_state,
                "created_at": created_iso,
                "updated_at": updated_iso,
                "sort_at": created_iso or updated_iso,
                "worktree_ref": str(r.get("worktree_ref") or ""),
                "repo": _run_repo(r),
                "title": str(r.get("command") or "run"),
                "run": r,
            })

        items.sort(
            key=lambda it: (
                2 if it["status"] == "running" else (1 if it["status"] == "paused" else 0),
                str(it.get("sort_at") or ""),
                str(it.get("id") or ""),
            ),
            reverse=True,
        )
        return {
            "items": items[:max_items],
            "total": len(items),
            "active_count": active_count,
        }

    @app.get("/api/flows/{flow_id}/events")
    def get_flow_events(
        flow_id: int,
        after_id: int = 0,
        limit: int = 1000,
        flow_only: bool = False,
    ) -> dict:
        """Return persisted run_events attached to *flow_id*."""
        from . import store_flows as _sf
        from . import store_sqlite as _sq

        db = _sq.db_path()
        flow = _sf.get_flow(db, int(flow_id), include_deleted_worktrees=True) if db.exists() else None
        if flow is None:
            raise HTTPException(status_code=404, detail=f"unknown flow id: {flow_id}")
        evs = _sq.list_flow_events(
            db,
            int(flow_id),
            after_id=max(0, int(after_id or 0)),
            limit=max(1, min(int(limit or 1000), 5000)),
            flow_only=bool(flow_only),
        )
        last_id = int(evs[-1]["id"]) if evs else int(after_id or 0)
        return {
            "flow_id": int(flow_id),
            "status": str(flow.get("status") or ""),
            "events": evs,
            "last_id": last_id,
        }

    @app.post("/api/flows/{flow_id}/cancel")
    async def cancel_flow_route(flow_id: int) -> dict:
        """Cancel a running flow by signalling its runner process group."""
        from . import store_flows as _sf
        from . import store_sqlite as _sq

        db = _sq.db_path()
        flow = _sf.get_flow(db, int(flow_id), include_deleted_worktrees=True) if db.exists() else None
        if flow is None:
            raise HTTPException(status_code=404, detail=f"unknown flow id: {flow_id}")
        if str(flow.get("status") or "") != "running":
            raise ApiError("conflict", f"flow {flow_id} is not running", 409)
        state = cancel_flow(int(flow_id), registry)
        return {"flow_id": int(flow_id), "state": state}
    def _is_gmd_harness(name: object) -> bool:
        from .gmd_harness import GmdHarness
        return name == GmdHarness.name

    def _attach_gmd_details(out: dict, metadata: dict | None) -> None:
        if not _is_gmd_harness(out.get("harness_name")):
            return
        from .gmd_helpers import extract_gmd_run_details

        chat_url, gmd_result = extract_gmd_run_details(str(out.get("session_file") or ""), metadata)
        out["chat_url"] = chat_url or None
        out["gmd_result"] = gmd_result

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict:
        try:
            run = registry.get(run_id)
        except ApiError:
            row = _persisted_row(run_id)
            if row is None:
                raise
            with registry.lock:
                live_running_db_ids = {
                    int(r.db_run_id)
                    for r in registry.runs.values()
                    if r.db_run_id and r.state == "running"
                }
            retried_map: dict[int, int] = {}
            try:
                from . import store_sqlite as _sq
                retried_map = _sq.retried_by_map(_sq.db_path(), [int(row["id"])])
            except Exception:
                retried_map = {}
            out = _persisted_summary(
                row,
                live_running_db_ids=live_running_db_ids,
                retried_by=retried_map,
            )
            out["lines"] = _persisted_lines(row)
            if out["state"] == "running":
                out["pending_question"] = _pending_question_from_texts(
                    [ln["text"] for ln in out["lines"]]
                )
            out["spawned_runs"] = _spawned_runs_for(int(row["id"]), registry)
            _attach_gmd_details(out, row.get("metadata") if isinstance(row.get("metadata"), dict) else None)
            return out
        with run.lock:
            db_id = run.db_run_id
        live_retried_map: dict[int, int] = {}
        if db_id:
            try:
                from . import store_sqlite as _sq
                live_retried_map = _sq.retried_by_map(_sq.db_path(), [int(db_id)])
            except Exception:
                live_retried_map = {}
        with run.lock:
            out = _summary(run, lines=list(run.lines), retried_by=live_retried_map)
        live_meta: dict | None = None
        if db_id:
            try:
                from . import store_sqlite as _sq
                from .orchestrator_attach import resolve_runs_orchestrator_context
                db = _sq.db_path()
                if db.exists():
                    db_row = _sq.get_run(db, db_id, include_deleted_worktrees=True)
                    if isinstance(db_row, dict):
                        if out.get("flow_id") is None:
                            out["flow_id"] = db_row.get("flow_id")
                        oi = resolve_runs_orchestrator_context(db, [db_row]).get(int(db_id))
                        if oi:
                            out["pipeline_id"] = oi.get("pipeline_id")
                            out["notify_orchestrator_uri"] = str(oi.get("notify_orchestrator_uri") or "")
                            out["orchestrator"] = oi.get("orchestrator")
                        if _is_gmd_harness(out.get("harness_name")):
                            if isinstance(db_row.get("metadata"), dict):
                                live_meta = db_row["metadata"]
                            cur_sf = str(out.get("session_file") or "")
                            if not cur_sf or not Path(cur_sf).exists():
                                db_sf = _stored_transcript(str(db_row.get("file_path") or ""))
                                if db_sf:
                                    out["session_file"] = db_sf
                    evs = _sq.list_run_events(db, db_id, limit=10_000)
                    if evs:
                        out["lines"] = [{
                            "seq": int(ev["id"]),
                            "text": str(ev["payload"]),
                            "kind": str(ev["kind"]),
                            "stream": str(ev["stream"]),
                            "step_run_id": ev["step_run_id"],
                        } for ev in evs]
                        if out["state"] == "running":
                            out["pending_question"] = _pending_question_from_texts(
                                [ln["text"] for ln in out["lines"]]
                            )
                    else:
                        out["lines"] = []
            except Exception:
                pass
        out["spawned_runs"] = _spawned_runs_for(db_id, registry)
        _attach_gmd_details(out, live_meta)
        from .web_runs import _maybe_append_gmd_action_lines
        out["lines"] = _maybe_append_gmd_action_lines(
            out.get("lines") or [],
            out.get("harness_name"),
            str(out.get("session_file") or ""),
        )
        return out

    @app.post("/api/orchestrator/attach")
    async def attach_orchestrator(body: dict[str, Any]) -> dict[str, Any]:
        """Initiate or reuse an orchestrator URI bound to the biggest owner (pipeline -> flow -> run)."""
        from .orchestrator_attach import (
            OrchestratorAttachError,
            initiate_and_attach_orchestrator,
        )

        if not isinstance(body, dict):
            raise ApiError("bad_arg", "JSON body must be an object", 400)
        owner_type = str(body.get("owner_type") or "").strip().lower()
        raw_owner_id = body.get("owner_id")
        owner_id = str(raw_owner_id).strip() if raw_owner_id is not None else ""
        harness_raw = body.get("harness")
        harness = str(harness_raw).strip() if harness_raw is not None else None

        if owner_type == "run" and owner_id:
            # Resolve live in-memory web run IDs to their persisted db-<id> when present.
            try:
                live_run = registry.get(owner_id)
                if live_run is not None and live_run.db_run_id:
                    owner_id = f"db-{int(live_run.db_run_id)}"
            except ApiError:
                pass

        try:
            return await run_in_threadpool(
                initiate_and_attach_orchestrator,
                owner_type,
                owner_id,
                harness=harness,
            )
        except OrchestratorAttachError as exc:
            raise ApiError(exc.code, exc.message, exc.status_code) from exc

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: str, request: Request) -> StreamingResponse:
        run: Run | None = None
        db_id: int = 0
        try:
            run = registry.get(run_id)
            db_id = int(run.db_run_id or 0)
        except ApiError:
            row = _persisted_row(run_id)
            if row is None:
                raise HTTPException(status_code=404,
                                    detail={"code": "not_found",
                                            "message": f"no such run: {run_id}"})
            db_id = int(row["id"])

        from . import store_sqlite as _sq
        db = _sq.db_path()
        last = request.headers.get("last-event-id", "")
        start_seq = int(last) if last.isdigit() else 0

        if db_id > 0 and db.exists():
            async def db_stream() -> Any:
                after_id = start_seq
                seen_any = after_id > 0
                last_beat = time.monotonic()
                while True:
                    while True:
                        evs = _sq.list_run_events(db, db_id, after_id=after_id, limit=500)
                        for ev in evs:
                            seen_any = True
                            after_id = int(ev["id"])
                            payload = json.dumps({
                                "seq": after_id,
                                "text": str(ev["payload"]),
                                "kind": str(ev["kind"]),
                                "stream": str(ev["stream"]),
                                "step_run_id": ev["step_run_id"],
                            })
                            yield (f"id: {after_id}\nevent: log\ndata: {payload}\n\n").encode()
                        if len(evs) < 500:
                            break
                    row_now = _sq.get_run(db, db_id, include_deleted_worktrees=True)
                    is_running = (row_now is not None and row_now.get("state") == "running")
                    if not is_running:
                        while True:
                            tail_evs = _sq.list_run_events(db, db_id, after_id=after_id, limit=500)
                            if not tail_evs:
                                break
                            for ev in tail_evs:
                                seen_any = True
                                after_id = int(ev["id"])
                                payload = json.dumps({
                                    "seq": after_id,
                                    "text": str(ev["payload"]),
                                    "kind": str(ev["kind"]),
                                    "stream": str(ev["stream"]),
                                    "step_run_id": ev["step_run_id"],
                                })
                                yield (f"id: {after_id}\nevent: log\ndata: {payload}\n\n").encode()
                        if not seen_any and row_now is not None:
                            legacy = _persisted_lines(row_now)
                            for ln in legacy:
                                if int(ln["seq"]) >= start_seq:
                                    after_id = int(ln["seq"])
                                    ev_obj: dict[str, Any] = {"seq": after_id, "text": ln["text"]}
                                    if ln.get("kind") is not None:
                                        ev_obj["kind"] = str(ln["kind"])
                                    if ln.get("stream") is not None:
                                        ev_obj["stream"] = str(ln["stream"])
                                    if "step_run_id" in ln:
                                        ev_obj["step_run_id"] = ln["step_run_id"]
                                    payload = json.dumps(ev_obj)
                                    yield (f"id: {after_id}\nevent: log\ndata: {payload}\n\n").encode()
                        summary_now = _persisted_summary(row_now) if row_now is not None else {
                            "state": "failed", "exit_code": -1, "last_seq": after_id,
                        }
                        payload = json.dumps({
                            "state": summary_now["state"],
                            "exit_code": summary_now["exit_code"],
                        })
                        yield (f"id: {after_id + 1}\nevent: state\ndata: {payload}\n\n").encode()
                        return
                    if time.monotonic() - last_beat > 15:
                        last_beat = time.monotonic()
                        yield b": keepalive\n\n"
                    await asyncio.sleep(0.2)

            return StreamingResponse(db_stream(), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache",
                                              "X-Accel-Buffering": "no"})

        assert run is not None

        async def stream() -> Any:
            seq = start_seq
            last_beat = time.monotonic()
            while True:
                with run.lock:
                    buf = [(s, t) for s, t in run.lines if s >= seq]
                for s, t in buf:
                    seq = s + 1
                    payload = json.dumps({"seq": s, "text": t})
                    yield (f"id: {s}\nevent: log\ndata: {payload}\n\n") \
                        .encode()
                if run.state != "running":
                    payload = json.dumps({"state": run.state,
                                          "exit_code": run.exit_code})
                    yield (f"id: {run.last_seq + 1}\nevent: state\n"
                           f"data: {payload}\n\n").encode()
                    return
                if time.monotonic() - last_beat > 15:
                    last_beat = time.monotonic()
                    yield b": keepalive\n\n"
                await asyncio.sleep(0.2)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel_run(run_id: str) -> dict:
        """Cancel a live run (SIGTERM→SIGKILL its process group).

        A registry miss falls back to the runs row, so persisted `db-<id>`
        runs still cancel after a `serve` restart and a flow step cancels
        through its parent flow run (steps own no process; issue #285).
        """
        try:
            run = registry.get(run_id)
        except ApiError:
            row = _persisted_row(run_id)
            if row is None:
                raise
            if row.get("exit_code") is not None or row.get("state") != "running":
                raise ApiError("conflict", f"run {run_id} is not running", 409)
            return {"id": run_id, "state": cancel_persisted_run(row, registry)}
        if run.state != "running":
            raise ApiError("conflict", f"run {run_id} is not running", 409)
        _cancel(run)
        return {"id": run.id, "state": run.state}

    @app.post("/api/runs/{run_id}/resume")
    async def resume_run(run_id: str) -> dict:
        """Open the OS default terminal resumed on this run's transcript.

        Non-destructive (same class as `open`): no confirm needed. 404 when
        the run names no transcript or the transcript is missing. Persisted
        runs (db-<id>) resolve from the runs table since the registry is
        empty after a restart.
        """
        from . import store as _store
        try:
            run = registry.get(run_id)
        except ApiError:
            row = _persisted_row(run_id)
            if row is None:
                raise
            args = row.get("args") if isinstance(row.get("args"), list) else []
            session_file = str(row.get("file_path") or "") or _session_file_arg(
                str(row.get("command") or ""), list(args))
            session_file = _resolve_session_file(session_file, row.get("id") or "")
            if not _transcript_ready(session_file):
                raise ApiError("missing_session",
                               f"session transcript missing: {session_file}", 404)
            worktree = _persisted_summary(row).get("worktree") or ""
            if not worktree:
                raise ApiError("no_worktree",
                               f"no worktree for run {run_id!r}", 404)
            ref = str(row.get("worktree_ref") or "")
            if (blocker := _live_terminal_blocker(worktree, ref)) is not None:
                raise ApiError("conflict", _conflict_msg(worktree, blocker), 409)
            hname = str(row.get("harness_name") or "") or _harness_arg(list(args)) or _store.default_harness()
            meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else None
            try:
                pid = _open_terminal(worktree, session_file,
                                     _env_file_arg(list(args)) or None,
                                     harness_name=hname, metadata=meta)
            except TypeError:
                pid = _open_terminal(worktree, session_file,
                                     _env_file_arg(list(args)) or None)
            _claim_terminal_lock(worktree, ref, pid, harness_name=hname)
            return {"id": run_id, "session_file": session_file,
                    "worktree": worktree}
        session_file = run.session_file \
            or _session_file_arg(run.command, run.args)
        if not session_file:
            raise ApiError("no_session",
                           f"run {run_id} executed no harness transcript", 404)
        arg_file = _session_file_arg(run.command, list(run.args) if isinstance(run.args, list) else [])
        resolved = ""
        for cand in (session_file, arg_file or ""):
            if not cand:
                continue
            resolved = _resolve_session_file(cand, run.db_run_id)
            if resolved:
                break
        session_file = resolved
        if not _transcript_ready(session_file):
            raise ApiError("missing_session",
                           f"session transcript missing: {session_file}", 404)
        worktree = run.worktree or _worktree_for_target(run.target)
        if not worktree and run.command in ("start", "review"):
            worktree = _worktree_for_target(f"{run.command}:{_first_positional(run.args, VAL_FLAGS[run.command])}")
        if not worktree and run.db_run_id:
            _row = _persisted_row(f"db-{run.db_run_id}")
            if _row is not None:
                worktree = _persisted_summary(_row).get("worktree") or ""
        if not worktree:
            raise ApiError("no_worktree",
                           f"no worktree for target {run.target!r}", 404)
        ref = _target_ref_key(run)
        if (blocker := _live_terminal_blocker(worktree, ref)) is not None:
            raise ApiError("conflict", _conflict_msg(worktree, blocker), 409)
        hname = run.harness_name or _harness_arg(run.args) or _store.default_harness()
        try:
            pid = _open_terminal(worktree, session_file,
                                 _session_file_env(run),
                                 harness_name=hname)
        except TypeError:
            pid = _open_terminal(worktree, session_file,
                                 _session_file_env(run))
        _claim_terminal_lock(worktree, ref, pid, harness_name=hname)
        return {"id": run.id, "session_file": session_file,
                "worktree": worktree}

    @app.post("/api/runs/{run_id}/start-terminal")
    async def start_terminal(run_id: str) -> dict:
        """Open the OS default terminal running this run's harness command.

        Same command as the Run page "Copy harness command" button (the last
        logged `harness command:` entry); the button's disabled state mirrors
        the 404 `no_harness_command` case. Non-destructive (same class as
        `open`/resume): no confirm needed.
        """
        from . import webapp as _w

        ref_key = ""
        worktree = ""
        session_file = ""
        db_run_id = None
        hname = ""
        try:
            live = registry.get(run_id)
            worktree = live.worktree or _worktree_for_target(live.target)
            if not worktree and live.command in ("start", "review"):
                worktree = _worktree_for_target(
                    f"{live.command}:{_first_positional(live.args, VAL_FLAGS[live.command])}")
            ref_key = _target_ref_key(live)
            session_file = live.session_file or ""
            db_run_id = live.db_run_id
            hname = live.harness_name or _harness_arg(live.args)
        except ApiError:
            row = _persisted_row(run_id)
            if row is not None:
                ref_key = str(row.get("worktree_ref") or "")
                worktree = _persisted_summary(row).get("worktree") or ""
                session_file = str(row.get("file_path") or "")
                db_run_id = row.get("id")
                hname = str(row.get("harness_name") or "")
        def _lines() -> list[str]:
            try:
                run = registry.get(run_id)
            except ApiError:
                row = _persisted_row(run_id)
                if row is None:
                    raise
                return [ln["text"] for ln in _persisted_lines(row)]
            with run.lock:
                return [text for _, text in run.lines]

        cmd = _w._extract_harness_command(_lines())
        if not cmd:
            raise ApiError("no_harness_command",
                           f"run {run_id} logged no harness command", 404)
        from . import env as _env
        if not cmd.lstrip().startswith("source "):
            cmd = _env.wrap_command(cmd, _env.ensure_env_file())
        if (blocker := _live_terminal_blocker(worktree, ref_key)) is not None:
            raise ApiError("conflict", _conflict_msg(worktree, blocker), 409)
        from . import store as _store
        hname = hname or _store.default_harness()
        if db_run_id and (worktree or session_file):
            import shlex as _shlex
            from pathlib import Path as _Path
            from . import store_sqlite as _sq
            scope = str(_Path(session_file).parent) if session_file else str(_sq.runs_dir() / hname)
            _Path(scope).mkdir(parents=True, exist_ok=True)
            before = _sq.newest_transcript(_Path(scope)) if scope else None
            shim_argv = [sys.executable, "-m", "workagent", "watch-and-exec",
                         "--run-id", str(db_run_id),
                         "--harness", hname,
                         "--workdir", worktree,
                         "--session-file", session_file,
                         "--scope-dir", scope,
                         "--before", str(before) if before else "",
                         "--", "bash", "-lc", cmd]
            cmd = " ".join(_shlex.quote(a) for a in shim_argv)
        pid = _w._open_terminal_command(cmd, worktree)
        _claim_terminal_lock(worktree, ref_key, pid, harness_name=hname)
        return {"id": run_id}

    @app.post("/api/terminal/stop")
    async def terminal_stop(body: dict) -> dict:
        """SIGTERM→SIGKILL the terminal-origin agent running for a worktree
        ref (the `--terminal` run mode's spawned process). Headless and
        preview runs are not stoppable here — 404. Read the worktree's
        live lock via Dashboard status (`harness` column = `terminal <pid>`)."""
        from . import store as _store
        ref = str((body or {}).get("worktree_ref", ""))
        if not ref:
            raise ApiError("bad_arg", "worktree_ref is required", 400)
        if not _store.stop_terminal_run(ref):
            raise ApiError("not_found", f"no live terminal agent for {ref}", 404)
        return {"worktree_ref": ref, "stopped": True}

    @app.post("/api/worktrees/{ref_key}/terminal")
    async def launch_worktree_terminal(ref_key: str, body: dict) -> dict:
        """Spawn a bare harness in the OS terminal for a worktree (no prompt).

        Body: {"mode": "harness" | "prodtest"}. Records ONE preview run row
        with the pinned transcript path (session_type from mode), spawns the
        terminal on it, and claims the terminal lock — so the StatusTable
        overlay re-run path finds it like other harness modes.
        """
        from . import store as _store
        from . import store_sqlite as _sq
        from . import worktrees as _wts
        mode = str((body or {}).get("mode", "harness") or "harness")
        if mode not in ("harness", "prodtest"):
            raise ApiError("bad_arg", f"unknown terminal mode: {mode!r}", 400)
        links = _store.load_links()
        key = ref_key if ref_key in links else ""
        if not key:
            resolved = _wts.resolve_worktree(ref_key, links)
            if isinstance(resolved, list):
                raise ApiError("ambiguous", f"ambiguous worktree ref {ref_key!r}", 400)
            if isinstance(resolved, str):
                key = resolved
        if not key or key not in links or not isinstance(links[key], dict):
            raise ApiError("not_found", f"no linked worktree for {ref_key!r}", 404)
        entry = links[key] or {}
        worktree = str(entry.get("worktree") or "")
        if not worktree:
            raise ApiError("no_worktree", f"no worktree for {key!r}", 404)
        raw_harness = (body or {}).get("harness")
        from . import backend as _backend
        if raw_harness is not None and str(raw_harness):
            harness_name = str(raw_harness)
            try:
                resolved_h = _backend.get_harness(harness_name)
            except Exception as exc:
                raise ApiError("bad_arg", str(exc), 400)
        else:
            harness_name = _store.default_harness()
            try:
                resolved_h = _backend.get_harness(harness_name)
            except Exception:
                resolved_h = None
        if resolved_h is not None and not getattr(resolved_h, "supports_bare_terminal", True):
            raise ApiError("bad_arg", f"harness {harness_name!r} does not support bare terminal launch", 400)
        branch = str(entry.get("branch") or "")
        db = _sq.db_path()
        transcript_id = _sq.gen_session_id()
        if mode == "prodtest":
            command, stype = "prodtest run", "prodtest_run"
        else:
            command, stype = "harness", None
        try:
            session_path = str(_sq.session_file_path(transcript_id, harness_name,
                                                     branch=branch or None,
                                                     session_type=stype))
        except Exception:
            session_path = ""
        if (blocker := _live_terminal_blocker(worktree, key)) is not None:
            raise ApiError("conflict", _conflict_msg(worktree, blocker), 409)
        # Claim the slot BEFORE the spawn: two concurrent POSTs must not
        # both pass the blocker check above. Re-claimed with the real pid
        # after a successful spawn (record_harness_run overwrites own slot).
        _claim_terminal_lock(worktree, key, None, harness_name=harness_name)
        row_id: int | None = None
        try:
            if db.exists() and key in _store.load_links(include_inactive=True, include_deleted=True):
                row_id = _sq.insert_run(db, command, [key], None,
                                        worktree_ref=key, harness_name=harness_name,
                                        initiator_command=command, prompt="",
                                        file_path=session_path, session_type=stype,
                                        metadata={"origin": "terminal-worktree"},
                                        state="running")
        except Exception:
            row_id = None
        scope_dir = str(Path(session_path).parent) if session_path else worktree
        try:
            before = _sq.newest_transcript(Path(scope_dir)) if scope_dir else None
        except Exception:
            before = None
        model = str((body or {}).get("model") or "") or None
        effort = str((body or {}).get("effort") or "") or None
        try:
            pid = _open_terminal_watch(worktree, session_path, row_id, scope_dir,
                                       str(before) if before else "",
                                       harness_name=harness_name,
                                       model=model, effort=effort)
        except Exception as exc:
            from . import store as _store2
            try:
                _store2.clear_harness_run(key)
            except Exception:
                pass
            if row_id:
                # No terminal to spawn: the preview row must not survive as a
                # permanently running row pointing at a transcript that will
                # never be minted (frontend would offer Resume/Cancel on it).
                _sq.update_run(db, row_id, exit_code=1,
                               output=[f"terminal spawn failed: {exc}"])
                _sq.finish_run(db, row_id, "failed",
                               exit_code=1, failure_phase="pre_execution")
            raise
        _claim_terminal_lock(worktree, key, pid, overwrite=True, harness_name=harness_name)
        if row_id:
            _sq.update_run(db, row_id, output=[f"terminal pid: {pid}"])
        return {"id": row_id, "session_file": session_path, "worktree": worktree, "mode": mode}

    @app.get("/api/harnesses/{name}/options")
    def harness_options(name: str, refresh: int = 0) -> dict:
        """ACP-discovered model/effort options for a harness.

        404 unknown harness; 200 + supported:False for non-ACP harnesses;
        200 + warning when the probe fails. 10-min TTL.
        `?refresh=1` bypasses the cache and re-probes the harness.
        """
        body, cached, _warning = _cached_harness_options(name, refresh=bool(refresh))
        return {**body, "cached": cached}

    @app.post("/api/runs/{run_id}/input")
    async def run_input(run_id: str, body: dict) -> dict:
        """Append a user answer to a running run's `input.jsonl`.

        404 unknown run, 409 finished run (`not_running`), 409 no pending
        question (`no_pending_question`), 409 qid mismatch (`qid_mismatch`),
        422 empty text. The ACP run loop tails
        `WORKAGENT_RUN_DIR/input.jsonl` for the answer.
        """
        raw_body = body or {}
        text = str(raw_body.get("text") or raw_body.get("answer") or raw_body.get("choice") or "")
        if not text.strip():
            raise ApiError("bad_arg", "input text is required", 422)
        qid = str(raw_body.get("qid") or "").strip()
        run_dir = ""
        db_id = 0
        fallback_texts: list[str] = []
        run: Run | None = None
        try:
            run = registry.get(run_id)
        except ApiError:
            run = None
        if run is not None:
            with run.lock:
                if run.state != "running":
                    raise ApiError("not_running",
                                   f"run {run_id} is not running", 409)
                fallback_texts = [txt for _, txt in run.lines]
                run_dir = run.run_dir or ""
                db_id = int(run.db_run_id or 0)
            if not run_dir:
                from . import run_store as _rs
                run_dir = str(_rs.runs_root() / run.id)
        else:
            row = _persisted_row(run_id)
            if row is None:
                raise ApiError("not_found", f"no such run: {run_id}", 404)
            if row.get("state") != "running":
                raise ApiError("not_running",
                               f"run {run_id} is not running", 409)
            db_id = int(row["id"])
            parent_id = row.get("parent_run_id")
            if parent_id:
                parent_key = f"db-{parent_id}"
                parent_live = registry.runs.get(parent_key)
                if parent_live is not None and parent_live.run_dir:
                    run_dir = parent_live.run_dir
                else:
                    from . import run_store as _rs
                    run_dir = str(_rs.runs_root() / parent_key)
            else:
                from . import run_store as _rs
                run_dir = str(_rs.runs_root() / run_id)
        acp_texts: list[str] = []
        if db_id > 0:
            try:
                from . import store_sqlite as _sq
                db = _sq.db_path()
                if db.exists():
                    acp_texts = _sq.list_acp_event_texts(db, db_id)
            except Exception:
                acp_texts = []
        pending = _pending_question_from_texts(acp_texts or fallback_texts)
        if pending is None:
            raise ApiError("no_pending_question",
                           f"run {run_id} has no pending question", 409)
        pqid = str(pending.get("qid") or "")
        if pqid and qid != pqid:
            raise ApiError("qid_mismatch",
                           f"qid {qid!r} does not match pending question {pqid!r}", 409)
        try:
            Path(run_dir).mkdir(parents=True, exist_ok=True)
            payload = {"text": text, "answer": text}
            if qid or pqid:
                payload["qid"] = qid or pqid
            with open(Path(run_dir) / "input.jsonl", "a",
                      encoding="utf-8") as fh:
                fh.write(json.dumps(payload) + "\n")
        except OSError as exc:
            raise ApiError("io_error",
                           f"cannot write input for run {run_id}: {exc}",
                           500)
        return {"id": run_id, "ok": True}

    @app.post("/api/runs/{run_id}/follow-up", status_code=202)
    async def run_follow_up(run_id: str, body: dict) -> dict:
        """Spawn a linked continuation run (`continued_from_run_id`) on the same worktree/session.

        Unlike `POST /api/runs/{id}/input`, this does not require a pending question or
        active run; it launches `workagent adhoc --follow-up --continue-run <id>` on the
        worktree so multi-turn follow-up prompts work after any turn finishes.
        """
        raw_body = body or {}
        prompt = str(raw_body.get("prompt") or raw_body.get("text") or "").strip()
        if not prompt:
            raise ApiError("bad_arg", "prompt is required", 422)
        db_run_id: int | None = None
        worktree_ref = ""
        message_id = ""
        message_workdir = ""
        default_harness = ""
        try:
            live = registry.get(run_id)
            db_run_id = live.db_run_id
            worktree_ref = _target_ref_key(live) or _ref_key_for_worktree(live.worktree)
            live_s = _summary(live)
            message_id = str(live_s.get("message_id") or "")
            message_workdir = str(live_s.get("worktree") or "")
            default_harness = live.harness_name or _harness_arg(list(live.args or []))
        except ApiError:
            row = _persisted_row(run_id)
            if row is None:
                raise
            db_run_id = row.get("id")
            worktree_ref = str(row.get("worktree_ref") or "")
            ps = _persisted_summary(row)
            message_id = str(ps.get("message_id") or "")
            message_workdir = str(ps.get("workdir") or ps.get("worktree") or "")
            if not worktree_ref:
                wt = ps.get("worktree") or ""
                if wt:
                    worktree_ref = _ref_key_for_worktree(wt)
            if not worktree_ref:
                raw_args = row.get("args", [])
                if isinstance(raw_args, str):
                    try:
                        raw_args = json.loads(raw_args)
                    except Exception:
                        raw_args = []
                if isinstance(raw_args, list):
                    worktree_ref = _db_row_target(str(row.get("command") or ""), raw_args)
            default_harness = str(row.get("harness_name") or "")
        if not worktree_ref and not message_id:
            raise ApiError("no_worktree", f"no worktree associated with run {run_id!r}", 404)

        from . import store as _store
        harness = str(raw_body.get("harness") or default_harness or "").strip()
        raw_mode = str(raw_body.get("run_mode") or "").strip().lower()
        run_mode = raw_mode or "headless"
        if run_mode not in ("preview", "headless", "terminal"):
            raise ApiError("bad_arg", f"bad run_mode {run_mode!r}: use preview, headless, or terminal", 400)
        model = str(raw_body.get("model") or "").strip()
        effort = str(raw_body.get("effort") or "").strip()

        if message_id and not worktree_ref:
            cmd_name = "message"
            args = ["custom-prompt", message_id, "--prompt", prompt, "--run-mode", run_mode, "--yes"]
            from .store_messages import repo_name_for_workdir
            msg_row = _store.get_message(message_id)
            pinned_repo = repo_name_for_workdir(
                message_workdir,
                (msg_row or {}).get("repos") if isinstance(msg_row, dict) else None,
            )
            if pinned_repo:
                args += ["--repo", pinned_repo]
        else:
            cmd_name = "adhoc"
            args = [worktree_ref, "--prompt", prompt, "--follow-up", "--run-mode", run_mode, "--yes"]
        if db_run_id is not None:
            args += ["--continue-run", str(db_run_id)]
        if harness:
            args += ["--harness", harness]
        if model:
            args += ["--model", model]
        if effort:
            args += ["--effort", effort]

        _validate_args(cmd_name, args)
        target = _target_for(cmd_name, args)
        new_run = registry.create(cmd_name, args, target)
        new_run.worktree = _worktree_for_target(target) or ""
        new_run.argv = _build_argv(cmd_name, args)
        _spawn(new_run, registry)
        return {
            "run_id": new_run.id,
            "continued_from_run_id": db_run_id,
            "worktree_ref": worktree_ref,
            **({"message_id": message_id} if message_id else {}),
        }

