"""Harness launch helpers: one-live-harness guard, display cell,
re-launch in a linked worktree, and the _run_harness launch core.

Moved verbatim from cli.py (god-file split); cli.py re-exports these
names so `cli._run_harness` / `cli._guard_harness` keep working.
"""
from __future__ import annotations

import contextvars
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

from . import backend, store
from .cli_core import _CLI_ARGV, _HARNESS_ARGS, _fail, _print_result, app, eprint
from .errors import HarnessError
from .web_args import ApiError

import typer

_ADOPT_RUN_ID: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "workagent_adopt_run_id", default=None,
)
_MESSAGE_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "workagent_message_id", default=None,
)


def append_extra_prompt(prompt: str, extra_prompt: str | None) -> str:
    """Append user-supplied extra instructions to a harness prompt."""
    if not isinstance(extra_prompt, str):
        return prompt
    extra = extra_prompt.strip()
    return prompt if not extra else f"{prompt}\n\n{extra}"


def default_run_mode_for_harness(harness_name: str | None = None) -> str:
    """Default run mode for *harness_name*: 'headless' for Web AI harnesses
    (``supports_bare_terminal = False``), else 'preview'."""
    try:
        h = backend.get_harness(harness_name or store.default_harness())
        if not getattr(h, "supports_bare_terminal", True):
            return "headless"
    except Exception:
        pass
    return "preview"


def is_exec_mode(launch: bool, acp: bool = False,
                 run_mode: str | None = None,
                 *, harness: str | None = None,
                 terminal: bool = False) -> bool:
    """True when flags select an executing harness mode (headless, or default headless for Web AI harnesses)."""
    mode = (run_mode or "").strip().lower() if isinstance(run_mode, str) else ""
    if mode in ("preview", "terminal") or terminal:
        return False
    if launch or acp or mode in ("headless", "acp"):
        return True
    if not mode:
        return default_run_mode_for_harness(harness) == "headless"
    return False


def _guard_harness(key: str | None, worktree: str) -> None:
    """Advisory pre-check: one live harness per worktree (issue #6).

    The atomic claim inside _run_harness is the real lock; this stays for
    early exits (review-all skip, --all skip, cleanup refusal) where we
    never reach a launch and must not claim a slot.
    """
    if not key:
        return
    rec = store.active_harness(key)
    if rec is None:
        # Same worktree may be recorded under a different key.
        for k, v in store.load_harnesses().items():
            if k != key and v.get("worktree") == worktree:
                rec = v
    if rec is not None:
        _fail(f"worktree {worktree} already has a live harness "
              f"({rec['harness']}, pid {rec['pid']}) — wait for it to "
              "finish or kill it", 1)


def _harness_cell(key: str, worktree: str = "") -> str:
    """Display cell: "<harness> <pid>" while one is live, "" otherwise."""
    rec = store.active_harness(key)
    if rec is None and worktree:
        # The live harness may be recorded under a different key.
        for v in store.load_harnesses().values():
            if v.get("worktree") == worktree:
                rec = v
                break
    if rec is not None and rec.get("origin") == "terminal":
        return f"terminal {rec['pid']}"
    return f"{rec['harness']} {rec['pid']}" if rec else ""


_TERMINAL_SPAWN_PROBE_SEC = 0.25
_WATCH_TAIL_BYTES = 16384
_WATCH_TAIL_MAX_LINES = 40
_ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)


def _clean_captured_tail(raw: bytes, max_lines: int = _WATCH_TAIL_MAX_LINES) -> list[str]:
    """Decode captured terminal/stderr bytes into clean, non-empty tail lines."""
    if not raw:
        return []
    text = raw.decode("utf-8", errors="replace")
    text = _ANSI_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    return lines[-max_lines:]


def _is_real_tty(stream) -> bool:
    """True when *stream* is backed by a real OS TTY file descriptor."""
    try:
        return bool(stream is not None and stream.isatty() and stream.fileno() >= 0)
    except Exception:
        return False


def _write_all(fd: int, data: bytes) -> None:
    """Write all bytes in *data* to *fd*, handling short writes and EINTR."""
    view = memoryview(data)
    while view:
        try:
            written = os.write(fd, view)
        except InterruptedError:
            continue
        if written <= 0:
            raise OSError("short write returned 0 bytes")
        view = view[written:]


