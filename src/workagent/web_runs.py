"""Run registry + spawn/cancel/mirror (from webapp.py).

Import cost mirrors the parent: only stdlib + dataclasses here. FastAPI
imports stay in webapp (create_app).
"""
from __future__ import annotations

import itertools
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .web_args import VAL_FLAGS, ApiError, _first_positional

ANSI_RE = None  # set lazily in _strip_ansi (keeps import cost tiny)
MAX_LINES = 10_000
MAX_RUNS = 100
CANCEL_GRACE = 10.0


def _strip_ansi(text: str) -> str:
    import re

    global ANSI_RE
    if ANSI_RE is None:
        ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
    return ANSI_RE.sub("", text)


def _transcript_ready(session_file: str) -> bool:
    """True when the path is a non-empty transcript resumable via --resume.

    omp v18+ rejects --resume on missing AND empty files, so both count as
    missing (the resume endpoint 404s on them; the copy button is gated on
    this flag — a preview row's path is only a ``--session-dir`` hint).
    """
    if not session_file:
        return False
    try:
        p = Path(session_file)
        return p.is_file() and p.stat().st_size > 0
    except OSError:
        return False


_WORKTREE_PREFIXES = ("start:", "review:", "sync:", "cleanup:", "open:", "adhoc:", "fix-ci:")


def _positionals(args: list[str], val_flags: tuple[str, ...] = ()) -> list[str]:
    """All positional tokens in `args`, skipping flags and their values."""
    out: list[str] = []
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a in val_flags:
            skip = True
            continue
        if a.startswith("-"):
            continue
        out.append(a)
    return out


def _db_row_target(command: str, args: list[str]) -> str:
    """Link ref owning a web run's DB row ("" when no worktree known yet).

    Worktree-attached commands link the row; everything else persists with
    a NULL ref so the run is still queryable (runs page shows the command).
    """
    cmd = str(command or "")
    argv = list(args or [])
    if cmd.startswith("flow step "):
        kind = cmd[len("flow step "):]
        if len(argv) >= 2 and argv[0] == kind:
            argv = argv[1:]
        if kind == "fix_comments":
            cmd = "review"
        elif kind == "prodtest_plan":
            cmd = "prodtest"
            argv = ["plan", *argv]
        elif kind == "prodtest":
            cmd = "prodtest"
            if not argv or argv[0] not in ("plan", "run"):
                argv = ["run", *argv]
        elif kind == "fix_ci":
            cmd = "fix-ci"
        else:
            cmd = kind
    cand = ""
    if cmd == "action":
        pos = _positionals(argv, VAL_FLAGS.get("action run", ()))
        if len(pos) >= 3 and pos[0] == "run":
            cand = pos[2]
    elif cmd == "prodtest":
        if argv and argv[0] in ("plan", "run"):
            sub = argv[0]
            pos = _positionals(argv[1:], VAL_FLAGS.get(f"prodtest {sub}", ()))
            if pos:
                cand = pos[0]
    elif cmd in ("start", "review", "sync", "cleanup", "open", "adhoc", "fix-ci"):
        cand = _first_positional(argv, VAL_FLAGS.get(cmd, ()))
    if not cand or cand == "all":
        return ""
    try:
        from . import store as _store
        links = _store.load_links(include_inactive=True, include_deleted=True)
        if cand in links:
            return cand
        for key, entry in links.items():
            if not isinstance(entry, dict):
                continue
            if entry.get("branch") == cand or entry.get("worktree") == cand:
                return key
    except Exception:
        return ""
    return ""

def _message_id_for_run(command: str, args: list[str], target: str = "",
                        metadata: dict | None = None) -> str:
    """Canonical message_id attributed to a run, or "" if not message-scoped."""
    if isinstance(metadata, dict):
        mid = str(metadata.get("message_id") or "").strip()
        if mid:
            return mid
    from .store_messages import extract_message_id
    raw_ref = ""
    if command == "message" and args:
        sub = args[0]
        if sub in ("custom-prompt", "verify-jira", "draft-reply", "resume", "adhoc", "validate"):
            sub_key = {"adhoc": "custom-prompt", "validate": "verify-jira"}.get(sub, sub)
            raw_ref = _first_positional(args[1:], VAL_FLAGS.get(f"message {sub_key}", ()))
        elif sub in ("action", "flow") and len(args) >= 4 and args[1] == "run":
            pos = _positionals(args[2:], VAL_FLAGS.get(f"message {sub} run", ()))
            if len(pos) >= 2:
                raw_ref = pos[1]
    if not raw_ref and target.startswith("message:"):
        tail = target[len("message:"):]
        if tail.startswith(("action:", "flow:")):
            tail = tail.split(":", 1)[1]
        raw_ref = tail
    if not raw_ref and args and len(args) == 1 and str(args[0]).startswith("msg:"):
        raw_ref = str(args[0])[4:]
    if not raw_ref:
        return ""
    mid = extract_message_id(raw_ref)
    try:
        from . import store as _store
        row = _store.get_message(mid)
        if row and row.get("message_id"):
            return str(row["message_id"])
    except Exception:
        pass
    return mid


def _message_workdir_fallback(message_id: str) -> str:
    """Best-effort repo path fallback for a repo-scoped message run."""
    if not message_id:
        return ""
    try:
        from . import store as _store
        msg = _store.get_message(message_id)
        if not msg:
            return ""
        repos = msg.get("repos") or []
        if repos:
            reg = _store.load_repos()
            hit = reg.get(repos[0]) or {}
            path = str(hit.get("path") or "")
            if path:
                return path
    except Exception:
        pass
    return ""


def _precreate_run_row(run: Run, registry: Registry | None = None) -> None:
    """Persist a web run at spawn as one state='running' row, adopted on finish.

    The row id is stashed on the Run (`db_run_id`) and promotes `run.id` to the
    canonical `db-<id>` identifier (updating registry maps atomically) so URLs
    stay invariant before, during, and after `serve` restarts. Never raises.

    In the 2-level Flow/Run model (#413), `command == "flow"` does not create a
    synthetic parent wrapper row in `runs`; the `flows` row and its step `runs`
    rows own the DB state while the live registry tracks the process for cancel/SSE.
    """
    if run.command == "flow":
        return
    try:
        from . import store as _store
        from . import store_sqlite as _sq
        db = _sq.db_path()
        if not db.exists():
            return
        try:
            ref = _db_row_target(run.command, list(run.args or []))
            if ref and ref not in _store.load_links(include_inactive=True,
                                                   include_deleted=True):
                ref = ""
        except Exception:
            ref = ""
        args = list(run.args or [])
        # Bare command first so review --fix-comments types as fix_comments
        # (a 'review' row would masquerade as the fix-continue target);
        # two-word subcommands (prodtest run/plan) need the joined argv.
        stype = (_sq.derive_session_type(run.command, "--fix-comments" in args)
                 or _sq.derive_session_type(f"{run.command} {' '.join(args)}".strip()))
        meta = {"origin": "web-run", "web_run_id": run.id,
                "target": run.target or ""}
        if run.command == "message":
            msg_id = _message_id_for_run(run.command, args, run.target or "")
            if msg_id:
                meta["message_id"] = msg_id
                wd = _message_workdir_fallback(msg_id)
                if wd:
                    meta["workdir"] = wd
        try:
            hname = run.harness_name or _harness_arg(args) or _store.default_harness()
            rid = _sq.insert_run(db, run.command, args, None,
                                 worktree_ref=ref or None,
                                 harness_name=hname, initiator_command=run.command,
                                 prompt="", file_path=run.session_file or "",
                                 session_type=stype, metadata=meta,
                                 state="running",
                                 output=[f"$ workagent {shlex.join([run.command, *args])}".strip()],
                                 validation={"web_run_id": run.id,
                                             "target": run.target or ""},
                                 model_id=run.model_id or _flag_arg(args, "--model"),
                                 effort=run.effort or _flag_arg(args, "--effort"))
        except Exception:
            return
        canonical_id = f"db-{rid}"
        try:
            _sq.set_run_metadata(db, rid, {"web_run_id": canonical_id})
            _sq.set_run_validation(db, rid, {"web_run_id": canonical_id,
                                             "target": run.target or ""})
        except Exception:
            pass
        old_id = run.id
        if registry is not None:
            with registry.lock:
                with run.lock:
                    run.id = canonical_id
                    run.db_run_id = rid
                    run.db_worktree_ref = ref or ""
                    run.session_type = stype
                registry.runs.pop(old_id, None)
                registry.runs[canonical_id] = run
                if registry.targets.get(run.target) == old_id:
                    registry.targets[run.target] = canonical_id
        else:
            with run.lock:
                run.id = canonical_id
                run.db_run_id = rid
                run.db_worktree_ref = ref or ""
                run.session_type = stype
    except Exception as e:
        print(f"[web] run precreate failed: {e}", file=sys.stderr, flush=True)

