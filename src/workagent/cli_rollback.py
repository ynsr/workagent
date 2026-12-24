"""`rollback` command group: branchless release rollback via `gitsmith rollback`."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Optional

import typer

from . import gitsmith, release_lock, release_util, repos, store
from .cli_core import (
    EXIT_GENERAL,
    EXIT_USAGE,
    _catch_harness_errors,
    _print_result,
    _print_rows,
    app,
)
from .errors import HarnessError

rollback_app = typer.Typer(help="Trigger and inspect branchless release rollbacks via gitsmith.")
app.add_typer(rollback_app, name="rollback")

_now = time.monotonic
_sleep = time.sleep
_POLL_INTERVAL_S = 5.0
_TERMINAL_OK = {"success", "passed", "succeeded"}
_TERMINAL_FAIL = {"failed", "failure", "canceled", "cancelled", "error"}


def _parse_timeout_s(raw: str) -> float:
    return float(release_util.parse_duration(raw or "15m"))


def _resolve_release_repo(repo_arg: str, *, require_release_branch: bool = True) -> tuple[str, Path, dict]:
    registry = store.load_repos()
    if repo_arg in registry:
        entry = registry[repo_arg]
        repo_path = Path(str(entry.get("path", "")))
        name = repo_arg
    else:
        repo_path = repos.resolve_repo(repo_arg, Path.cwd())
        name = repo_path.name
        entry = registry.get(name, {})
        for k, v in registry.items():
            try:
                if Path(str(v.get("path", ""))).resolve() == repo_path.resolve():
                    name, entry = k, v
                    break
            except OSError:
                continue
    release_branch = str(entry.get("release_branch", "") or "")
    if require_release_branch and not release_branch:
        raise HarnessError(
            f"repo {name!r} has no release_branch configured — run: "
            f"workagent repo update {name} --release-branch <branch>",
            exit_code=EXIT_USAGE,
        )
    return name, repo_path, entry


def _run_meta(name: str, release_branch: str, result: dict, target_ref: str,
              var_name: str, raw: bool) -> dict:
    return {
        "repo": name,
        "release_branch": release_branch,
        "target_ref": str(result.get("target_ref") or target_ref),
        "target_sha": str(result.get("target_sha") or ""),
        "var_name": str(result.get("var_name") or var_name),
        "raw": bool(result.get("raw", raw)),
        "pipeline_id": result.get("pipeline_id"),
        "pipeline_status": str(result.get("pipeline_status") or result.get("status") or ""),
        "web_url": str(result.get("web_url") or ""),
    }


def _poll_rollback_pipeline(
    repo_path: Path,
    release_branch: str,
    pipeline_id: object,
    *,
    var: str | None,
    remote: str | None,
    provider: str | None,
    timeout_s: float,
    baseline_ids: set[str] | None = None,
) -> dict:
    deadline = _now() + max(timeout_s, 0.0)
    want_id = str(pipeline_id) if pipeline_id not in (None, "") else ""
    seen = baseline_ids or set()
    while True:
        statuses = gitsmith.rollback_status(
            repo_path, branch=release_branch, var=var,
            limit=10, remote=remote, provider=provider,
        )
        matched = None
        if want_id:
            matched = next((s for s in statuses if str(s.get("pipeline_id", "")) == want_id), None)
        elif statuses:
            if seen:
                matched = next(
                    (s for s in statuses if str(s.get("pipeline_id", "")) not in seen),
                    None,
                )
            else:
                matched = statuses[0]
        if matched is not None:
            st = str(matched.get("status") or "").lower()
            if st in _TERMINAL_OK or st in _TERMINAL_FAIL:
                return matched
        if _now() >= deadline:
            return {"status": "timeout", "pipeline_id": pipeline_id or ""}
        _sleep(_POLL_INTERVAL_S)


def _env_run_id(env_name: str) -> int:
    raw = os.environ.get(env_name, "").strip()
    try:
        val = int(raw)
        return val if val > 0 else 0
    except ValueError:
        return 0


def run_rollback_apply(
    repo: str,
    ref: str | None = None,
    *,
    var: str | None = None,
    workflow: str | None = None,
    raw: bool = False,
    remote: str | None = None,
    provider: str | None = None,
    kind: str | None = None,
    wait: bool = False,
    timeout: str = "15m",
    dry_run: bool = False,
    yes: bool = False,
    json_output: bool = False,
    allow_prompt: bool = True,
    flow_id: int | None = None,
    parent_run_id: int | None = None,
    step_index: int | None = None,
    skip_run_insert: bool = False,
) -> dict:
    """Apply (or dry-run preview) a branchless rollback for *repo*."""
    name, repo_path, entry = _resolve_release_repo(repo, require_release_branch=True)
    release_branch = str(entry.get("release_branch", "") or "")
    eff_var = var if var is not None else (str(entry.get("rollback_var") or "") or None)
    eff_workflow = workflow if workflow is not None else (str(entry.get("rollback_workflow") or "") or None)
    eff_kind = kind if kind is not None else (str(entry.get("rollback_ref_kind") or "tags"))
    if eff_kind not in ("tags", "commits"):
        raise HarnessError(f"invalid --kind {eff_kind!r}: use tags or commits", exit_code=EXIT_USAGE)
    timeout_s = _parse_timeout_s(timeout) if wait else 0.0

    target = (ref or "").strip()
    is_tty = allow_prompt and sys.stdin.isatty() and not json_output
    if not target:
        if not is_tty:
            raise HarnessError(
                "rollback apply requires <ref> in non-interactive mode",
                exit_code=EXIT_USAGE,
            )
        candidates = gitsmith.rollback_refs(repo_path, kind=eff_kind, provider=provider)
        if not candidates:
            raise HarnessError(f"no {eff_kind} found for {name}", exit_code=EXIT_USAGE)
        from . import pick
        labels = [
            f"{c.get('ref', '')}  {str(c.get('sha', ''))[:8]}  {c.get('subject', '')}"
            for c in candidates
        ]
        idx = pick.pick_index(f"Select rollback target ({eff_kind}) for {name}:", labels)
        if idx is None:
            raise HarnessError("no rollback target selected", exit_code=EXIT_USAGE)
        target = str(candidates[idx].get("ref") or "")

    if dry_run:
        return gitsmith.rollback_apply(
            repo_path, target, branch=release_branch,
            var=eff_var, remote=remote, provider=provider,
            workflow=eff_workflow, raw=raw, dry_run=True, yes=False,
        )

    if not yes:
        if not is_tty:
            raise HarnessError(
                "non-interactive rollback requires --yes or --dry-run",
                exit_code=EXIT_USAGE,
            )
        confirm_msg = (
            f"Rollback {name} (branch={release_branch}) to {target!r}"
            f"{' [raw]' if raw else ''}"
            f"{f' via {eff_var}' if eff_var else ''}?"
        )
        if not typer.confirm(confirm_msg, err=True):
            raise HarnessError("rollback cancelled", exit_code=EXIT_USAGE)

    lock_p = release_lock.lock_path(str(release_util.worktree_base()), name)
    with release_lock.held_lock(lock_p):
        from . import store_sqlite as _sq
        rid = 0
        owns_run = False
        db = _sq.db_path()
        initial_meta = {
            "repo": name, "release_branch": release_branch,
            "target_ref": target, "var_name": eff_var or "ROLLBACK_VERSION",
            "raw": raw,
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
                    db, "rollback", ["apply", name, target], None,
                    state="running", worktree_ref=None,
                    initiator_command="rollback", session_type="rollback",
                    metadata=initial_meta,
                    flow_id=flow_id, parent_run_id=parent_run_id, step_index=step_index,
                )
                owns_run = True
        try:
            baseline_ids: set[str] = set()
            if wait:
                try:
                    prior = gitsmith.rollback_status(
                        repo_path, branch=release_branch, var=eff_var,
                        limit=10, remote=remote, provider=provider,
                    )
                    baseline_ids = {
                        str(s.get("pipeline_id", ""))
                        for s in prior
                        if s.get("pipeline_id") not in (None, "")
                    }
                except HarnessError:
                    baseline_ids = set()
            result = gitsmith.rollback_apply(
                repo_path, target, branch=release_branch,
                var=eff_var, remote=remote, provider=provider,
                workflow=eff_workflow, raw=raw, dry_run=False, yes=True,
            )
            meta = _run_meta(name, release_branch, result, target, eff_var or "ROLLBACK_VERSION", raw)
            if wait:
                final = _poll_rollback_pipeline(
                    repo_path, release_branch, result.get("pipeline_id"),
                    var=eff_var, remote=remote, provider=provider, timeout_s=timeout_s,
                    baseline_ids=baseline_ids,
                )
                final_st = str(final.get("status") or "").lower()
                result["pipeline_status"] = final_st
                if final.get("pipeline_id"):
                    result["pipeline_id"] = final["pipeline_id"]
                if final.get("web_url"):
                    result["web_url"] = final["web_url"]
                meta = _run_meta(name, release_branch, result, target, eff_var or "ROLLBACK_VERSION", raw)
                if rid:
                    _sq.set_run_metadata(db, rid, meta)
                if final_st not in _TERMINAL_OK:
                    if rid and owns_run:
                        _sq.finish_run(db, rid, "failed", exit_code=EXIT_GENERAL)
                    raise HarnessError(
                        f"rollback pipeline for {name} ended with status {final_st!r}",
                        exit_code=EXIT_GENERAL,
                    )
            if rid:
                _sq.set_run_metadata(db, rid, meta)
                if owns_run:
                    _sq.finish_run(db, rid, "finished", exit_code=0)
            return result
        except BaseException:
            if rid and owns_run:
                row = _sq.get_run(db, rid, include_deleted_worktrees=True)
                if row and row.get("state") == "running":
                    _sq.finish_run(db, rid, "failed", exit_code=EXIT_GENERAL)
            raise


@rollback_app.command("apply")
@_catch_harness_errors
def rollback_apply_cmd(
    repo: str = typer.Argument(..., help="Registered repo name or path."),
    ref: Optional[str] = typer.Argument(None, help="Target tag, commit SHA, or raw image tag."),
    var: Optional[str] = typer.Option(None, "--var", help="CI variable name override."),
    workflow: Optional[str] = typer.Option(None, "--workflow", help="GitHub workflow file/id override."),
    raw: bool = typer.Option(False, "--raw", help="Pass ref verbatim as a raw image/version tag."),
    remote: Optional[str] = typer.Option(None, "--remote", help="Git remote name."),
    provider: Optional[str] = typer.Option(None, "--provider", help="Provider override: github or gitlab."),
    kind: Optional[str] = typer.Option(None, "--kind", help="Ref kind for interactive picker: tags or commits."),
    wait: bool = typer.Option(False, "--wait/--no-wait", help="Poll rollback status until pipeline completes."),
    timeout: str = typer.Option("15m", "--timeout", help="Max wait duration when --wait is enabled."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview rollback payload without triggering."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Trigger a branchless rollback pipeline on the repo's release branch."""
    result = run_rollback_apply(
        repo, ref, var=var, workflow=workflow, raw=raw, remote=remote,
        provider=provider, kind=kind, wait=wait, timeout=timeout,
        dry_run=dry_run, yes=yes, json_output=json_output,
    )
    _print_result(result, json_output)