def spawn_in_terminal(cmd: str, cwd: str = "") -> int | None:
    """Detached-spawn the OS default terminal running *cmd*; returns the
    terminal process pid (mirrors `workagent open` detachment). `cwd`
    seeds the terminal's directory — parsed from a leading `cd` when
    omitted. Shared by the CLI `--terminal` run-mode and the web Run page.
    """
    if not cwd:
        try:
            parts = shlex.split(cmd, posix=True)
            if len(parts) >= 2 and parts[0] == "cd":
                cwd = parts[1]
        except ValueError:
            cwd = ""
    # serve's unit exports NO_COLOR=1 plus WORKAGENT_SERVICE=1 (agy-guard
    # honors NO_COLOR, omp doesn't) and starts under linger before the
    # desktop session exports DISPLAY/WAYLAND_DISPLAY/XAUTHORITY. Strip
    # NO_COLOR only when from_service, and hydrate missing graphical session
    # vars. Two layers: env= covers the terminal process; the shell prefix
    # covers emulators that reuse an existing server (ptyxis/kitty/macOS
    # open) and ignore our env.
    from . import env as _env
    from_service = bool(os.environ.get("WORKAGENT_SERVICE"))
    gfx_env = _env.graphical_session_env(os.environ)
    if os.name == "posix":
        prefixes: list[str] = []
        if from_service:
            prefixes.append("unset NO_COLOR WORKAGENT_SERVICE")
        if gfx_env:
            exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in gfx_env.items())
            prefixes.append(f"export {exports}")
        if prefixes:
            cmd = f"{'; '.join(prefixes)}; {cmd}"
    kwargs: dict = {"stdin": subprocess.DEVNULL,
                    "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    if from_service or gfx_env:
        base_env = {
            k: v for k, v in os.environ.items()
            if not (from_service and k in ("NO_COLOR", "WORKAGENT_SERVICE"))
        }
        base_env.update(gfx_env)
        kwargs["env"] = base_env
    if sys.platform == "darwin":
        argv = ["open", "-a", "Terminal", *([cwd] if cwd else []),
                "--args", "bash", "-lc", cmd]
    elif os.name == "nt":
        argv = ["cmd", "/c", "start", "", "cmd", "/k", cmd]
    else:
        term = os.environ.get("TERMINAL", "")
        eff_env = kwargs.get("env", os.environ)
        has_display = bool(eff_env.get("DISPLAY") or eff_env.get("WAYLAND_DISPLAY"))
        for t in ([term] if term else []) + [
            "x-terminal-emulator", "ptyxis", "gnome-terminal", "kgx",
            "konsole", "xfce4-terminal", "alacritty", "kitty",
            "wezterm", "foot", "terminator", "xterm"]:
            if t and shutil.which(t):
                if t == "gnome-terminal":
                    argv = [t, "--", "bash", "-lc", cmd]
                elif t in ("konsole", "xfce4-terminal"):
                    argv = [t, "-e", "bash", "-lc", cmd]
                elif t == "ptyxis":
                    argv = [t, "-x", "bash", "-lc", cmd]
                elif t in ("kitty", "wezterm", "foot"):
                    argv = [t, "bash", "-lc", cmd]
                else:
                    argv = [t, "-e", "bash", "-lc", cmd]
                break
        else:
            if not has_display:
                raise ApiError("no_display",
                               "the server has no graphical session (no $DISPLAY/"
                               "$WAYLAND_DISPLAY) — copy the harness command instead", 500)
            raise ApiError("no_terminal",
                           "no terminal emulator found (set $TERMINAL)", 500)
    err_file = None
    try:
        err_file = tempfile.TemporaryFile(mode="w+b")
        kwargs["stderr"] = err_file
    except OSError:
        err_file = None
        kwargs["stderr"] = subprocess.DEVNULL
    try:
        proc = subprocess.Popen(argv, **kwargs)
    except (FileNotFoundError, OSError, PermissionError) as e:
        if err_file is not None:
            try:
                err_file.close()
            except OSError:
                pass
        raise ApiError("no_terminal", f"terminal spawn failed: {e}", 500)
    try:
        wait_fn = getattr(proc, "wait", None)
        if callable(wait_fn):
            try:
                probe_s = float(
                    os.environ.get(
                        "WORKAGENT_TERMINAL_SPAWN_PROBE_S",
                        str(_TERMINAL_SPAWN_PROBE_SEC),
                    )
                )
            except ValueError:
                probe_s = _TERMINAL_SPAWN_PROBE_SEC
            if not math.isfinite(probe_s):
                probe_s = _TERMINAL_SPAWN_PROBE_SEC
            if probe_s > 0:
                try:
                    rc = wait_fn(timeout=probe_s)
                except subprocess.TimeoutExpired:
                    rc = None
            else:
                poll_fn = getattr(proc, "poll", None)
                rc = poll_fn() if callable(poll_fn) else None
            if rc is not None and rc != 0:
                detail = ""
                if err_file is not None:
                    try:
                        err_file.flush()
                        err_file.seek(0)
                        raw_err = err_file.read(4096)
                        lines = _clean_captured_tail(raw_err, max_lines=8)
                        detail = " | ".join(lines) if lines else ""
                    except OSError:
                        detail = ""
                msg = f"terminal spawn failed (exit {rc})"
                if detail:
                    msg = f"{msg}: {detail}"
                raise ApiError("no_terminal", msg, 500)
        return proc.pid
    finally:
        if err_file is not None:
            try:
                err_file.close()
            except OSError:
                pass


def _launch_in_worktree(key: str, entry: dict, harness: str | None, no_tty: bool,
                        launch: bool, session_file: str | None, json_output: bool,
                        extra_prompt: str | None = None,
                        terminal: bool = False, env_file: str | None = None,
                        plan: bool = False,
                   acp: bool = False, run_mode: "str | None" = None,
                   model: "str | None" = None, effort: "str | None" = None) -> None:
    """Re-launch the harness in an already-linked worktree (issue #26 rule 1)."""
    worktree = str(entry.get("worktree", ""))
    repo = str(entry.get("repo", worktree))
    harness_name = harness or store.default_harness()
    prompt = append_extra_prompt(backend.prompt_for_issue(
        str(entry.get("issue_title", "") or ""), "", str(entry.get("issue", key) or key),
        worktree=worktree, branch=str(entry.get("branch", "")), plan_mode=plan,
        harness=harness_name), extra_prompt)
    result = {"worktree_path": worktree, "branch": str(entry.get("branch", "")),
              "key": key, "harness": harness_name, "reused": True, "command": "start"}
    eprint(f"worktree: {worktree}  branch: {entry.get('branch', '')}")
    if is_exec_mode(launch, acp, run_mode, harness=harness_name, terminal=terminal):
        _guard_harness(key, worktree)
    _run_harness(harness_name, prompt, worktree, repo, no_tty, launch,
                 result, json_output, run_key=key, session_file=session_file,
                 terminal=terminal, env_file=env_file,
                 acp=acp, run_mode=run_mode, model=model, effort=effort)


def _session_action(result: dict) -> str | None:
    """Session-type dir for a result: start/review/sync/fix_comments.

    Derived from result["command"] (+ result["fix_comments"]) — the same
    rule as store.derive_session_type. Unknown → None (no action segment).
    """
    try:
        from . import store_sqlite as _sq
        return _sq.derive_session_type(str(result.get("command", "")),
                                       bool(result.get("fix_comments")))
    except Exception:
        return None


def _resolve_run_command_args(
    command: str,
    fallback_key: str = "",
    *,
    harness_name: str = "",
    model: str | None = None,
    effort: str | None = None,
    terminal: bool = False,
    acp: bool = False,
    launch: bool = False,
    fix_comments: bool = False,
) -> tuple[str, list[str]]:
    """Return ``(cmd, args)`` representing the full executed command for a sub-run.

    Prefers the real CLI argv captured in ``cli.main()`` when its leading
    command matches *command* (so subcommands like ``custom-prompt``/``plan``
    and all passed flags like ``--prompt``, ``--repo``, ``--harness``,
    ``--model``, ``--effort``, ``--terminal``, ``--yes`` are preserved verbatim).
    Falls back to synthesizing non-empty args from the resolved parameters when
    invoked in-process (e.g. tests or nested calls) — never returning ``[""]``.
    """
    raw_cmd = (command or "").strip()
    cmd_parts = raw_cmd.split()
    global_flags = {"-v", "--verbose", "-q", "--quiet"}
    tokens = list(_CLI_ARGV)
    idx = 0
    while idx < len(tokens) and tokens[idx] in global_flags:
        idx += 1
    trimmed = tokens[idx:]
    if cmd_parts and len(trimmed) >= len(cmd_parts) and trimmed[:len(cmd_parts)] == cmd_parts:
        return cmd_parts[0], list(trimmed[1:])
    if len(cmd_parts) >= 2:
        resolved_cmd = cmd_parts[0]
        args: list[str] = list(cmd_parts[1:])
    else:
        resolved_cmd = raw_cmd or harness_name
        args = []
    fk = (fallback_key or "").strip()
    if fk:
        args.append(fk)
    if fix_comments and "--fix-comments" not in args:
        args.append("--fix-comments")
    if harness_name:
        args.extend(["--harness", harness_name])
    if model:
        args.extend(["--model", model])
    if effort:
        args.extend(["--effort", effort])
    if terminal:
        args.append("--terminal")
    elif acp:
        args.append("--acp")
    elif launch:
        args.append("--launch")
    return resolved_cmd, args


def _rescope_session_path(session_path: str, harness_name: str, branch: str,
                          session_type: str | None = None) -> str:
    """Move a branch-less pinned path under runs/<harness>/<branch>/<action>/.

    The web server mints --session-file before the branch is known (Review
    learns the MR head branch only after fetching it). The CLI child knows
    the branch — rescope there so transcripts land branch-scoped like Start.
    The transcript id (file stem) is unchanged. No-op when the branch is
    empty or the path is already scoped.
    """
    if not session_path or not branch:
        return session_path
    try:
        from pathlib import Path as _Path
        if _Path(session_path).is_file() and _Path(session_path).stat().st_size > 0:
            return session_path
    except OSError:
        pass
    try:
        from . import store_sqlite as _sq
        rescoped = str(_sq.session_file_path(_Path(session_path).stem,
                                             harness_name,
                                             branch=branch or None,
                                             session_type=session_type))
        return rescoped if rescoped != session_path else session_path
    except Exception:
        return session_path


def _run_harness(harness_name: str, prompt: str, worktree: str, fallback_dir: str,
                 no_tty: bool, launch: bool, result: dict, json_output: bool,
                 run_key: str | None = None, session_file: str | None = None,
                 terminal: bool = False, env_file: str | None = None,
                 timeout_s: "int | None" = None,
                 acp: bool = False, run_mode: "str | None" = None,
                 model: "str | None" = None,
                 effort: "str | None" = None) -> None:
    """Launch the harness in the worktree with --launch; without it print the exact
    command instead and hand the worktree to the user (shell exec on TTY).

    Every real launch carries a transcript file: an explicit session_file
    (CLI --session-file) wins, otherwise a path is generated under
    runs/<harness>/<branch>/<action>/ and passed to the harness.
    Preview (no --launch, no --terminal) and --dry-run (never reaches
    here) write no transcript file; both persist a state='preview' run
    row via record_preview_run. --terminal spawns the harness command in
    the OS terminal and claims a terminal lock. Runs rows are recorded
    post-cutover (state.db exists) only.
    """
    _pipe_extra = (os.environ.get("WORKAGENT_PIPELINE_EXTRA_PROMPT") or "").strip()
    if _pipe_extra and _pipe_extra not in (prompt or ""):
        prompt = append_extra_prompt(prompt or "", _pipe_extra)
    if timeout_s is None:
        _raw_step_to = (os.environ.get("WORKAGENT_FLOW_STEP_TIMEOUT_S") or "").strip()
        if _raw_step_to.isdigit() and int(_raw_step_to) > 0:
            timeout_s = int(_raw_step_to)
    from . import store_sqlite as _sq
    if not isinstance(terminal, bool):
        terminal = False
    # Direct python-level calls (tests) bypass Typer/Click: the OptionInfo
    # default object leaks through instead of None. Normalize to None.
    if not isinstance(session_file, str):
        session_file = None
    if not isinstance(env_file, str):
        env_file = None
    for _k in ("run_mode", "model", "effort"):
        _v = {"run_mode": run_mode, "model": model, "effort": effort}[_k]
        if not isinstance(_v, (str, type(None))):
            if _k == "run_mode":
                run_mode = None
            elif _k == "model":
                model = None
            else:
                effort = None
    if isinstance(acp, str):
        acp = False
    if acp and (launch or terminal):
        from .cli_core import _fail as _fail_mode, EXIT_USAGE as _EXIT_USAGE
        _fail_mode("--acp cannot be used with --launch/--terminal (pick one run mode)", _EXIT_USAGE)
    mode = (run_mode or "").strip().lower() if isinstance(run_mode, str) else ""
    if mode and mode not in ("preview", "headless", "terminal"):
        from .cli_core import _fail as _fail_mode, EXIT_USAGE as _EXIT_USAGE
        _fail_mode(f"bad --run-mode {run_mode!r}: use preview, headless, or terminal", _EXIT_USAGE)
    from . import env as _env
    # Env file for every launch path (preview included): explicit
    # --env-file wins, else the configured default (auto-created with
    # sane defaults on first launch). Terminal spinners source it
    # in-shell; headless children get it parsed into their environment;
    # the preview shows the exact same wrapped command.
    env_path = _env.ensure_env_file(env_file)
    harness = backend.get_harness(harness_name)
    if not mode:
        if acp:
            mode = "acp"
        elif terminal:
            mode = "terminal"
        elif launch:
            mode = "headless"
        elif not getattr(harness, "supports_bare_terminal", True):
            mode = "headless"
            launch = True
            no_tty = True
        else:
            mode = "preview"
    elif mode == "terminal":
        terminal = True
    elif mode == "headless":
        launch = True
    if mode in ("preview", "terminal"):
        no_tty = False
    is_exec = bool(launch or mode == "acp")
    model, effort = backend.resolve_model_effort(harness_name, model, effort)
    if model and effort:
        supported_efforts = store.cached_model_efforts(harness.name, model)
        if supported_efforts is not None:
            if not supported_efforts:
                eprint(f"warning: model {model!r} does not support --effort {effort!r}; omitting --effort")
                effort = None
            elif effort not in supported_efforts:
                eprint(f"warning: model {model!r} does not support --effort {effort!r} "
                       f"(supported: {', '.join(supported_efforts)}); omitting --effort")
                effort = None
    from . import prompts as _prompts
    prompt = _prompts.ensure_prompt_context(
        prompt,
        run_key=run_key,
        result=result,
        worktree=worktree,
        fallback_dir=fallback_dir,
        allow_fetch=bool(is_exec or terminal),
    )
    # Propagate message_id from _MESSAGE_ID contextvar or WORKAGENT_MESSAGE_ID
    # env fallback (e.g. message action/flow child runs) and record workdir
    # for repo-scoped message runs so resume works without a worktree link.
    _smeta_in = result.get("session_metadata")
    _ctx_msg_id = (_MESSAGE_ID.get() or os.environ.get("WORKAGENT_MESSAGE_ID") or "").strip()
    if _ctx_msg_id:
        if not isinstance(_smeta_in, dict):
            _smeta_in = {}
            result["session_metadata"] = _smeta_in
        _smeta_in.setdefault("message_id", _ctx_msg_id)
    _msg_id = str(_smeta_in.get("message_id") or "").strip() if isinstance(_smeta_in, dict) else ""
    if _msg_id and isinstance(_smeta_in, dict) and (worktree or fallback_dir):
        _smeta_in.setdefault("workdir", worktree or fallback_dir)
    # Default-orchestrator activation for sessions that may file issues or spawn
    # follow-up worktrees/flows/pipelines (orchestrate, message sessions, prodtest run).
    _is_orchestrator_session = bool(
        result.get("propagate_parent_run_id")
        or _msg_id
        or str(result.get("command") or "").strip() == "prodtest run"
    )
    if _is_orchestrator_session:
        result["propagate_parent_run_id"] = True
        if not isinstance(_smeta_in, dict):
            _smeta_in = {}
            result["session_metadata"] = _smeta_in
        _smeta_in.setdefault("orchestrator_agent", True)
        prompt = _prompts.ensure_orchestrator_prompt(prompt, harness_name)
    needs_judge = getattr(harness, "need_judgment", lambda: True)()
    if no_tty and is_exec and not terminal and needs_judge:
        prompt += backend.VERDICT_SUFFIX
    action = _session_action(result)
    branch0 = str(result.get("branch", "") or "")
    if result.get("reuse_run_id"):
        # Fix-continue reuses the review transcript as-is: rescoping it
        # into fix_comments/ would split one transcript across two dirs.
        pass
    elif isinstance(session_file, str) and session_file:
        rescoped = _rescope_session_path(session_file, harness_name,
                                         branch0, action)
        if rescoped != session_file:
            session_file = rescoped
            result["session_file"] = rescoped
    elif branch0:
        try:
            session_file = str(_sq.session_file_path(
                _sq.gen_session_id(), harness_name,
                branch=branch0 or None, session_type=action))
            result["session_file"] = session_file
        except Exception:
            pass
    def _sflag(p: str) -> list[str]:
        meta = result.get("session_metadata")
        if not p and not meta:
            return []
        try:
            return harness.session_file_flag(p, metadata=meta)
        except TypeError:
            return harness.session_file_flag(p) if p else []

    preview_extra = _sflag(session_file or "")
    preview_args = _HARNESS_ARGS + preview_extra if preview_extra else list(_HARNESS_ARGS)
    if terminal and session_file:
        from .gmd_harness import GmdHarness as _GmdH_term
        if harness_name == _GmdH_term.name and "--events-file" not in preview_args:
            from .action_stream import actions_file_for_session as _term_actions_file
            _term_ef = _term_actions_file(session_file)
            if _term_ef:
                preview_args = [*preview_args, "--events-file", _term_ef]
    preview_no_tty = no_tty and launch
    preview_cmd = " ".join(shlex.quote(a) for a in
                           harness.command_argv(prompt, preview_no_tty, preview_args,
                           model=model, effort=effort))
    # Copy-paste runnable: the harness must execute inside the worktree.
    # Terminal/headless commands source the env file first; the preview
    # shows the exact same command the user (or terminal) will run.
    full_cmd = _env.wrap_command(
        f"cd {shlex.quote(worktree or fallback_dir)} && {preview_cmd}", env_path)

    if terminal:
        # Terminal spawns detach: the harness mints its .jsonl seconds after
        # we return, so no post-launch detection is possible here. Record the
        # branch-scoped dir in the preview metadata; the next status/serve
        # read can resolve the minted file via newest_transcript.
        # Best effort — preview continues regardless.
        session_dir = ""
        bpath = ""
        try:
            from . import store_sqlite as _sq2
            bpath = _sq2.branch_path(branch0)
            d = Path(session_file).parent if session_file else None
            if d is None:
                d = _sq2.runs_dir() / harness_name
                if bpath:
                    d = d / bpath
                if action:
                    d = d / action
            d.mkdir(parents=True, exist_ok=True)
            session_dir = str(d)
        except Exception:
            session_dir = ""
        _term_meta = dict(_smeta_in) if isinstance(_smeta_in, dict) else {}
        _term_meta.setdefault("origin", "terminal")
        if session_dir:
            _term_meta.update({"session_dir": session_dir, "branch_path": bpath})
        _term_key = run_key or str(result.get("key", "")) or (f"msg:{_msg_id}" if _msg_id else fallback_dir)
        _term_cmd, _term_args = _resolve_run_command_args(
            str(result.get("command", harness_name)),
            _term_key,
            harness_name=harness_name,
            model=model,
            effort=effort,
            terminal=True,
            acp=acp,
            launch=launch,
            fix_comments=bool(result.get("fix_comments")),
        )
        rid = record_preview_run(
            _term_key,
            _term_cmd,
            prompt, harness_name, f"harness command: {full_cmd}",
            exit_code=None,
            args=_term_args,
            metadata=_term_meta or None,
            session_file=session_file if isinstance(session_file, str) else None,
            fix_comments=bool(result.get("fix_comments")),
            model_id=model or "",
            effort=effort or "",
            session_type=action,
            state="running")
        if rid:
            result["run_id"] = rid
        term_cmd = full_cmd
        inline_argv: list[str] = ["bash", "-lc", full_cmd]
        if rid:
            try:
                before_t = _sq.newest_transcript(Path(session_dir)) if session_dir else None
                watch_shim = [
                    sys.executable, "-m", "workagent", "watch-and-exec",
                    "--run-id", str(rid),
                    "--harness", harness_name,
                    "--workdir", worktree or fallback_dir,
                    "--session-file", session_file or "",
                    "--scope-dir", session_dir or "",
                    "--before", str(before_t) if before_t else "",
                    "--", "bash", "-lc", full_cmd,
                ]
                inline_argv = watch_shim
                term_cmd = " ".join(shlex.quote(a) for a in watch_shim)
            except Exception:
                inline_argv = ["bash", "-lc", full_cmd]
                term_cmd = full_cmd
        if os.environ.get("WORKAGENT_IN_TERMINAL_WRAP") == "1":
            key_t = run_key or str(result.get("key", "")) or ""
            claimed_lock = False
            rc = 1
            try:
                if key_t:
                    blocker = store.record_harness_run(
                        key_t, harness_name, worktree or fallback_dir,
                        origin="terminal", pid=os.getpid())
                    if blocker is not None:
                        _fail(f"worktree {worktree or fallback_dir} already has a live harness "
                              f"({blocker['harness']}, pid {blocker['pid']}) — wait for it to "
                              "finish or kill it", 1)
                    claimed_lock = True
                _prev_term_msg_env = os.environ.pop("WORKAGENT_MESSAGE_ID", None)
                try:
                    proc_res = subprocess.run(
                        inline_argv,
                        cwd=worktree or fallback_dir or None,
                        check=False,
                    )
                finally:
                    if _prev_term_msg_env is not None:
                        os.environ["WORKAGENT_MESSAGE_ID"] = _prev_term_msg_env
                rc = int(proc_res.returncode)
            except KeyboardInterrupt:
                rc = 130
                raise
            finally:
                if claimed_lock and key_t:
                    try:
                        store.clear_harness_run(key_t)
                    except Exception:
                        pass
                if rid:
                    try:
                        _db_inline = _sq.db_path()
                        if _db_inline.exists():
                            _sq.finish_run(
                                _db_inline, rid,
                                "finished" if rc == 0 else "failed",
                                exit_code=rc,
                            )
                    except Exception:
                        pass
            if rc != 0:
                raise typer.Exit(rc)
            result["inline_terminal"] = True
            _print_result(result, json_output)
            return
        key_t = run_key or str(result.get("key", "")) or ""
        claimed_term_lock = False
        if key_t:
            blocker = store.record_harness_run(
                key_t, harness_name, worktree or fallback_dir,
                origin="terminal", pid=None)
            if blocker is not None:
                msg = (
                    f"worktree {worktree or fallback_dir} already has a live harness "
                    f"({blocker['harness']}, pid {blocker['pid']}) — wait for it to "
                    "finish or kill it"
                )
                if rid:
                    try:
                        _db_blk = _sq.db_path()
                        if _db_blk.exists():
                            _sq.update_run(_db_blk, rid, exit_code=1,
                                           output=[msg], append=True)
                            _sq.finish_run(_db_blk, rid, "failed",
                                           exit_code=1, failure_phase="pre_execution")
                    except Exception:
                        pass
                _fail(msg, 1)
            claimed_term_lock = True
        _prev_term_msg_env = os.environ.pop("WORKAGENT_MESSAGE_ID", None)
        try:
            tpid = spawn_in_terminal(term_cmd, worktree or fallback_dir)
        except Exception as exc:
            if claimed_term_lock and key_t:
                try:
                    store.clear_harness_run(key_t)
                except Exception:
                    pass
            if rid:
                try:
                    _db_spawn = _sq.db_path()
                    if _db_spawn.exists():
                        _sq.update_run(
                            _db_spawn, rid, exit_code=1,
                            output=[f"terminal spawn failed: {exc}"], append=True,
                        )
                        _sq.finish_run(
                            _db_spawn, rid, "failed",
                            exit_code=1, failure_phase="pre_execution",
                        )
                except Exception:
                    pass
            if isinstance(exc, ApiError):
                raise HarnessError(exc.message, 1, failure_phase="pre_execution") from exc
            raise
        finally:
            if _prev_term_msg_env is not None:
                os.environ["WORKAGENT_MESSAGE_ID"] = _prev_term_msg_env
        if key_t:
            store.record_harness_run(
                key_t, harness_name, worktree or fallback_dir,
                origin="terminal", pid=tpid if isinstance(tpid, int) else None,
                overwrite=True)
        result["terminal_pid"] = tpid
        eprint(f"terminal agent pid: {tpid}")
        _print_result(result, json_output)
        return
    if mode == "acp" and not getattr(harness, "supports_acp", False):
        from .cli_core import _fail as _fail_acp, EXIT_USAGE as _EXIT_ACP
        _fail_acp(f"harness {harness_name!r} does not support --acp", _EXIT_ACP)
    if not is_exec:
        eprint(f"harness command: {full_cmd}")
        result["harness_command"] = full_cmd
        _prev_meta = dict(_smeta_in) if isinstance(_smeta_in, dict) else None
        _prev_key = run_key or str(result.get("key", "")) or (f"msg:{_msg_id}" if _msg_id else fallback_dir)
        _prev_cmd, _prev_args = _resolve_run_command_args(
            str(result.get("command", harness_name)),
            _prev_key,
            harness_name=harness_name,
            model=model,
            effort=effort,
            terminal=False,
            acp=acp,
            launch=launch,
            fix_comments=bool(result.get("fix_comments")),
        )
        rid = record_preview_run(
            _prev_key,
            _prev_cmd,
            prompt, harness_name, f"harness command: {full_cmd}",
            args=_prev_args,
            metadata=_prev_meta,
            session_file=session_file if isinstance(session_file, str) else None,
            fix_comments=bool(result.get("fix_comments")),
            model_id=model or "",
            effort=effort or "",
            session_type=action)
        if rid:
            result["run_id"] = rid
        _print_result(result, json_output)
        if sys.stdin.isatty():
            # "cd" for the user: replace this process with their shell in the
            # worktree; the printed harness command is theirs to run.
            backend.cd_worktree(worktree or fallback_dir)
            shell = os.environ.get("SHELL") or "/bin/sh"
            os.execvpe(shell, [shell], _env.merged_env(env_path))
        return
    run_id: int | None = None
    db = _sq.db_path()
    session_path = session_file or ""
    if run_key and is_exec:
        # Atomic one-harness-per-worktree lock: claim first, inside the same
        # flock that records it; launch only when we own the slot. A live
        # record (pid alive) fails here instead of spawning a second run.
        blocker = store.record_harness_run(run_key, harness_name, worktree or fallback_dir)
        if blocker is not None:
            _fail(f"worktree {worktree or fallback_dir} already has a live harness "
                  f"({blocker['harness']}, pid {blocker['pid']}) — wait for it to "
                  "finish or kill it", 1)
    # Every real launch gets a transcript path: explicit --session-file wins,
    # otherwise generate one under runs/<harness>/<branch>/<action>/.
    # The parent dir is created; the file itself must NOT be pre-touched.
    # Pre-cutover (no state.db) there is no runs row — the dir alone still
    # scopes the transcript location.
    branch = str(result.get("branch", "") or "")
    reuse_run_id = result.get("reuse_run_id")
    rescoped_launch = (session_path if reuse_run_id
                       else _rescope_session_path(session_path, harness_name, branch, action))
    if rescoped_launch != session_path:
        session_path = rescoped_launch
        if isinstance(session_file, str):
            session_file = rescoped_launch
    if not session_path:
        session_path = str(_sq.session_file_path(_sq.gen_session_id(),
                                                 harness_name, branch=branch or None,
                                                 session_type=action))
    Path(session_path).parent.mkdir(parents=True, exist_ok=True)
    if isinstance(session_file, str) and session_file != session_path and branch:
        # Report the rescoped path back so run summaries / resume buttons
        # carry the branch-scoped path from the very first run.
        result["session_file"] = session_path
    # Transcript chain head: a launch continuing an already-recorded transcript
    # (pinned --session-file adopted from a preview, or a fix-continue reuse)
    # links back to that transcript's first run. Exact file_path first — a
    # harness-minted filename never matches its stem — then the legacy stem.
    stype = action
    chain_root: int | None = None
    explicit_continued = result.get("continued_from_run_id")
    if explicit_continued is not None:
        try:
            chain_root = int(explicit_continued)
        except (TypeError, ValueError):
            chain_root = None
    anchor = None
    if chain_root is None and db.exists() and session_path:
        if reuse_run_id is not None:
            try:
                anchor = _sq.get_run(db, int(reuse_run_id),
                                     include_deleted_worktrees=True)
            except Exception:
                anchor = None
        if anchor is None:
            try:
                anchor = (_sq.run_by_file_path(db, session_path,
                                               include_deleted_worktrees=True)
                          or _sq.run_by_file_stem(db, Path(session_path).stem,
                                                  include_deleted_worktrees=True))
            except Exception:
                anchor = None
        if anchor is not None:
            try:
                root = (_sq.transcript_root_run(
                    db, str(anchor.get("file_path") or ""),
                    include_deleted_worktrees=True) or anchor)
            except Exception:
                root = anchor
            chain_root = int(root["id"])
    # The launch owns one runs row: state='running' until the execution
    # reports back (a 'finished' default would hide it from
    # latest_review_run, which skips running rows for fix-continue).
    # Every row this launch writes (the launch itself and its headless
    # validation attempts) carries the worktree ref when the key is a
    # recorded link, so transcript GC can attribute and purge them all.
    wt_ref: str | None = None
    if run_key and db.exists():
        try:
            from . import store as _store2
            linked = run_key in _store2.load_links(include_inactive=True,
                                                  include_deleted=True)
            wt_ref = run_key if linked else None
        except Exception:
            wt_ref = None
    adopt_id = _ADOPT_RUN_ID.get()
    if adopt_id is not None:
        _ADOPT_RUN_ID.set(None)
    if adopt_id and db.exists():
        try:
            _sq.adopt_run(
                db, adopt_id,
                harness_name=harness_name,
                prompt=prompt,
                file_path=session_path,
                session_type=stype,
                metadata=result.get("session_metadata"),
                worktree_ref=wt_ref,
                continued_from_run_id=chain_root,
                model_id=model or "",
                effort=effort or "",
            )
            run_id = adopt_id
        except Exception as e:
            eprint(f"warning: adopt_run failed: {e}")
            run_id = None
    elif (run_key or _msg_id) and db.exists():
        try:
            _run_cmd, _run_args = _resolve_run_command_args(
                str(result.get("command", harness_name)),
                run_key or (f"msg:{_msg_id}" if _msg_id else ""),
                harness_name=harness_name,
                model=model,
                effort=effort,
                terminal=terminal,
                acp=acp,
                launch=launch,
                fix_comments=bool(result.get("fix_comments")),
            )
            run_id = _sq.insert_run(
                db, _run_cmd, _run_args,
                None,
                worktree_ref=wt_ref,
                harness_name=harness_name,
                initiator_command=_run_cmd,
                prompt=prompt, file_path=session_path,
                session_type=stype,
                metadata=result.get("session_metadata"),
                state="running",
                continued_from_run_id=chain_root,
                model_id=model or "",
                effort=effort or "")
        except Exception as e:
            # Post-cutover insert failure: launch continues, warn only.
            # No transcript file is pre-created, so there is nothing to clean up.
            eprint(f"warning: run record failed: {e}")
            run_id = None
            session_path = session_file or ""
    if (_msg_id or _is_orchestrator_session) and db.exists():
        _web_rid_s = (os.environ.get("WORKAGENT_RUN_ID") or "").strip()
        if _web_rid_s.isdigit() and int(_web_rid_s) > 0 and int(_web_rid_s) != (run_id or 0):
            try:
                _parent_meta: dict = {}
                if _msg_id:
                    _parent_meta["message_id"] = _msg_id
                    if worktree or fallback_dir:
                        _parent_meta["workdir"] = worktree or fallback_dir
                if _is_orchestrator_session:
                    _parent_meta["orchestrator_agent"] = True
                if _parent_meta:
                    _sq.set_run_metadata(db, int(_web_rid_s), _parent_meta)
                if _msg_id and session_path:
                    _p_row = _sq.get_run(db, int(_web_rid_s), include_deleted_worktrees=True)
                    if _p_row and not str(_p_row.get("file_path") or ""):
                        _sq.set_run_file_path(db, int(_web_rid_s), session_path)
            except Exception:
                pass
    if run_id and not (os.environ.get("WORKAGENT_FLOW_ID") or "").strip():
        store.link_active_pipeline_item(run_id=int(run_id), only_if_unset=True)
    if run_id and not result.get("session_file") and session_path:
        # First-run command with no minted transcript yet: report the pinned
        # scope path so callers carry the full path from the very first run
        # and reuse it for future runs of the same transcript.
        result["session_file"] = session_path
    # The harness mints its own transcript or mirrors it after start, so
    # the pre-launch guessed path is only a scope hint.
    # Headless (blocking): daemon watcher thread records the minted file
    # ASAP during the run. Interactive (execvp, never returns): exec goes
    # through the watch-and-exec shim, which watches then execs the harness
    # — same UX, full path in DB seconds after start. Terminal spawns detach
    # (return instantly): no watcher; metadata carries the scope dir.
    scope_dir = Path(session_path).parent if session_path else None
    before = _sq.newest_transcript(scope_dir) if scope_dir is not None else None
    stop_watch = (_watch_minted_transcript(db, scope_dir, before, run_id, result,
                                           harness_name=harness_name,
                                           workdir=worktree or fallback_dir,
                                           session_file=session_path)
                  if no_tty and run_id and getattr(harness, "watches_headless", True) else None)
    watch = ({"run_id": run_id,
              "scope_dir": str(scope_dir) if scope_dir else "",
              "before": str(before) if before else "",
              "session_file": session_path}
             if not no_tty and run_id else None)
    _prev_parent_env = os.environ.get("WORKAGENT_PARENT_RUN_ID")
    _set_parent_env = False
    _prev_orch_env = os.environ.get("WORKAGENT_ORCHESTRATOR_URI")
    _set_orch_env = False
    _prev_msg_env: str | None = None
    _prev_wt_env = os.environ.get("WORKAGENT_WORKTREE_REF")
    _set_wt_env = False
    started_mono = time.monotonic()
    try:
        _prev_msg_env = os.environ.pop("WORKAGENT_MESSAGE_ID", None)
        if result.get("propagate_parent_run_id"):
            _parent_rid = str(run_id or os.environ.get("WORKAGENT_RUN_ID") or "").strip()
            if _parent_rid:
                os.environ["WORKAGENT_PARENT_RUN_ID"] = _parent_rid
                _set_parent_env = True
            _orch_uri = ""
            try:
                from .orchestrator_uri import (
                    format_orchestrator_uri as _fmt_orch_uri,
                    resolve_orchestrator_uri_from_run as _res_orch_uri,
                )

                if run_id:
                    _orch_uri = _res_orch_uri(int(run_id)) or ""
                if not _orch_uri:
                    from .acp_harness import OmpAcpHarness as _OmpH
                    from .agy_harness import AgyAcpHarness as _AgyH
                    from .gmd_harness import GmdHarness as _GmdH

                    _h_norm = (harness_name or "").strip().lower()
                    _smeta = result.get("session_metadata") if isinstance(result.get("session_metadata"), dict) else {}
                    if _h_norm == _OmpH.name and session_path:
                        _orch_uri = _fmt_orch_uri(_OmpH.name, "file", str(Path(session_path).resolve()))
                    elif _h_norm == _OmpH.name and result.get("resume_session_id"):
                        _orch_uri = _fmt_orch_uri(_OmpH.name, "session", str(result["resume_session_id"]))
                    elif _h_norm == _AgyH.name and _smeta.get("conversation_id"):
                        _orch_uri = _fmt_orch_uri(_AgyH.name, "conversation", str(_smeta["conversation_id"]))
                    elif _h_norm == _GmdH.name and str(_smeta.get("chat_url") or "").startswith("https://"):
                        _orch_uri = _fmt_orch_uri(_GmdH.name, "chat", str(_smeta["chat_url"]))
            except Exception:
                _orch_uri = ""
            if _orch_uri:
                os.environ["WORKAGENT_ORCHESTRATOR_URI"] = _orch_uri
                _set_orch_env = True
            if _parent_rid:
                from .gmd_harness import GmdHarness as _GmdH_ctx
                if (harness_name or "").strip().lower() == _GmdH_ctx.name:
                    _marker = f"WORKAGENT_PARENT_RUN_ID={_parent_rid}"
                    if _marker not in (prompt or ""):
                        _ctx_lines = [
                            "Orchestrator run context (export when running workagent commands via MCP shell):",
                            f"- export {_marker}",
                        ]
                        if _orch_uri:
                            _ctx_lines.append(f"- export WORKAGENT_ORCHESTRATOR_URI={shlex.quote(_orch_uri)}")
                        prompt = append_extra_prompt(prompt or "", "\n".join(_ctx_lines))
        _wt_ref = (
            str(wt_ref or "").strip()
            or str(result.get("worktree_ref") or "").strip()
            or (store.detect_worktree_ref(worktree) if worktree else "")
        )
        if _wt_ref:
            os.environ["WORKAGENT_WORKTREE_REF"] = _wt_ref
            _set_wt_env = True
        started_mono = time.monotonic()
        extra = _sflag(session_path or "") or None
        _launch_kw: dict = {}
        if timeout_s is not None:
            _launch_kw["timeout_s"] = timeout_s
        exit_code = 0
        validation = None
        last_output = ""

        def _on_acp_session_id(sid: str) -> None:
            result["acp_session_id"] = sid
            if run_id and db.exists():
                try:
                    _sq.set_run_metadata(db, run_id, {"acp_session_id": sid})
                except Exception:
                    pass

        if no_tty:
            import tempfile
            from . import cli_validate as _cv, harness_summary as _hs

            current_path = session_path

            def run_once(attempt_prompt):
                nonlocal current_path
                if mode == "acp":
                    code = harness.launch_acp(
                        attempt_prompt, worktree or fallback_dir,
                        model=model, effort=effort,
                        session_file=current_path or None,
                        env_file=str(env_path) if env_path else None,
                        timeout_s=timeout_s,
                        input_stream=None,
                        no_tty=True,
                        resume_session_id=result.get("resume_session_id") or None,
                        resume_context=result.get("resume_context") or None,
                        on_session_id=_on_acp_session_id,
                    )
                    if current_path and Path(current_path).is_file():
                        result["session_file"] = current_path
                        if run_id:
                            _sq.set_run_file_path(db, run_id, current_path)
                    text = (harness.extract_last_assistant_text(current_path, max_chars=None)
                            if current_path else "")
                    return {"exit_code": code, "transcript": text,
                            "transcript_path": current_path}
                flags = _sflag(current_path or "")

                from .action_stream import (
                    ActionStreamTailer as _ActionStreamTailer,
                    actions_file_for_session as _actions_file_for_session,
                    format_action_cli_line as _format_action_cli_line,
                )

                _cli_progress = (
                    not json_output
                    and not (os.environ.get("WORKAGENT_RUN_DIR") or "").strip()
                    and not (os.environ.get("WORKAGENT_RUN_ID") or "").strip()
                )

                def _on_action_cli(ev: dict[str, str]) -> None:
                    eprint(_format_action_cli_line(ev))

                from .gmd_harness import GmdHarness as _GmdH_as

                action_tailer = _ActionStreamTailer(
                    harness_name,
                    db_path=db if db.exists() else None,
                    run_id=run_id,
                    workdir=worktree or fallback_dir,
                    session_file=current_path or "",
                    scope_dir=scope_dir,
                    before=before,
                    events_file=(
                        _actions_file_for_session(current_path)
                        if harness_name == _GmdH_as.name and current_path
                        else ""
                    ),
                    metadata=result.get("session_metadata") if isinstance(result.get("session_metadata"), dict) else None,
                    on_event=_on_action_cli if _cli_progress else None,
                )

                def on_cid(cid: str) -> None:
                    nonlocal _set_orch_env
                    action_tailer.set_conversation_id(cid)
                    meta_update = {"conversation_id": cid}
                    if isinstance(cid, str) and cid.startswith(("http://", "https://")):
                        meta_update["chat_url"] = cid
                    result.setdefault("session_metadata", {}).update(meta_update)
                    if db.exists():
                        targets: list[int] = []
                        if run_id:
                            targets.append(int(run_id))
                        if result.get("propagate_parent_run_id") or not run_id or _msg_id:
                            _env_rid = (os.environ.get("WORKAGENT_RUN_ID") or "").strip()
                            if _env_rid.isdigit() and int(_env_rid) > 0 and int(_env_rid) not in targets:
                                targets.append(int(_env_rid))
                        for _tid in targets:
                            try:
                                _sq.set_run_metadata(db, _tid, meta_update)
                            except Exception:
                                pass
                    if result.get("propagate_parent_run_id") and isinstance(cid, str) and cid:
                        try:
                            from .agy_harness import AgyAcpHarness as _AgyH_live
                            from .gmd_harness import GmdHarness as _GmdH_live
                            from .orchestrator_uri import format_orchestrator_uri as _fmt_live_uri
                            _live_uri = ""
                            if cid.startswith("https://"):
                                _live_uri = _fmt_live_uri(_GmdH_live.name, "chat", cid)
                            elif (harness_name or "").strip().lower() == _AgyH_live.name:
                                _live_uri = _fmt_live_uri(_AgyH_live.name, "conversation", cid)
                            if _live_uri:
                                os.environ["WORKAGENT_ORCHESTRATOR_URI"] = _live_uri
                                _set_orch_env = True
                        except Exception:
                            pass
                    result["session_file"] = current_path

                action_tailer.start()
                try:
                    code = backend.launch(harness_name, attempt_prompt, worktree or fallback_dir,
                                          True, _HARNESS_ARGS + flags,
                                          env_file=str(env_path) if env_path else None,
                                          watch=None,
                                          session_file=current_path,
                                          on_conversation_id=on_cid,
                                          model=model, effort=effort,
                                          resolved=True,
                                          **_launch_kw)
                finally:
                    minted_post = _sq.newest_transcript(scope_dir) if scope_dir is not None else None
                    if minted_post is not None and minted_post != before:
                        action_tailer.set_session_file(str(minted_post))
                    action_tailer.stop()
                minted = _sq.newest_transcript(scope_dir) if scope_dir is not None else None
                if minted is not None and minted != before:
                    current_path = str(minted)
                if current_path and Path(current_path).is_file():
                    result["session_file"] = current_path
                    if run_id:
                        _sq.set_run_file_path(db, run_id, current_path)
                    if _msg_id:
                        _w_rid = (os.environ.get("WORKAGENT_RUN_ID") or "").strip()
                        if _w_rid.isdigit() and int(_w_rid) > 0 and int(_w_rid) != (run_id or 0):
                            try:
                                _sq.set_run_file_path(db, int(_w_rid), current_path)
                            except Exception:
                                pass
                text = harness.extract_last_assistant_text(current_path, max_chars=None) if current_path else ""
                return {"exit_code": code, "transcript": text,
                        "transcript_path": current_path}

            judge_invoked = False

            def run_judge(judge_prompt):
                nonlocal judge_invoked
                judge_invoked = True
                with tempfile.TemporaryDirectory(prefix="workagent-judge-") as directory:
                    judge_path = str(Path(directory) / "judge.jsonl")
                    flags = harness.session_file_flag(judge_path)
                    # Bare judge session: cheap model, no skills/tools/rules/
                    # context (judge_argv) — prompt carries everything inline.
                    eprint("--- validation: judge ---")
                    try:
                        code = backend.launch(harness_name, judge_prompt, directory,
                                              True, _HARNESS_ARGS + harness.judge_argv + flags,
                                              env_file=str(env_path) if env_path else None,
                                              watch=None,
                                              session_file=judge_path,
                                              **_launch_kw)
                    finally:
                        eprint("--- end validation: judge ---")
                    target = (Path(judge_path)
                              if (Path(judge_path).is_file() and Path(judge_path).stat().st_size > 0)
                              else (_sq.newest_transcript(Path(directory)) if Path(directory).is_dir() else None))
                    if code != 0 or target is None:
                        raise RuntimeError(f"judge failed (exit {code}) or produced no transcript")
                    return harness.extract_last_assistant_text(str(target), max_chars=None)

            h_max_retries = getattr(harness, "max_headless_retries", lambda: None)()
            _val_kw: dict = {}
            if h_max_retries is not None:
                _val_kw["max_retries"] = h_max_retries
            validation = _cv.validate_headless(
                worktree=worktree or fallback_dir, branch=branch, prompt=prompt,
                session_type=stype, run_once=run_once,
                run_judge=run_judge if needs_judge else None,
                run_db=db if db.exists() else None,
                # The attempt counter belongs to the transcript, not to this
                # invocation's fresh row: key it on the chain head so a
                # WAITING resume continues where validation stopped. A new
                # transcript has no chain yet — its fresh row is the head.
                run_id=chain_root or run_id,
                harness_name=harness_name,
                **_val_kw)
            verdict = validation["verdict"]
            exit_code = 2 if verdict == "WAITING_USER_RESPONSE" else (
                0 if verdict in ("JOB_DONE", "INTENTIONALLY_UNCOMMITTED_CHANGES") else 1)
            v_runs = validation.get("runs") or []
            last_output = str(v_runs[-1].get("output") or "") if v_runs else ""
            if run_id and db.exists():
                try:
                    _sq.set_run_validation(db, run_id, {
                        "verdict": verdict,
                        "attempts": validation.get("attempts", len(v_runs)),
                        "runs": v_runs,
                    })
                    _sq.update_run(db, run_id,
                                   output=[f"harness command: {full_cmd}", last_output],
                                   append=True)
                    ev_batch = [
                        {"stream": "system", "kind": "command",
                         "payload": f"harness command: {full_cmd}"},
                    ]
                    if last_output and not _sq.has_run_stdout_event(db, run_id):
                        for ln in last_output.splitlines():
                            ev_batch.append({
                                "stream": "stdout",
                                "kind": "response",
                                "payload": ln,
                            })
                    judge_ran = judge_invoked or any(
                        isinstance(r, dict)
                        and isinstance(r.get("trace"), dict)
                        and r["trace"].get("phase") == "judge"
                        for r in v_runs
                    )
                    if judge_ran:
                        ev_batch.append(
                            {"stream": "system", "kind": "validation",
                             "payload": f"validation: {verdict} (attempts={validation.get('attempts', len(v_runs))})"}
                        )
                    parent_env = (os.environ.get("WORKAGENT_PARENT_RUN_ID") or "").strip()
                    try:
                        parent_rid = int(parent_env) if parent_env else None
                    except ValueError:
                        parent_rid = None
                    if parent_rid and parent_rid != run_id:
                        _sq.append_run_events(
                            db, parent_rid,
                            [{**ev, "step_run_id": run_id} for ev in ev_batch],
                        )
                    else:
                        _sq.append_run_events(db, run_id, ev_batch)
                except Exception as e:
                    eprint(f"warning: run validation record failed: {e}")
        elif mode == "acp":
            exit_code = harness.launch_acp(
                prompt, worktree or fallback_dir,
                model=model, effort=effort,
                session_file=session_path or None,
                env_file=str(env_path) if env_path else None,
                timeout_s=timeout_s,
                input_stream=sys.stdin,
                no_tty=False,
                resume_session_id=result.get("resume_session_id") or None,
                resume_context=result.get("resume_context") or None,
                on_session_id=_on_acp_session_id,
            )
            if session_path and Path(session_path).is_file():
                result["session_file"] = session_path
                if run_id:
                    _sq.set_run_file_path(db, run_id, session_path)
        else:
            backend.launch(harness_name, prompt, worktree or fallback_dir, False,
                           (_HARNESS_ARGS + extra) if extra else _HARNESS_ARGS,
                           env_file=str(env_path) if env_path else None, watch=watch,
                           session_file=session_path,
                           model=model, effort=effort,
                           resolved=True,
                           **_launch_kw)
            minted = _sq.newest_transcript(scope_dir) if scope_dir is not None else None
            if minted is not None and minted != before and run_id:
                _sq.set_run_file_path(db, run_id, str(minted))
        if run_id:
            duration_ms = max(0, int((time.monotonic() - started_mono) * 1000))
            usage: dict = {}
            try:
                from . import harness_summary as _hs_fin
                usage = _hs_fin.extract_usage(result.get("session_file") or session_path)
            except Exception:
                usage = {}
            _sq.finish_run(
                db, run_id, "failed" if exit_code not in (0, 2) else "finished",
                exit_code=exit_code,
                duration_ms=duration_ms,
                model_id=model or str(usage.get("model_id") or "") or None,
                effort=effort or None,
                input_tokens=usage.get("input_tokens"),
                output_tokens=usage.get("output_tokens"),
                cached_tokens=usage.get("cached_tokens"),
                cost_usd=usage.get("cost_usd"),
            )
        if no_tty and run_key:
            _publish_headless_summary(
                result, json_output, harness_name=harness_name,
                suppress_stdout=bool(last_output),
            )

    except Exception:
        if run_id:
            try:
                duration_ms = max(0, int((time.monotonic() - started_mono) * 1000))
                _sq.finish_run(
                    db, run_id, "failed",
                    duration_ms=duration_ms,
                    model_id=model or None,
                    effort=effort or None,
                )
            except Exception:
                pass
        raise
    finally:
        _inv_cmd = str((result or {}).get("command") or "").strip() if isinstance(result, dict) else ""
        if run_key and _inv_cmd:
            try:
                from .cli_status import invalidate_pr_cache_for_worktree
                invalidate_pr_cache_for_worktree(run_key, _inv_cmd)
            except Exception:
                pass
        if _set_parent_env:
            if _prev_parent_env is None:
                os.environ.pop("WORKAGENT_PARENT_RUN_ID", None)
            else:
                os.environ["WORKAGENT_PARENT_RUN_ID"] = _prev_parent_env
        if _set_orch_env:
            if _prev_orch_env is None:
                os.environ.pop("WORKAGENT_ORCHESTRATOR_URI", None)
            else:
                os.environ["WORKAGENT_ORCHESTRATOR_URI"] = _prev_orch_env
        if _prev_msg_env is not None:
            os.environ["WORKAGENT_MESSAGE_ID"] = _prev_msg_env
        if _set_wt_env:
            if _prev_wt_env is None:
                os.environ.pop("WORKAGENT_WORKTREE_REF", None)
            else:
                os.environ["WORKAGENT_WORKTREE_REF"] = _prev_wt_env
        if stop_watch is not None:
            stop_watch.set()
        if run_key:
            store.clear_harness_run(run_key)
    _print_result(result, json_output)
    if exit_code:
        if exit_code == 2:
            eprint(f"waiting for user response: worktree {worktree or fallback_dir}; "
                   f"transcript {result.get('session_file', session_path)}")
            raise HarnessError(
                f"waiting for user response: worktree {worktree or fallback_dir}",
                exit_code=2)
        if validation is None:
            raise HarnessError(f"acp run failed (exit {exit_code})", exit_code=exit_code)
        eprint(f"headless validation failed: {validation['verdict']} "
               f"after {validation['attempts']} attempts")
        raise HarnessError(
            f"headless validation failed: {validation['verdict']} "
            f"after {validation['attempts']} attempts",
            exit_code=exit_code)


def _publish_headless_summary(result: dict, json_output: bool = False,
                              harness_name: str | None = None,
                              *, suppress_stdout: bool = False) -> None:
    """Print the run summary and post it to the linked issue (best effort).

    Headless runs only (no_tty): parses the last assistant text from the
    minted transcript, prints it to stdout (human, unless *suppress_stdout* is
    set because the harness already streamed it) or as result["summary"]
    (--json), and posts it to the worktree record's issue_url when present.
    Never raises; failures warn on stderr.
    """
    from . import issue_comments as _ic
    summary = ""
    try:
        session_file = str(result.get("session_file", "") or "")
        if session_file:
            h_name = harness_name or str(result.get("harness") or "") or store.default_harness()
            harness_obj = backend.get_harness(h_name)
            summary = harness_obj.extract_last_assistant_text(session_file)
    except Exception as e:
        eprint(f"warning: summary parse failed: {e}")
    if not summary:
        summary = (f"headless {result.get('command', 'harness')} run finished "
                   f"(branch {result.get('branch', '')}); no transcript summary.")
    if json_output:
        result["summary"] = summary
    elif not suppress_stdout:
        print(summary)
    key = str(result.get("key", "") or "")
    if not key:
        return
    try:
        entry = store.lookup_link(key) or {}
    except Exception as e:
        eprint(f"warning: link lookup failed for {key}: {e}")
        return
    issue_url = str(entry.get("issue_url", "") or "")
    if issue_url:
        _ic.post_issue_comment(issue_url, summary)


def _watch_minted_transcript(db, scope_dir, before, run_id, result,
                             harness_name: str | None = None,
                             workdir: str = "", session_file: str = ""):
    """Poll for the harness-minted transcript or conversation; record it ASAP.

    Returns a threading.Event the caller sets when the launch returns
    (stops the daemon). Never raises; all DB writes best-effort.
    Only started for blocking headless launches (returning control).
    """
    stop = threading.Event()
    if run_id is None:
        return stop

    h_name = harness_name or store.default_harness()
    harness_obj = backend.get_harness(h_name)

    def _poll() -> None:
        try:
            harness_obj.watch_transcript(
                workdir, scope_dir, before, run_id, db,
                result=result, session_file=session_file, launched_at=time.time(),
                stop_event=stop,
            )
        except Exception:
            pass

    t = threading.Thread(target=_poll, name="workagent-minted-watch",
                         daemon=True)
    t.start()
    return stop


def record_headless_attempt(key: str, command: str, args: list[str],
                            output: str, exit_code: int = 1,
                            harness_name: str = "",
                            session_file: str | None = None,
                            prompt: str = "",
                            metadata: dict | None = None,
                            fix_comments: bool = False) -> int | None:
    """Persist a failed-before-launch headless attempt as one run row.

    Pre-link failures (no worktree row for the key yet) persist too —
    runs carry no worktree FK, so the row survives with a dangling ref
    until the worktree is hard-deleted. Same ``harness command:`` output
    contract as previews. Never raises.
    """
    return record_preview_run(
        key, command, prompt, harness_name, output,
        exit_code=exit_code, args=args,
        metadata={**(metadata or {}), "origin": "headless-attempt"},
        session_file=session_file, fix_comments=fix_comments)


def record_preview_run(key: str, command: str, prompt: str,
                       harness_name: str, output: str,
                       exit_code: int | None = 0,
                       args: list[str] | None = None,
                       metadata: dict | None = None,
                       session_file: str | None = None,
                       fix_comments: bool = False,
                       model_id: str = "",
                       effort: str = "",
                       session_type: str | None = None,
                       state: str = "preview") -> int | None:
    """Persist a preview (no-launch) invocation as one run row.

    None pre-cutover (no state.db). Preview = transcript identity + full
    prompt stored, state='preview' — one row, no separate session entity.
    session_type is derived from the command + the *fix_comments*
    discriminator (`review --fix-comments` types as fix_comments, not
    review; unknown → NULL, never guessed). Never raises: warns to stderr
    so callers keep their own result flow.

    Contract: preview callers (start/review/terminal) MUST pass output
    starting with the literal ``harness command: `` prefix — the
    RunDetail parser and ``/api/runs/{id}/start-terminal`` only find the
    command through it. Bare-command output renders as terminal output
    after a reload.

    An explicit *session_file* (the web server's minted --session-file, or
    CLI --session-file) pins the transcript: the first run command already
    carries the full path and later runs of the same transcript reuse it.
    Without it file_path stays "" until the harness mints a transcript.
    A pinned path that already matches a run (fix-continue reusing the
    review transcript, a preview rerun) does not re-declare the transcript
    identity: only the invocation row is added, linked to that
    transcript's first run via ``continued_from_run_id`` — and that row
    carries the derived session_type too (it has none of its own) while
    the adopted row keeps its state (a finished review row must not flip
    back to preview). The invocation row still carries its own worktree
    attribution (worktree_ref, harness_name, initiator command, prompt):
    only the transcript identity (file_path) stays with the adopted row.
    """
    from . import store_sqlite as _sq
    try:
        db = _sq.db_path()
        if not db.exists():
            return None
        orig_key = key
        try:
            from . import store as _store
            if key and key not in _store.load_links(include_inactive=True,
                                                   include_deleted=True):
                # Dangling past ref (hard-deleted worktree): the ref no
                # longer names anything — persist unattached ('' ref).
                key = ""
        except Exception:
            pass
        meta = {"origin": "preview"}
        if metadata:
            meta.update(metadata)
        pinned = session_file if isinstance(session_file, str) and session_file else ""
        if args is not None:
            run_args = list(args)
        else:
            run_args = [orig_key] if orig_key else []
        stype = session_type if session_type is not None else _sq.derive_session_type(command, fix_comments)
        adopt_id = _ADOPT_RUN_ID.get()
        if adopt_id is not None:
            _ADOPT_RUN_ID.set(None)
        if adopt_id:
            try:
                adopt_file_path = pinned
                adopt_continued_from: int | None = None
                if pinned:
                    try:
                        existing = (_sq.run_by_file_path(db, pinned,
                                                         include_deleted_worktrees=True)
                                    or _sq.run_by_file_stem(db, Path(pinned).stem,
                                                            include_deleted_worktrees=True))
                    except Exception:
                        existing = None
                    if existing is not None and int(existing["id"]) != adopt_id:
                        try:
                            root = (_sq.transcript_root_run(
                                db, str(existing.get("file_path") or ""),
                                include_deleted_worktrees=True) or existing)
                        except Exception:
                            root = existing
                        adopt_file_path = ""
                        adopt_continued_from = int(root["id"])
                _sq.adopt_run(
                    db, adopt_id,
                    harness_name=harness_name,
                    prompt=prompt,
                    file_path=adopt_file_path,
                    session_type=stype,
                    metadata=meta,
                    worktree_ref=key or None,
                    continued_from_run_id=adopt_continued_from,
                    model_id=model_id or "",
                    effort=effort or "",
                )
                if output:
                    _sq.update_run(db, adopt_id, output=[output], append=True)
                return adopt_id
            except Exception as e:
                eprint(f"warning: adopt preview run failed: {e}")
        if pinned:
            try:
                existing = (_sq.run_by_file_path(db, pinned,
                                                 include_deleted_worktrees=True)
                            or _sq.run_by_file_stem(db, Path(pinned).stem,
                                                    include_deleted_worktrees=True))
            except Exception:
                existing = None
            if existing is not None:
                try:
                    root = (_sq.transcript_root_run(
                        db, str(existing.get("file_path") or ""),
                        include_deleted_worktrees=True) or existing)
                except Exception:
                    root = existing
                return _sq.insert_run(
                    db, command, run_args, exit_code,
                    worktree_ref=key or None, harness_name=harness_name,
                    initiator_command=command, prompt=prompt,
                    metadata=meta, state=state, session_type=stype,
                    continued_from_run_id=int(root["id"]),
                    output=[output],
                    model_id=model_id or "",
                    effort=effort or "")
        return _sq.insert_run(
            db, command, run_args, exit_code,
            worktree_ref=key or None, harness_name=harness_name,
            initiator_command=command, prompt=prompt, file_path=pinned,
            session_type=stype,
            metadata=meta, state=state, output=[output],
            model_id=model_id or "",
            effort=effort or "")
    except Exception as e:
        eprint(f"warning: preview run record failed: {e}")
        return None

def _run_watch_child_pty(
    argv: list[str],
    on_spawn=None,
    tail_limit: int = _WATCH_TAIL_BYTES,
) -> tuple[int, bytes]:
    """Run *argv* inside a PTY proxy, preserving TTY UX and capturing tail output."""
    import fcntl
    import pty
    import select
    import signal
    import termios
    import tty

    stdin_fd = sys.stdin.fileno()
    stdout_fd = sys.stdout.fileno()
    master_fd, slave_fd = pty.openpty()
    old_tty = None
    prev_handlers: dict[int, object] = {}
    proc: subprocess.Popen | None = None

    def _sync_winsize() -> None:
        try:
            ws = fcntl.ioctl(stdin_fd, termios.TIOCGWINSZ, b"\x00" * 8)
            fcntl.ioctl(master_fd, termios.TIOCSWINSZ, ws)
        except OSError:
            pass

    def _set_ctty() -> None:
        os.setsid()
        try:
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        except OSError:
            pass

    _sync_winsize()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
            preexec_fn=_set_ctty,
        )
    except OSError:
        try:
            os.close(slave_fd)
        except OSError:
            pass
        try:
            os.close(master_fd)
        except OSError:
            pass
        raise

    try:
        os.close(slave_fd)
    except OSError:
        pass

    if callable(on_spawn):
        on_spawn()

    def _handle_winch(_signum: int, _frame) -> None:
        _sync_winsize()
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGWINCH)
            except OSError:
                pass

    def _handle_term(signum: int, _frame) -> None:
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signum)
            except OSError:
                pass

    try:
        old_tty = termios.tcgetattr(stdin_fd)
        tty.setraw(stdin_fd)
    except OSError:
        old_tty = None

    for sig_name, handler in (("SIGWINCH", _handle_winch),
                              ("SIGTERM", _handle_term),
                              ("SIGHUP", _handle_term)):
        sig_obj = getattr(signal, sig_name, None)
        if sig_obj is None:
            continue
        try:
            prev_handlers[sig_obj] = signal.signal(sig_obj, handler)
        except (ValueError, OSError):
            pass

    tail = bytearray()
    stdin_open = True
    try:
        while True:
            rlist = [master_fd]
            if stdin_open:
                rlist.append(stdin_fd)
            try:
                ready, _, _ = select.select(rlist, [], [], 0.2)
            except InterruptedError:
                continue
            except OSError:
                break
            if master_fd in ready:
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                try:
                    _write_all(stdout_fd, chunk)
                except OSError:
                    pass
                tail.extend(chunk)
                if len(tail) > tail_limit * 2:
                    del tail[:-tail_limit]
            if stdin_fd in ready:
                try:
                    data = os.read(stdin_fd, 4096)
                except OSError:
                    data = b""
                if not data:
                    stdin_open = False
                else:
                    try:
                        _write_all(master_fd, data)
                    except OSError:
                        break
            if not ready and proc.poll() is not None:
                try:
                    r2, _, _ = select.select([master_fd], [], [], 0.05)
                    if master_fd in r2:
                        chunk = os.read(master_fd, 4096)
                        if chunk:
                            try:
                                _write_all(stdout_fd, chunk)
                            except OSError:
                                pass
                            tail.extend(chunk)
                            if len(tail) > tail_limit * 2:
                                del tail[:-tail_limit]
                            continue
                except OSError:
                    pass
                break
        rc = proc.wait()
        return int(rc), bytes(tail[-tail_limit:])
    finally:
        if old_tty is not None:
            try:
                termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_tty)
            except OSError:
                pass
        for sig_obj, prev in prev_handlers.items():
            try:
                signal.signal(sig_obj, prev)
            except (ValueError, OSError):
                pass
        try:
            os.close(master_fd)
        except OSError:
            pass


