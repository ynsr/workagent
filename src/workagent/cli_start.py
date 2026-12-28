"""`start` command + _start_from_pr helper (moved verbatim from cli.py).

Registered on the shared `cli_core.app`; cli.py imports this module
for its side effect. Autocompletion callbacks come from cli_core.
"""
from __future__ import annotations

import os
import sys

from pathlib import Path
from typing import Optional

import typer

from . import backend, gitsmith, refs, repos, store, trackers, worktrees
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
from .cli_harness import _guard_harness, _launch_in_worktree, _run_harness, append_extra_prompt, is_exec_mode
from .cli_review import _ensure_branch_worktree, _preview_branch_key, _resolve_pr_checkout, _resolve_pr_remote
from .errors import HarnessError

def _backfill_active_flow_and_runs(key: str) -> None:
    """Best-effort: stamp worktree_ref onto the active flow and parent/step runs
    as soon as `record_link` persists the worktree, before the harness blocks."""
    if not key:
        return
    raw_fid = (os.environ.get("WORKAGENT_FLOW_ID") or "").strip()
    if raw_fid:
        try:
            fid = int(raw_fid)
            if fid > 0:
                store.update_flow(fid, worktree_ref=key)
        except Exception as exc:
            eprint(f"[workagent] warning: failed to backfill flow {raw_fid}: {exc}")
    run_ids: set[int] = set()
    for var in ("WORKAGENT_RUN_ID", "WORKAGENT_PARENT_RUN_ID", "WORKAGENT_STEP_RUN_ID"):
        raw = (os.environ.get(var) or "").strip()
        if raw:
            try:
                val = int(raw)
                if val > 0:
                    run_ids.add(val)
            except ValueError:
                pass
    if run_ids:
        try:
            from . import store_sqlite as _sq
            db = _sq.db_path()
            if db.exists():
                for rid in run_ids:
                    try:
                        _sq.adopt_run(db, rid, worktree_ref=key)
                    except Exception as exc:
                        eprint(f"[workagent] warning: failed to backfill run {rid}: {exc}")
        except Exception as exc:
            eprint(f"[workagent] warning: failed to backfill runs: {exc}")


def _resolve_repo_for_compare(explicit: str) -> str:
    """Registry/local-path view of --repo for the reuse comparison.
    A registered name maps to its path; anything else passes through
    (never clone: a URL here must not mint side effects before the check)."""
    try:
        got = (store.load_repos() or {}).get(explicit, {})
        if isinstance(got, dict) and str(got.get("path", "") or ""):
            return str(got.get("path", ""))
    except Exception as exc:
        eprint(f"warning: repo registry unreadable ({exc}); comparing --repo literally")
    return explicit

def _same_repo_path(a: str, b: str) -> bool:
    """True when two repo paths name the same directory (no false disagree)."""
    if not a or not b:
        return False
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except OSError:
        return str(a) == str(b)


def _exact_live_worktree_keys(ref: str, links: dict) -> list[str]:
    """Exact link-key, branch, or normalized-path hits whose worktree exists on disk."""
    needle = (ref or "").strip()
    if not needle:
        return []

    def _is_live(entry: object) -> bool:
        if not isinstance(entry, dict):
            return False
        wt = str(entry.get("worktree", "") or "")
        return bool(wt) and Path(wt).is_dir()

    if needle in links and _is_live(links.get(needle)):
        return [needle]
    branch_hits = sorted(
        k for k, v in links.items()
        if _is_live(v) and needle == str(v.get("branch", "") or "")
    )
    if branch_hits:
        return branch_hits
    want = worktrees._norm_path(needle)
    if want:
        path_hits = sorted(
            k for k, v in links.items()
            if _is_live(v) and want == worktrees._norm_path(str(v.get("worktree", "") or ""))
        )
        if path_hits:
            return path_hits
    return []

_COMP = _init_completions()
_complete_repos = _COMP["repos"]
_complete_branches = _COMP["branches"]

from .cli_core import _DEFAULT_BRANCH_NAMES as _CORE_DEFAULTS