@rollback_app.command("refs")
@_catch_harness_errors
def rollback_refs_cmd(
    repo: str = typer.Argument(..., help="Registered repo name or path."),
    kind: Optional[str] = typer.Option(None, "--kind", help="Ref kind: tags or commits (defaults to repo config)."),
    limit: int = typer.Option(20, "--limit", help="Maximum number of refs to return."),
    provider: Optional[str] = typer.Option(None, "--provider", help="Provider override: github or gitlab."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """List tags or commits available as rollback targets."""
    _, repo_path, entry = _resolve_release_repo(repo, require_release_branch=False)
    eff_kind = kind if kind is not None else str(entry.get("rollback_ref_kind") or "tags")
    if eff_kind not in ("tags", "commits"):
        raise HarnessError(f"invalid --kind {eff_kind!r}: use tags or commits", exit_code=EXIT_USAGE)
    rows = gitsmith.rollback_refs(repo_path, kind=eff_kind, limit=limit, provider=provider)
    _print_rows(rows, json_output, False, ["kind", "ref", "sha", "date", "subject"], "Rollback refs", "(no refs)")


@rollback_app.command("status")
@_catch_harness_errors
def rollback_status_cmd(
    repo: str = typer.Argument(..., help="Registered repo name or path."),
    var: Optional[str] = typer.Option(None, "--var", help="CI variable name override."),
    limit: int = typer.Option(5, "--limit", help="Maximum number of pipeline rows to return."),
    remote: Optional[str] = typer.Option(None, "--remote", help="Git remote name."),
    provider: Optional[str] = typer.Option(None, "--provider", help="Provider override: github or gitlab."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Inspect recent rollback pipelines on the repo's release branch."""
    _, repo_path, entry = _resolve_release_repo(repo, require_release_branch=True)
    release_branch = str(entry.get("release_branch", "") or "")
    eff_var = var if var is not None else (str(entry.get("rollback_var") or "") or None)
    rows = gitsmith.rollback_status(
        repo_path, branch=release_branch, var=eff_var,
        limit=limit, remote=remote, provider=provider,
    )
    _print_rows(
        rows, json_output, False,
        ["pipeline_id", "status", "source", "branch", "rollback_version", "created_at", "web_url"],
        "Rollback status", "(no rollback pipelines)",
    )