def _review_run_row(db, session_file: str) -> dict | None:
    """The review row owning *session_file* (fix-continue metadata target).

    The fix-continue child inserts its own row for the same transcript, so
    the stored path resolves to that newest row first; its chain head (or
    the row itself) is the review run the fix stamped.
    """
    from . import store_sqlite as _sq
    row = _sq.run_by_file_path(db, session_file, include_deleted_worktrees=True)
    if row is None:
        row = _sq.run_by_file_stem(db, Path(session_file).stem,
                                   include_deleted_worktrees=True)
    if row is None:
        return None
    try:
        root = _sq.transcript_root_run(
            db, str(row.get("file_path") or session_file),
            include_deleted_worktrees=True)
    except Exception:
        root = None
    for cand in (root, row):
        if cand is not None and cand.get("session_type") == "review":
            return cand
    return None


def _stamp_fixed_review(db, run: Run) -> None:
    """Stamp the review run a successful fix-continue execution updated.

    Targets the review row (the transcript's chain head), never the fix
    run's own row. Best effort: a missing review row or DB error is a
    silent skip.
    """
    argv = run.argv or []
    if not (run.command == "review" and run.exit_code == 0
            and "--fix-comments" in argv and "--use-review-session" in argv):
        return
    if not run.session_file:
        return
    try:
        from . import store_sqlite as _sq
        review = _review_run_row(db, run.session_file)
        if review is None:
            return
        from datetime import datetime, timezone
        _sq.set_run_metadata(db, int(review["id"]), {
            "review_comments_fixed_at": datetime.now(timezone.utc).isoformat(),
            "fixed_by_run_id": run.id})
    except Exception as exc:
        print(f"workagent: _close_stuck_rows failed: {exc}", file=sys.stderr)


def active_web_run_ids(registry: Registry) -> set[str]:
    """Return IDs of currently running in-memory web runs."""
    with registry.lock:
        return {
            rid
            for rid, run in registry.runs.items()
            if getattr(run, "state", "") == "running"
        }


def _reconcile_failed_flow_run(db: Path, parent_rid: int, exit_code: int | None) -> None:
    """Best-effort: when a web-launched flow run exits non-zero (e.g. SIGKILL/SIGTERM),
    mark any still-running child step runs and linked running flows as failed."""
    try:
        from . import store_sqlite as _sq
        _sq.reconcile_failed_flow_run(db, parent_rid, exit_code)
    except Exception as exc:
        print(f"[workagent-web] flow reconciliation error: {exc}", file=sys.stderr)


def _mirror_run(run: Run, *, db_path: Path | None = None) -> None:
    """Best-effort mirror of a web run into the runs table.

    A run precreated at spawn (`_precreate_run_row`) is adopted: its row is
    finalized with the live log, exit code and terminal state, so the web
    invocation persists exactly one row. A headless child launch owns the
    row it recorded itself — matched by the transcript it names (`file_path`
    first, then filename stem for a row never updated to the minted path),
    never by a separate id — so the mirror only closes a row the child left
    'running' and stamps fix-continue metadata on the review run. It never
    adds a row for a transcript that already has one. Anything missing (no
    db, no row) is a silent skip — the live registry remains the source of
    truth.
    """
    precreated = bool(getattr(run, "db_run_id", 0))
    if precreated:
        try:
            from . import store_sqlite as _sq
            db = db_path if db_path is not None else _sq.db_path()
            rid = int(getattr(run, "db_run_id"))
            with run.lock:
                output = [text for _, text in run.lines]
                truncated = run.truncated
            if output and not _sq.list_run_events(db, rid, limit=1):
                _sq.update_run(db, rid, exit_code=run.exit_code, output=output,
                               truncated=truncated)
            if run.state == "unknown":
                _sq.finish_run(
                    db, rid, "unknown",
                    exit_code=None,
                    duration_ms=run.duration_ms,
                    model_id=run.model_id or _flag_arg(run.args, "--model") or None,
                    effort=run.effort or _flag_arg(run.args, "--effort") or None,
                    input_tokens=run.input_tokens,
                    output_tokens=run.output_tokens,
                    cached_tokens=run.cached_tokens,
                    cost_usd=run.cost_usd,
                )
            else:
                _sq.finish_run(
                    db, rid, "finished" if run.exit_code in (0, 2) else "failed",
                    exit_code=run.exit_code,
                    duration_ms=run.duration_ms,
                    model_id=run.model_id or _flag_arg(run.args, "--model") or None,
                    effort=run.effort or _flag_arg(run.args, "--effort") or None,
                    input_tokens=run.input_tokens,
                    output_tokens=run.output_tokens,
                    cached_tokens=run.cached_tokens,
                    cost_usd=run.cost_usd,
                )
            _stamp_fixed_review(db, run)
            if run.state != "unknown" and run.exit_code not in (0, 2):
                _reconcile_failed_flow_run(db, rid, run.exit_code)
        except Exception as e:
            print(f"[web] run mirror failed: {e}", file=sys.stderr, flush=True)
        return
    if not run.session_file:
        return
    argv = run.argv or []
    if "--launch" not in argv:
        return
    try:
        from . import store_sqlite as _sq
        db = db_path if db_path is not None else _sq.db_path()
        if not db.exists():
            return
        row = _sq.run_by_file_path(db, run.session_file,
                                   include_deleted_worktrees=True)
        if row is None:
            row = _sq.run_by_file_stem(db, Path(run.session_file).stem,
                                       include_deleted_worktrees=True)
        if row is None:
            return
        rid = int(row.get("id") or 0)
        db_file = str(row.get("file_path") or "")
        if db_file and db_file != run.session_file:
            # The child rescoped the path (branch-less → branch-scoped, or
            # pinned → minted): point the live row at the real transcript.
            with run.lock:
                run.session_file = db_file
        if (_sq.get_run(db, rid, include_deleted_worktrees=True)
                or {}).get("state") == "running":
            # The child died before closing its own row: finalize it here.
            with run.lock:
                output = [text for _, text in run.lines]
                truncated = run.truncated
            _sq.update_run(db, rid, exit_code=run.exit_code, output=output,
                           truncated=truncated)
            _sq.finish_run(db, rid, "finished" if run.exit_code == 0 else "failed")
        _stamp_fixed_review(db, run)
    except Exception as e:
        print(f"[web] run mirror failed: {e}", file=sys.stderr, flush=True)


def _worktree_for_target(target: str) -> str:
    """Best-effort worktree path for a run target (review:/sync:/start: keys
    strip to the recorded worktree ref)."""
    from . import store as _store
    try:
        links = _store.load_links()
    except Exception:
        return ""
    if target in links and isinstance(links[target], dict):
        wt = links[target].get("worktree", "")
        if wt:
            return wt
    for prefix in _WORKTREE_PREFIXES:
        if target.startswith(prefix):
            ref = target[len(prefix):]
            if ref in links and isinstance(links[ref], dict):
                wt = links[ref].get("worktree", "")
                if wt:
                    return wt
            for key, entry in links.items():
                if not isinstance(entry, dict):
                    continue
                if key == ref or entry.get("branch") == ref \
                        or entry.get("worktree") == ref:
                    wt = entry.get("worktree", "")
                    if wt:
                        return wt
    return ""


def _flag_arg(args: list[str], flag: str) -> str:
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(f"{flag}="):
            return a.split("=", 1)[1]
    return ""


def _harness_arg(args: list[str]) -> str:
    return _flag_arg(args, "--harness")