def _run_watch_child_piped(
    argv: list[str],
    on_spawn=None,
    tail_limit: int = _WATCH_TAIL_BYTES,
) -> tuple[int, bytes]:
    """Run *argv* with piped stdout/stderr, forwarding live output and capturing tail."""
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if callable(on_spawn):
        on_spawn()

    out_tail = bytearray()
    err_tail = bytearray()

    def _pump(src, dst, buf: bytearray) -> None:
        if src is None:
            return
        try:
            while True:
                chunk = src.read(4096)
                if not chunk:
                    break
                try:
                    raw_dst = getattr(dst, "buffer", None)
                    if raw_dst is not None:
                        raw_dst.write(chunk)
                        raw_dst.flush()
                    else:
                        dst.write(chunk.decode("utf-8", errors="replace"))
                        dst.flush()
                except Exception:
                    pass
                buf.extend(chunk)
                if len(buf) > tail_limit * 2:
                    del buf[:-tail_limit]
        finally:
            try:
                src.close()
            except OSError:
                pass

    t_out = threading.Thread(
        target=_pump, args=(proc.stdout, sys.stdout, out_tail),
        name="watch-stdout-pump", daemon=True,
    )
    t_err = threading.Thread(
        target=_pump, args=(proc.stderr, sys.stderr, err_tail),
        name="watch-stderr-pump", daemon=True,
    )
    t_out.start()
    t_err.start()
    try:
        rc = proc.wait()
    finally:
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
    captured = err_tail if err_tail else out_tail
    return int(rc), bytes(captured[-tail_limit:])


