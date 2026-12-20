"""Cleanup recovery orchestrator: auto-fix-tests loop, reactive auto-sync loop, post-push settle."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import backend, cleanup_ecosystems as _ce, cleanup_tests as _ct, fix_ci as _fc, store, sync as sync_mod
from .cli_cleanup_merge import _merge_blocked_reason, _pr_conflicted, _pr_missing
from .cli_core import EXIT_GENERAL, eprint
from .errors import HarnessError, run_cmd
from .release_gates import CommandFailedError

_CHECKING_STATES = ("checking", "unchecked", "cannot_be_merged_recheck", "unknown")
_NON_SYNCABLE_REASONS = frozenset({
    "discussions_not_resolved",
    "unresolved",
    "blocking_discussions",
    "approvals",
    "draft",
    "requested_changes",
})
_SYNC_FIXABLE_REASONS = frozenset({"need_rebase", "behind"})
_SYNC_FIXABLE_ERR_TOKENS = (
    "405",
    "method not allowed",
    "out of date",
    "out-of-date",
    "not mergeable",
    "conflict",
    "behind",
    "rebase",
)


@dataclass
class RecoveryConfig:
    """Resolved recovery options for a single-worktree cleanup/merge-only run."""

    auto_sync: bool = False
    auto_fix_tests: bool = False
    run_tests: bool = False
    max_sync_retries: int = 2
    max_fix_retries: int = 2
    ci_timeout_s: int = 900
    test_timeout: str = _ct.DEFAULT_TEST_TIMEOUT
    harness: str | None = None
    model: str | None = None
    effort: str | None = None
    run_mode: str = "headless"
    env_file: str | None = None
    extra_prompt: str | None = None
    json_output: bool = False


def is_sync_fixable_blocker(fresh: dict | None, merge_err: HarnessError | None = None) -> bool:
    """True when PR state or host merge error can plausibly be fixed by rebasing/syncing."""
    if merge_err is not None:
        msg = str(merge_err).lower()
        if _pr_missing(msg):
            return False
        if any(tok in msg for tok in _NON_SYNCABLE_REASONS):
            return False
        if any(tok in msg for tok in _SYNC_FIXABLE_ERR_TOKENS):
            return True
    if not fresh:
        return False
    if _pr_conflicted(fresh):
        return True
    reason = _merge_blocked_reason(fresh)
    if reason in _NON_SYNCABLE_REASONS:
        return False
    if reason in _SYNC_FIXABLE_REASONS:
        return True
    vals = " ".join(str(fresh.get(k) or "") for k in ("mergeable", "merge_state")).lower()
    return "behind" in vals or "need_rebase" in vals


def build_fix_tests_prompt(
    *,
    repo: str,
    branch: str,
    cmd: str,
    diag: _ce.TestDiagnostics,
    ecosystems: list[_ce.Ecosystem],
    attempt: int,
    max_attempts: int,
    extra_prompt: str | None = None,
) -> str:
    """Build the AI harness prompt for auto-fixing failing pre-release tests."""
    fence = _fc.markdown_fence(diag.summary)
    hints = _ce.build_fix_tests_ecosystem_hints(ecosystems)
    parts = [
        f"Pre-release tests failed during `workagent cleanup` (attempt {attempt}/{max_attempts}).",
        f"Repository: {repo}",
        f"Branch: {branch}",
        f"Failed command: `{cmd}`",
        "",
        "Failure diagnostics:",
        fence,
        diag.summary,
        fence,
    ]
    if hints:
        parts.extend(["", hints])
    if (extra_prompt or "").strip():
        parts.extend(["", "Additional instructions:", extra_prompt.strip()])
    parts.extend([
        "",
        "Mandatory rules:",
        "1. Diagnose the root cause and fix the code, tests, or dependencies.",
        "2. You are FORBIDDEN from deleting, skipping, xfailing, or weakening tests just to make the suite pass.",
        "3. Re-run the relevant tests locally to verify your fix.",
        f"4. Leave `git status` clean; if you changed repo files, commit your fix and push to `origin/{branch}` "
        f"(verify `git log origin/{branch}..HEAD` is empty).",
        "",
        backend.VERDICT_SUFFIX,
    ])
    return "\n".join(parts)


def _git_head(wt: str) -> str:
    return (run_cmd("git", "-C", wt, "rev-parse", "HEAD", echo=False) or "").strip()


def _git_unpushed(wt: str, branch: str) -> list[str]:
    if not branch:
        return []
    try:
        out = run_cmd("git", "-C", wt, "log", f"origin/{branch}..HEAD", "--oneline", echo=False)
        return [ln for ln in (out or "").splitlines() if ln.strip()]
    except HarnessError:
        return []


def _default_harness_invoke(key: str, entry: dict, cfg: RecoveryConfig, prompt: str) -> None:
    from .cli_harness import _guard_harness, _run_harness
    wt = str(entry.get("worktree", "") or "")
    repo = str(entry.get("repo", wt) or wt)
    branch = str(entry.get("branch", "") or "")
    _guard_harness(key, wt)
    mode = "acp" if cfg.run_mode == "acp" else "headless"
    _run_harness(
        cfg.harness or store.default_harness(),
        prompt,
        wt,
        repo,
        True,
        mode == "headless",
        {
            "command": "cleanup",
            "key": key,
            "branch": branch,
            "session_metadata": {"action": "cleanup_fix_tests", "mode": mode},
        },
        cfg.json_output,
        run_key=key,
        env_file=cfg.env_file,
        acp=(mode == "acp"),
        run_mode=mode,
        model=cfg.model,
        effort=cfg.effort,
    )


def run_tests_with_autofix(
    *,
    key: str,
    entry: dict,
    cfg: RecoveryConfig,
    run_tests_fn: Callable[[], None] | None = None,
    harness_fn: Callable[[str], None] | None = None,
    dirty_fn: Callable[[str], list[str]] | None = None,
    head_fn: Callable[[str], str] | None = None,
    unpushed_fn: Callable[[str, str], list[str]] | None = None,
) -> bool:
    """Run pre-release tests; on failure with auto_fix_tests, invoke harness & re-verify.

    Returns True if HEAD changed during recovery, False otherwise.
    """
    wt = str(entry.get("worktree", "") or "")
    branch = str(entry.get("branch", "") or "")
    repo = str(entry.get("repo", "") or "")
    _run = run_tests_fn or (lambda: _ct.run_cleanup_tests(key, dict(entry), cfg.test_timeout))
    _harness = harness_fn or (lambda p: _default_harness_invoke(key, entry, cfg, p))
    _dirty = dirty_fn or sync_mod.dirty_files
    _head = head_fn or _git_head
    _unpushed = unpushed_fn or _git_unpushed

    ecosystems = _ce.detect_ecosystems(wt) if wt else []
    head_changed = False
    last_sig: str | None = None
    attempts = 0

    while True:
        try:
            _run()
            return head_changed
        except CommandFailedError as err:
            if not cfg.auto_fix_tests or attempts >= cfg.max_fix_retries:
                raise
            if _dirty(wt):
                raise HarnessError(
                    f"cleanup --auto-fix-tests: worktree {wt} is dirty — commit or stash changes first.",
                    exit_code=EXIT_GENERAL,
                )
            diag = _ce.extract_test_diagnostics(Path(wt), ecosystems, err.stdout, err.stderr)
            if last_sig is not None and diag.signature == last_sig:
                raise HarnessError(
                    f"cleanup --auto-fix-tests: identical test failure repeated (signature {diag.signature[:12]}); aborting.",
                    exit_code=EXIT_GENERAL,
                )
            last_sig = diag.signature
            attempts += 1
            eprint(f"cleanup: tests failed for {key}; invoking auto-fix ({attempts}/{cfg.max_fix_retries})")
            head_before = _head(wt)
            prompt = build_fix_tests_prompt(
                repo=repo,
                branch=branch,
                cmd=err.command or "pre-release",
                diag=diag,
                ecosystems=ecosystems,
                attempt=attempts,
                max_attempts=cfg.max_fix_retries,
                extra_prompt=cfg.extra_prompt,
            )
            _harness(prompt)
            head_after = _head(wt)
            if _dirty(wt):
                raise HarnessError(
                    "cleanup --auto-fix-tests: harness left dirty worktree; aborting.",
                    exit_code=EXIT_GENERAL,
                )
            if _unpushed(wt, branch):
                raise HarnessError(
                    f"cleanup --auto-fix-tests: harness left unpushed commits on {branch}; aborting.",
                    exit_code=EXIT_GENERAL,
                )
            if head_after == head_before:
                eprint(
                    f"cleanup: HEAD unchanged after auto-fix ({head_after[:12]}); "
                    "re-running tests to verify..."
                )
                try:
                    _run()
                    return head_changed
                except CommandFailedError as re_err:
                    raise HarnessError(
                        f"cleanup --auto-fix-tests: no progress (HEAD unchanged at {head_after[:12]} "
                        "and tests still failing); aborting.",
                        exit_code=EXIT_GENERAL,
                    ) from re_err
            head_changed = True


def _is_mergeability_checking(fresh: dict | None) -> bool:
    if not fresh:
        return False
    vals = " ".join(str(fresh.get(k) or "") for k in ("mergeable", "merge_state")).lower()
    return any(tok in vals for tok in _CHECKING_STATES)


def wait_post_push_settle(
    *,
    key: str,
    entry: dict,
    pr_url: str,
    host_cwd: str,
    ci_timeout_s: int,
    mergeability_timeout_s: int = 60,
    poll_s: float = 5.0,
    fetch_pr_fn: Callable[[str, str], dict | None] | None = None,
    poll_ci_fn: Callable[..., dict] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> dict | None:
    """Wait for host PR mergeability recomputation (<=60s) and CI settle (--ci-timeout)."""
    from . import cli_cleanup as _cc
    _fetch_pr = fetch_pr_fn or _cc._fresh_pr_state
    _poll_ci = poll_ci_fn or _fc.poll_and_fetch_ci

    deadline = now() + mergeability_timeout_s
    fresh = _fetch_pr(pr_url, host_cwd)
    while _is_mergeability_checking(fresh) and now() < deadline:
        sleep(min(poll_s, max(0.0, deadline - now())))
        fresh = _fetch_pr(pr_url, host_cwd)

    ci_entry = dict(entry)
    if pr_url:
        ci_entry["pr_url"] = pr_url
    _poll_ci(key, ci_entry, ci_timeout_s=ci_timeout_s)
    return _fetch_pr(pr_url, host_cwd)


def run_merge_with_autosync(
    *,
    key: str,
    entry: dict,
    pr_url: str,
    host_cwd: str,
    cfg: RecoveryConfig,
    fresh_pr: dict | None,
    merge_fn: Callable[[], bool],
    sync_fn: Callable[[str | None], dict] | None = None,
    settle_fn: Callable[[], dict | None] | None = None,
    retest_fn: Callable[[], bool] | None = None,
    dirty_fn: Callable[[str], list[str]] | None = None,
    head_fn: Callable[[str], str] | None = None,
) -> dict:
    """Attempt merge; on sync-fixable blocker with auto_sync, sync, settle, retest, and retry."""
    from . import cli_sync as _cs
    wt = str(entry.get("worktree", "") or "")
    ecosystems = _ce.detect_ecosystems(wt) if wt else []
    sync_hints = _ce.build_sync_ecosystem_hints(ecosystems)
    extra = "\n\n".join(p for p in ((cfg.extra_prompt or "").strip(), sync_hints) if p) or None

    _sync = sync_fn or (lambda ep: _cs._sync_one(
        key, dict(entry), merge=False, harness=cfg.harness, yes=True,
        dry_run=False, json_output=False, extra_prompt=ep, env_file=cfg.env_file,
        acp=(cfg.run_mode == "acp"), run_mode=cfg.run_mode,
        model=cfg.model, effort=cfg.effort,
    ))
    _settle = settle_fn or (lambda: wait_post_push_settle(
        key=key, entry=entry, pr_url=pr_url, host_cwd=host_cwd, ci_timeout_s=cfg.ci_timeout_s,
    ))
    _retest = retest_fn or (lambda: run_tests_with_autofix(key=key, entry=entry, cfg=cfg))
    _dirty = dirty_fn or sync_mod.dirty_files
    _head = head_fn or _git_head

    fresh = fresh_pr
    attempts = 0
    while True:
        blocked = _pr_conflicted(fresh) or bool(_merge_blocked_reason(fresh))
        merge_err: HarnessError | None = None
        if not blocked:
            try:
                remote_deleted = bool(merge_fn())
                return {"merged": True, "remote_deleted": remote_deleted, "fresh": fresh, "sync_attempts": attempts}
            except HarnessError as e:
                merge_err = e
        if not cfg.auto_sync or attempts >= cfg.max_sync_retries or not is_sync_fixable_blocker(fresh, merge_err):
            if merge_err is not None:
                raise merge_err
            reason = "conflicts with its destination branch" if _pr_conflicted(fresh) else f"cannot merge yet ({_merge_blocked_reason(fresh)})"
            raise HarnessError(
                f"{pr_url} {reason} — remote branch kept.\n"
                "  Resolve it on the host, then re-run cleanup.",
                exit_code=EXIT_GENERAL,
            )
        if _dirty(wt):
            raise HarnessError(
                f"cleanup --auto-sync: worktree {wt} is dirty — commit or stash changes first.",
                exit_code=EXIT_GENERAL,
            )
        attempts += 1
        eprint(f"cleanup: sync-fixable merge blocker on {pr_url}; running auto-sync ({attempts}/{cfg.max_sync_retries})")
        head_before = _head(wt)
        res = _sync(extra)
        if _cs.result_failed(res):
            code = EXIT_USAGE if res.get("exit_code") == EXIT_USAGE or res.get("result") == "WAITING_USER_RESPONSE" else EXIT_GENERAL
            raise HarnessError(f"cleanup --auto-sync failed ({res.get('result')}); aborting.", exit_code=code)
        head_after = _head(wt)
        fresh = _settle()
        if cfg.run_tests and head_after != head_before and _retest():
            fresh = _settle()