@dataclass
class Run:
    id: str
    command: str
    args: list[str]
    target: str
    argv: list[str] = field(default_factory=list)
    state: str = "running"
    exit_code: int | None = None
    truncated: bool = False
    lines: list[tuple[int, str]] = field(default_factory=list)
    _seq: itertools.count = field(default_factory=itertools.count)
    proc: subprocess.Popen | None = None
    created: float = field(default_factory=time.time)
    lock: threading.RLock = field(default_factory=threading.RLock)
    session_file: str = ""
    session_type: str | None = None
    worktree: str = ""
    run_dir: str = ""
    db_run_id: int = 0
    db_worktree_ref: str = ""
    harness_name: str = ""
    resume_command: str = ""
    parent_run_id: int | None = None
    step_index: int | None = None
    finished: float | None = None
    duration_ms: int | None = None
    model_id: str = ""
    effort: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    cost_usd: float | None = None
    _tailer: threading.Thread | None = None

    def append(self, text: str) -> None:
        with self.lock:
            for ln in _strip_ansi(text).splitlines():
                n = next(self._seq)
                if len(self.lines) >= MAX_LINES:
                    self.lines.pop(0)
                    self.truncated = True
                self.lines.append((n, ln))

    @property
    def last_seq(self) -> int:
        with self.lock:
            return self.lines[-1][0] if self.lines else 0

class Registry:
    def __init__(self) -> None:
        self.runs: dict[str, Run] = {}
        self.targets: dict[str, str] = {}
        self.lock = threading.Lock()
        self.serve_url: str = ""
        self.pty_internal_token: str = ""

    def create(self, command: str, args: list[str], target: str) -> Run:
        with self.lock:
            finished = [r for r in self.runs.values() if r.state != "running"]
            while len(self.runs) >= MAX_RUNS and finished:
                old = min(finished, key=lambda r: r.created)
                del self.runs[old.id]
                finished.remove(old)
            if target in self.targets:
                raise ApiError(
                    "conflict",
                    f"a run for target {target!r} is already in progress "
                    f"({self.targets[target]})", 409)
            hname = _harness_arg(args)
            run = Run(id=uuid.uuid4().hex[:12], command=command, args=args,
                      target=target, harness_name=hname,
                      model_id=_flag_arg(args, "--model"),
                      effort=_flag_arg(args, "--effort"))
            self.runs[run.id] = run
            self.targets[target] = run.id
            return run

    def get(self, run_id: str) -> Run:
        run = self.runs.get(run_id)
        if run is None:
            raise ApiError("not_found", f"no such run: {run_id}", 404)
        return run

    def release_target(self, run: Run) -> None:
        with self.lock:
            if self.targets.get(run.target) == run.id:
                del self.targets[run.target]

    def running(self) -> list[Run]:
        with self.lock:
            return [r for r in self.runs.values() if r.state == "running"]


def _pending_question_from_texts(texts: list[str]) -> dict | None:
    """Newest unanswered ACP question event in log lines (None when none).

    ACP agents stream `ACP: {"t": "question", ...}` lines; an `answer`
    event (or a further `session/prompt` round-trip turn) resolves the
    pending question. Newest question wins. A non-waiting `turn_end`
    from the same unanswered turn (e.g. agy co-emits question +
    end_turn) does not clear it — only the explicit `waiting: true`
    marker emitted when the run blocks on input closes the wait.
    """
    import json as _json
    pending: dict | None = None
    answered_qids: set[str] = set()
    parked = False
    for ln in reversed(texts):
        text = ln[4:] if ln.startswith("ACP:") else ln
        try:
            ev = _json.loads(text)
        except (ValueError, TypeError):
            continue
        if not isinstance(ev, dict):
            continue
        t = ev.get("t")
        if t == "answer":
            qid = str(ev.get("qid") or ev.get("id") or "")
            if qid:
                answered_qids.add(qid)
            parked = False
            pending = None
        elif t == "turn_end":
            if ev.get("waiting", False):
                parked = True
            elif not parked:
                pending = None
        elif t == "question":
            qid = str(ev.get("qid") or ev.get("id") or "")
            if qid and qid in answered_qids:
                answered_qids.discard(qid)
                parked = False
                continue
            if pending is None:
                raw_opts = ev.get("options") or []
                opts = [str(o.get("label", "") if isinstance(o, dict)
                            else o) for o in raw_opts]
                pending = {"t": "question",
                           "qid": qid,
                           "text": str(ev.get("text") or ""),
                           "options": opts,
                           "multi": bool(ev.get("multi", False))}
    return pending


def _refresh_live_worktree_ref(run: Run) -> str:
    """Backfill run.db_worktree_ref and run.worktree from SQLite when still empty."""
    with run.lock:
        ref = str(run.db_worktree_ref or "").strip()
        db_run_id = run.db_run_id
        has_worktree = bool(run.worktree)
        is_running = run.state == "running"
        final_checked = bool(getattr(run, "_worktree_ref_final_checked", False))
    if not ref and db_run_id and (is_running or not final_checked):
        try:
            from . import store_sqlite as _sq
            db = _sq.db_path()
            if db.exists():
                row = _sq.get_run(db, db_run_id, include_deleted_worktrees=True)
                ref = str((row or {}).get("worktree_ref") or "").strip()
                with run.lock:
                    if ref:
                        run.db_worktree_ref = ref
                    elif run.state != "running":
                        run._worktree_ref_final_checked = True  # type: ignore[attr-defined]
        except Exception:
            pass
    if ref and not has_worktree:
        try:
            from . import store as _store
            entry = _store.load_links().get(ref)
            if isinstance(entry, dict) and entry.get("worktree"):
                with run.lock:
                    if not run.worktree:
                        run.worktree = str(entry["worktree"])
        except Exception:
            pass
    return ref


def _summary(
    run: Run,
    lines: list[tuple[int, str]] | None = None,
    *,
    retried_by: dict[int, int] | None = None,
) -> dict:
    from . import store as _store
    _refresh_live_worktree_ref(run)
    worktree = run.worktree
    if not worktree and run.state != "running" and run.command in ("start", "review"):
        # Replays after the child recorded its link: the global `start` key
        # can't know the worktree at spawn time.
        worktree = _worktree_for_target(f"{run.command}:{_first_positional(run.args, VAL_FLAGS[run.command])}") or ""
    hname = run.harness_name or _harness_arg(run.args) or _store.default_harness()
    t_ready = _transcript_ready(run.session_file)
    resume_cmd = ""
    if t_ready and worktree and run.session_file:
        try:
            resume_cmd = _resume_shell_command(worktree, run.session_file, harness_name=hname)
        except Exception:
            resume_cmd = ""
    out: dict[str, Any] = {"id": run.id, "command": run.command,
                           "args": run.args, "state": run.state,
                           "exit_code": run.exit_code,
                           "truncated": run.truncated,
                           "created": run.created, "target": run.target,
                           "session_file": run.session_file,
                           "transcript_ready": t_ready,
                           "session_type": run.session_type,
                           "worktree": worktree,
                           "worktree_ref": (run.db_worktree_ref or None),
                           "message_id": (_message_id_for_run(run.command, list(run.args or []), run.target or "") or None),
                           "harness_name": hname,
                           "resume_command": resume_cmd,
                           "last_seq": run.last_seq,
                           "parent_run_id": (f"db-{run.parent_run_id}"
                                             if run.parent_run_id is not None else None),
                           "step_index": run.step_index,
                           "retry_of_run_id": None,
                           "attempt_number": 1,
                           "failure_phase": "",
                           "retried_by_run_id": (
                               f"db-{retried_by[int(run.db_run_id)]}"
                               if (retried_by and run.db_run_id is not None and int(run.db_run_id) in retried_by)
                               else None
                           ),
                           "finished": run.finished,
                           "duration_ms": run.duration_ms,
                           "model_id": run.model_id or _flag_arg(run.args, "--model"),
                           "effort": run.effort or _flag_arg(run.args, "--effort"),
                           "input_tokens": run.input_tokens,
                           "output_tokens": run.output_tokens,
                           "cached_tokens": run.cached_tokens,
                           "cost_usd": run.cost_usd}
    if lines is not None:
        out["lines"] = [{"seq": s, "text": t} for s, t in lines]
        src = [txt for _, txt in lines]
    else:
        with run.lock:
            src = [txt for _, txt in run.lines]
    out["pending_question"] = _pending_question_from_texts(src) if run.state == "running" else None
    return out

