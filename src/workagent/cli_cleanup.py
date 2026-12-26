"""`cleanup` command + PR/issue-close helpers (moved verbatim from cli.py)."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer

from . import backend, gitsmith, refs, repos, store, trackers, worktrees
from . import sync as sync_mod
from .cli_core import (
    EXIT_GENERAL,
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _init_completions,
    _print_result,
    _print_rows,
    app,
    eprint,
)
from .cli_harness import _guard_harness
from .cli_repo_util import _repo_tool
from .errors import HarnessError
from .cli_cleanup_merge import (  # noqa: F401 (re-export: moved helpers keep import sites working)
    _BLOCKED_MERGE_TOKENS,
    _LONG_LIVED_SOURCES,
    _close_issue,
    _close_pr,
    _fresh_pr_state,
    _merge_blocked_reason,
    _merge_pr,
    _pr_conflicted,
    _pr_missing,
    _remote_branch_gone,
    _resolve_branch_pr,
    _source_needs_squash,
)
from .cli_prodtest_gate import (  # noqa: F401 (re-export)
    _prodtest_blocked,
    _prodtest_issue_key,
    current_prodtest_diff,
    manifest_path_for,
    prodtest_gate,
    run_validate,
)
from .cli_cleanup_gc import (  # noqa: F401 (re-export)
    _dry_run_local_items, _format_cascade_items, destroy_deleted,
    gc_soft_deleted, prune_stale_worktrees, purge_orphans)
_COMP = _init_completions()
_complete_refs = _COMP["refs"]


def _format_removed_col(row: dict) -> dict:
    """Format list-valued ``removed``/``would_remove`` for Rich table display."""
    out = dict(row)
    items = row.get("removed") if "removed" in row else row.get("would_remove")
    if isinstance(items, list):
        out["removed"] = ", ".join(str(x) for x in items) if items else "-"
    return out


def _print_cleanup_report(result: dict, json_output: bool) -> None:
    """Print a compact cleanup report (JSON on --json, concise key-value lines otherwise)."""
    if json_output:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    order = ("key", "branch", "mode", "status", "pr_url", "deleted_at",
             "removed", "would_remove", "kept", "repo")
    seen: set[str] = set()
    for k in order:
        if k not in result:
            continue
        seen.add(k)
        v = result[k]
        if v == "" or v is None:
            continue
        if isinstance(v, list):
            print(f"{k}: {', '.join(str(x) for x in v) if v else 'none'}")
        else:
            print(f"{k}: {v}")
    for k, v in result.items():
        if k in seen or k in ("cleanup", "cascaded", "force", "merge", "dry_run",
                              "remote_deleted", "transcripts_removed"):
            continue
        if v == "" or v is None:
            continue
        print(f"{k}: {v}")

# ── cleanup ───────────────────────────────────────────────────────────


@app.command("cleanup")
@_catch_harness_errors
def cleanup(
    ctx: typer.Context,
    ref: Optional[str] = typer.Argument(None, autocompletion=_complete_refs, help="Issue ID/URL, PR/MR URL, or worktree ref (key/branch/worktree); omit with --merged."),
    force: bool = typer.Option(False, "--force", help="Skip state validation."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompts."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print plan without acting."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    merged: bool = typer.Option(False, "--merged", help="Clean every linked worktree whose PR/MR is merged/closed (requires --yes; skips live-harness and invalid worktrees)."),
    released: bool = typer.Option(False, "--released", help="Close every linked issue contained in its repo release branch (requires --yes; skips invalid worktrees)."),
    no_squash: bool = typer.Option(False, "--no-squash", help="Merge open PRs with a merge commit instead of squash."),
    merge_only: bool = typer.Option(False, "--merge-only", help="Merge the open PR/MR (squash) without deleting anything: worktree, branch, and link all survive."),
    hard_delete: bool = typer.Option(False, "--hard-delete", help="Delete the row, worktree, and branch immediately (skip the 7-day soft-delete recovery window)."),
    create_prodtest: bool = typer.Option(False, "--create-prodtest", help="Ensure a prodtest_items row exists for the issue key (preserving plan/release fields) before teardown; teardown proceeds normally."),
    run_tests: bool = typer.Option(True, "--run-tests/--no-run-tests", help="Run the repo's pre-release command in the worktree first; abort cleanup/merge on failure (opt-out with --no-run-tests)."),
    test_timeout: str = typer.Option("10m", "--test-timeout", help="Timeout for --run-tests (e.g. 90s, 10m, 1h)."),
    auto_sync: bool = typer.Option(True, "--auto-sync/--no-auto-sync", help="Reactively sync and retry merge on sync-fixable PR blockers (opt-out with --no-auto-sync)."),
    auto_fix_tests: bool = typer.Option(True, "--auto-fix-tests/--no-auto-fix-tests", help="Auto-fix failing pre-release tests via AI harness and retry (implies --run-tests; opt-out with --no-auto-fix-tests)."),
    max_sync_retries: int = typer.Option(2, "--max-sync-retries", help="Max auto-sync retries (>=1)."),
    max_fix_retries: int = typer.Option(2, "--max-fix-retries", help="Max auto-fix-tests retries (>=1)."),
    ci_timeout: str = typer.Option("15m", "--ci-timeout", help="CI settle timeout after recovery push (e.g. 15m)."),
    harness: Optional[str] = typer.Option(None, "--harness", help="AI harness for recovery runs."),
    model: Optional[str] = typer.Option(None, "--model", help="Model override for recovery runs."),
    effort: Optional[str] = typer.Option(None, "--effort", help="Effort override for recovery runs."),
    acp: bool = typer.Option(False, "--acp", help="Run recovery harness over ACP."),
    run_mode: Optional[str] = typer.Option(None, "--run-mode", help="Recovery run mode: headless or acp."),
    env_file: Optional[str] = typer.Option(None, "--env-file", help="Env file for recovery harness runs."),
    extra_prompt: Optional[str] = typer.Option(None, "--extra-prompt", help="Extra instructions for recovery prompts."),
) -> None:
    """Close issue + remove worktree/branch/PR.

    Example:
      workagent cleanup OWNER/REPO#22 --force --yes
      workagent cleanup OWNER/REPO#22 --dry-run
      workagent cleanup --merged --yes
    """
    if merged and ref:
        _fail("--merged takes no ref; it loops every linked worktree.", EXIT_USAGE)
    # --released accepts an optional ref (Dashboard per-key close); --merged does not.
    if merged and released:
        _fail("--merged and --released cannot be combined.", EXIT_USAGE)
    if merge_only and (merged or released):
        _fail("--merge-only cannot be combined with --merged/--released.", EXIT_USAGE)
    def _is_cli_arg(name: str) -> bool:
        src = ctx.get_parameter_source(name)
        return getattr(src, "name", None) == "COMMANDLINE"

    run_tests_explicit = _is_cli_arg("run_tests")
    auto_sync_explicit = _is_cli_arg("auto_sync")
    auto_fix_explicit = _is_cli_arg("auto_fix_tests")
    if merged or released:
        if run_tests and run_tests_explicit:
            _fail("--run-tests cannot be combined with --merged/--released.", EXIT_USAGE)
        if (auto_sync and auto_sync_explicit) or (auto_fix_tests and auto_fix_explicit):
            _fail("--auto-sync/--auto-fix-tests cannot be combined with --merged/--released.", EXIT_USAGE)
        run_tests = False
        auto_sync = False
        auto_fix_tests = False
    else:
        if not run_tests and not auto_fix_explicit:
            auto_fix_tests = False
        elif not run_tests and run_tests_explicit and auto_fix_tests and auto_fix_explicit:
            _fail("--no-run-tests cannot be combined with --auto-fix-tests.", EXIT_USAGE)
        elif auto_fix_tests:
            run_tests = True
    if max_sync_retries < 1:
        _fail("--max-sync-retries must be >= 1.", EXIT_USAGE)
    if max_fix_retries < 1:
        _fail("--max-fix-retries must be >= 1.", EXIT_USAGE)
    from .release_util import parse_duration as _parse_dur
    try:
        ci_timeout_s = _parse_dur(ci_timeout or "15m")
    except Exception as e:
        _fail(f"invalid --ci-timeout {ci_timeout!r}: {e}", EXIT_USAGE)
    if run_mode is not None and run_mode not in ("headless", "acp"):
        _fail(f"invalid --run-mode {run_mode!r}: expected 'headless' or 'acp'.", EXIT_USAGE)
    if acp and run_mode == "headless":
        _fail("--acp cannot be combined with --run-mode headless.", EXIT_USAGE)
    effective_run_mode = "acp" if (acp or run_mode == "acp") else "headless"
    if merge_only and not ref:
        _fail("--merge-only takes a ref (per-worktree merge, no teardown).", EXIT_USAGE)
    if not ref and not merged and not released and not merge_only:
        _fail("ref required.\n"
              "  Pass a ref, or use --merged to clean every merged/closed link.",
              EXIT_USAGE)
    if merged and not yes and not dry_run:
        _fail("--merged requires --yes (non-interactive).\n"
              "  Re-run with --yes, or add --dry-run to preview.", EXIT_USAGE)
    if released and not ref and not yes and not dry_run:
        _fail("--released requires --yes (non-interactive).\n"
              "  Re-run with --yes, or add --dry-run to preview.", EXIT_USAGE)
    links = store.load_links()
    if merged or released:
        links = store.load_links(include_inactive=True,
                                 include_deleted=released)
    if released:
        from . import issue_status as _st

        def _close_if_jira_release_mark(key: str, entry: dict) -> dict | None:
            """Close guard for skipped rows: Jira Product Test -> done, else keep skip.

            `Released` no longer exists (issue #48); the release mark is now
            `Product Test`, with `released` still accepted for trackers that
            report it. Returns the result row when the Jira status matches,
            else None (caller keeps the original skip). Non-issue refs,
            unknown states, and non-matching states all keep the skip.
            Worktree/branch/PR untouched — issue state only.
            """
            stored = entry.get("issue", "") or key
            try:
                parsed = _st._parse(stored)
            except Exception:
                return None
            if parsed is None:
                return None
            cur = _st._issue_state(parsed.get("number", ""), parsed.get("tool", ""),
                                   parsed.get("url", ""))
            if cur not in ("product test", "released"):
                return None
            if dry_run:
                return {"key": key, "branch": entry.get("branch", ""),
                        "status": "dry-run",
                        "would_remove": [f"issue {stored}"]}
            ok = _st.set_issue_status(stored, "done", dry_run=False)
            return {"key": key, "branch": entry.get("branch", ""),
                    "status": "closed" if ok else "failed",
                    "removed": [f"issue {stored}"] if ok else []}

        targets = dict(links)
        if ref:
            try:
                rkey, rentry, _ = worktrees.resolve_any(ref, links)
            except worktrees.NoLinkedState:
                if released:
                    # Per-ref close must also reach soft-deleted rows.
                    all_links = store.load_links(include_inactive=True,
                                                 include_deleted=True)
                    try:
                        rkey, rentry, _ = worktrees.resolve_any(ref, all_links)
                    except worktrees.NoLinkedState:
                        _fail(f"no linked state for {ref}.", EXIT_USAGE)
                else:
                    _fail(f"no linked state for {ref}.", EXIT_USAGE)
            targets = {rkey: rentry} if rkey and rentry else {}
        rows = []
        rkey_key = "would_remove" if dry_run else "removed"
        for key, entry in targets.items():
            if entry.get("deleted_at"):
                decided = _close_if_jira_release_mark(key, entry)
                rows.append(decided or {"key": key, "branch": entry.get("branch", ""),
                                        "status": "skipped:deleted", rkey_key: []})
                continue
            if entry.get("active", 1) == 0:
                decided = _close_if_jira_release_mark(key, entry)
                rows.append(decided or {"key": key, "branch": entry.get("branch", ""),
                                        "status": "skipped:deactivated", rkey_key: []})
                continue
            repo = str(entry.get("repo", "") or "")
            branch = str(entry.get("branch", "") or "")
            info = (store.load_repos().get(repo, {}) or {})
            rel_branch = str(info.get("release_branch", "") or "")
            if not repo or not branch or not rel_branch:
                decided = _close_if_jira_release_mark(key, entry)
                rows.append(decided or {"key": key, "branch": branch,
                                        "status": "skipped:no-release-branch",
                                        rkey_key: []})
                continue
            wt = str(entry.get("worktree", "") or "")
            tip = ""
            try:
                from .errors import run_cmd as _run
                tip = (_run("git", "-C", wt if wt else repo, "rev-parse",
                            branch, echo=False) or "").strip() if (wt or repo) else ""
            except Exception:
                tip = ""
            contained = False
            if tip:
                try:
                    from .errors import run_cmd as _run2
                    _run2("git", "-C", wt if wt else repo, "merge-base",
                          "--is-ancestor", tip, f"origin/{rel_branch}", echo=False)
                    contained = True
                except Exception:
                    contained = False
            if not contained:
                rows.append({"key": key, "branch": branch,
                             "status": "skipped:unreleased", rkey_key: []})
                continue
            stored = entry.get("issue", "") or key
            if dry_run:
                try:
                    from . import refs as _refs
                    _refs.parse_ref(stored)
                    rows.append({"key": key, "branch": branch, "status": "dry-run",
                                 "would_remove": [f"issue {stored}"]})
                except Exception:
                    rows.append({"key": key, "branch": branch,
                                 "status": "skipped:no-issue", "would_remove": []})
                continue
            ok = _st.set_issue_status(stored, "done", dry_run=False)
            rows.append({"key": key, "branch": branch,
                         "status": "closed" if ok else "failed",
                         "removed": [f"issue {stored}"] if ok else []})
        if json_output:
            print(json.dumps({"results": rows}, indent=2, ensure_ascii=False))
        else:
            acted = sum(1 for r in rows if r.get("status") in ("closed", "dry-run"))
            skipped = len(rows) - acted
            label = "would close" if dry_run else "closed"
            _print_rows(rows, json_output=False, csv_output=False,
                        columns=["key", "branch", "status", "removed"],
                        title="Close released",
                        empty="no linked worktrees",
                        caption=f"{acted} {label}, {skipped} skipped" if rows else None,
                        colorize=_format_removed_col)
        return

    if merged:
        # _status_cells(refresh_pr=True) is the merged/closed source of truth;
        # live harnesses and invalid worktrees are skipped, never torn down.
        rows = []
        rkey_key = "would_remove" if dry_run else "removed"
        for key, entry in links.items():
            branch = entry.get("branch", "")
            from . import cli as _cli
            _sc = _cli._status_cells
            state = ((_sc(key, dict(entry), refresh_pr=True).get("pr_data")
                     or {}).get("state", "") or "").upper()
            if state not in ("MERGED", "CLOSED"):
                rows.append({"key": key, "branch": branch,
                             "status": f"skipped:{state.lower() or 'no-pr'}",
                             rkey_key: []})
                continue
            if store.active_harness(key):
                rows.append({"key": key, "branch": branch,
                             "status": "skipped:live-harness", rkey_key: []})
                continue
            if entry.get("active", 1) == 0:
                rows.append({"key": key, "branch": branch,
                             "status": "skipped:deactivated", rkey_key: []})
                continue
            wt = entry.get("worktree", "")
            if not wt or not worktrees.is_valid_worktree(wt):
                rows.append({"key": key, "branch": branch,
                             "status": "skipped:invalid", rkey_key: []})
                continue
            # Run-only gate (issue #50): --merged proceeds regardless of a
            # stale/invalid plan — prodtest state no longer blocks teardown.
            if create_prodtest and not dry_run:
                _ensure_prodtest_row(key, dict(entry))
            rows.append(_cleanup_one(key, dict(entry), force, yes, dry_run,
                               json_output, squash=not no_squash,
                               merge=False, hard_delete=hard_delete))
        if json_output:
            print(json.dumps({"results": rows}, indent=2, ensure_ascii=False))
        else:
            acted = sum(1 for r in rows if r.get("status") in ("cleaned", "dry-run"))
            skipped = len(rows) - acted
            label = "would clean" if dry_run else "cleaned"
            _print_rows(rows, json_output=False, csv_output=False,
                        columns=["key", "branch", "status", "removed"],
                        title="Cleanup (merged/closed)",
                        empty="no linked worktrees",
                        caption=f"{acted} {label}, {skipped} skipped" if rows else None,
                        colorize=_format_removed_col)
        return

    try:
        key, entry, _ = worktrees.resolve_any(ref, links)
    except worktrees.NoLinkedState:
        _fail(
            f"no linked state for {ref}.\n"
            "  Run `workagent link list` to see linked worktrees.",
            EXIT_USAGE,
        )
    if not key or not entry:
        _fail(
            f"no linked state for {ref}.\n"
            "  Run `workagent link list` to see linked worktrees.",
            EXIT_USAGE,
        )
    repo = Path(entry.get("repo", "")).expanduser()
    branch = entry.get("branch", "")
    if not branch:
        _fail(f"linked entry for {ref} has no branch", EXIT_USAGE)
    if key != ref and not yes and not dry_run and sys.stdin.isatty():
        try:
            answer = input(f"ref {ref!r} matches worktree {key!r} — use it? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            _fail("aborted", EXIT_USAGE)

    test_cmd = ""
    if run_tests:
        from . import cleanup_tests as _ct
        if run_tests_explicit or (auto_fix_tests and auto_fix_explicit):
            _, test_cmd, _ = _ct.validate_run_tests(dict(entry), test_timeout)
        else:
            _repo_name, _cmd = _ct._repo_for(dict(entry))
            _wt_dir = str(entry.get("worktree", "") or "")
            if not _cmd:
                eprint(f"cleanup: skipping pre-release tests (no pre-release command configured for {_repo_name or entry.get('repo', '')}).")
                run_tests = False
                auto_fix_tests = False
            elif not dry_run and (not _wt_dir or not Path(_wt_dir).is_dir()):
                eprint(f"cleanup: skipping pre-release tests (worktree for {key} is missing).")
                run_tests = False
                auto_fix_tests = False
            else:
                _, test_cmd, _ = _ct.validate_run_tests(dict(entry), test_timeout)
    from . import cleanup_recovery as _cr
    recovery_cfg = _cr.RecoveryConfig(
        auto_sync=auto_sync,
        auto_fix_tests=auto_fix_tests,
        run_tests=run_tests,
        max_sync_retries=max_sync_retries,
        max_fix_retries=max_fix_retries,
        ci_timeout_s=ci_timeout_s,
        test_timeout=test_timeout,
        harness=harness,
        model=model,
        effort=effort,
        run_mode=effective_run_mode,
        env_file=env_file,
        extra_prompt=extra_prompt,
        json_output=json_output,
    ) if (auto_sync or auto_fix_tests) else None
    if dry_run:
        mode = ("merge-only" if merge_only
                else ("hard-delete" if hard_delete else "soft-delete"))
        wt_path = str(entry.get("worktree", "") or "")
        extra: dict[str, object] = {}
        if run_tests:
            extra["run_tests"] = True
            extra["test_command"] = test_cmd
        if auto_sync or auto_fix_tests:
            from . import cleanup_ecosystems as _ce
            ecos = _ce.detect_ecosystems(wt_path or str(repo))
            extra.update({
                "auto_sync": auto_sync,
                "auto_fix_tests": auto_fix_tests,
                "max_sync_retries": max_sync_retries,
                "max_fix_retries": max_fix_retries,
                "ci_timeout": ci_timeout,
                "detected_ecosystems": [e.label for e in ecos],
                "harness": harness or store.default_harness(),
                "run_mode": effective_run_mode,
            })
            if model:
                extra["model"] = model
            if effort:
                extra["effort"] = effort
        if merge_only:
            pr_url = str(entry.get("pr_url", "") or "")
            would_remove = [f"merged PR {pr_url}"] if pr_url else []
            extra["kept"] = ["worktree", "local branch", "worktree row"]
        elif hard_delete:
            would_remove = _dry_run_local_items(key, branch, wt_path)
        else:
            would_remove = [f"worktree row {key} (soft-deleted)"]
        _print_cleanup_report(
            {"dry_run": True, "mode": mode, "status": "dry-run", "key": key,
             "repo": str(repo), "branch": branch,
             "pr_url": entry.get("pr_url", ""), "force": force,
             "merge": entry.get("pr_url", ""), "would_remove": would_remove,
             **extra},
            json_output,
        )
        return

    if merge_only:
        if run_tests:
            if recovery_cfg and recovery_cfg.auto_fix_tests:
                if _cr.run_tests_with_autofix(key=key, entry=dict(entry), cfg=recovery_cfg) and entry.get("pr_url"):
                    _cr.wait_post_push_settle(
                        key=key, entry=dict(entry), pr_url=str(entry["pr_url"]),
                        host_cwd=str(entry.get("worktree") or "."), ci_timeout_s=recovery_cfg.ci_timeout_s,
                    )
            else:
                _run_cleanup_tests(key, dict(entry), test_timeout)
        result = _merge_only_one(key, dict(entry), force, json_output,
                                 squash=not no_squash, recovery=recovery_cfg)
        _print_cleanup_report(result, json_output)
        return
    if not yes and not force and sys.stdin.isatty():
        try:
            answer = input(f"Remove worktree + delete branch '{branch}'? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            _fail("aborted", EXIT_USAGE)

    if run_tests:
        if recovery_cfg and recovery_cfg.auto_fix_tests:
            if _cr.run_tests_with_autofix(key=key, entry=dict(entry), cfg=recovery_cfg) and entry.get("pr_url"):
                _cr.wait_post_push_settle(
                    key=key, entry=dict(entry), pr_url=str(entry["pr_url"]),
                    host_cwd=str(entry.get("worktree") or "."), ci_timeout_s=recovery_cfg.ci_timeout_s,
                )
        else:
            _run_cleanup_tests(key, dict(entry), test_timeout)
    if create_prodtest:
        _ensure_prodtest_row(key, dict(entry))
    if recovery_cfg is not None:
        result = _cleanup_one(key, dict(entry), force, True, False, json_output,
                              squash=not no_squash, hard_delete=hard_delete,
                              recovery=recovery_cfg)
    else:
        result = _cleanup_one(key, dict(entry), force, True, False, json_output,
                              squash=not no_squash, hard_delete=hard_delete)
    _print_cleanup_report(result, json_output)


def _run_cleanup_tests(key: str, entry: dict, test_timeout: str = "10m") -> None:
    from . import cleanup_tests as _ct
    _ct.run_cleanup_tests(key, entry, test_timeout)


def _merge_only_one(key: str, entry: dict, force: bool, json_output: bool,
                    squash: bool = True, recovery=None) -> dict:
    """Squash-merge the open PR/MR for *key*; tear nothing down.

    Shared resolution/startup with _cleanup_one up to PR dispatch, then
    stops: no issue close, no gitsmith wt cleanup, no branch delete, no row
    change. Conflicted/blocked PRs fail closed (exit 1) unless --force.
    """
    from . import cli as _cli  # shim: tests patch cli.*
    repo = Path(entry.get("repo", "")).expanduser()
    branch = entry.get("branch", "")
    pr_url = entry.get("pr_url", "")
    worktree = entry.get("worktree", "")
    stored_ref = entry.get("issue", "") or entry.get("pr_url", "") or key
    effective = worktrees.effective_repo_for_entry(dict(entry), default=repo) or repo
    repo = effective
    host_cwd = worktree if worktree and Path(worktree).is_dir() else str(repo)
    try:
        parsed = refs.parse_ref(key if not key.startswith("pr:") else stored_ref)
    except HarnessError:
        try:
            parsed = refs.parse_ref(stored_ref)
        except HarnessError:
            parsed = {"kind": "", "tool": "", "repo": "", "number": "",
                      "url": pr_url or stored_ref}
    _sc2 = _cli._status_cells
    state = (_sc2(key, dict(entry), refresh_pr=False).get("pr_data")
             or {}).get("state", "")
    tool = _repo_tool(str(repo))
    recorded_url = pr_url
    pr_url, fresh, picked = _cli._resolve_branch_pr(branch, recorded_url, host_cwd,
                                                     tool=tool)
    if picked:
        eprint(f"note: acting on {pr_url} (latest for branch {branch}).")
    fresh_state = ((fresh or {}).get("state") or "").lower()
    # Run-only gate (issue #50): --merge-only proceeds regardless of a
    # stale/invalid plan — prodtest state no longer blocks the merge.
    open_states = ("open", "opened")
    if pr_url and fresh_state in open_states:
        if recovery is not None and recovery.auto_sync:
            from . import cleanup_recovery as _cr
            try:
                _cr.run_merge_with_autosync(
                    key=key, entry=dict(entry), pr_url=pr_url, host_cwd=host_cwd,
                    cfg=recovery, fresh_pr=fresh,
                    merge_fn=lambda: bool(_cli._merge_pr(
                        pr_url, squash=squash, cwd=host_cwd,
                        source_branch=branch, no_squash=not squash)),
                )
            except HarnessError as e:
                if force and not _pr_missing(str(e)) and e.exit_code != EXIT_USAGE:
                    eprint(f"note: {pr_url} could not be merged ({e}); left open.")
                    return {"key": key, "branch": branch, "mode": "merge-only",
                            "status": "merge-failed", "pr_url": pr_url,
                            "removed": [], "kept": ["worktree", "local branch", "worktree row"]}
                raise
            if not json_output:
                eprint(f"{key}: merged {pr_url} (worktree/branch/link kept)")
            return {"key": key, "branch": branch, "mode": "merge-only",
                    "status": "merged", "pr_url": pr_url,
                    "removed": [f"merged PR {pr_url}"],
                    "kept": ["worktree", "local branch", "worktree row"]}
        if not force and _pr_conflicted(fresh):
            _fail(f"{pr_url} conflicts with its destination branch — remote branch kept.\n"
                  "  Resolve the conflict on the host, then re-run.",
                  EXIT_GENERAL)
        blocked_reason = _merge_blocked_reason(fresh)
        if not force and blocked_reason:
            _fail(f"{pr_url} cannot merge yet ({blocked_reason}) — remote branch kept.\n"
                  "  Resolve it on the host (threads/pipeline/approvals), then re-run.",
                  EXIT_GENERAL)
        try:
            _cli._merge_pr(pr_url, squash=squash, cwd=host_cwd,
                           source_branch=branch, no_squash=not squash)
        except HarnessError as e:
            if force and not _pr_missing(str(e)):
                eprint(f"note: {pr_url} could not be merged ({e}); left open.")
                return {"key": key, "branch": branch, "mode": "merge-only",
                        "status": "merge-failed", "pr_url": pr_url,
                        "removed": [], "kept": ["worktree", "local branch", "worktree row"]}
            raise
        if not json_output:
            eprint(f"{key}: merged {pr_url} (worktree/branch/link kept)")
        return {"key": key, "branch": branch, "mode": "merge-only",
                "status": "merged", "pr_url": pr_url,
                "removed": [f"merged PR {pr_url}"],
                "kept": ["worktree", "local branch", "worktree row"]}
    if pr_url and fresh_state in ("merged", "closed"):
        if not json_output:
            eprint(f"note: {pr_url} already {fresh_state}; nothing to merge.")
        return {"key": key, "branch": branch, "mode": "merge-only",
                "status": "already-merged", "pr_url": pr_url,
                "removed": [], "kept": ["worktree", "local branch", "worktree row"]}
    parsed_kind = parsed.get("kind", "")
    _fail(f"no open PR/MR to merge for {key} ({parsed_kind or 'no PR tracked'}).\n"
          "  Push the branch and open a PR first, then re-run --merge-only.",
          EXIT_GENERAL)


def _cleanup_one(key: str, entry: dict, force: bool, yes: bool,
                 dry_run: bool, json_output: bool, squash: bool = True,
                 merge: bool | None = None, hard_delete: bool = False,
                 recovery=None) -> dict:
    """Clean one linked worktree: merge open PR/MR, gitsmith wt cleanup, close + drop link.

    Shared by `cleanup <ref>` (after confirmation) and the `cleanup --merged`
    loop (after the merged/live-harness/validity gates). The caller owns ref
    resolution and prompts; this only acts. Returns a summary row with
    "status": "cleaned" or "dry-run".

    Soft-delete (default): the MR merge-or-close still runs, local teardown
    is skipped and the row is stamped deleted_at instead of dropped —
    recoverable for 7 days via `link undelete`. The one exception (issue
    #124): a merged feature branch's REMOTE ref is deleted before the stamp
    (host-side `--delete-branch`/`--remove-source-branch` on merge, or a
    `git push origin --delete` backstop when the merge happened outside
    workagent). Local files/branch survive for recovery; stale remote refs
    don't. Long-lived sources (dev/develop/main/master) keep their remote.
    `hard_delete` restores the immediate full teardown.
    """
    from . import cli as _cli  # shim: tests patch cli.*
    repo = Path(entry.get("repo", "")).expanduser()
    branch = entry.get("branch", "")
    pr_url = entry.get("pr_url", "")
    worktree = entry.get("worktree", "")
    stored_ref = entry.get("issue", "") or entry.get("pr_url", "") or key
    # Host CLIs (gh/glab) bind host+remote from the process cwd. The
    # recorded repo can be stale (e.g. a link created while cwd was an
    # unrelated checkout), so prefer the live worktree — it resolves to
    # the real repo via --git-common-dir — and repair the stored repo.
    effective = worktrees.effective_repo_for_entry(dict(entry), default=repo) or repo
    if effective != repo:
        entry["repo"] = str(effective)
        if not dry_run:
            store.record_link(key, {"repo": str(effective)})
    repo = effective
    # cwd for host-CLI calls: the worktree when it still exists (its
    # origin remote is authoritative), else the effective repo root.
    host_cwd = worktree if worktree and Path(worktree).is_dir() else str(repo)
    try:
        parsed = refs.parse_ref(key if not key.startswith("pr:") else stored_ref)
    except HarnessError:
        try:
            parsed = refs.parse_ref(stored_ref)
        except HarnessError:
            parsed = {"kind": "", "tool": "", "repo": "", "number": "",
                      "url": pr_url or stored_ref}
    if dry_run:
        mode = "hard-delete" if hard_delete else "soft-delete"
        would_remove = (_dry_run_local_items(key, branch, worktree)
                        if hard_delete else [f"worktree row {key} (soft-deleted)"])
        return {"key": key, "branch": branch, "repo": str(repo),
                "pr_url": pr_url, "force": force, "mode": mode,
                "status": "dry-run", "merge": pr_url or "",
                "would_remove": would_remove}
    _sc2 = _cli._status_cells
    state = (_sc2(key, dict(entry), refresh_pr=False).get("pr_data")
             or {}).get("state", "")
    tool = _repo_tool(str(repo))
    recorded_url = pr_url
    pr_url, fresh, picked = _cli._resolve_branch_pr(branch, recorded_url, host_cwd,
                                               tool=tool)
    if picked:
        eprint(f"note: acting on {pr_url} (latest for branch {branch}).")
    fresh_state = ((fresh or {}).get("state") or "").lower()
    # A 404 on the fresh lookup means the cached row is stale but the host
    # PR is gone; fall back to cached state unless it is explicitly open.
    if fresh is None and state.lower() not in ("open", "opened"):
        fresh = {"state": state}
        fresh_state = (state or "").lower()
    conflicted = _pr_conflicted(fresh)
    merged_now = False
    remote_deleted = False
    if merge is None:
        # Merge only on explicitly open states; unknown ("") falls back
        # to close-and-remove so offline/cache-miss cleanup still works.
        merge = bool(pr_url) and state in ("open", "opened", "OPEN", "OPENED")
    state_norm = (state or "").lower()
    # Remote close BEFORE local teardown: host-CLI calls run with cwd
    # inside the live worktree (its origin remote is authoritative). After
    # gitsmith removes the worktree the cwd no longer exists and glab falls
    # back to the server cwd — an unrelated checkout — failing with
    # "no git remote points to a known host" (IPG-953). Merge failures
    # raise BEFORE teardown — nothing is torn down on a failed merge.
    open_states = ("open", "opened")
    use_auto_sync = bool(recovery is not None and recovery.auto_sync and merge and pr_url and fresh_state in open_states)
    if not use_auto_sync:
        if (not force and pr_url and fresh_state in open_states and conflicted):
            # Rule 2: conflicted PR stays open; nothing is torn down.
            _fail(f"{pr_url} conflicts with its destination branch — remote branch kept.\n"
                  "  Resolve the conflict on the host, then re-run cleanup.",
                  EXIT_GENERAL)
        blocked_reason = _merge_blocked_reason(fresh)
        if (not force and pr_url and fresh_state in open_states and blocked_reason):
            # Same Rule 2 for non-conflict blockers (e.g. unresolved
            # discussions, pipeline gate): the host would refuse the merge
            # (405), so fail closed BEFORE attempting it — nothing torn down.
            _fail(f"{pr_url} cannot merge yet ({blocked_reason}) — remote branch kept.\n"
                  "  Resolve it on the host (threads/pipeline/approvals), then re-run cleanup.",
                  EXIT_GENERAL)
    # Run-only gate (issue #50): cleanup proceeds regardless of a
    # stale/invalid plan — prodtest state no longer blocks teardown.
    issue_closed: str | None = None
    pr_closed: str | None = None
    if merge:
        try:
            if use_auto_sync:
                from . import cleanup_recovery as _cr
                mres = _cr.run_merge_with_autosync(
                    key=key, entry=dict(entry), pr_url=pr_url, host_cwd=host_cwd,
                    cfg=recovery, fresh_pr=fresh,
                    merge_fn=lambda: bool(_cli._merge_pr(
                        pr_url, squash=squash, cwd=host_cwd,
                        source_branch=branch, no_squash=not squash)),
                )
                remote_deleted = bool(mres.get("remote_deleted", False))
            else:
                remote_deleted = bool(_cli._merge_pr(
                    pr_url, squash=squash, cwd=host_cwd,
                    source_branch=branch, no_squash=not squash))
        except HarnessError as e:
            if force and not _pr_missing(str(e)) and e.exit_code != EXIT_USAGE:
                # Rule 3: --force merge failed (e.g. conflicts) → leave the
                # PR open, keep the remote branch, continue local cleanup.
                issue_closed = _cli._close_issue(parsed, force)
                eprint(f"note: {pr_url} could not be merged ({e}); left open.")
                merged_now = False
            else:
                # 404 without force, or conflict without force: PR stays
                # open, user notified via the raised error; nothing torn down.
                raise
        else:
            merged_now = True
    else:
        issue_closed = _cli._close_issue(parsed, force)
        if state_norm in ("merged", "closed"):
            # Already terminal on the host: closing is a no-op (glab fails
            # "already been merged"), so skip straight to local teardown.
            eprint(f"note: {pr_url} already {state_norm}; skipping remote close.")
        else:
            try:
                pr_closed = _cli._close_pr(parsed, pr_url, force, cwd=host_cwd)
            except HarnessError as e:
                if _pr_missing(str(e)):
                    # 404: host PR is gone; keep the remote branch and the
                    # link so nothing is lost silently.
                    _fail(f"{pr_url} not found on the host (404) — remote branch kept.\n"
                          "  Re-run with the branch deleted manually once confirmed.",
                          EXIT_GENERAL)
                raise
    # gitsmith only removes the local branch (delete_branch=False below):
    # remote deletion is workagent's call. Rule 1: delete the remote branch
    # iff the PR/MR merged with this branch as its source (merged here, or
    # already-merged for this branch, verified via head_ref) AND the source
    # is a feature branch (issue #124: long-lived dev/develop/main/master
    # are standing refs, never deleted). Unmerged PRs — closed, open,
    # conflicted, or left open after a failed --force merge — keep theirs.
    deletable_remote = bool(branch) and _source_needs_squash(branch)
    head_ref = ""
    head_verified = False
    if (pr_url and (merged_now or fresh_state == "merged") and deletable_remote
            and not remote_deleted):
        try:
            head_ref = (refs.fetch_pr_info(refs.parse_ref(pr_url),
                                           cwd=host_cwd).get("head_ref") or "")
            head_verified = bool(head_ref)
        except HarnessError as e:
            eprint(f"warning: cannot verify PR head branch for {pr_url}: {e}; "
                   f"remote branch {branch!r} kept.")
            head_verified = False
    delete_remote = (not remote_deleted and deletable_remote
        and (merged_now or fresh_state == "merged")
        and head_verified and head_ref == branch)
    removed: list[str] = []
    if merged_now and pr_url:
        removed.append(f"merged PR {pr_url}")
    if pr_closed:
        removed.append(f"closed PR {pr_closed}")
    if issue_closed:
        removed.append(f"closed {issue_closed}")
    if not hard_delete:
        # Issue #124: a merged feature PR must not leave its remote branch
        # behind — delete it BEFORE the soft-delete stamp so recovery only
        # restores local files, never a stale remote ref. Long-lived
        # sources (dev/develop/main/master) are standing refs: kept.
        if delete_remote:
            try:
                _cli.run_cmd("git", "-C", str(repo), "push", "origin",
                        "--delete", branch)
                remote_deleted = True
            except HarnessError as e:
                if _remote_branch_gone(str(e)):
                    remote_deleted = True  # host-side delete won the race
                else:
                    eprint(f"warning: remote branch delete failed: {e}")
        # Soft-delete: no local teardown — worktree files and the local
        # branch survive. Only the row is stamped (plus the merged remote
        # delete above).
        deleted_at = store.soft_delete_worktree(key)
        if remote_deleted:
            removed.append(f"remote branch {branch}")
        removed.append(f"worktree row {key} (soft-deleted)")
        tail = (" (soft-deleted; remote branch deleted; local state recoverable "
                "within 7 days via `link undelete`)") if remote_deleted else \
               " (soft-deleted; recover within 7 days via `link undelete`)"
        if not json_output:
            eprint(f"{key}: cleaned{tail}")
        try:
            from . import cli_harness as _h
            _h.record_headless_attempt(
                key, "cleanup", [key, "--yes", "--force"] if force else [key, "--yes"],
                f"harness command: workagent cleanup {key}"
                f" -> cleaned{tail} pr={pr_url or 'none'}",
                exit_code=0, metadata={"mode": "cleanup",
                                       "soft_deleted": True})
        except Exception:
            pass
        return {"key": key, "branch": branch, "mode": "soft-delete",
                "status": "cleaned", "deleted_at": deleted_at,
                "remote_deleted": remote_deleted, "removed": removed}
    from .cli_cleanup_gc import (
        _harness_run_info, _is_main_repo_path, _remove_transcripts,
        _worktree_for_branch,
    )
    wt_raw = str(entry.get("worktree", "") or "")
    wt_path = Path(wt_raw).expanduser() if wt_raw else None
    guard_path = wt_path if wt_path is not None else _worktree_for_branch(repo, branch)
    local_branch_deleted = False
    if guard_path is not None and _is_main_repo_path(guard_path, repo):
        eprint(f"warning: refusing to delete main repo folder {guard_path} for {key}")
        cleanup = {"actions": [], "skipped": "main-repo"}
    else:
        wt_existed = bool(wt_path is not None and wt_path.exists())
        cleanup = gitsmith.cleanup_worktree(repo, branch, delete_branch=False,
                                         force=force, yes=yes)
        if wt_existed and wt_path is not None and not wt_path.exists():
            removed.append(f"worktree dir {wt_raw}")
        try:
            _cli.run_cmd("git", "-C", str(repo), "branch", "-D", branch)
            cleanup.setdefault("actions", []).append(f"deleted local branch {branch}")
            local_branch_deleted = True
        except HarnessError:
            pass
        if local_branch_deleted:
            removed.append(f"local branch {branch}")
    if delete_remote:
        # Remote branch goes LAST: local cleanup already succeeded.
        try:
            _cli.run_cmd("git", "-C", str(repo), "push", "origin",
                    "--delete", branch)
            remote_deleted = True
        except HarnessError as e:
            if _remote_branch_gone(str(e)):
                remote_deleted = True  # host-side delete won the race
            else:
                eprint(f"warning: remote branch delete failed: {e}")
    if remote_deleted:
        removed.append(f"remote branch {branch}")
    # Snapshot the transcript targets before the row (and via FK its runs)
    # goes: cleanup --hard-delete cascades to the AI harness sessions too.
    targets, scoped_dirs = _harness_run_info(key)
    cascaded = store.delete_worktree_row(key)
    t_count = _remove_transcripts(targets, key, scoped_dirs=scoped_dirs) or 0
    removed.append(f"worktree row {key}")
    removed.extend(_format_cascade_items(cascaded, t_count))
    if not json_output:
        tail = " (remote branch deleted)" if remote_deleted \
            else " (remote branch kept)"
        eprint(f"{key}: cleaned{tail}")
    return {"key": key, "branch": branch, "mode": "hard-delete",
            "status": "cleaned", "cleanup": cleanup,
            "remote_deleted": remote_deleted, "cascaded": cascaded,
            "transcripts_removed": t_count, "removed": removed}


def _ensure_prodtest_row(key: str, entry: dict) -> None:
    """Ensure a prodtest_items row exists for the issue key (best effort).

    Preserves existing plan/release fields: the bare upsert only touches
    ``worktree_ref`` (linked key, so the row is attributable post-teardown)
    plus the touch timestamp. Teardown proceeds regardless — never raises.
    """
    try:
        store.upsert_prodtest(_prodtest_issue_key(key, entry), worktree_ref=str(key or ""))
    except Exception as e:
        eprint(f"warning: prodtest row ensure failed: {e}")
