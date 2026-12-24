"""gitsmith wt subprocess wrapper — harness shells out to gitsmith, never imports it."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import repos
from .errors import HarnessError, run_cmd


def require_gitsmith() -> str:
    if shutil.which("gitsmith") is None:
        raise HarnessError("`gitsmith` not found on PATH (https://github.com/ynsr/gitsmith)")
    return "gitsmith"


def start_worktree(repo: Path, branch: str | None = None, issue: str | None = None,
                   slug: str | None = None, link: str | None = None,
                   base: str | None = None, depth: int = 7,
                   ensure_branch: bool = True,
                   pr_number: str | None = None,
                   pr_remote: str = "origin",
                   set_upstream: bool = True) -> dict:
    """Create a worktree via `gitsmith wt start --json`. Never fails on existing state.

    If the branch/worktree already exists, falls back to `gitsmith wt start --resume`
    (branch name extracted from gitsmith's error message) and continues.
    After creation/resume, verifies the worktree upstream points at the feature
    branch — never the base/default branch — and repairs it if needed.
    Returns parsed result (with an extra `resumed: True` flag on fallback).

    `ensure_branch=False` skips the pre-flight `_ensure_local_branch` check:
    for creating a *new* branch via `--branch` (e.g. related-repo fan-out
    passes the just-created main-repo branch), where the branch is expected
    NOT to exist in this repo yet — `gitsmith wt start` creates it via
    `worktree add -b`. Keep the default True when checking out an existing
    branch (PR/MR source, --base branch mode).
    """
    require_gitsmith()
    _ = depth  # gitsmith owns fetch depth today; kept for CLI compatibility
    if branch and ensure_branch:
        _ensure_local_branch(repo, branch, pr_number=pr_number,
                             pr_remote=pr_remote)
    _fetch_base(repo, base)
    args = _start_args(repo, branch, issue, slug, link, base)
    try:
        result = _run_start(args, repo)
    except HarnessError as e:
        existing = _extract_existing_branch(str(e))
        if existing is None:
            raise
        result = _resume_existing(repo, existing, base)
    else:
        _repair_path_mismatch(repo, result, base)
    if set_upstream:
        _ensure_upstream(result, base)
    return result

def _fetch_base(repo: Path, base: str | None) -> None:
    """Fetch the base branch so the new worktree branches from a fresh tip.

    Best-effort: offline mirrors still work, the create just uses the
    last-known tip (a stderr note names the stale branch).
    """
    if not base:
        return
    try:
        run_cmd("git", "fetch", "origin",
                f"+refs/heads/{base}:refs/remotes/origin/{base}", cwd=repo)
    except HarnessError:
        from .cli_core import eprint
        eprint(f"warning: cannot fetch origin/{base} — branching from last-known tip")


def _ensure_local_branch(repo: Path, branch: str,
                         pr_number: str | None = None,
                         pr_remote: str = "origin") -> None:
    """Make sure ``--branch <branch>`` names a local branch gitsmith can check out.

    When *pr_number* is set (external contributor fork PR — Topology B),
    fetches ``refs/pull/<pr_number>/head`` directly into ``refs/heads/<branch>``
    without creating an ``origin/<branch>`` tracking branch.

    Otherwise fetches from origin first so a freshly-pushed PR/MR source branch
    is visible even when the local remote-tracking mirror is stale; a
    remote-only branch is then materialized as a local tracking branch.
    Missing everywhere → actionable error.
    """
    if run_cmd("git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}",
               cwd=repo, check=False) is not None:
        return
    if pr_number:
        run_cmd("git", "fetch", pr_remote,
                f"+refs/pull/{pr_number}/head:refs/heads/{branch}",
                cwd=repo, check=False)
        if run_cmd("git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}",
                   cwd=repo, check=False) is not None:
            return
        raise HarnessError(
            f"PR #{pr_number} ref (refs/pull/{pr_number}/head) not found on {pr_remote} "
            f"(repo: {repo})"
        )
    run_cmd("git", "fetch", "origin",
            f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
            cwd=repo, check=False)
    if run_cmd("git", "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}",
               cwd=repo, check=False) is not None:
        run_cmd("git", "branch", "--track", branch, f"origin/{branch}", cwd=repo)
        return
    raise HarnessError(
        f"branch {branch!r} not found locally or as origin/{branch} "
        f"(repo: {repo})"
    )


def _resume_existing(repo: Path, branch: str, base: str | None) -> dict:
    """Resume an existing branch; prune/recreate when worktree metadata is stale."""
    try:
        result = _run_start(
            ["gitsmith", "wt", "start", "--json", "--repo", str(repo), "--resume", branch],
            repo,
        )
        result["resumed"] = True
        return result
    except HarnessError:
        pass
    # Stale worktree registration (path removed but git still lists it): prune and retry.
    run_cmd("git", "-C", str(repo), "worktree", "prune", check=False)
    try:
        result = _run_start(
            ["gitsmith", "wt", "start", "--json", "--repo", str(repo), "--resume", branch],
            repo,
        )
        result["resumed"] = True
        return result
    except HarnessError:
        pass
    # Last resort: branch exists but no usable worktree — recreate in place.
    run_cmd("git", "-C", str(repo), "worktree", "prune", check=False)
    wt_path = _expected_worktree_path(repo, branch)
    if wt_path.exists() and not _is_git_worktree(wt_path):
        import shutil
        shutil.rmtree(wt_path)
    result = _run_start(
        ["gitsmith", "wt", "start", "--json", "--repo", str(repo), "--resume", branch],
        repo,
    )
    result["resumed"] = True
    return result


def _repair_path_mismatch(repo: Path, result: dict, base: str | None) -> None:
    """Handle create-success where the path on disk isn't a live worktree."""
    wt = result.get("worktree_path")
    if not wt or _is_git_worktree(Path(str(wt))):
        return
    branch = result.get("branch", "")
    run_cmd("git", "-C", str(repo), "worktree", "prune", check=False)
    if branch:
        resumed = _resume_existing(repo, branch, base)
        result.update(resumed)


def _expected_worktree_path(repo: Path, branch: str) -> Path:
    from pathlib import Path as _P
    return _P.home() / "dev" / "worktrees" / repo.resolve().name / branch


def _is_git_worktree(path: Path) -> bool:
    try:
        out = run_cmd("git", "-C", str(path), "rev-parse", "--is-inside-work-tree")
        return (out or "").strip() == "true"
    except HarnessError:
        return False


def _start_args(repo: Path, branch: str | None, issue: str | None, slug: str | None,
                link: str | None, base: str | None) -> list[str]:
    args = ["gitsmith", "wt", "start", "--json", "--repo", str(repo)]
    if branch:
        args += ["--branch", branch]
    elif issue or slug:
        if issue:
            args += ["--issue", issue]
        if slug:
            args += ["--slug", slug]
    elif link:
        args += ["--link", link]
    if base:
        args += ["--base", base]
    return args


def _run_start(args: list[str], repo: Path) -> dict:
    out = run_cmd(*args, cwd=repo)
    try:
        return json.loads(out or "{}")
    except json.JSONDecodeError:
        raise HarnessError(f"cannot parse gitsmith output: {out!r}")


def _extract_existing_branch(message: str) -> str | None:
    """Pull the branch name out of gitsmith's 'already exists' error."""
    import re
    m = re.search(r"branch '([^']+)' already exists", message)
    if m:
        return m.group(1)
    # `git worktree add` collision variants
    m = re.search(r"'(?:[^']*?/)?([^'/]+)' already (?:used|registered|exists)", message)
    return m.group(1) if m else None


def _ensure_upstream(result: dict, base: str | None) -> None:
    """Point the worktree at its feature branch (never the base) for push.

    Normalizes every stale shape — no upstream, origin/<base>, or a legacy
    origin/<branch> backed by a local-only update-ref fake — to plain
    branch.*.config intent. Never fabricates refs/remotes/origin/<branch>:
    the fake shadows the real remote and fails git's tracking check
    ("starting point ... is not a branch"). First `git push -u` makes a
    genuine upstream. Refuses when the upstream points elsewhere.
    """
    wt = result.get("worktree_path")
    branch = result.get("branch")
    if not wt or not branch:
        return
    bad = {None, "", base, f"origin/{base}" if base else "\0"}
    upstream = _read_upstream(wt, branch)
    if upstream is not None and upstream not in bad and upstream != f"origin/{branch}":
        raise HarnessError(
            f"worktree {wt} tracks unexpected upstream '{upstream}' "
            f"(expected origin/{branch}) — refusing to continue",
        )
    # Drop a legacy fake ref (if any) so it can't shadow the real remote,
    # then state push intent as plain config.
    run_cmd("git", "-C", str(wt), "update-ref", "-d",
            f"refs/remotes/origin/{branch}", check=False, echo=False)
    run_cmd("git", "-C", str(wt), "config", f"branch.{branch}.remote", "origin")
    run_cmd("git", "-C", str(wt), "config", f"branch.{branch}.merge",
            f"refs/heads/{branch}")
    result["upstream_fixed"] = True


def _read_upstream(wt: str, branch: str) -> str | None:
    """Read the upstream of <branch> via config (works without a remote)."""
    try:
        remote = run_cmd("git", "-C", str(wt), "config", f"branch.{branch}.remote")
        merge = run_cmd("git", "-C", str(wt), "config", f"branch.{branch}.merge")
    except HarnessError:
        return None
    if not remote or not merge:
        return None
    short = merge.removeprefix("refs/heads/")
    return f"{remote}/{short}" if remote != "." else short


def build_branch_for_issue(parsed_link: dict, title: str) -> tuple[str | None, str | None]:
    """Best-effort branch parts from an issue: (issue_id, slug)."""
    number = parsed_link.get("number", "")
    slug = _slugify(title) if title else ""
    return number or None, slug or None


def _slugify(text: str, max_len: int = 50) -> str:
    import re
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return slug[:max_len].strip("-")


def cleanup_worktree(repo: Path, branch: str, delete_branch: bool = True,
                     force: bool = False, yes: bool = False) -> dict:
    args = ["gitsmith", "wt", "cleanup", "--json", "--repo", str(repo), "--branch", branch]
    if delete_branch:
        args.append("--delete-branch")
    if force:
        args.append("--force")
    if yes:
        args.append("--yes")
    out = run_cmd(*args, cwd=repo)
    try:
        return json.loads(out or "{}")
    except json.JSONDecodeError:
        raise HarnessError(f"cannot parse gitsmith output: {out!r}")


def _parse_gitsmith_json(out: str | None, expected_type: type, cmd_label: str):
    try:
        parsed = json.loads(out or "")
    except json.JSONDecodeError:
        raise HarnessError(f"cannot parse gitsmith {cmd_label} output: {out!r}")
    if not isinstance(parsed, expected_type):
        raise HarnessError(
            f"unexpected gitsmith {cmd_label} output type "
            f"(expected {expected_type.__name__}, got {type(parsed).__name__})"
        )
    return parsed


def rollback_refs(repo: Path, *, kind: str = "tags", limit: int = 20,
                  provider: str | None = None) -> list[dict]:
    """List rollback candidate refs via `gitsmith rollback refs --json`."""
    require_gitsmith()
    args = ["gitsmith", "rollback", "refs", "--repo", str(repo),
            "--kind", kind, "--limit", str(limit)]
    if provider:
        args += ["--provider", provider]
    args.append("--json")
    out = run_cmd(*args, cwd=repo)
    return _parse_gitsmith_json(out, list, "rollback refs")


def rollback_apply(repo: Path, ref: str, *, branch: str,
                   var: str | None = None, remote: str | None = None,
                   provider: str | None = None, workflow: str | None = None,
                   raw: bool = False, dry_run: bool = False,
                   yes: bool = False) -> dict:
    """Trigger (or preview) a branchless rollback via `gitsmith rollback apply --json`."""
    require_gitsmith()
    args = ["gitsmith", "rollback", "apply", ref,
            "--repo", str(repo), "--branch", branch]
    if var:
        args += ["--var", var]
    if remote:
        args += ["--remote", remote]
    if provider:
        args += ["--provider", provider]
    if workflow:
        args += ["--workflow", workflow]
    if raw:
        args.append("--raw")
    if dry_run:
        args.append("--dry-run")
    if yes:
        args.append("--yes")
    args.append("--json")
    out = run_cmd(*args, cwd=repo)
    return _parse_gitsmith_json(out, dict, "rollback apply")


def rollback_status(repo: Path, *, branch: str, var: str | None = None,
                    limit: int = 5, remote: str | None = None,
                    provider: str | None = None) -> list[dict]:
    """Inspect recent rollback pipelines via `gitsmith rollback status --json`."""
    require_gitsmith()
    args = ["gitsmith", "rollback", "status",
            "--repo", str(repo), "--branch", branch]
    if var:
        args += ["--var", var]
    args += ["--limit", str(limit)]
    if remote:
        args += ["--remote", remote]
    if provider:
        args += ["--provider", provider]
    args.append("--json")
    out = run_cmd(*args, cwd=repo)
    return _parse_gitsmith_json(out, list, "rollback status")