def _maybe_append_gmd_action_lines(
    lines: list[dict],
    harness_name: object,
    session_file: str,
) -> list[dict]:
    """Backfill normalized ``kind='action'`` lines from a ``gmd`` session transcript when absent."""
    from .gmd_harness import GmdHarness
    if str(harness_name or "").strip().lower() != GmdHarness.name or not session_file:
        return lines
    if any(ln.get("kind") == "action" for ln in lines):
        return lines
    resolved_sf = session_file
    if not Path(resolved_sf).is_file():
        try:
            from . import store_sqlite as _sq
            resolved_sf = str(_sq.resolve_transcript_path(session_file))
        except Exception:
            resolved_sf = session_file
    try:
        from .action_stream import extract_gmd_action_events
        extracted = extract_gmd_action_events(resolved_sf)
    except Exception:
        return lines
    if not extracted:
        return lines
    import json as _json
    base_seq = max((int(ln.get("seq") or 0) for ln in lines), default=0) + 1
    out = list(lines)
    for idx, ev in enumerate(extracted):
        out.append({
            "seq": base_seq + idx,
            "text": _json.dumps(ev, ensure_ascii=False, separators=(",", ":")),
            "kind": "action",
            "stream": "action",
            "step_run_id": None,
        })
    return out


def _persisted_lines(row: dict) -> list[dict]:
    """Log lines for a runs-table row: read run_events first, fall back to runs.output."""
    rid = row.get("id")
    session_file = str(row.get("file_path") or "").strip()
    harness_name = row.get("harness_name")
    if rid is not None:
        try:
            from . import store_sqlite as _sq
            db = _sq.db_path()
            if db.exists():
                evs = _sq.list_run_events(db, int(rid), limit=MAX_LINES)
                if evs:
                    lines = [{
                        "seq": int(ev["id"]),
                        "text": str(ev["payload"]),
                        "kind": str(ev["kind"]),
                        "stream": str(ev["stream"]),
                        "step_run_id": ev["step_run_id"],
                    } for ev in evs]
                    return _maybe_append_gmd_action_lines(lines, harness_name, session_file)
        except Exception:
            pass
    text = str(row.get("output") or "")
    lines = [{"seq": i, "text": ln} for i, ln in enumerate(text.split("\n"))] if text else []
    return _maybe_append_gmd_action_lines(lines, harness_name, session_file)



def _is_persisted_row_live(
    row: dict,
    live_running_db_ids: set[int] | None = None,
) -> bool:
    """True when a persisted DB row with state='running' and exit_code=None is confirmed live.

    A row is live when its ``metadata.pid`` refers to a live process (matching
    ``pid_ticks`` when recorded), or — when no PID is recorded — when its
    ``parent_run_id`` belongs to a running web run in the registry. Unconfirmed
    rows fall back to ``unknown``.
    """
    if str(row.get("state") or "") != "running" or row.get("exit_code") is not None:
        return False
    import json
    meta = row.get("metadata")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            meta = None
    if isinstance(meta, dict):
        raw_pid = meta.get("pid")
        if raw_pid is not None:
            try:
                pid = int(raw_pid)
            except (TypeError, ValueError):
                pid = 0
            if pid <= 0:
                return False
            from . import store as _store
            if not _store._pid_alive(pid):
                return False
            ticks = meta.get("pid_ticks")
            if ticks is None:
                return True
            try:
                expected_ticks = int(ticks)
            except (TypeError, ValueError):
                return True
            return _store._proc_start_ticks(pid) in (None, expected_ticks)
    parent_id = row.get("parent_run_id")
    if parent_id is not None and live_running_db_ids:
        try:
            if int(parent_id) in live_running_db_ids:
                return True
        except (TypeError, ValueError):
            pass
    return False


def _persisted_summary(
    row: dict,
    *,
    max_event_ids: dict[int, int] | None = None,
    live_running_db_ids: set[int] | None = None,
    retried_by: dict[int, int] | None = None,
    orch_context: dict[int, dict[str, Any]] | None = None,
) -> dict:
    """Map a runs-table row to the live Run summary shape (log included)."""
    import json
    from datetime import datetime
    args = row.get("args", [])
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            args = []
    exit_code = row.get("exit_code")
    # Same derivation as the live summary (`_finish_state`): exit 2 is
    # "needs input" (a flow step paused on a question), never "failed".
    state = "running" if exit_code is None else _finish_state(exit_code)
    # The stored state wins only where the exit code is silent: a row whose
    # exit code never landed but finished (or failed) stays terminal. A real
    # exit code always wins — exit 2 is needs_input even though _mirror_run
    # finished the run as 'failed', matching the live summary.
    stored = str(row.get("state") or "")
    if exit_code is None:
        if stored == "failed":
            state = "failed"
        elif stored in ("finished", "preview"):
            state = "succeeded"
        elif stored == "paused":
            state = "paused"
        elif _is_persisted_row_live(row, live_running_db_ids):
            state = "running"
        else:
            # Stale DB row with no live registry entry, live parent, or live PID:
            # report uncertainty rather than falsely showing "running".
            state = "unknown"
    created = 0.0
    try:
        created = datetime.fromisoformat(str(row.get("created_at", ""))).timestamp()
    except Exception:
        created = 0.0
    session_file = str(row.get("file_path") or "")
    if session_file:
        # Legacy rows may name the pre-rename sessions/ tree; resolve it so
        # the surfaced path is the one a resume command can actually use.
        try:
            from . import store_sqlite as _sq
            session_file = str(_sq.resolve_transcript_path(session_file))
        except Exception:
            session_file = str(row.get("file_path") or "")
    worktree = ""
    try:
        from . import store as _store
        links = _store.load_links()
        ref = str(row.get("worktree_ref") or "")
        if ref in links and isinstance(links[ref], dict):
            worktree = str(links[ref].get("worktree") or "")
        if not worktree:
            cmd = str(row.get("command") or "")
            if isinstance(args, list):
                resolved_ref = _db_row_target(cmd, list(args))
                if resolved_ref and resolved_ref in links and isinstance(links[resolved_ref], dict):
                    worktree = str(links[resolved_ref].get("worktree") or "")
    except Exception:
        worktree = ""
    meta_dict = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    if not worktree:
        worktree = str(meta_dict.get("workdir") or "")
    cmd = str(row.get("command") or "")
    argv = list(args) if isinstance(args, list) else []
    msg_id = _message_id_for_run(cmd, argv, str(meta_dict.get("target") or ""), meta_dict)
    if not worktree and msg_id:
        worktree = _message_workdir_fallback(msg_id)
    # Step rows store `flow step <kind>` as the command: not a real
    # subcommand (issue #91 showed `workagent flow step review …`
    # in the header). Map back to the step's real command + ref so the
    # header shows (and re-runs) a valid argv and the target resolves.
    # New rows store args=[kind, ref]; legacy rows stored args=[ref].
    if cmd.startswith("flow step "):
        from .store_flows import STEP_KINDS as _STEP_KINDS
        kind = cmd[len("flow step "):]
        if len(argv) >= 2 and argv[0] in _STEP_KINDS:
            kind, ref = argv[0], argv[1]
        else:
            ref = argv[0] if argv else ""
        mapped = {"start": "start", "review": "review",
                    "fix_comments": "review", "sync": "sync",
                    "cleanup": "cleanup", "action": "action",
                    "prodtest_plan": "prodtest", "fix_ci": "fix-ci",
                    "release": "release"}.get(kind)
        if mapped is not None:
            if kind == "prodtest_plan":
                cmd, argv = "prodtest", (["plan", ref] if ref else ["plan"])
            else:
                cmd, argv = mapped, [ref] if ref else []
    target = ""
    try:
        from .web_args import _target_for
        target = _target_for(cmd, argv)
    except Exception:
        target = ""
    from . import store as _store
    hname = str(row.get("harness_name") or "") or _harness_arg(argv) or _store.default_harness()
    t_ready = _transcript_ready(session_file)
    resume_cmd = ""
    if t_ready and worktree and session_file:
        try:
            meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else None
            resume_cmd = _resume_shell_command(worktree, session_file, harness_name=hname, metadata=meta)
        except Exception:
            resume_cmd = ""
    raw_output = str(row.get("output") or "")
    last_seq = len(raw_output.split("\n")) if raw_output else 0
    rid_val = row.get("id")
    if rid_val is not None:
        if max_event_ids is not None:
            if int(rid_val) in max_event_ids:
                last_seq = max_event_ids[int(rid_val)]
        else:
            try:
                from . import store_sqlite as _sq
                db = _sq.db_path()
                if db.exists():
                    with _sq.connect(db) as _conn:
                        ev_row = _conn.execute(
                            "SELECT MAX(id) FROM run_events WHERE run_id = ? OR step_run_id = ?",
                            (int(rid_val), int(rid_val)),
                        ).fetchone()
                        if ev_row and ev_row[0] is not None:
                            last_seq = int(ev_row[0])
            except Exception:
                pass
    pending_q: dict | None = None
    if state == "running":
        acp_texts: list[str] = []
        rid_val = row.get("id")
        if rid_val is not None:
            try:
                from . import store_sqlite as _sq
                db = _sq.db_path()
                if db.exists():
                    acp_texts = _sq.list_acp_event_texts(db, int(rid_val))
            except Exception:
                acp_texts = []
        if not acp_texts and raw_output:
            acp_texts = raw_output.split("\n")
        pending_q = _pending_question_from_texts(acp_texts) if acp_texts else None
    finished: float | None = None
    finished_raw = str(row.get("finished_at") or "")
    if finished_raw:
        try:
            finished = datetime.fromisoformat(finished_raw).timestamp()
        except Exception:
            finished = None
    duration_ms = row.get("duration_ms")
    if duration_ms is None and finished is not None and created > 0:
        duration_ms = max(0, int((finished - created) * 1000))
    orch_info: dict[str, Any] = {"pipeline_id": None, "notify_orchestrator_uri": "", "orchestrator": None}
    if rid_val is not None:
        rid_i = int(rid_val)
        if orch_context is not None:
            orch_info = orch_context.get(rid_i, orch_info)
        else:
            try:
                from . import store_sqlite as _sq
                from .orchestrator_attach import resolve_runs_orchestrator_context

                orch_info = resolve_runs_orchestrator_context(_sq.db_path(), [row]).get(rid_i, orch_info)
            except Exception:
                pass
    return {"id": f"db-{row.get('id')}", "command": cmd,
            "args": argv, "state": state,
            "exit_code": exit_code, "truncated": bool(row.get("truncated")),
            "created": created, "finished": finished, "target": target,
            "session_file": session_file, "worktree": worktree,
            "workdir": worktree,
            "worktree_ref": (str(row.get("worktree_ref") or "") or None),
            "message_id": msg_id or None,
            "harness_name": hname,
            "resume_command": resume_cmd,
            "transcript_ready": t_ready,
            "session_type": row.get("session_type"),
            "last_seq": last_seq,
            "parent_run_id": (f"db-{row['parent_run_id']}"
                              if row.get("parent_run_id") is not None else None),
            "flow_id": row.get("flow_id"),
            "pipeline_id": orch_info.get("pipeline_id"),
            "notify_orchestrator_uri": str(orch_info.get("notify_orchestrator_uri") or ""),
            "orchestrator": orch_info.get("orchestrator"),
            "step_index": row.get("step_index"),
            "retry_of_run_id": (f"db-{row['retry_of_run_id']}"
                                if row.get("retry_of_run_id") is not None else None),
            "attempt_number": int(row.get("attempt_number") or 1),
            "failure_phase": str(row.get("failure_phase") or ""),
            "retried_by_run_id": (
                f"db-{retried_by[int(row['id'])]}"
                if (retried_by and row.get("id") is not None and int(row["id"]) in retried_by)
                else None
            ),
            "duration_ms": duration_ms,
            "model_id": str(row.get("model_id") or "") or _flag_arg(argv, "--model"),
            "effort": str(row.get("effort") or "") or _flag_arg(argv, "--effort"),
            "input_tokens": row.get("input_tokens"),
            "output_tokens": row.get("output_tokens"),
            "cached_tokens": row.get("cached_tokens"),
            "cost_usd": row.get("cost_usd"),
            "validation": row.get("validation") if isinstance(row.get("validation"), dict) else {},
            "pending_question": pending_q}