@app.command("start")
@_catch_harness_errors
def start(
    ref: str = typer.Argument(..., help="Issue key/URL, OWNER/REPO#NUM, or bare number."),
    repo: Optional[str] = typer.Option(None, "--repo", autocompletion=_complete_repos, help="Registered name, local path, or clone URL."),
    related_repo: Optional[list[str]] = typer.Option(None, "--related-repo", autocompletion=_complete_repos, help="Additional repo checkouts to fan out (repeatable): one child worktree per repo on the same branch."),
    depth: int = typer.Option(7, "--depth", help="Clone depth for repo URLs."),
    base: Optional[str] = typer.Option(None, "--base", autocompletion=_complete_branches, help="Base branch (default: repo default). A non-default branch runs on that branch instead of creating a new one."),
    harness: Optional[str] = typer.Option(None, "--harness", help="Harness to run (default: configured)."),
    run_mode: Optional[str] = typer.Option(None, "--run-mode", help="Run mode: preview|headless|terminal (default: derived from --launch/--terminal; Web AI harnesses default to headless)."),
    model: Optional[str] = typer.Option(None, "--model", help="Model id (ACP-discovered; non-ACP harnesses pass --model through when supported)."),
    effort: Optional[str] = typer.Option(None, "--effort", help="Effort level (ACP-discovered; non-ACP harnesses pass --effort through when supported)."),
    no_tty: bool = typer.Option(False, "--no-tty", help="Run harness non-interactively (auto commit/push/MR prompt suffix)."),
    launch: bool = typer.Option(False, "-L", "--launch", help="Launch the harness in the worktree (default: print the harness command and land in an interactive shell inside the worktree)."),
    terminal: bool = typer.Option(False, "--terminal", help="Open the harness command in the OS terminal instead of running headless (mutually exclusive with --launch)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print plan without acting."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompts."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    session_file: Optional[str] = typer.Option(None, "--session-file", help="Transcript .jsonl path to resume or populate."),
    env_file: Optional[str] = typer.Option(None, "--env-file", help="Shell script sourced before terminal/headless harness commands (default: env_file in config.json, auto-created)."),
    extra_prompt: Optional[str] = typer.Option(None, "--extra-prompt", help="Extra instructions appended to the harness prompt."),
    no_status: bool = typer.Option(False, "--no-status", help="Skip automatic issue status transitions."),
    no_review: bool = typer.Option(False, "--no-review", help="Chain has no later review step: post-start status is 'done' when no PR/MR exists, else 'code review'."),
    plan: bool = typer.Option(False, "--plan", help="Plan mode: no implementation — brainstorm/grill the user, write spec+plan MD files, push and open a PR/MR, then stop."),
    register_only: bool = typer.Option(False, "--register-only", help="Check preconditions and create/register the worktree without launching an AI harness."),
) -> None:
    """Create worktree from issue and launch harness.

    Example:
      workagent start https://github.com/OWNER/REPO/issues/22
      workagent start OWNER/REPO#22 --repo my-checkout --no-tty
      workagent start OWNER/REPO#22 --dry-run
      workagent start OWNER/REPO#22 --base feat/22--add-login
      workagent start OWNER/REPO#22 --launch
    """
    if terminal and launch:
        _fail("--terminal cannot be used with --launch (pick one run mode)", EXIT_USAGE)
    parsed: dict | None = None
    parse_err: HarnessError | None = None
    try:
        parsed = refs.parse_ref(ref)
    except HarnessError as e:
        parse_err = e
    links = store.load_links()
    key = ""
    existing: dict = {}
    if parsed is None:
        live_hits = _exact_live_worktree_keys(ref, links)
        if not live_hits:
            if parse_err is not None:
                raise parse_err
            raise HarnessError(f"cannot parse issue/PR ref: {ref}", exit_code=EXIT_USAGE)
        resolved: str | list[str] = live_hits[0] if len(live_hits) == 1 else live_hits
        key = worktrees.pick_worktree(ref, resolved, links)
        existing = links.get(key, {})
        fallback_ref = str(existing.get("issue_url", "") or existing.get("issue", "") or existing.get("pr_url", "") or "")
        if fallback_ref:
            try:
                parsed = refs.parse_ref(fallback_ref)
            except HarnessError:
                parsed = None
        if parsed is not None and parsed["kind"] in ("pr", "mr") and related_repo:
            _fail("--related-repo is not supported in PR/MR mode (start from the issue instead)", EXIT_USAGE)
    else:
        pr_mode = parsed["kind"] in ("pr", "mr")
        if pr_mode and related_repo:
            _fail("--related-repo is not supported in PR/MR mode (start from the issue instead)", EXIT_USAGE)
        if pr_mode:
            return _start_from_pr(ref, parsed, repo, depth, harness, no_tty,
                                  launch, dry_run, yes, json_output,
                                  session_file, extra_prompt, terminal=terminal,
                                  env_file=env_file, run_mode=run_mode,
                                  model=model, effort=effort,
                                  register_only=register_only is True)
        bare = refs.issue_key(parsed)
        if parsed["tool"] == "jira" and repo:
            # Explicit --repo pins the worktree: suffix first so each repo gets
            # its own row. Dual-resolve: a bare legacy row for the same issue
            # in the SAME repo still reuses — else gitsmith --resume returns the
            # same branch and record_link crashes on UNIQUE(repo_key, branch).
            explicit_path = repos.resolve_repo(repo, Path.cwd(), depth=depth)
            key = refs.issue_key(parsed, explicit_path.name)
            existing = links.get(key, {})
            if not (existing.get("worktree")
                    and Path(str(existing.get("worktree", ""))).is_dir()):
                kin = [k for k in refs.matching_issue_keys(bare, links)
                       if (links.get(k) or {}).get("worktree")
                       and Path(str((links.get(k) or {}).get("worktree", ""))).is_dir()
                       and _same_repo_path(str((links.get(k) or {}).get("repo", "")),
                                           str(explicit_path))]
                if len(kin) == 1:
                    key = kin[0]
                    existing = links.get(key, {})
                elif len(kin) > 1:
                    _fail(f"{bare} has {len(kin)} linked worktrees in {explicit_path}"
                          f" ({', '.join(sorted(kin))}) — re-run with --repo <name|path> to pick one", EXIT_USAGE)
        else:
            key = bare
            kin = [k for k in refs.matching_issue_keys(bare, links)
                   if (links.get(k) or {}).get("worktree")
                   and Path(str((links.get(k) or {}).get("worktree", ""))).is_dir()]
            existing = links.get(kin[0], {}) if len(kin) == 1 else {}
            if len(kin) > 1:
                _fail(f"{bare} has {len(kin)} linked worktrees ({', '.join(sorted(kin))})"
                      f" — re-run with --repo <name|path> to pick one", EXIT_USAGE)
            if kin:
                key = kin[0]
    if existing.get("worktree") and Path(str(existing["worktree"])).is_dir():
        # Rule 1: the issue is already linked — reuse that worktree (never
        # create a second one, never touch the CWD). Its repo wins; an
        # explicit --repo that disagrees is a usage error, not a silent drop.
        _want = _resolve_repo_for_compare(str(repo)) if repo else ""
        if repo and str(existing.get("repo", "")) and not _same_repo_path(_want, str(existing.get("repo", ""))):
            _fail(f"--repo {repo} disagrees with the linked worktree repo"
                  f" {existing.get('repo', '')} for {key}", EXIT_USAGE)
        eprint(f"note: reusing linked worktree {existing['worktree']} for {key}")
        _reuse_ref = str(existing.get("issue_url", "") or existing.get("issue", "") or "")
        if dry_run:
            _print_result({"dry_run": True, "repo": str(existing.get("repo", "")),
                           "worktree": str(existing.get("worktree", "")),
                           "branch": str(existing.get("branch", "")),
                           "key": key, "reused": True,
                           "tracker": trackers.tracker_id(parsed) if parsed is not None else "",
                           "tracker_link": "reused"}, json_output)
            if not no_status and _reuse_ref:
                from . import issue_status as _st
                _st.set_issue_status(_reuse_ref, "in progress", dry_run=True)
            return
        if not no_status and _reuse_ref:
            from . import issue_status as _st
            _st.set_issue_status(_reuse_ref, "in progress", dry_run=False)
        _backfill_active_flow_and_runs(key)
        if register_only is True:
            _print_result({"worktree_path": str(existing.get("worktree", "")),
                           "branch": str(existing.get("branch", "")),
                           "repo": str(existing.get("repo", "")),
                           "key": key, "reused": True, "command": "start",
                           "register_only": True}, json_output)
            return
        _launch_in_worktree(key, existing, harness, no_tty, launch,
                            session_file, json_output, extra_prompt,
                            terminal=terminal, env_file=env_file, plan=plan,
                            run_mode=run_mode, model=model, effort=effort)
        if _reuse_ref:
            _start_post_status(_reuse_ref, launch, terminal, no_status, no_review, run_mode=run_mode, harness=harness)
        return
    r, detected_default, tid, outcome = trackers.resolve_repo_for_ref(
        parsed, repo, Path.cwd(), depth=depth,
        yes=yes, persist=not dry_run)
    # --base naming a non-default branch: run on that existing branch (worktree
    # checked out at it, upstream origin/<branch>); no new branch is created.
    branch_mode = base is not None and base != detected_default and base not in _CORE_DEFAULTS
    base_branch = base or detected_default
    cwd_root = repos.repo_root(Path.cwd())
    cur = repos.current_branch(r) if cwd_root == r else None
    # Running from inside a linked worktree on a non-protected branch
    # continues on that branch: the worktree exists, no new branch is created.
    cwd_branch = repos.worktree_branch(Path.cwd()) if cwd_root is not None else None
    cwd_mode = (cwd_branch is not None
                and cwd_branch not in _CORE_DEFAULTS
                and cwd_branch != detected_default)
    if cur and cur != base_branch and not yes and not dry_run and sys.stdin.isatty() and not cwd_mode:
        if branch_mode:
            eprint(f"note: repo is on '{cur}', worktree will check out existing branch '{base}'.")
        else:
            eprint(f"note: repo is on '{cur}', worktree will branch from '{base_branch}'.")
    elif cwd_mode and not yes and not dry_run and sys.stdin.isatty():
        eprint(f"note: continuing on existing branch '{cwd_branch}' (current worktree); no new branch created.")

    issue = refs.fetch_issue(parsed)
    if parsed["tool"] == "jira":
        key = refs.issue_key(parsed, Path(r).name)
    harness_name = harness or store.default_harness()

    # gitsmith detects the tracker from a URL (--link must be a URL, never a
    # shorthand like `OWNER/REPO#N`); build full issue URLs from parsed refs.
    link_url: str | None = None
    if parsed["tool"] == "jira":
        if parsed["url"].startswith("http"):
            link_url = parsed["url"]
        else:
            site = refs.jira_site()
            if site:
                link_url = f"{site}/browse/{parsed['number']}"
    elif parsed["tool"] == "gh" and parsed["repo"]:
        link_url = refs.issue_url(key) or None
    elif parsed["tool"] == "glab" and parsed["repo"]:
        # parse_ref only yields full GitLab issue URLs today; keep the guard
        # explicit so a future shorthand still can't leak a non-URL --link.
        link_url = parsed["url"] if parsed["url"].startswith("http") else None
    elif parsed["repo"]:
        link_url = parsed["url"] if parsed["url"].startswith("http") else None
    issue_id, slug = gitsmith.build_branch_for_issue(parsed, issue["title"])
    if parsed["tool"] == "jira" and not issue_id:
        issue_id = parsed["number"]
    related_paths = _resolve_related_repos(related_repo, r, depth=depth)

    if dry_run:
        result = {"dry_run": True, "repo": str(r),
                  "base": detected_default if branch_mode else base_branch,
                  "issue": {"title": issue["title"]}, "harness": harness_name,
                  "key": key, "tracker": tid, "tracker_link": outcome,
                  "link": None if (branch_mode or cwd_mode) else link_url}
        if related_paths:
            result["related_repos"] = [name for name, _ in related_paths]
        if branch_mode:
            result["branch"] = base
        elif cwd_mode:
            result["branch"] = cwd_branch
        _print_result(result, json_output)
        if not no_status:
            from . import issue_status as _st
            _st.set_issue_status(link_url or ref, "in progress", dry_run=True)
        return
    if branch_mode:
        wt = gitsmith.start_worktree(r, branch=base, base=detected_default)
    elif cwd_mode:
        wt = gitsmith.start_worktree(r, branch=cwd_branch, base=detected_default)
    else:
        wt = gitsmith.start_worktree(r, issue=issue_id, slug=slug, link=link_url, base=base_branch)
    worktree = wt.get("worktree_path", "")
    branch = wt.get("branch", "")
    # Last-resort guard: gitsmith --resume can hand back an already-recorded
    # (repo, branch) under a different key (e.g. suffixed vs bare legacy).
    # Reusing that row beats a UNIQUE(repo_key, branch) crash.
    prior = worktrees.recorded_key(worktree, branch, store.load_links(include_inactive=True), repo=str(r))
    if isinstance(prior, str) and prior != key:
        key = prior
    rec = {"issue": ref, "worktree": worktree, "branch": branch, "repo": str(r)}
    if issue.get("title"):
        rec["issue_title"] = str(issue["title"])
    if link_url and link_url.startswith("http"):
        rec["issue_url"] = link_url
    if related_paths:
        rec["related_repos"] = [str(p) for _, p in related_paths]
    store.record_link(key, rec)
    _backfill_active_flow_and_runs(key)
    # Remember the repo under a derived name for future --repo picks.
    try:
        repos.register_repo(repos.repo_name(r), r)
    except HarnessError:
        pass
    child_paths = _fan_out_related(parsed, key, branch, base_branch, related_paths)
    result = {"worktree_path": worktree, "branch": branch,
              "base": detected_default if branch_mode else base_branch,
              "key": key, "harness": harness_name, "command": "start"}
    eprint(f"worktree: {worktree}  branch: {branch}")
    if register_only is True:
        if not no_status:
            from . import issue_status as _st
            _st.set_issue_status(link_url or ref, "in progress", dry_run=False)
        result["register_only"] = True
        _print_result(result, json_output)
        return
    prompt = backend.prompt_for_issue(issue["title"], issue["body"], ref,
                                      worktree=worktree, branch=branch,
                                      related_paths=child_paths, plan_mode=plan,
                                      harness=harness_name)
    if issue.get("title"):
        result["issue_title"] = str(issue["title"])
    prompt = append_extra_prompt(prompt, extra_prompt)
    if is_exec_mode(launch, False, run_mode, harness=harness_name, terminal=terminal):
        _guard_harness(key, worktree)
    _run_harness(harness_name, prompt, worktree, str(r), no_tty, launch,
                 result, json_output, run_key=key, session_file=session_file,
                 terminal=terminal, env_file=env_file,
                 run_mode=run_mode, model=model, effort=effort)
    _start_post_status(link_url or ref, launch, terminal, no_status, no_review,
                       pr_url=_discover_branch_pr(str(r), branch), run_mode=run_mode,
                       harness=harness_name)


def _discover_branch_pr(repo: str, branch: str) -> str:
    """Best-effort PR/MR URL for *branch* ("" when none). Never raises."""
    try:
        from pathlib import Path as _P
        from . import repos as _repos
        tool = _repos._detect_host_cli(_P(repo)) if repo else ""
    except Exception:
        return ""
    try:
        from . import refs as _refs
        prs = _refs.fetch_pr_list_for_branch(tool, branch, cwd=repo) or []
    except Exception:
        return ""
    for pr in prs or []:
        url = str((pr or {}).get("url", "") or "")
        if url:
            return url
    return ""


def _start_post_status(issue_ref: str, launch: bool, terminal: bool,
                       no_status: bool, no_review: bool, pr_url: str = "",
                       acp: bool = False, run_mode: "str | None" = None,
                       harness: "str | None" = None) -> None:
    """Post-start transition after headless harness success (best effort).

    Done-branch: `code review` when a PR/MR exists (or one is expected via
    no_review=False), else `done`. Opt-out via --no-status.
    """
    if no_status or not is_exec_mode(launch, acp, run_mode, harness=harness, terminal=terminal) or terminal:
        return
    from . import issue_status as _st
    if no_review:
        _st.settle_issue_post_work(issue_ref, pr_url, dry_run=False)
        return
    _st.set_issue_status(issue_ref, "code review", dry_run=False)


def _resolve_related_repos(related: list[str] | None, main_repo: Path,
                           depth: int = 7) -> list[tuple[str, Path]]:
    """Resolve --related-repo values to (name, path), deduped, minus main.

    Values accept a registered name, local path, or clone URL (same
    surface as --repo). The main repo itself is a usage error (exit 2):
    silently dropping it would hide a no-op fan-out.
    """
    seen: set[str] = set()
    out: list[tuple[str, Path]] = []
    names = related if isinstance(related, (list, tuple)) else []
    for name in names:
        path = repos.resolve_repo(name, Path.cwd(), depth=depth)
        if _same_repo_path(str(path), str(main_repo)):
            _fail(f"--related-repo {name} is the main repo"
                  " (already covered; related repos must differ)", EXIT_USAGE)
        norm = str(path.expanduser().resolve()) if str(path) else str(path)
        if norm in seen:
            continue
        seen.add(norm)
        out.append((name, path))
    return out


def _fan_out_related(parsed: dict, parent_key: str, branch: str,
                     base_branch: str,
                     related: list[tuple[str, Path]]) -> list[tuple[str, str]]:
    """Create/adopt one child worktree per related repo on *branch*.

    Child rows key as refs.related_issue_key(parsed, <repo-name>) with
    parent_key_ref → parent. Re-runs adopt live-path children (idempotent).
    Returns [(name, worktree-path)] for the harness prompt.
    """
    paths: list[tuple[str, str]] = []
    for name, repo_path in related:
        child_key = refs.related_issue_key(parsed, Path(str(repo_path)).name)
        existing = store.load_links(include_inactive=True).get(child_key, {})
        if (existing.get("worktree")
                and Path(str(existing["worktree"])).is_dir()
                and str(existing.get("branch", "")) == branch
                and _same_repo_path(str(existing.get("repo", "")), str(repo_path))):
            eprint(f"note: reusing linked worktree {existing['worktree']} for {child_key}")
            paths.append((name, str(existing["worktree"])))
            rec = dict(existing)
            rec["parent_key_ref"] = parent_key
            store.record_link(child_key, rec)
            continue
        # The branch was just created in the main repo — it is expected NOT to
        # exist in the related repo yet; gitsmith creates it via `worktree add -b`.
        wt = gitsmith.start_worktree(repo_path, branch=branch, base=base_branch,
                                  ensure_branch=False)
        wt_path = wt.get("worktree_path", "")
        child_branch = wt.get("branch", branch)
        prior = worktrees.recorded_key(
            wt_path, child_branch, store.load_links(include_inactive=True),
            repo=str(repo_path))
        use_key = prior if isinstance(prior, str) else child_key
        store.record_link(use_key, {"issue": parent_key, "worktree": wt_path,
                                    "branch": child_branch, "repo": str(repo_path),
                                    "parent_key_ref": parent_key})
        try:
            repos.register_repo(repos.repo_name(repo_path), repo_path)
        except HarnessError:
            pass
        paths.append((name, wt_path))
    return paths


def _start_from_pr(ref: str, parsed: dict, repo: str | None, depth: int,
                   harness: str | None, no_tty: bool, launch: bool,
                   dry_run: bool, yes: bool, json_output: bool,
                   session_file: str | None, extra_prompt: str | None = None,
                   terminal: bool = False, env_file: str | None = None,
                   acp: bool = False, run_mode: "str | None" = None,
                   model: "str | None" = None, effort: "str | None" = None,
                   register_only: bool = False) -> None:
    """Start a coding session on a PR/MR source branch (branch-keyed row)."""
    repo_dir, base_branch, tid, outcome = trackers.resolve_repo_for_ref(
        parsed, repo, Path.cwd(), depth=depth, yes=yes, persist=not dry_run)
    harness_name = harness or store.default_harness()
    pr_url = parsed["url"]
    try:
        info, head_ref = refs.require_head_ref(parsed, repo_dir, ref)
    except HarnessError as e:
        _fail(str(e), EXIT_USAGE)
    local_branch, pr_num_fetch, set_up = _resolve_pr_checkout(
        repo_dir, parsed, info, head_ref)
    if dry_run:
        _print_result({"dry_run": True, "repo": str(repo_dir), "pr_url": pr_url,
                       "key": _preview_branch_key(repo_dir, local_branch),
                       "branch": local_branch,
                       "harness": harness_name,
                       "tracker": tid, "tracker_link": outcome}, json_output)
        return
    pr_remote = _resolve_pr_remote(repo_dir, parsed) if pr_num_fetch else "origin"
    key, worktree, branch = _ensure_branch_worktree(
        repo_dir, local_branch, base_branch, pr_url,
        pr_number=pr_num_fetch, pr_remote=pr_remote, set_upstream=set_up)
    _backfill_active_flow_and_runs(key)
    result = {"worktree_path": worktree, "branch": branch,
              "base": base_branch, "key": key, "pr_url": pr_url,
              "harness": harness_name, "command": "start"}
    eprint(f"worktree: {worktree}  branch: {branch}")
    if register_only:
        result["register_only"] = True
        _print_result(result, json_output)
        return
    if info.get("title"):
        store.record_link(key, {"pr_title": str(info["title"])})
        result["pr_title"] = str(info["title"])
    prompt = backend.prompt_for_issue(info.get("title", ""), info.get("body", ""),
                                      pr_url, worktree=worktree, branch=branch,
                                      harness=harness_name, pr_url=pr_url,
                                      pr_title=str(info.get("title", "") or ""))
    prompt = append_extra_prompt(prompt, extra_prompt)
    if is_exec_mode(launch, acp, run_mode, harness=harness_name, terminal=terminal):
        _guard_harness(key, worktree)
    _run_harness(harness_name, prompt, worktree, str(repo_dir), no_tty,
                 launch, result, json_output, run_key=key,
                 session_file=session_file, terminal=terminal,
                 env_file=env_file,
                 acp=acp, run_mode=run_mode, model=model, effort=effort)


