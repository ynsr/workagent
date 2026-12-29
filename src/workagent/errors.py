"""Errors and subprocess helpers."""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

#: Fixed secrets file parsed (never logged) for `jira` invocations.
_SECRETS_ENV_FILE = ".secrets/.env"

#: Cache of the parsed token: (mtime_ns, value).
_jira_token_cache: tuple = (None, "")


def _jira_api_token() -> str:
    """Read JIRA_API_TOKEN: exported env wins, else ~/.secrets/.env.

    Parsed lazily and cached by mtime; "" when absent/unreadable.
    The value is never printed or logged.
    """
    if os.environ.get("JIRA_API_TOKEN"):
        return os.environ["JIRA_API_TOKEN"]
    global _jira_token_cache
    try:
        mtime = (Path.home() / _SECRETS_ENV_FILE).stat().st_mtime_ns
    except OSError:
        return ""
    cached_mtime, cached_value = _jira_token_cache
    if cached_mtime == mtime:
        return cached_value
    value = ""
    try:
        for raw in (Path.home() / _SECRETS_ENV_FILE).read_text().splitlines():
            line = raw.strip()
            if line.startswith("export "):
                line = line[len("export "):].strip()
            if not line.startswith("JIRA_API_TOKEN"):
                continue
            _, sep, val = line.partition("=")
            if not sep:
                continue
            value = val.strip().strip("'").strip('"')
            break
    except OSError:
        value = ""
    _jira_token_cache = (mtime, value)
    return value


#: Closed set of failure phases recorded on runs.failure_phase (#364).
FAILURE_PHASES: tuple[str, ...] = (
    "",
    "pre_execution",
    "harness",
    "post_execution",
    "deterministic",
)


class HarnessError(Exception):
    """Fatal harness error with a process exit code."""

    def __init__(self, message: str, exit_code: int = 1,
                 failure_phase: str = "") -> None:
        if failure_phase not in FAILURE_PHASES:
            raise ValueError(
                f"failure_phase must be one of {', '.join(repr(p) for p in FAILURE_PHASES)}"
                f" (got {failure_phase!r})"
            )
        super().__init__(message)
        self.exit_code = exit_code
        self.failure_phase = failure_phase


class HarnessTimeout(HarnessError):
    """Headless harness call exceeded its timeout (child already killed)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, exit_code=1, failure_phase="harness")


def run_cmd(*args: str, cwd=None, check: bool = True, timeout: int = 60,
            echo: bool = True, use_proxy: bool = True,
            env_extra: dict[str, str] | None = None) -> str | None:
    """Run a command, return stripped stdout. Raises HarnessError on failure.

    The full argv is echoed to stderr first (suppressible via echo=False)
    so CLI output and web run logs capture exactly what ran.
    The env file (~/.config/workagent/env.sh) is applied to this process
    first, so every child (git/jira/gh/glab/uv) inherits it — including
    `source`d secrets and the proxy guard — without per-call wiring.
    `jira` invocations additionally inherit JIRA_API_TOKEN from
    ~/.secrets/.env when it is not already exported (never logged).
    `use_proxy` (default True): ensure the local egress proxy env
    (http_proxy/https_proxy/...) is present when its listener is up —
    direct port-53 DNS is blocked on this workstation, so external
    fetches (gh/glab) fail without it. Explicit user config always wins.
    """
    import sys
    from .env import apply_env_file as _apply_env, ensure_proxy_env as _ensure_proxy_env
    _applied: dict[str, str] = {}
    try:
        _applied = _apply_env()
    except Exception:
        _applied = {}
    if use_proxy:
        _ensure_proxy_env()
    # Freshly-sourced vars are passed explicitly so the child's env is
    # pinned even if the caller mocks subprocess (and visible in tests);
    # otherwise inherit os.environ (None) — explicit exports already won
    # inside apply_env_file. Jira token overlays the same way.
    env = dict(os.environ) if _applied else None
    if env_extra:
        if env is None:
            env = dict(os.environ)
        env.update(env_extra)
    if args and Path(str(args[0])).name == "jira":
        token = _jira_api_token()
        if token and not os.environ.get("JIRA_API_TOKEN"):
            if env is None:
                env = dict(os.environ)
            env["JIRA_API_TOKEN"] = token
        print(f"$ {shlex.join(args)}", file=sys.stderr, flush=True)
    try:
        proc = subprocess.run(
            list(args),
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except FileNotFoundError:
        raise HarnessError(f"command not found: {args[0]}")
    except subprocess.TimeoutExpired:
        raise HarnessError(f"command timed out: {' '.join(args)}")
    if check and proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise HarnessError(f"{' '.join(args)} failed: {err}" or f"{' '.join(args)} failed")
    out = (proc.stdout or "").strip()
    return out or None