def _persisted_row(run_id: str) -> dict | None:
    """Fetch a runs-table row for a `db-<id>` run id (None otherwise)."""
    if not run_id.startswith("db-"):
        return None
    try:
        rid = int(run_id[3:])
    except ValueError:
        return None
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        return _sq.get_run(db, rid, include_deleted_worktrees=True)
    except Exception:
        return None


def _spawned_runs_for(parent_db_id: int | None, registry: Any = None) -> list[dict]:
    """Return child worker run summaries whose parent_run_id == parent_db_id.

    Merges live in-memory registry runs with persisted SQLite rows (live wins on
    duplicate db_run_id) and enriches each entry with `worktree_ref` and `branch`
    for direct `/worktrees/:ref` workspace links in `SpawnedWorkersCard`.
    """
    if not parent_db_id:
        return []
    links: dict[str, Any] = {}
    wt_to_ref: dict[str, str] = {}
    try:
        from . import store as _store
        links = _store.load_links(include_inactive=True)
        for k, v in links.items():
            if isinstance(v, dict) and v.get("worktree"):
                wt_to_ref[str(v["worktree"])] = k
    except Exception:
        links = {}
        wt_to_ref = {}

    _STEP_LABELS = {
        "start": "Start",
        "review": "Review",
        "fix_comments": "Fix",
        "sync": "Sync",
        "cleanup": "Cleanup",
        "release": "Release",
        "prodtest": "Prodtest",
        "prodtest_plan": "Prodtest",
        "fix-ci": "Fix CI",
        "fix_ci": "Fix CI",
    }

    def _step_label(summary: dict) -> str:
        cmd = str(summary.get("command") or "")
        args = summary.get("args") or []
        if cmd == "action" and isinstance(args, list) and len(args) >= 2 and args[0] == "run":
            return str(args[1] or cmd)
        if cmd == "review" and isinstance(args, list) and "--fix-comments" in args:
            return "Fix"
        return _STEP_LABELS.get(cmd, cmd)

    def _enrich(summary: dict, wt_ref: str = "", step_index: int | None = None) -> dict:
        wt_path = str(summary.get("worktree") or "")
        ref = wt_ref or wt_to_ref.get(wt_path, "")
        if not ref:
            target = str(summary.get("target") or "")
            if ":" in target:
                cand = target.split(":", 1)[1]
                if cand in links:
                    ref = cand
        branch = ""
        if ref and isinstance(links.get(ref), dict):
            branch = str(links[ref].get("branch") or "")
            if not wt_path:
                wt_path = str(links[ref].get("worktree") or "")
        return {
            "id": summary["id"],
            "command": summary["command"],
            "state": summary["state"],
            "exit_code": summary.get("exit_code"),
            "created": summary.get("created", 0.0),
            "target": summary.get("target", ""),
            "harness_name": summary.get("harness_name", ""),
            "worktree": wt_path,
            "worktree_ref": ref,
            "branch": branch,
            "step_index": step_index,
            "label": _step_label(summary),
            "retry_of_run_id": summary.get("retry_of_run_id"),
            "attempt_number": int(summary.get("attempt_number") or 1),
            "failure_phase": str(summary.get("failure_phase") or ""),
            "retried_by_run_id": summary.get("retried_by_run_id"),
        }

    by_db_id: dict[int, dict] = {}
    live_list: list[dict] = []
    live_running_db_ids: set[int] = set()
    if registry is not None:
        for r in list(registry.runs.values()):
            if r.db_run_id and r.state == "running":
                live_running_db_ids.add(int(r.db_run_id))
            if r.parent_run_id == parent_db_id:
                item = _enrich(_summary(r))
                if r.db_run_id:
                    by_db_id[int(r.db_run_id)] = item
                else:
                    live_list.append(item)
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        if db.exists():
            db_rows = [
                row
                for row in _sq.runs_by_parent(db, parent_db_id, include_deleted_worktrees=True)
                if int(row["id"]) not in by_db_id
            ]
            max_event_ids = _sq.max_run_event_ids(db, [int(r["id"]) for r in db_rows])
            retried_map = _sq.retried_by_map(db, [int(r["id"]) for r in db_rows])
            for row in db_rows:
                rid = int(row["id"])
                wt_ref = str(row.get("worktree_ref") or "")
                raw_step = row.get("step_index")
                step_idx = int(raw_step) if raw_step is not None else None
                by_db_id[rid] = _enrich(
                    _persisted_summary(
                        row,
                        max_event_ids=max_event_ids,
                        live_running_db_ids=live_running_db_ids,
                        retried_by=retried_map,
                    ),
                    wt_ref=wt_ref,
                    step_index=step_idx,
                )
    except Exception as exc:
        print(f"workagent: _close_stuck_rows failed: {exc}", file=sys.stderr)
    out = list(by_db_id.values()) + live_list
    out.sort(
        key=lambda item: (
            item.get("step_index") is None,
            int(item["step_index"]) if item.get("step_index") is not None else 0,
            float(item.get("created") or 0.0),
        )
    )
    # Deduplicate flow step runs sharing the same step_index (e.g. retries or
    # terminal/harness child runs that inherited WORKAGENT_PARENT_RUN_ID and
    # WORKAGENT_STEP_INDEX), keeping the latest run for each step (#350).
    # Orchestrator workers have step_index=None and are never deduplicated.
    deduped: list[dict] = []
    step_pos: dict[int, int] = {}
    for item in out:
        sidx = item.get("step_index")
        if sidx is None:
            deduped.append(item)
            continue
        key = int(sidx)
        if key in step_pos:
            deduped[step_pos[key]] = item
        else:
            step_pos[key] = len(deduped)
            deduped.append(item)
    return deduped




