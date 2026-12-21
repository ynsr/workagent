"""Fix-CI helpers: prompt builder (port of web/src/lib/fixCiPrompt.ts) and CI polling."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Sequence

from . import refs as _refs  # noqa: F401  (avoid refs <-> refs_ci import cycle)
from . import refs_ci, store, store_timeline
from .errors import HarnessError

CI_LOG_TAIL_LINES = 50
DEFAULT_CI_TIMEOUT = "15m"
NOT_STARTED_GRACE_S = 30.0
POLL_START_S = 5.0
POLL_MAX_S = 30.0


def markdown_fence(text: str) -> str:
    """Backtick fence strictly longer than any backtick run in *text* (min 3)."""
    import re
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def build_fix_ci_prompt(failing_checks: Sequence[dict],
                        fallback_ci_url: str | None = None, *,
                        harness: str | None = None) -> str:
    """Build compact fix-CI prompt referencing workagent-fix-ci + failing checks."""
    from . import prompts as _prompts

    skill = _prompts.skill_ref("workagent-fix-ci", harness)
    fallback = (fallback_ci_url or "").strip()
    if not failing_checks:
        base = f"Use {skill} to fix the failing CI checks."
        return f"{base}\n\nFailing CI job URL: {fallback}" if fallback else base
    names = [str(c.get("name")) for c in failing_checks if c.get("name")]
    header = (f"Use {skill} for failing CI checks: {', '.join(names)}."
              if names else f"Use {skill} to fix the failing CI checks.")
    lines = [header, "", "Failing CI checks:"]
    for chk in failing_checks:
        status = chk.get("conclusion") or chk.get("status") or "failed"
        url = str(chk.get("url") or fallback).strip()
        tail = refs_ci._tail_log_lines(str(chk.get("log_tail") or ""), CI_LOG_TAIL_LINES, 0)
        lines.append(f"- {chk.get('name', '')} ({status})" + (f" — URL: {url}" if url else ""))
        if tail:
            fence = markdown_fence(tail)
            lines += [f"Last {CI_LOG_TAIL_LINES} lines of terminal log:", fence, tail, fence]
    return "\n".join(lines)


def _skip(reason: str, ci_url: str = "") -> dict:
    return {"state": "skipped", "reason": reason, "failing_checks": [], "ci_url": ci_url}


def poll_and_fetch_ci(key: str, entry: dict, *, ci_timeout_s: int,
                      poll_start_s: float = POLL_START_S, poll_max_s: float = POLL_MAX_S,
                      not_started_grace_s: float = NOT_STARTED_GRACE_S,
                      fetch=None, sleep=time.sleep, now=time.monotonic) -> dict:
    """Wait for CI to settle; return {state: skipped|failure, reason, failing_checks, ci_url}.

    Raises HarnessError (exit 1) when CI is still running at the deadline.
    """
    fetch = fetch or refs_ci.fetch_ci_details
    branch = str(entry.get("branch", "") or "")
    repo = str(entry.get("repo", "") or "")
    wt = str(entry.get("worktree", "") or "")
    cwd = wt if wt and Path(wt).is_dir() else repo
    cached = store.lookup_pr_cache(branch, repo) if branch else None
    pr_url = str(entry.get("pr_url") or (cached or {}).get("pr_url") or "")
    if not pr_url:
        from . import worktrees as _wt
        pr_url = str(_wt.worktree_pr_url(key, dict(entry)) or "")
    tool = refs_ci.infer_pr_tool(pr_url, cached) if pr_url else ""
    if not pr_url or not tool:
        return _skip("no-pr")
    start = now()
    deadline = start + ci_timeout_s
    delay = poll_start_s
    while True:
        status, ci_url, checks = fetch(tool, pr_url, cwd)
        if status == "success":
            if branch:
                try:
                    store.cache_ci_status(branch, "success", ci_url=ci_url, repo=repo)
                except Exception:
                    pass
            try:
                store.replace_pr_checks(key, checks)
            except Exception:
                pass
            return _skip("ci-green", ci_url)
        if status == "cancelled":
            # Issue #283: cancelled/superseded pipelines say nothing about the
            # code. Skip instead of inventing a failure to "fix" — but persist
            # the state like the success branch so the badge/timeline stop
            # showing the previous CI status (and its short-poll TTL).
            if branch:
                try:
                    store.cache_ci_status(branch, "cancelled", ci_url=ci_url, repo=repo)
                except Exception:
                    pass
            try:
                store.replace_pr_checks(key, checks)
            except Exception:
                pass
            return _skip("ci-cancelled", ci_url)
        if status == "failure":
            try:
                checks = refs_ci.populate_failing_check_logs(
                    tool, checks, cwd=cwd, fallback_url=ci_url)
            except Exception:  # soft-fail: keep names/URLs
                pass
            failing = [c for c in checks if store_timeline.is_failing_check(c)]
            if branch:
                try:
                    store.cache_ci_status(branch, "failure", ci_url=ci_url, repo=repo)
                except Exception:
                    pass
            try:
                store.replace_pr_checks(key, checks)
            except Exception:
                pass
            return {"state": "failure", "reason": "ci-failed",
                    "failing_checks": failing, "ci_url": ci_url}
        elapsed = now() - start
        if status == "not_started" and elapsed >= min(not_started_grace_s, ci_timeout_s):
            return _skip("no-ci")
        if now() >= deadline:
            raise HarnessError(
                f"CI timed out waiting for {pr_url} ({ci_timeout_s}s).", exit_code=1)
        sleep(max(0.0, min(delay, deadline - now())))
        delay = min(delay * 2, poll_max_s)
