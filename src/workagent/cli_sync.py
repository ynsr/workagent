"""sync command + helpers (moved verbatim from cli.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

import typer

from . import backend, refs, repos, store, trackers, worktrees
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
from .cli_harness import _guard_harness, _run_harness, append_extra_prompt
from .cli_review import _ensure_branch_worktree
from .errors import HarnessError

_COMP = _init_completions()
_complete_refs = _COMP["refs"]

# ── sync ──────────────────────────────────────────────────────────────


@app.command("sync")
@_catch_harness_errors
def sync_cmd(
    ref: Optional[str] = typer.Argument(None, autocompletion=_complete_refs,
                                        help="Issue/PR ref or worktree key (omit: interactive pick)."),
    merge: bool = typer.Option(False, "-m", "--merge", help="Merge locally in the worktree instead of the default remote rebase. The branch is pushed to origin afterwards."),
    rebase: bool = typer.Option(False, "--rebase", help="Rebase via remote host (default). Mutually exclusive with -m/--merge."),
    harness: Optional[str] = typer.Option(None, "--harness", help="On unresolvable conflicts, launch the coding harness in the worktree."),
    run_mode: Optional[str] = typer.Option(None, "--run-mode", help="Run mode: preview|headless|terminal."),
    model: Optional[str] = typer.Option(None, "--model", help="Model id (ACP-discovered; non-ACP harnesses pass --model through when supported)."),
    effort: Optional[str] = typer.Option(None, "--effort", help="Effort level (ACP-discovered; non-ACP harnesses pass --effort through when supported)."),
    yes: bool = typer.Option(False, "--yes", "--force", "-y", help="Skip confirmations."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would run without touching anything."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    session_file: Optional[str] = typer.Option(None, "--session-file", help="Transcript .jsonl path: resumed when non-empty, otherwise used as scope for a fresh session."),
    env_file: Optional[str] = typer.Option(None, "--env-file", help="Shell script sourced before terminal/headless harness commands (default: env_file in config.json, auto-created)."),
    extra_prompt: Optional[str] = typer.Option(None, "--extra-prompt", help="Extra instructions appended to the conflict-resolution prompt."),
    no_auto_register: bool = typer.Option(False, "--no-auto-register", help="Do not auto-register a worktree when ref is an unlinked PR/MR."),
) -> None:
    """Bring a worktree branch up to date with its base branch.

    Default: remote rebase via `gh pr update-branch --rebase` /
    `glab mr rebase` (host merges server-side). With -m/--merge: fetch,
    fast-forward the local default branch and merge it into the
    worktree's branch; the branch is pushed to origin afterwards
    (including after harness-resolved conflicts).

    Example:
      workagent sync IPG-929
      workagent sync IPG-929 --merge
    """
    from . import cli as _cli  # shim: tests patch cli._sync_one
    if merge and rebase:
        _fail("cannot combine --rebase and --merge", EXIT_USAGE)
    if harness:
        backend.get_harness(harness)
    if not isinstance(session_file, str):
        session_file = None
    links = store.load_links()
    if ref:
        try:
            key, _entry, parsed_any = worktrees.resolve_any(ref, links)
        except worktrees.NoLinkedState:
            parsed_any, key = None, ""
        if key:
            keys = [key]
        elif parsed_any is not None and parsed_any["kind"] in ("pr", "mr"):
            if no_auto_register:
                _fail(f"no linked state for {ref}", EXIT_USAGE)
            key = _sync_create_pr_worktree(ref, parsed_any, dry_run, yes=yes)
            if key is None:
                return
            links = store.load_links()
            keys = [key]
        else:
            _fail(f"no linked state for {ref}", EXIT_USAGE)
    else:
        if not links:
            _fail("no linked worktrees", EXIT_USAGE)
        if not sys.stdin.isatty():
            _fail("no ref given and stdin is not a TTY — pass a ref",
                  EXIT_USAGE)
        keys = [worktrees.pick_worktree("sync", list(links), links)]
    results = []
    for k in keys:
        entry = links[k]
        eprint(f"syncing {k} …")
        if not yes and not dry_run and sys.stdin.isatty():
            if not typer.confirm(f"sync {k} ({entry.get('branch', '?')})?"):
                _fail("aborted", EXIT_USAGE)
        results.append(_cli._sync_one(k, entry, merge=merge,
                                 harness=harness, yes=yes,
                                 dry_run=dry_run, json_output=json_output,
                                 session_file=session_file, extra_prompt=extra_prompt,
                                 env_file=env_file, run_mode=run_mode,
                                 model=model, effort=effort))
    if json_output:
        out = results[0] if len(results) == 1 and ref else results
        print(json.dumps(out, indent=2, ensure_ascii=False))


def _sync_create_pr_worktree(ref: str, parsed: dict, dry_run: bool,
                             *, yes: bool = True) -> str | None:
    """Create the branch-keyed worktree for an unregistered PR/MR ref.

    Returns the link key (the source branch name); the shared helper
    reuses an already-recorded row when one exists. Dry-run prints the
    plan without creating anything and returns None.
    """
    from . import cli_review as _cr
    if dry_run:
        _, preview = _cr.auto_register_pr_worktree(ref, parsed, yes=yes, dry_run=True)
        _print_result(preview, False)
        return None
    key, _entry = _cr.auto_register_pr_worktree(ref, parsed, yes=yes)
    return key


def result_failed(result: dict) -> bool:
    """True when a sync result reports a failure state."""
    return result.get("result") in ("conflict", "needs-harness", "missing-worktree", "error") \
        or result.get("result", "").startswith("conflict-") \
        or result.get("result") is None

def _fail_on_deleted_branch(key: str, entry: dict, pr: dict | None,
                            dry_run: bool = False) -> None:
    """Abort sync when the branch is gone on the remote and the MR is done.

    Detection is two-part (per user choice): the cached PR state must be
    merged/closed, AND `git ls-remote` must show no remote ref. Either
    side alone is insufficient — cached state can be stale, and a missing
    ref alone could be a fetch hiccup on a live branch.
    """
    state = ((pr or {}).get("state") or "").lower()
    if state not in ("merged", "closed"):
        return
    wt = entry.get("worktree", "")
    branch = entry.get("branch", "")
    if not wt or not branch:
        return
    if dry_run:
        # A dry run promises to touch nothing — no network probe. The
        # cached terminal state alone is enough to warn here.
        _fail(f"{key}: PR/MR is {state} and origin/{branch} looks deleted — "
              f"nothing to sync; run `workagent cleanup {key}`", EXIT_GENERAL)
    try:
        from . import errors as _errors
        out = _errors.run_cmd("git", "-C", wt, "ls-remote", "--heads",
                              "origin", branch, echo=False)
    except HarnessError:
        return  # offline/unknown — let the normal sync path report it
    if out:
        return
    _fail(f"{key}: PR/MR is {state} and origin/{branch} no longer exists "
          f"on the remote — nothing to sync; "
          f"run `workagent cleanup {key}`", EXIT_GENERAL)


def _record_no_harness_run(key: str, result: dict, exit_code: int = 0) -> None:
    """Persist a preview run for sync paths that never launch.

    No-harness outcomes (merged/up-to-date/rebased/conflict) run no harness,
    so `_run_harness` never records them. Every work run must still produce a
    record in the runs table, so stamp a preview run here (best effort;
    sync continues on failure). Excluded from `latest_review_run`
    (type sync, state preview) so fix-continue never reuses these.
    Dry-run plans (would-*) record nothing: --dry-run must not touch state.
    """
    from .cli_harness import record_preview_run
    args = [key]
    if result.get("strategy"):
        args += ["-m" if result["strategy"] == "local-merge" else "--rebase"]
    rid = record_preview_run(key, "sync", "", "",
                             f"{key}: {result.get('result', '')}",
                             exit_code, args=args)
    if rid:
        result["run_id"] = rid

def _sync_one(key: str, entry: dict, merge: bool,
              harness: str | None = None,
              yes: bool = False, dry_run: bool = False, json_output: bool = False,
              session_file: str | None = None, extra_prompt: str | None = None,
              env_file: str | None = None,
              use_harness: str | bool | None = None,
              acp: bool = False, run_mode: "str | None" = None,
              model: "str | None" = None, effort: "str | None" = None) -> dict:
    from . import cli as _cli  # shim: tests patch cli.*
    if harness is None and use_harness is not None:
        harness = store.default_harness() if use_harness is True else (str(use_harness) if use_harness else None)
    if not isinstance(session_file, str):
        session_file = None
    wt = entry.get("worktree", "")
    branch = entry.get("branch", "")
    repo = entry.get("repo", "")
    result: dict = {"key": key, "branch": branch, "strategy": None, "result": None}
    if not wt or not Path(wt).exists():
        result["result"] = "missing-worktree"
        eprint(f"{key}: worktree missing — skipped")
        _record_no_harness_run(key, result, exit_code=1)
        return result
    dirty = sync_mod.dirty_files(Path(wt))
    if dirty:
        if sync_mod.merge_in_progress(Path(wt)):
            hint = (" — a merge is in progress; resolve conflicts, commit the "
                    "merge, and push")
        elif sync_mod.rebase_in_progress(Path(wt)):
            hint = (" — a rebase is in progress; resolve conflicts, continue "
                    "or abort the rebase, and push")
        else:
            hint = ""
        _fail(f"{key}: worktree has uncommitted changes: {', '.join(dirty)}"
              f"{hint}", EXIT_GENERAL)
    cells = _cli._status_cells(key, entry, refresh_pr=False)
    pr = cells["pr_data"]
    tool = store.get_cached_pr_tool(branch, repo) or _cli._repo_tool(repo)
    db = cells["base_branch"] or _cli._repo_default_branch(repo)
    _fail_on_deleted_branch(key, entry, pr, dry_run)
    # A recorded pr_url seed (state "") is display-only: it never reached a
    if merge or not pr or not pr.get("state"):
        if not db:
            _fail(f"{key}: cannot determine default branch for {repo}", EXIT_GENERAL)
        out = _sync_local_merge(key, wt, branch, db, result,
                                harness=harness, yes=yes,
                                dry_run=dry_run, json_output=json_output,
                                session_file=session_file, extra_prompt=extra_prompt,
                                env_file=env_file, acp=acp, run_mode=run_mode,
                                model=model, effort=effort, merge=merge)
        if out.get("result") in ("merged", "rebased", "up-to-date"):
            _record_no_harness_run(key, out)
        return out
    # Remote rebase (default): host rebases the branch on its base.
    result["strategy"] = "remote-rebase"
    if dry_run:
        result["result"] = f"would-rebase-via-{tool}"
        eprint(f"{key}: would run {tool} rebase for PR #{pr['number']} ({pr['url']})")
        return result
    try:
        sync_mod.rebase_remote(tool, pr, Path(wt))
    except HarnessError as e:
        eprint(f"{key}: {tool} rebase failed ({e}) — falling back to "
               "local rebase")
        result["strategy"] = "local-rebase"
        result["fallback"] = True
        if not db:
            _fail(f"{key}: cannot determine default branch for {repo}", EXIT_GENERAL)
        out = _sync_local_merge(key, wt, branch, db, result,
                                harness=harness, yes=yes,
                                dry_run=False, json_output=json_output,
                                session_file=session_file, extra_prompt=extra_prompt,
                                env_file=env_file, acp=acp, run_mode=run_mode,
                                model=model, effort=effort, merge=merge)
        if out.get("result") in ("merged", "rebased", "up-to-date"):
            _record_no_harness_run(key, out)
        return out
    result["result"] = "rebased"
    eprint(f"{key}: rebased PR #{pr['number']} via {tool}")
    result["pull"] = sync_mod.pull_rebased(Path(wt), branch)
    eprint(f"{key}: worktree updated from rebased origin/{branch} "
           f"({result['pull']})")
    _record_no_harness_run(key, result)
    return result


def _sync_local_merge(key: str, wt: str, branch: str, db: str, result: dict,
                      harness: str | None = None,
                      yes: bool = False, dry_run: bool = False,
                      json_output: bool = False, session_file: str | None = None, extra_prompt: str | None = None,
                      env_file: str | None = None,
                      use_harness: str | bool | None = None,
                      acp: bool = False, run_mode: "str | None" = None,
                      model: "str | None" = None, effort: "str | None" = None,
                      merge: bool = True) -> dict:
    """Local sync flow shared by --merge, no-PR fallback, and rebase
    failure fallback (when merge=False, tries local_rebase with
    deterministic CHANGELOG.md auto-resolution before escalating to
    the AI rebase harness)."""
    from . import cli as _cli  # shim: tests patch cli._run_harness/_guard_harness
    if harness is None and use_harness is not None:
        harness = store.default_harness() if use_harness is True else (str(use_harness) if use_harness else None)
    if not isinstance(session_file, str):
        session_file = None
    if not merge:
        result["strategy"] = "local-rebase"
        if dry_run:
            result["result"] = "would-rebase"
            eprint(f"{key}: would rebase {branch} onto origin/{db} in {wt}")
            return result
        try:
            pulled = sync_mod.sync_remote_branch_for_rebase(Path(wt), branch)
            if pulled == "fast-forward":
                eprint(f"{key}: pulled origin/{branch} ({pulled})")
                result["pulled"] = pulled
            out = sync_mod.local_rebase(Path(wt), db)
        except HarnessError as e:
            eprint(f"{key}: local rebase failed ({e}) — escalating to harness")
            return _handle_merge_conflict(key, wt, branch, db, result,
                                          harness, yes, json_output,
                                          session_file, None, extra_prompt,
                                          env_file, None, acp, run_mode, model, effort, merge=False)
        if out["status"] == "conflict":
            eprint(f"{key}: rebase conflicts in: {', '.join(out['conflicts'])}")
            return _handle_merge_conflict(key, wt, branch, db, result,
                                          harness, yes, json_output,
                                          session_file, out["conflicts"], extra_prompt,
                                          env_file, None, acp, run_mode, model, effort, merge=False)
        if out["status"] == "up-to-date":
            result["result"] = "up-to-date"
            eprint(f"{key}: already up to date")
            return result
        result["result"] = "rebased"
        if out.get("changelog_auto_resolved"):
            result["changelog_auto_resolved"] = out["changelog_auto_resolved"]
            eprint(f"{key}: rebased {branch} onto {db} "
                   f"(auto-resolved CHANGELOG.md Unreleased conflict)")
        else:
            eprint(f"{key}: rebased {branch} onto {db}")
        sync_mod.push_force_with_lease(Path(wt), branch)
        eprint(f"{key}: pushed {branch} (--force-with-lease)")
        result["pushed"] = True
        return result
    result["strategy"] = "local-merge"
    if dry_run:
        result["result"] = "would-merge"
        eprint(f"{key}: would merge origin/{db} into {branch} in {wt}")
        return result
    # Pull origin/<branch> first: merge/push on a stale local tip either
    # conflicts spuriously or gets push-rejected (fetch first). A pull
    # conflict is left in progress for the same harness/prompt resolution
    # path as a base-merge conflict below.
    try:
        pulled = sync_mod.pull_branch(Path(wt), branch)
        if pulled != "up-to-date":
            eprint(f"{key}: pulled origin/{branch} ({pulled})")
            result["pulled"] = pulled
    except HarnessError as e:
        conflicts = sync_mod._conflicted_files(Path(wt))
        eprint(f"{key}: {e}")
        return _handle_merge_conflict(key, wt, branch, db, result,
                                      harness, yes, json_output,
                                      session_file, conflicts or ["<unknown>"], extra_prompt,
                                      env_file, None, acp, run_mode, model, effort, merge=merge)
    out = sync_mod.local_merge(Path(wt), db)
    if out["status"] == "conflict":
        handled = sync_mod.auto_resolve_changelog(Path(wt), out["conflicts"])
        if not handled:
            eprint(f"{key}: conflicts in: {', '.join(out['conflicts'])}")
            return _handle_merge_conflict(key, wt, branch, db, result,
                                          harness, yes, json_output,
                                          session_file, out["conflicts"], extra_prompt,
                                          env_file, None, acp, run_mode, model, effort, merge=merge)
        result["result"] = "merged"
    elif out["status"] == "up-to-date" and result.get("pulled") == "merged":
        result["result"] = "merged"
        eprint(f"{key}: pulled origin/{branch} (merged) — pushing")
    elif out["status"] == "up-to-date":
        result["result"] = "up-to-date"
        eprint(f"{key}: already up to date")
    else:
        result["result"] = "merged"
        eprint(f"{key}: merged {db} into {branch}")
        if out.get("changelog_repaired"):
            eprint(f"{key}: repaired misplaced Unreleased entries")
            result["changelog_repaired"] = True
        if sync_mod.prune_merged_changelog(Path(wt)):
            eprint(f"{key}: pruned released lines from Unreleased")
            result["changelog_pruned"] = True
    if result["result"] == "merged":
        sync_mod.push(Path(wt), branch)
        eprint(f"{key}: pushed {branch}")
        result["pushed"] = True
    return result

def _sync_conflict_prompt(branch: str, db: str, conflicts: list[str] | None,
                          *, merge: bool, extra_prompt: str | None = None,
                          harness: str | None = None) -> str:
    """Build the compact conflict-resolution prompt for merge or rebase sync mode."""
    from . import prompts as _prompts

    skill = _prompts.skill_ref("workagent-sync", harness)
    mode = "merge" if merge else "rebase"
    lines = [
        f"Use {skill}.",
        f"Mode: {mode}",
        f"Branch: {branch}",
        f"Base branch: {db}",
    ]
    if merge:
        files = ", ".join(conflicts or ["<unknown>"])
        lines.append(f"Conflicts: {files}")
    return append_extra_prompt("\n".join(lines), extra_prompt)


def _handle_merge_conflict(key: str, wt: str, branch: str, db: str,
                           result: dict, harness: str | None = None,
                           yes: bool = False,
                           json_output: bool = False, session_file: str | None = None,
                           conflicts: list[str] | None = None, extra_prompt: str | None = None,
                           env_file: str | None = None,
                           use_harness: str | bool | None = None,
                   acp: bool = False, run_mode: "str | None" = None,
                   model: "str | None" = None, effort: "str | None" = None,
                   merge: bool = True) -> dict:
    """Harness/prompt resolution for a merge left in progress or AI rebase."""
    from . import cli as _cli  # shim: tests patch cli._run_harness/_guard_harness
    if harness is None and use_harness is not None:
        harness = store.default_harness() if use_harness is True else (str(use_harness) if use_harness else None)
    run_harness_now = bool(harness) or yes
    selected_harness = harness or store.default_harness()
    harness_result = "conflict-harness" if merge else "rebase-harness"
    confirm_msg = ("launch the harness to resolve?" if merge
                   else "launch the harness to rebase?")
    if run_harness_now or (sys.stdin.isatty() and typer.confirm(confirm_msg)):
        result["result"] = harness_result
        result["command"] = "sync"
        prompt = _sync_conflict_prompt(branch, db, conflicts, merge=merge,
                                       extra_prompt=extra_prompt,
                                       harness=selected_harness)
        _cli._guard_harness(key, wt)
        try:
            _cli._run_harness(selected_harness, prompt, wt, wt,
                         no_tty=bool(yes),
                         launch=True,
                         result=result, json_output=json_output, run_key=key,
                         session_file=session_file, env_file=env_file,
                         run_mode=run_mode, model=model, effort=effort)
        except HarnessError as e:
            if not e.failure_phase:
                raise HarnessError(str(e), exit_code=e.exit_code,
                                   failure_phase="harness") from e
            raise
    elif sys.stdin.isatty():
        _fail("aborted (merge left in progress; abort with `git merge --abort`)"
              if merge else "aborted", EXIT_USAGE)
    else:
        result["result"] = "conflict" if merge else "needs-harness"
        msg = ("conflicts need human resolution" if merge
               else "rebase needs AI harness")
        eprint(f"{key}: {msg} — re-run with --harness or --yes to auto-launch the harness")
        _record_no_harness_run(key, result, exit_code=1)
    return result