def _run_dir(run: Run) -> Path:
    """State dir for a run (cached on the Run; derived when missing)."""
    if run.run_dir:
        return Path(run.run_dir)
    from . import run_store as _rs
    return _rs.runs_root() / run.id


def _finish_state(code: int | None) -> str:
    if code == 0:
        return "succeeded"
    if code == 2:
        return "needs_input"
    if code is not None and code < 0:
        return "cancelled"
    return "failed"


def _resolve_usage(line_texts: list[str], truncated: bool, sfile: str) -> dict:
    """Usage telemetry honoring buffer truncation.

    A buffer capped at MAX_LINES holds only the tail for long runs, so a
    partial total there undercounts even when it contains a usage event.
    When the buffer was truncated and the full session file exists, parse
    the file first and fall back to the buffer only when the file yields
    nothing; otherwise parse the buffer and use the file as the fallback.
    """
    from . import harness_summary as _hs
    if truncated and sfile:
        usage = _hs.extract_usage(sfile)
        if (usage.get("input_tokens") is None
                and usage.get("output_tokens") is None
                and usage.get("cost_usd") is None):
            usage = _hs.extract_usage_from_lines(line_texts)
        return usage
    usage = _hs.extract_usage_from_lines(line_texts)
    if (usage.get("input_tokens") is None
            and usage.get("output_tokens") is None
            and usage.get("cost_usd") is None
            and sfile):
        usage = _hs.extract_usage(sfile)
    return usage


def _invalidate_run_pr_cache(run: Run) -> None:
    """Expire affected pr_cache sub-fields when a web run exits."""
    try:
        from .cli_status import invalidate_pr_cache_for_worktree

        ref = _refresh_live_worktree_ref(run)
        if ref:
            invalidate_pr_cache_for_worktree(ref, run.command, run.args)
            return
        candidates: list[str] = []
        target = str(run.target or "").strip()
        if target:
            candidates.append(target)
            if ":" in target:
                candidates.append(target.split(":", 1)[1])
        for tok in run.args:
            s = str(tok or "").strip()
            if s and not s.startswith("-") and s not in candidates:
                candidates.append(s)
        for cand in candidates:
            if invalidate_pr_cache_for_worktree(cand, run.command, run.args):
                return
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("pr_cache invalidation failed for run %s: %s", run.id, exc)


def _start_tailer(run: Run, registry: Registry, backfill: bool = False,
                  initial_offset: int | None = None) -> None:
    """Follow output.log into run.lines; close out when exit_code lands.

    `run_events` streaming to SQLite is handled by `run_supervised`.
    `initial_offset` sets the tailer start when the caller already
    backfilled synchronously (skips the stat/read race).
    """
    from . import run_store as _rs, store_sqlite as _sq
    d = _run_dir(run)
    initial_db = _sq.db_path()

    def tailer() -> None:
        offset = 0
        if not backfill and initial_offset is not None:
            offset = initial_offset
        elif backfill:
            # Post-restart adopt: load the tail (≤10k lines) without OOM.
            # When the file exceeds the buffer the tail is incomplete, so
            # mark truncation — the finish path then prefers the session
            # file for usage telemetry over the partial buffer.
            try:
                data = (d / "output.log").read_bytes()
                all_lines = data.decode(errors="replace").splitlines()
                if len(all_lines) > MAX_LINES:
                    run.truncated = True
                for ln in all_lines[-MAX_LINES:]:
                    run.append(ln + "\n")
                offset = len(data)
            except OSError:
                offset = 0
        else:
            try:
                offset = (d / "output.log").stat().st_size
            except OSError:
                offset = 0
        polls = 0
        while True:
            try:
                with open(d / "output.log", "rb") as fh:
                    fh.seek(offset)
                    chunk = fh.read()
                    offset = fh.tell()
            except OSError:
                chunk = b""
            if chunk:
                run.append(chunk.decode(errors="replace"))
                if (d / "truncated").exists():
                    run.truncated = True
            polls += 1
            code = _rs.read_exit(d)
            if code is not None:
                now = time.time()
                with run.lock:
                    run.exit_code = code
                    if run.state == "running":
                        run.state = _finish_state(code)
                    if run.finished is None:
                        run.finished = now
                    if run.duration_ms is None:
                        run.duration_ms = max(0, int((run.finished - run.created) * 1000))
                    line_texts = [t for _, t in run.lines]
                    truncated = run.truncated
                    sfile = run.session_file
                try:
                    usage = _resolve_usage(line_texts, truncated, sfile)
                    with run.lock:
                        if usage.get("input_tokens") is not None:
                            run.input_tokens = int(usage["input_tokens"])
                        if usage.get("output_tokens") is not None:
                            run.output_tokens = int(usage["output_tokens"])
                        if usage.get("cached_tokens") is not None:
                            run.cached_tokens = int(usage["cached_tokens"])
                        if usage.get("cost_usd") is not None:
                            run.cost_usd = float(usage["cost_usd"])
                        if usage.get("model_id") and not run.model_id:
                            run.model_id = str(usage["model_id"])
                except Exception:
                    pass
                registry.release_target(run)
                _mirror_run(run, db_path=initial_db)
                if _sq.db_path() == initial_db:
                    _invalidate_run_pr_cache(run)
                return
            time.sleep(0.2)

    t = threading.Thread(target=tailer, daemon=True)
    run._tailer = t
    t.start()


