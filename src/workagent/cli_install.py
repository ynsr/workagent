"""Per-repo local install command (`workagent install <repo>`).

Pulls the repo's default branch (--ff-only), runs optional
`repos.commands["release"]` (or executable `./release.sh` fallback, unless
`--no-release`), and runs `repos.commands["install"]` in the repo root under
`SequentialStepLock`, with env.sh sourcing, timeout enforcement, `runs` table
persistence, and deferred `workagent service restart` support for
self-reinstalling `workagent` cleanly from inside `workagent serve`.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

import typer

from . import flow_lock as _flock
from . import release_gates as _gates
from . import release_util as _rutil
from . import repos_release as _rrel
from . import store
from .cli_core import (
    EXIT_GENERAL,
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _init_completions,
    _print_result,
    app,
    eprint,
)
from .errors import HarnessError, run_cmd

_COMP = _init_completions()
_complete_repos = _COMP["repos"]

DEFAULT_INSTALL_TIMEOUT = "10m"
DEFER_RESTART_ENV = "WORKAGENT_DEFER_SERVICE_RESTART"
DEFER_RESTART_FILE_ENV = "WORKAGENT_DEFER_RESTART_FILE"
_DEFERRED_RESTART_DELAY_S = 2


def _env_run_id(name: str) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        v = int(raw)
        return v if v > 0 else 0
    except ValueError:
        return 0


def _resolve_registered_repo(target: str) -> tuple[str, dict]:
    """Resolve *target* (registered name or path) to ``(repo_name, repo_entry)``."""
    registry = store.load_repos()
    if target in registry:
        return target, registry[target]
    try:
        resolved = Path(target).expanduser().resolve()
    except OSError:
        resolved = None
    if resolved is not None:
        for rname, info in registry.items():
            try:
                if Path(str(info.get("path") or "")).expanduser().resolve() == resolved:
                    return rname, info
            except OSError:
                continue
    _fail(f"unknown repo: {target}", EXIT_USAGE)
    raise AssertionError("unreachable")


def _schedule_deferred_service_restart(delay_s: int = _DEFERRED_RESTART_DELAY_S) -> bool:
    """Spawn a detached process to run `workagent service restart` after *delay_s*.

    Used when `install.sh` deferred its inline restart via
    `WORKAGENT_DEFER_SERVICE_RESTART=1` so the in-flight `runs` (and parent
    `flow`) DB rows finalize cleanly before `workagent serve` restarts.
    """
    exe = shutil.which("workagent")
    restart_cmd = (
        f"{shlex.quote(exe)} service restart"
        if exe
        else f"{shlex.quote(sys.executable)} -m workagent service restart"
    )
    script = f"sleep {int(max(1, delay_s))} && {restart_cmd}"
    try:
        subprocess.Popen(
            ["/bin/sh", "-c", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        eprint(f"scheduled deferred workagent service restart in {delay_s}s")
        return True
    except OSError as exc:
        eprint(f"warning: failed to schedule deferred service restart: {exc}")
        return False


def _verify_clean_default_checkout(repo_name: str, repo_path: Path, default_branch: str) -> str:
    """Ensure *repo_path* is on *default_branch* (when set) and has a clean working tree."""
    if not repo_path.is_dir():
        raise HarnessError(f"repo path missing: {repo_path}", exit_code=EXIT_GENERAL)
    branch = (run_cmd("git", "-C", str(repo_path), "branch", "--show-current", echo=False) or "").strip()
    if not branch:
        raise HarnessError(
            f"repo {repo_name} is in detached HEAD state — checkout {default_branch or 'your default branch'} first",
            exit_code=EXIT_GENERAL,
        )
    if default_branch and branch != default_branch:
        raise HarnessError(
            f"repo {repo_name} is on branch {branch!r}, expected default branch {default_branch!r} "
            f"— switch to {default_branch!r} before installing",
            exit_code=EXIT_GENERAL,
        )
    dirty = _rrel._dirty_files(str(repo_path))
    if dirty:
        preview = ", ".join(dirty[:5])
        more = f" (+{len(dirty) - 5} more)" if len(dirty) > 5 else ""
        raise HarnessError(
            f"repo {repo_name} has uncommitted changes: {preview}{more}",
            exit_code=EXIT_GENERAL,
        )
    return branch


def _resolve_release_command(info: dict, repo_path: Path, no_release: bool) -> str:
    """Resolve optional release script: commands['release'] or executable ./release.sh fallback."""
    if no_release:
        return ""
    configured = str(((info.get("commands") or {}).get("release") or "")).strip()
    if configured:
        return configured
    from . import repos as _repos
    return _repos.detect_release_command(repo_path) or ""


def run_install(
    repo: str,
    *,
    no_pull: bool = False,
    no_release: bool = False,
    timeout: str = DEFAULT_INSTALL_TIMEOUT,
    env_file: str | None = None,
    dry_run: bool = False,
    yes: bool = False,
    json_output: bool = False,
    allow_prompt: bool = True,
    skip_run_insert: bool = False,
    acquire_lock: bool = True,
    schedule_deferred_restart: bool = True,
) -> dict:
    """Core install runner shared by `workagent install` and `flow` install steps."""
    repo_name, info = _resolve_registered_repo(repo)
    install_cmd = str(((info.get("commands") or {}).get("install") or "")).strip()
    if not install_cmd:
        _fail(
            f"{repo_name}: no install command configured "
            f"(run `workagent repo update {repo_name} --install-cmd \"./install.sh\"`)",
            EXIT_USAGE,
        )
    timeout_s = _rutil.parse_duration(timeout)
    repo_path = Path(str(info.get("path") or "")).expanduser()
    default_branch = str(info.get("default_branch") or "").strip()
    release_cmd = _resolve_release_command(info, repo_path, no_release)

    if dry_run:
        return {
            "dry_run": True,
            "repo": repo_name,
            "path": str(repo_path),
            "default_branch": default_branch,
            "pull": not no_pull,
            "release_command": release_cmd or None,
            "skip_release": no_release,
            "command": install_cmd,
            "timeout": timeout,
            "timeout_s": timeout_s,
        }

    if not yes:
        if allow_prompt and sys.stdin.isatty():
            run_desc = f"`{release_cmd}` then `{install_cmd}`" if release_cmd else f"`{install_cmd}`"
            action_desc = f"pull {default_branch or 'default branch'} and run {run_desc}" if not no_pull else f"run {run_desc}"
            if not typer.confirm(f"Install {repo_name} ({action_desc})?"):
                raise typer.Exit(EXIT_USAGE)
        else:
            _fail("non-interactive install requires --yes (or preview with --dry-run)", EXIT_USAGE)

    from . import store_sqlite as _sq
    db = _sq.db_path()
    rid = 0
    owns_run = False
    flow_id = _env_run_id("WORKAGENT_FLOW_ID") or None
    parent_run_id = _env_run_id("WORKAGENT_PARENT_RUN_ID") or None
    raw_step = (os.environ.get("WORKAGENT_STEP_INDEX") or "").strip()
    step_index = int(raw_step) if raw_step.isdigit() else None
    cli_args = [repo_name]
    if no_pull:
        cli_args.append("--no-pull")
    if no_release:
        cli_args.append("--no-release")
    if timeout != DEFAULT_INSTALL_TIMEOUT:
        cli_args += ["--timeout", timeout]
    if env_file:
        cli_args += ["--env-file", env_file]
    initial_meta = {
        "repo": repo_name,
        "path": str(repo_path),
        "default_branch": default_branch,
        "release_command": release_cmd or None,
        "skip_release": no_release,
        "command": install_cmd,
        "pull": not no_pull,
    }
    if skip_run_insert:
        step_rid = _env_run_id("WORKAGENT_STEP_RUN_ID")
        if step_rid and db.exists():
            rid = step_rid
            try:
                _sq.set_run_metadata(db, rid, initial_meta)
            except Exception:
                rid = 0
    else:
        web_rid = _env_run_id("WORKAGENT_RUN_ID")
        if web_rid and db.exists():
            rid = web_rid
            try:
                _sq.set_run_metadata(db, rid, initial_meta)
            except Exception:
                rid = 0
        if not rid:
            _sq.init_db(db)
            rid = _sq.insert_run(
                db, "install", cli_args, None,
                state="running", worktree_ref=None,
                initiator_command="install", session_type="install",
                metadata=initial_meta,
                flow_id=flow_id, parent_run_id=parent_run_id, step_index=step_index,
            )
            owns_run = True

    deferred_restart = False
    marker_fd, marker_raw = tempfile.mkstemp(prefix="workagent-defer-restart-")
    os.close(marker_fd)
    marker_path = Path(marker_raw)
    try:
        marker_path.unlink(missing_ok=True)
        with _flock.SequentialStepLock() as seq_lock:
            if acquire_lock:
                try:
                    lock_scope = str(repo_path.resolve())
                except OSError:
                    lock_scope = repo_name
                seq_lock.acquire(
                    lock_scope,
                    on_wait=lambda scope: eprint(f"waiting for sequential repo lock ({scope})…"),
                    on_acquired=lambda scope: eprint(f"acquired sequential repo lock ({scope})"),
                )
            branch = _verify_clean_default_checkout(repo_name, repo_path, default_branch)
            pull_result: dict | None = None
            if not no_pull:
                eprint(f"pulling {repo_name} ({branch})…")
                pull_result = _rrel.pull_repo(repo_name)
            release_cmd = _resolve_release_command(info, repo_path, no_release)
            resolved_rel = release_cmd or None
            if rid and resolved_rel != initial_meta.get("release_command"):
                initial_meta["release_command"] = resolved_rel
                try:
                    _sq.set_run_metadata(db, rid, initial_meta)
                except Exception:
                    pass
            release_ran = False
            if release_cmd:
                eprint(f"running release for {repo_name} ({release_cmd})…")
                _gates.run_repo_command(
                    repo_name,
                    "release",
                    release_cmd,
                    str(repo_path),
                    timeout_s,
                    env_file,
                )
                release_ran = True
            _gates.run_repo_command(
                repo_name,
                "install",
                install_cmd,
                str(repo_path),
                timeout_s,
                env_file,
                extra_env={
                    DEFER_RESTART_ENV: "1",
                    DEFER_RESTART_FILE_ENV: str(marker_path),
                },
            )
        if marker_path.is_file() and marker_path.read_text(encoding="utf-8", errors="replace").strip():
            deferred_restart = True
        result = {
            "status": "installed",
            "repo": repo_name,
            "path": str(repo_path),
            "branch": branch,
            "pulled": not no_pull,
            "pull_output": (pull_result or {}).get("output", ""),
            "release_command": release_cmd or None,
            "release_ran": release_ran,
            "skip_release": no_release,
            "command": install_cmd,
            "deferred_service_restart": deferred_restart,
        }
        if rid:
            try:
                _sq.set_run_metadata(db, rid, {**initial_meta, **result})
            except Exception:
                pass
            if owns_run:
                _sq.finish_run(db, rid, "finished", exit_code=0)
        if deferred_restart and schedule_deferred_restart:
            _schedule_deferred_service_restart()
        return result
    except BaseException as exc:
        if rid and owns_run:
            code = exc.exit_code if isinstance(exc, HarnessError) else EXIT_GENERAL
            try:
                row = _sq.get_run(db, rid, include_deleted_worktrees=True)
                if row and row.get("state") == "running":
                    _sq.finish_run(db, rid, "failed", exit_code=code)
            except Exception:
                pass
        raise
    finally:
        marker_path.unlink(missing_ok=True)


@app.command("install")
@_catch_harness_errors
def install_cmd(
    repo: str = typer.Argument(..., autocompletion=_complete_repos, help="Registered repo name or path."),
    no_pull: bool = typer.Option(False, "--no-pull", help="Skip fast-forward pulling the default branch before running the install command."),
    no_release: bool = typer.Option(False, "--no-release", help="Skip running release.sh / commands['release'] before the install command."),
    timeout: str = typer.Option(DEFAULT_INSTALL_TIMEOUT, "--timeout", help="Timeout for the install command (e.g. 10m)."),
    env_file: Optional[str] = typer.Option(None, "--env-file", help="Shell script sourced before the install command (default: env_file in config.json)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview the install target, branch, pull action, and command without running."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip interactive confirmation (required on non-TTY)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Pull a repo's default branch, run release.sh when present, and run its local install command.

    Acquires the per-repo sequential lock, verifies a clean checkout on the
    default branch, fast-forward pulls from origin (unless --no-pull), runs
    `repos.commands["release"]` or executable `./release.sh` (unless
    --no-release), and executes `repos.commands["install"]`.

    Example:
      workagent install workagent --dry-run --json
      workagent install workagent --yes
    """
    result = run_install(
        repo,
        no_pull=no_pull,
        no_release=no_release,
        timeout=timeout,
        env_file=env_file,
        dry_run=dry_run,
        yes=yes,
        json_output=json_output,
    )
    _print_result(result, json_output)