@app.command("watch-and-exec", hidden=True)
def watch_and_exec(
    run_id: int = typer.Option(..., "--run-id", help="Run row id to update."),
    harness: str = typer.Option("", "--harness", help="AI harness name (empty = default)."),
    workdir: str = typer.Option("", "--workdir", help="Working directory."),
    session_file: str = typer.Option("", "--session-file", help="Pinned session file path."),
    scope_dir: str = typer.Option("", "--scope-dir", help="Branch-scoped transcript dir to watch."),
    before: str = typer.Option("", "--before", help="Pre-launch newest transcript (empty = none)."),
    argv: list[str] = typer.Argument(..., help="Harness argv after --."),
) -> None:
    """Watch transcript, run *argv*, and finalize the SQLite run row on exit.

    Hidden shim: detached `--terminal` and interactive launches route through
    here so the minted transcript lands in SQLite ASAP and the real exit code
    and failure output tail are recorded when the inner harness exits (#406).
    """
    from . import store_sqlite as _sq
    harness_name = harness or store.default_harness()
    w_dir = workdir or os.getcwd()
    scope = Path(scope_dir) if scope_dir else None
    before_p = Path(before) if before else None
    harness_obj = backend.get_harness(harness_name)
    db = _sq.db_path()

    if run_id and run_id > 0 and db.exists():
        try:
            _sq.mark_run_running(db, run_id)
        except Exception:
            pass

    stop_event = threading.Event()
    watcher_holder: list[threading.Thread | None] = [None]
    action_tailer_holder: list[object | None] = [None]

    def _start_watcher() -> None:
        if watcher_holder[0] is not None:
            return
        launched_at = time.time()

        def _watch() -> None:
            try:
                harness_obj.watch_transcript(
                    w_dir, scope, before_p, run_id, db,
                    session_file=session_file, launched_at=launched_at,
                    stop_event=stop_event,
                )
            except Exception:
                pass

        t = threading.Thread(target=_watch, name="workagent-watch-thread", daemon=True)
        watcher_holder[0] = t
        t.start()

        if run_id and run_id > 0 and db.exists():
            try:
                from .action_stream import (
                    ActionStreamTailer as _ActionStreamTailer,
                    actions_file_for_session as _actions_file_for_session,
                )
                row_meta: dict | None = None
                try:
                    row = _sq.get_run(db, run_id, include_deleted_worktrees=True)
                    if isinstance((row or {}).get("metadata"), dict):
                        row_meta = row["metadata"]
                except Exception:
                    row_meta = None
                from .gmd_harness import GmdHarness as _GmdH_wae

                at = _ActionStreamTailer(
                    harness_name,
                    db_path=db,
                    run_id=run_id,
                    workdir=w_dir,
                    session_file=session_file,
                    scope_dir=scope,
                    before=before_p,
                    events_file=(
                        _actions_file_for_session(session_file)
                        if harness_name == _GmdH_wae.name and session_file
                        else ""
                    ),
                    metadata=row_meta,
                    launched_at=launched_at,
                    on_event=None,  # Never write to interactive terminal TTY.
                )
                at.start()
                action_tailer_holder[0] = at
            except Exception:
                pass

    rc = 1
    captured_tail = b""
    spawn_error = ""
    try:
        if not argv:
            spawn_error = "watch-and-exec requires a command after --"
            eprint(f"error: {spawn_error}")
            rc = 2
        elif os.name == "posix" and _is_real_tty(sys.stdin) and _is_real_tty(sys.stdout):
            rc, captured_tail = _run_watch_child_pty(list(argv), on_spawn=_start_watcher)
        else:
            rc, captured_tail = _run_watch_child_piped(list(argv), on_spawn=_start_watcher)
    except KeyboardInterrupt:
        rc = 130
    except OSError as exc:
        rc = 127 if isinstance(exc, FileNotFoundError) else 1
        spawn_error = f"failed to execute {argv[0]}: {exc}"
        eprint(f"error: {spawn_error}")
    finally:
        stop_event.set()
        wt = watcher_holder[0]
        if wt is not None:
            wt.join(timeout=1.0)
        at = action_tailer_holder[0]
        if at is not None:
            try:
                at.stop(timeout=1.5)  # type: ignore[union-attr]
            except Exception:
                pass
        if run_id and run_id > 0 and db.exists():
            try:
                if rc != 0:
                    tail_lines = _clean_captured_tail(captured_tail)
                    failure_lines: list[str] = [f"terminal harness exited with code {rc}"]
                    if spawn_error:
                        failure_lines.append(spawn_error)
                    failure_lines.extend(tail_lines)
                    _sq.update_run(
                        db, run_id, exit_code=rc,
                        output=failure_lines, append=True,
                    )
                    _sq.finish_run(
                        db, run_id, "failed",
                        exit_code=rc, failure_phase="harness",
                    )
                else:
                    _sq.finish_run(db, run_id, "finished", exit_code=0)
            except Exception:
                pass
    if rc != 0:
        raise typer.Exit(rc)