def _wait_log(run: Run, needle: str, timeout: float = 5.0) -> bool:
    """Poll run.lines for *needle* (integration-test helper)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        with run.lock:
            if any(needle in t for _, t in run.lines):
                return True
        time.sleep(0.05)
    return False


def _spawn(run: Run, registry: Registry) -> None:
    from . import run_store as _rs
    from .run_supervised import supervisor_argv
    _precreate_run_row(run, registry)
    d = _rs.new_run_dir(run.id)
    run.run_dir = str(d)
    with run.lock:
        created = run.created
    _rs.write_meta(d, {"command": run.command, "args": run.args,
                       "target": run.target, "created": created,
                       "session_file": run.session_file,
                       "worktree": run.worktree,
                       "harness_name": run.harness_name,
                       "db_run_id": run.db_run_id,
                       "db_worktree_ref": run.db_worktree_ref,
                       "session_type": run.session_type})
    try:
        from .env import apply_env_file as _apply_env
        _apply_env()
    except Exception as exc:
        print(f"workagent: _close_stuck_rows failed: {exc}", file=sys.stderr)
    try:
        spawn_env = dict(os.environ)
        if run.db_run_id:
            spawn_env["WORKAGENT_RUN_ID"] = str(run.db_run_id)
        if run.command == "flow":
            if getattr(registry, "serve_url", ""):
                spawn_env["WORKAGENT_SERVE_URL"] = registry.serve_url
            if getattr(registry, "pty_internal_token", ""):
                spawn_env["WORKAGENT_PTY_INTERNAL_TOKEN"] = registry.pty_internal_token
        subprocess.Popen(
            supervisor_argv(d, run.argv, run_id=run.db_run_id),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            shell=False, start_new_session=True, close_fds=True,
            env=spawn_env)
    except OSError as e:  # spawn failure — surface in the buffer
        run.append(f"[web] spawn failed: {e}\n")
        with run.lock:
            run.exit_code = 1
            if run.state == "running":
                run.state = "failed"
        registry.release_target(run)
        _mirror_run(run)
        return
    _start_tailer(run, registry)


def _resolve_db_run_id(d: Path, meta: dict) -> int:
    """Resolve the precreated DB row id from meta.json or by web_run_id lookup."""
    try:
        rid = int(meta.get("db_run_id") or 0)
    except (TypeError, ValueError):
        rid = 0
    if rid:
        return rid
    if d.name.startswith("db-"):
        try:
            parsed = int(d.name[3:])
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        row = _sq.find_web_run(db, d.name)
        if row is not None:
            return int(row.get("id") or 0)
    except Exception as exc:
        print(f"workagent: _close_stuck_rows failed: {exc}", file=sys.stderr)
    return 0


def _run_from_meta(d: Path, meta: dict, db_run_id: int) -> Run:
    """Construct a Run hydrated from disk meta.json and a resolved DB row id."""
    cmd = str(meta.get("command", ""))
    args = [str(a) for a in (meta.get("args") or [])]
    run = Run(
        id=d.name,
        command=cmd,
        args=args,
        target=str(meta.get("target", f"run:{d.name}")),
        argv=[cmd, *args] if cmd else list(args),
    )
    run.run_dir = str(d)
    if meta.get("created") is not None:
        try:
            run.created = float(meta["created"])
        except (TypeError, ValueError):
            pass
    run.session_file = str(meta.get("session_file", ""))
    run.worktree = str(meta.get("worktree", ""))
    run.harness_name = str(meta.get("harness_name", ""))
    run.db_run_id = db_run_id
    run.db_worktree_ref = str(meta.get("db_worktree_ref", ""))
    run.session_type = meta.get("session_type")
    return run


def _finalize_rehydrated_run(
    d: Path, meta: dict, exit_code: int | None, *, unknown: bool = False
) -> None:
    """Finalize a precreated DB row if it is still 'running' after a serve restart."""
    is_unknown = unknown or exit_code is None
    rid = _resolve_db_run_id(d, meta)
    if not rid:
        return
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        if not db.exists():
            return
        existing = _sq.get_run(db, rid, include_deleted_worktrees=True)
        if existing is None:
            return
        if existing.get("state") != "running":
            if not is_unknown and (exit_code not in (0, 2) or existing.get("state") == "failed"):
                ec = exit_code if exit_code not in (0, 2) else existing.get("exit_code")
                _reconcile_failed_flow_run(db, rid, ec)
            return
    except Exception:
        return
    run = _run_from_meta(d, meta, rid)
    try:
        data = (d / "output.log").read_bytes()
        all_lines = data.decode(errors="replace").splitlines()
        if len(all_lines) > MAX_LINES:
            run.truncated = True
        for ln in all_lines[-MAX_LINES:]:
            run.append(ln + "\n")
    except OSError:
        pass
    try:
        finished = (d / "exit_code").stat().st_mtime
    except OSError:
        finished = time.time()
    if is_unknown:
        run.exit_code = None
        run.state = "unknown"
    else:
        run.exit_code = exit_code
        run.state = _finish_state(exit_code)
    run.finished = finished
    run.duration_ms = max(0, int((finished - run.created) * 1000))
    try:
        usage = _resolve_usage([t for _, t in run.lines], run.truncated, run.session_file)
        if usage.get("input_tokens") is not None:
            run.input_tokens = int(usage["input_tokens"])
        if usage.get("output_tokens") is not None:
            run.output_tokens = int(usage["output_tokens"])
        if usage.get("cached_tokens") is not None:
            run.cached_tokens = int(usage["cached_tokens"])
        if usage.get("cost_usd") is not None:
            run.cost_usd = float(usage["cost_usd"])
        if usage.get("model_id") and not run.model_id:
            run.model_id = str(usage["model_id"])
    except Exception as exc:
        print(f"workagent: _close_stuck_rows failed: {exc}", file=sys.stderr)
    _mirror_run(run)
    _invalidate_run_pr_cache(run)


def rehydrate(registry: Registry) -> dict:
    """Re-adopt live runs from disk after a serve restart."""
    from . import run_store as _rs
    from . import store as _store
    adopted, closed = [], []
    for d in _rs.iter_run_dirs():
        if _rs.is_unknown(d):
            _finalize_rehydrated_run(d, _rs.read_meta(d), None, unknown=True)
            continue
        exit_code = _rs.read_exit(d)
        if exit_code is not None:
            _finalize_rehydrated_run(d, _rs.read_meta(d), exit_code)
            continue
        with _rs.lock(d):
            if _rs.is_unknown(d):
                _finalize_rehydrated_run(d, _rs.read_meta(d), None, unknown=True)
                continue
            exit_code = _rs.read_exit(d)
            if exit_code is not None:
                _finalize_rehydrated_run(d, _rs.read_meta(d), exit_code)
                continue
            meta = _rs.read_meta(d)
            pid, ticks = _rs.read_pid(d)
            alive = (pid is not None and _store._pid_alive(pid)
                     and _store._proc_start_ticks(pid) in (None, ticks))
            if not alive:
                _rs.write_unknown(d)
                _finalize_rehydrated_run(d, meta, None, unknown=True)
                closed.append(d.name)
                continue
            run = _run_from_meta(d, meta, _resolve_db_run_id(d, meta))
            with registry.lock:
                registry.runs[run.id] = run
                registry.targets.setdefault(run.target, run.id)
            try:
                raw = (d / "output.log").read_bytes()
            except OSError:
                raw = b""
            last_nl = raw.rfind(b"\n")
            complete_raw = raw[: last_nl + 1] if last_nl != -1 else b""
            for ln in complete_raw.decode(errors="replace").splitlines()[-MAX_LINES:]:
                run.append(ln + "\n")
            _start_tailer(run, registry, backfill=False, initial_offset=len(complete_raw))
            adopted.append(d.name)
    _rs.prune_finished()
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        if db.exists():
            active_ids = active_web_run_ids(registry)
            _sq.reconcile_orphaned_web_runs(db, active_ids)
            _sq.reconcile_stale_flows(db, active_web_ids=active_ids)
    except Exception as exc:
        print(f"workagent: _close_stuck_rows failed: {exc}", file=sys.stderr)
    return {"adopted": adopted, "closed": closed}


def _cancel(run: Run) -> None:
    from . import run_store as _rs
    from . import store as _store
    # Fake-spawned runs (tests): keep the old in-memory branch.
    proc = run.proc
    if proc is not None:
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass

        def escalate() -> None:
            try:
                proc.wait(timeout=CANCEL_GRACE)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            with run.lock:
                if run.state == "running":
                    run.state = "cancelled"

        threading.Thread(target=escalate, daemon=True).start()
        with run.lock:
            if run.state == "running":
                run.state = "cancelled"
        return
    # Detached path: pid group persisted in the run dir (works post-restart).
    d = _run_dir(run)
    pid, ticks = _rs.read_pid(d)
    if pid is None:
        return
    if ticks is not None and _store._proc_start_ticks(pid) not in (None, ticks):
        # Pid reused by an unrelated process: never kill it; close the run.
        with run.lock:
            run.exit_code = -1
            if run.state == "running":
                run.state = "failed"
        _rs.write_exit(d, -1)
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass

    def escalate_detached() -> None:
        deadline = time.time() + CANCEL_GRACE
        while time.time() < deadline:
            if not _store._pid_alive(pid):
                break
            time.sleep(0.2)
        else:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        with run.lock:
            if run.state == "running":
                run.state = "cancelled"

    threading.Thread(target=escalate_detached, daemon=True).start()
    with run.lock:
        if run.state == "running":
            run.state = "cancelled"


PARENT_CANCEL_DEPTH = 5


def _close_stuck_rows(chain: list[dict]) -> str:
    """Fail every still-running row in *chain* plus its flow children.

    A `running` row with no process left behind it keeps the UI stuck, and a
    closed flow must not leave its steps `running`. Rows already finalized
    by their own supervisor are left untouched. No exit code is stamped:
    none was observed, so every reader derives `failed`.
    """
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        if db.exists():
            # The chain plus every descendant (flow steps and the runs they
            # spawned) is stuck: none of them owns a process now.
            ids = [int(c["id"]) for c in chain]
            seen_ids = set(ids)
            with _sq.connect(db) as conn:
                pending = list(ids)
                while pending:
                    for (child,) in conn.execute(
                            "SELECT id FROM runs WHERE parent_run_id = ?",
                            (pending.pop(),)).fetchall():
                        cid = int(child)
                        if cid not in seen_ids:
                            seen_ids.add(cid)
                            ids.append(cid)
                            pending.append(cid)
            for rid in ids:
                cur = _sq.get_run(db, rid, include_deleted_worktrees=True)
                if (cur is None or cur.get("exit_code") is not None
                        or cur.get("state") != "running"):
                    continue
                _sq.finish_run(db, rid, "failed")
            _reconcile_failed_flow_run(db, int(chain[-1]["id"]), None)
    except Exception as exc:
        print(f"workagent: _close_stuck_rows failed: {exc}", file=sys.stderr)
    return "failed"


def cancel_persisted_run(row: dict, registry: Registry) -> str:
    """Cancel a run known only from its runs row (registry miss, issue #285).

    A flow step owns no process — it executes inside its parent flow run —
    so the parent chain is walked to the row whose live registry entry or
    persisted pid group (ticks-guarded against pid reuse) can be
    signalled. Returns the resulting state: ``cancelled`` once a process
    was signalled, ``failed`` when the chain has no live process and its
    rows were closed instead of left `running` forever.
    """
    from . import run_store as _rs
    from . import store as _store

    chain: list[dict] = [row]
    seen = {int(row.get("id") or 0)}
    cur = row
    for _ in range(PARENT_CANCEL_DEPTH):
        parent = cur.get("parent_run_id")
        if not parent:
            break
        parent_row = _persisted_row(f"db-{int(parent)}")
        if parent_row is None or int(parent_row["id"]) in seen:
            break
        seen.add(int(parent_row["id"]))
        chain.append(parent_row)
        cur = parent_row

    for cand in chain:
        cid = int(cand.get("id") or 0)
        if cid <= 0:
            continue
        key = f"db-{cid}"
        with registry.lock:
            live = registry.runs.get(key)
        if live is not None:
            with live.lock:
                if live.state != "running":
                    continue
            _cancel(live)
            with live.lock:
                return live.state
        d = _rs.runs_root() / key
        pid, ticks = _rs.read_pid(d)
        if pid is None or not _store._pid_alive(pid):
            continue
        if ticks is not None and _store._proc_start_ticks(pid) not in (None, ticks):
            # Pid reused by an unrelated process: never kill it.
            continue
        # Signalling the group makes the supervisor/tailer finalize the
        # row; a transient Run just drives the shared kill path.
        transient = _run_from_meta(d, _rs.read_meta(d), cid)
        _cancel(transient)
        with transient.lock:
            return transient.state

    # `running` with no live process of its own behind it. Nothing is
    # signalled (a harness lock on the worktree may belong to an unrelated
    # CLI/terminal run), so the rows close as failed rather than cancelled.
    # In the 2-level model (#413), a flow step has no parent_run_id; delegate
    # to cancel_flow when row.flow_id is set so the flow runner is signalled.
    if row.get("flow_id"):
        return cancel_flow(int(row["flow_id"]), registry)
    return _close_stuck_rows(chain)


def cancel_flow(flow_id: int, registry: Registry) -> str:
    """Cancel a running flow by signalling its web/CLI runner process group.

    Returns ``cancelled`` if a live process was signalled, or ``failed`` if no
    live process remained and stuck running step/flow rows were reconciled.
    """
    from . import run_store as _rs
    from . import store as _store
    from . import store_flows as _sf
    from . import store_sqlite as _sq

    db = _sq.db_path()
    flow = _sf.get_flow(db, int(flow_id), include_deleted_worktrees=True) if db.exists() else None
    snap = (flow.get("repo_snapshot") if isinstance(flow, dict) else None) or {}
    if not isinstance(snap, dict):
        snap = {}
    web_run_id = str(snap.get("web_run_id") or "").strip()
    if web_run_id:
        with registry.lock:
            live = registry.runs.get(web_run_id)
        if live is not None:
            is_running = False
            with live.lock:
                is_running = live.state == "running"
            if is_running:
                _cancel(live)
                _sq.reconcile_failed_flow(db, int(flow_id), None)
                with live.lock:
                    return live.state
        d = _rs.runs_root() / web_run_id
        pid, ticks = _rs.read_pid(d)
        if pid is not None and _store._pid_alive(pid):
            if ticks is None or _store._proc_start_ticks(pid) in (None, ticks):
                transient = _run_from_meta(d, _rs.read_meta(d), 0)
                _cancel(transient)
                _sq.reconcile_failed_flow(db, int(flow_id), None)
                with transient.lock:
                    return transient.state
    runner_pid = snap.get("runner_pid")
    if isinstance(runner_pid, int) and not isinstance(runner_pid, bool) and runner_pid > 0:
        runner_ticks = snap.get("runner_pid_ticks")
        if _store._pid_alive(runner_pid) and (
            runner_ticks is None or _store._proc_start_ticks(runner_pid) in (None, runner_ticks)
        ):
            try:
                os.killpg(runner_pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(runner_pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
            _sq.reconcile_failed_flow(db, int(flow_id), None)
            return "cancelled"
    _sq.reconcile_failed_flow(db, int(flow_id), None)
    return "failed"


def _resume_shell_command(worktree: str, session_file: str,
                          env_file: str | None = None,
                          harness_name: str = "",
                          metadata: dict | None = None) -> str:
    """Shell command that cds to the worktree then continues the session.

    Routes through the configured harness (Harness.resume_argv).
    The env file (explicit or configured default) is sourced first so
    terminal launches see the same env as login shells.
    """
    from . import backend as _backend
    from . import env as _env
    from . import store as _store

    hname = harness_name or _store.default_harness()
    harness = _backend.get_harness(hname)
    argv = harness.resume_argv(session_file, metadata=metadata)
    harness_cmd = " ".join(shlex.quote(a) for a in argv)
    cmd = f"cd {shlex.quote(worktree)} && {harness_cmd}"
    resolved = _env.ensure_env_file(env_file)
    return _env.wrap_command(cmd, resolved)


def _extract_harness_command(texts: list[str]) -> str:
    """Last logged `harness command:` entry, rejoining quote-continued lines.

    Mirrors the RunDetail parser: the CLI preview embeds the prompt as one
    shlex-quoted argv element, so prompts containing newlines split the
    logged command across lines. Scan from the end — the last harness
    command is the runnable one.
    """
    import re

    start = -1
    for i in range(len(texts) - 1, -1, -1):
        if re.search(r"harness command:\s*\S", texts[i] or ""):
            start = i
            break
    if start < 0:
        return ""
    cmd = re.sub(r"^.*harness command:\s*", "", texts[start] or "").rstrip()
    for i in range(start + 1, len(texts)):
        if cmd.count("'") % 2 == 0:
            break
        cmd += "\n" + (texts[i] or "")
    return cmd.strip()


def _open_terminal_command(cmd: str, cwd: str = "") -> int | None:
    """Detached-spawn the OS default terminal running an arbitrary shell
    command (core moved to `cli_harness.spawn_in_terminal`; kept here as
    the web-side alias). `cwd` seeds the terminal's directory — parsed
    from a leading `cd` when omitted. Returns the spawned pid."""
    from .cli_harness import spawn_in_terminal
    return spawn_in_terminal(cmd, cwd)


def _open_terminal(worktree: str, session_file: str,
                   env_file: str | None = None,
                   harness_name: str = "",
                   metadata: dict | None = None) -> int | None:
    """Detached-spawn the OS default terminal resumed on the session
    (mirrors `workagent open` detachment). Returns the spawned pid."""
    return _open_terminal_command(
        _resume_shell_command(worktree, session_file, env_file,
                              harness_name=harness_name, metadata=metadata),
        worktree)