@app.command("_terminal-wrap", hidden=True,
              context_settings={"allow_extra_args": True,
                                "ignore_unknown_options": True})
def terminal_wrap_cmd(
    ctx: typer.Context,
    flow_id: int = typer.Option(..., "--flow-id", help="Parent flow id."),
    step: int = typer.Option(..., "--step", help="0-indexed flow step index."),
    run_id: int = typer.Option(0, "--run-id", help="SQLite step run id."),
    sentinel: str = typer.Option(..., "--sentinel", help="Sentinel JSON path."),
    parent_pid: int = typer.Option(0, "--parent-pid", help="Waiting parent flow-run PID."),
    parent_ticks: Optional[int] = typer.Option(None, "--parent-ticks", help="Waiting parent process start ticks."),
    total_steps: int = typer.Option(0, "--total-steps", help="Total steps in flow."),
    next_step_kind: str = typer.Option("", "--next-step-kind", help="Next step kind label."),
    auto_continue: bool = typer.Option(False, "--auto-continue", help="Continue without TTY prompt."),
    tmux: bool = typer.Option(False, "--tmux", help="Wrap inner command in a named tmux session."),
    harness: str = typer.Option("", "--harness", help="Harness name."),
    key: str = typer.Option("", "--key", help="Worktree link key."),
    ref: str = typer.Option("", "--ref", help="Original launch ref."),
) -> None:
    """Run an interactive terminal flow step and write a completion sentinel."""
    from .flow_terminal import run_terminal_wrap as _run_wrap
    inner = list(ctx.args or [])
    if inner and inner[0] == "--":
        inner = inner[1:]
    raise SystemExit(
        _run_wrap(
            flow_id=flow_id,
            step_index=step,
            run_id=run_id,
            sentinel=Path(sentinel),
            parent_pid=parent_pid,
            parent_ticks=parent_ticks,
            inner_argv=inner,
            next_step_kind=next_step_kind,
            total_steps=total_steps,
            auto_continue=auto_continue,
            use_tmux=tmux,
            harness=harness,
            key=key,
            ref=ref,
        )
    )


@app.command("_run-supervised", hidden=True,
              context_settings={"allow_extra_args": True,
                                "ignore_unknown_options": True})
def run_supervised_cmd(
    ctx: typer.Context,
    run_dir: str = typer.Option(..., "--run-dir", help="Run state dir."),
    run_id: int = typer.Option(0, "--run-id", help="SQLite runs.id for DB event streaming."),
) -> None:
    """Detach *argv* so it survives serve restarts; log + record exit.

    Hidden shim: `web_runs._spawn` runs through here for every /api/runs
    child. The supervisor double-detaches (setsid + own group), streams
    child output to output.log, and writes pid/exit_code files.
    """
    from pathlib import Path as _Path
    from .run_supervised import run_supervised as _run
    child = [a for a in (ctx.args or []) if a != "--"]
    raise SystemExit(_run(_Path(run_dir), child, run_id=run_id))
