"""repo/tracker/link management commands (moved verbatim from cli.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

import typer

from . import backend, refs, repos, store, trackers, worktrees
from .cli_core import (
    EXIT_GENERAL,
    EXIT_USAGE,
    _catch_harness_errors,
    _fail,
    _print_result,
    _print_rows,
    app,
    eprint,
)
from .cli_core import _init_completions
from .errors import HarnessError

_COMP = _init_completions()
_complete_repos = _COMP["repos"]

# ── repo ──────────────────────────────────────────────────────────────

repo_app = typer.Typer(help="Manage registered offline repos.", no_args_is_help=True)
app.add_typer(repo_app, name="repo")


@repo_app.command("add")
@_catch_harness_errors
def repo_add(
    name: str = typer.Option(..., "--name", help="Name to register the repo under."),
    path: Path = typer.Option(..., "--path", help="Local path of the repo."),
    tracker: Optional[str] = typer.Option(None, "--tracker", help="Issue tracker project key/URL to map."),
    fetch: Optional[bool] = typer.Option(None, "--fetch/--no-fetch",
        help="Fetch this repo's MRs/PRs for Candidates (default: on, except GitHub gh-tooled repos which default off)."),
    release_branch: Optional[str] = typer.Option(None, "--release-branch", help="Release branch (default: auto-detect master on Jibit repos, else none)."),
    pre_release: Optional[str] = typer.Option(None, "--pre-release", help="Pre-release gate command (default: auto-detect from project type; empty string clears)."),
    install_cmd: Optional[str] = typer.Option(None, "--install-cmd", help="Local install command (default: auto-detect ./install.sh if executable; empty string clears)."),
    release_cmd: Optional[str] = typer.Option(None, "--release-cmd", help="Local release script run before install (default: auto-detect ./release.sh if executable; empty string clears override and reverts to ./release.sh fallback — use --no-release to skip)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Register an offline repo.

    Example:
      workagent repo add --name projectx --path ~/projects/projectx
      workagent repo add --name projectx --path ~/projects/projectx --tracker IPG
    """
    p = path.expanduser()
    if not (p / ".git").exists() and not p.is_dir():
        _fail(f"not a repo path: {p}", EXIT_USAGE)
    # --tracker omitted: derive it from the repo's origin remote (GitHub
    # O/R, GitLab host/group/repo). Unknowable remote → no mapping, exit 2
    # (before register_repo: no half-registered repo on the failure path).
    tid = trackers.normalize_id(tracker) if tracker else trackers.default_tracker_for_repo(p)
    if not tid:
        _fail("cannot derive tracker from origin remote: pass --tracker IPG|github:O/R|GitLab URL", EXIT_USAGE)
    repos.register_repo(name, p, tracker_key=tid, fetch_enabled=fetch, release_branch=release_branch, pre_release=pre_release, install_cmd=install_cmd, release_cmd=release_cmd)
    _print_result({"registered": name, "path": str(p), "tracker": tid}, json_output)


def _repo_tracker_map(cfg: dict) -> dict:
    """Reverse-lookup {resolved repo path: tracker id} from the mapping.

    A repo listed under several trackers (e.g. ``jira:IPG`` recorded first,
    ``github:o/r`` derived later) shows the remote-derived host-scoped id:
    it names the repo's own remote, while a Jira prefix legitimately spans
    many repos/hosts. First-write still wins among equal-preference ids.
    """
    out: dict = {}
    for tid, entry in (cfg.get("trackers", {}) or {}).items():
        for r in (entry or {}).get("repos", []):
            try:
                key = str(Path(r).expanduser().resolve())
            except Exception:
                continue
            cur = out.get(key, "")
            if not cur or (cur.startswith("jira:") and tid.startswith(("github:", "gitlab:"))):
                out[key] = tid
    return out


@repo_app.command("list")
def repo_list(
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    csv_output: bool = typer.Option(False, "--csv", help="Output as CSV (stdout; logs go to stderr)."),
) -> None:
    """List registered repos (Rich table by default).

    Example:
      workagent repo list
      workagent repo list --csv
      workagent repo list --json | jq '.[].name'
    """
    items = [{"name": n, "path": v.get("path", ""),
              "trackers": ",".join(v.get("trackers", []) or ([v["tracker"]] if v.get("tracker") else [])),
              "default_branch": v.get("default_branch", ""),
              "release_branch": v.get("release_branch", ""),
              "pre-release": (v.get("commands") or {}).get("pre-release", ""),
              "install": (v.get("commands") or {}).get("install", ""),
              "release": (v.get("commands") or {}).get("release", ""),
              "overlay_buttons": v.get("overlay_buttons", {}) or {}}
             for n, v in store.load_repos().items()]
    _print_rows(items, json_output, csv_output,
                ["name", "path", "trackers", "default_branch", "release_branch", "pre-release", "install"],
                "Registered repos", "(no repos registered)")


@repo_app.command("update")
@_catch_harness_errors
def repo_update(
    name: str = typer.Argument(..., autocompletion=_complete_repos, help="Registered repo name."),
    default_branch: Optional[str] = typer.Option(None, "--default-branch", help="Default branch (empty string clears)."),
    release_branch: Optional[str] = typer.Option(None, "--release-branch", help="Release branch (empty string clears release support)."),
    pre_release: Optional[str] = typer.Option(None, "--pre-release", help="Pre-release gate command (empty string clears)."),
    install_cmd: Optional[str] = typer.Option(None, "--install-cmd", help="Local install command (empty string clears)."),
    release_cmd: Optional[str] = typer.Option(None, "--release-cmd", help="Local release script run before install (empty string clears override and reverts to ./release.sh fallback — use --no-release to skip)."),
    overlay_buttons: Optional[str] = typer.Option(None, "--overlay-buttons", help="StatusTable overlay visibility: comma list of button ids, `-id` hides (e.g. 'sync,review,-adhoc'; flow:<label>/action:<label> for dedicated buttons; empty string resets to all visible)."),
    auto_fix_ci: Optional[bool] = typer.Option(None, "--auto-fix-ci/--no-auto-fix-ci", help="Opt-in background watcher to auto-fix failing PR CI checks."),
    auto_fix_reviews: Optional[bool] = typer.Option(None, "--auto-fix-reviews/--no-auto-fix-reviews", help="Opt-in background watcher to auto-fix unresolved PR review comments."),
    ci_ignore: Optional[str] = typer.Option(None, "--ci-ignore", help="Comma-separated glob patterns for side-CI pipelines/jobs/checks to ignore (empty string clears)."),
    rollback_var: Optional[str] = typer.Option(None, "--rollback-var", help="Default CI variable name for rollback (empty string clears to gitsmith default)."),
    rollback_workflow: Optional[str] = typer.Option(None, "--rollback-workflow", help="Default GitHub workflow file/id for rollback (empty string clears)."),
    rollback_ref_kind: Optional[str] = typer.Option(None, "--rollback-ref-kind", help="Default rollback ref picker kind: tags or commits."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Update a registered repo's default/release branches.

    Example: workagent repo update projectx --release-branch master
    """
    registry = store.load_repos()
    if name not in registry:
        _fail(f"unknown repo: {name}", EXIT_USAGE)
    if (default_branch is None and release_branch is None and pre_release is None
            and install_cmd is None and release_cmd is None
            and overlay_buttons is None and auto_fix_ci is None and auto_fix_reviews is None
            and ci_ignore is None and rollback_var is None and rollback_workflow is None
            and rollback_ref_kind is None):
        _fail("nothing to update: pass --default-branch, --release-branch, --pre-release, --install-cmd, --release-cmd, --overlay-buttons, --auto-fix-ci/--no-auto-fix-ci, --auto-fix-reviews/--no-auto-fix-reviews, --ci-ignore, --rollback-var, --rollback-workflow, or --rollback-ref-kind.", EXIT_USAGE)
    if rollback_ref_kind is not None and rollback_ref_kind not in ("tags", "commits"):
        _fail(f"invalid --rollback-ref-kind {rollback_ref_kind!r}: use tags or commits.", EXIT_USAGE)
    overlay_reset = overlay_buttons is not None and overlay_buttons.strip() == ""
    overlay_map = repos.parse_overlay_buttons(overlay_buttons) if overlay_buttons and overlay_buttons.strip() else ({} if overlay_reset else None)
    ci_ignore_list = [t.strip() for t in ci_ignore.split(",") if t.strip()] if ci_ignore is not None else None
    if store._sqlite_path() is None:
        cfg = store.load_config()
        entry = cfg.get("repos", {}).get(name)
        if entry is None:
            _fail(f"unknown repo: {name}", EXIT_USAGE)
        if default_branch is not None:
            entry["default_branch"] = default_branch
        if release_branch is not None:
            entry["release_branch"] = release_branch
        if pre_release is not None or install_cmd is not None or release_cmd is not None:
            cmds = dict(entry.get("commands") or {})
            if pre_release is not None:
                if pre_release:
                    cmds["pre-release"] = pre_release
                else:
                    cmds.pop("pre-release", None)
            if install_cmd is not None:
                if install_cmd:
                    cmds["install"] = install_cmd
                else:
                    cmds.pop("install", None)
            if release_cmd is not None:
                if release_cmd:
                    cmds["release"] = release_cmd
                else:
                    cmds.pop("release", None)
            entry["commands"] = cmds
        if overlay_map is not None:
            if overlay_reset:
                entry["overlay_buttons"] = {}
            else:
                merged = dict(entry.get("overlay_buttons") or {})
                merged.update(overlay_map)
                entry["overlay_buttons"] = merged
        if auto_fix_ci is not None:
            entry["auto_fix_ci"] = bool(auto_fix_ci)
        if auto_fix_reviews is not None:
            entry["auto_fix_reviews"] = bool(auto_fix_reviews)
        if ci_ignore_list is not None:
            entry["ci_ignore"] = ci_ignore_list
        if rollback_var is not None:
            entry["rollback_var"] = rollback_var
        if rollback_workflow is not None:
            entry["rollback_workflow"] = rollback_workflow
        if rollback_ref_kind is not None:
            entry["rollback_ref_kind"] = rollback_ref_kind
        store.save_config(cfg)
        _print_result({"updated": name, "default_branch": entry.get("default_branch", ""),
                       "release_branch": entry.get("release_branch", ""),
                       "pre-release": (entry.get("commands") or {}).get("pre-release", ""),
                       "install": (entry.get("commands") or {}).get("install", ""),
                       "release": (entry.get("commands") or {}).get("release", ""),
                       "overlay_buttons": entry.get("overlay_buttons", {}),
                       "auto_fix_ci": bool(entry.get("auto_fix_ci", False)),
                       "auto_fix_reviews": bool(entry.get("auto_fix_reviews", False)),
                       "ci_ignore": list(entry.get("ci_ignore") or []),
                       "rollback_var": entry.get("rollback_var", ""),
                       "rollback_workflow": entry.get("rollback_workflow", ""),
                       "rollback_ref_kind": entry.get("rollback_ref_kind", "tags")}, json_output)
        return
    from . import store_sqlite as _sq
    db = _sq.db_path()
    _sq.init_db(db)
    with _sq.connect(db) as conn:
        if default_branch is not None:
            conn.execute("UPDATE repos SET default_branch = ? WHERE key_ref = ?",
                         (default_branch, name))
        if release_branch is not None:
            conn.execute("UPDATE repos SET release_branch = ? WHERE key_ref = ?",
                         (release_branch, name))
        if pre_release is not None or install_cmd is not None or release_cmd is not None:
            import json as _json
            cur = conn.execute("SELECT commands FROM repos WHERE key_ref = ?", (name,)).fetchone()
            from .store_trackers import _parse_commands as _pc
            cmds = _pc(cur[0] if cur else None)
            if pre_release is not None:
                if pre_release:
                    cmds["pre-release"] = pre_release
                else:
                    cmds.pop("pre-release", None)
            if install_cmd is not None:
                if install_cmd:
                    cmds["install"] = install_cmd
                else:
                    cmds.pop("install", None)
            if release_cmd is not None:
                if release_cmd:
                    cmds["release"] = release_cmd
                else:
                    cmds.pop("release", None)
            conn.execute("UPDATE repos SET commands = ? WHERE key_ref = ?",
                         (_json.dumps(cmds), name))
        if overlay_map is not None:
            import json as _json2
            if overlay_reset:
                conn.execute("UPDATE repos SET overlay_buttons = ? WHERE key_ref = ?",
                             (_json2.dumps({}), name))
            else:
                cur = conn.execute("SELECT overlay_buttons FROM repos WHERE key_ref = ?", (name,)).fetchone()
                from .store_trackers import _parse_overlay_buttons as _po
                stored_ov = _po(cur[0] if cur else None)
                stored_ov.update(overlay_map)
                conn.execute("UPDATE repos SET overlay_buttons = ? WHERE key_ref = ?",
                             (_json2.dumps(stored_ov), name))
        if auto_fix_ci is not None:
            conn.execute("UPDATE repos SET auto_fix_ci = ? WHERE key_ref = ?",
                         (1 if auto_fix_ci else 0, name))
        if auto_fix_reviews is not None:
            conn.execute("UPDATE repos SET auto_fix_reviews = ? WHERE key_ref = ?",
                         (1 if auto_fix_reviews else 0, name))
        if ci_ignore_list is not None:
            import json as _json3
            conn.execute("UPDATE repos SET ci_ignore = ? WHERE key_ref = ?",
                         (_json3.dumps(ci_ignore_list), name))
        if rollback_var is not None:
            conn.execute("UPDATE repos SET rollback_var = ? WHERE key_ref = ?",
                         (rollback_var, name))
        if rollback_workflow is not None:
            conn.execute("UPDATE repos SET rollback_workflow = ? WHERE key_ref = ?",
                         (rollback_workflow, name))
        if rollback_ref_kind is not None:
            conn.execute("UPDATE repos SET rollback_ref_kind = ? WHERE key_ref = ?",
                         (rollback_ref_kind, name))
        row = conn.execute("SELECT default_branch, release_branch, commands, overlay_buttons, auto_fix_ci, auto_fix_reviews, ci_ignore, rollback_var, rollback_workflow, rollback_ref_kind FROM repos WHERE key_ref = ?",
                           (name,)).fetchone()
    if ci_ignore_list is not None:
        try:
            from . import store_cache as _sc
            _sc.invalidate_repo_pr_ci_cache(name)
        except Exception:
            pass
        try:
            from .cache_scheduler import get_active_scheduler as _get_sched
            sched = _get_sched()
            if sched is not None:
                sched.soft_refresh("pr_cache")
        except Exception:
            pass
    from .store_trackers import _parse_commands as _pc2
    from .store_trackers import _parse_overlay_buttons as _po2
    from .store_trackers import _parse_ci_ignore as _pci
    parsed_cmds = _pc2(row[2] if row else None)
    stored = {"updated": name, "default_branch": (row[0] if row else "") or "",
              "release_branch": (row[1] if row else "") or "",
              "pre-release": parsed_cmds.get("pre-release", ""),
              "install": parsed_cmds.get("install", ""),
              "release": parsed_cmds.get("release", ""),
              "overlay_buttons": _po2(row[3] if row else None),
              "auto_fix_ci": bool(row[4]) if row and row[4] is not None else False,
              "auto_fix_reviews": bool(row[5]) if row and row[5] is not None else False,
              "ci_ignore": _pci(row[6] if row else None),
              "rollback_var": (row[7] if row and len(row) > 7 else "") or "",
              "rollback_workflow": (row[8] if row and len(row) > 8 else "") or "",
              "rollback_ref_kind": (row[9] if row and len(row) > 9 else "") or "tags"}
    _print_result(stored, json_output)


@repo_app.command("remove")
@_catch_harness_errors
def repo_remove(
    name: str = typer.Argument(..., autocompletion=_complete_repos, help="Registered repo name."),
    force: bool = typer.Option(False, "--force", help="Remove even when linked worktrees exist (cascades them)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Unregister a repo.

    Example: workagent repo remove projectx
    """
    if store._sqlite_path() is not None:
        from . import store_sqlite as sq
        n = sq.worktree_count_for_repo(sq.db_path(), name)
        if n and not force:
            _fail(f"repo {name} still has {n} linked worktree(s) — clean them "
                  "up first (or pass --force to remove them with the repo)",
                  EXIT_USAGE)
    if not repos.unregister_repo(name):
        _fail(f"unknown repo: {name}", EXIT_USAGE)
    _print_result({"removed": name}, json_output)


@repo_app.command("pull")
@_catch_harness_errors
def repo_pull(
    name: str = typer.Argument(..., autocompletion=_complete_repos, help="Registered repo name."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Fast-forward pull the registered repo's local checkout from origin.

    Refuses if the local checkout has uncommitted changes.
    """
    from . import repos_release as _rr
    result = _rr.pull_repo(name)
    _print_result(result, json_output)

# ── tracker ───────────────────────────────────────────────────────────

tracker_app = typer.Typer(help="Manage issue trackers (CRUD over the trackers table).",
                           no_args_is_help=True)
app.add_typer(tracker_app, name="tracker")

# ── link ──────────────────────────────────────────────────────────────

link_app = typer.Typer(help="View and manage tracker↔repo relations and worktree links.", no_args_is_help=True)
app.add_typer(link_app, name="link")


@tracker_app.command("add")
@_catch_harness_errors
def tracker_add(
    tracker: str = typer.Argument(..., help="Tracker id (e.g. jira:IPG, github:OWNER/REPO, gitlab:host/group/repo)."),
    vendor: str = typer.Option("", "--vendor", help="Tracker vendor: jira or github (default: derived from the id)."),
    remote_url: str = typer.Option("", "--remote-url", help="Tracker web URL (required; e.g. https://github.com/OWNER/REPO)."),
    fetch: Optional[bool] = typer.Option(None, "--fetch/--no-fetch",
        help="Fetch this tracker's issues for Candidates/Launch (default: on, except github: ids which default off)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Create (or update) an issue tracker.

    --remote-url is required and must be a real URL — it is stored as-is
    (no derivation from the key). Example:

      workagent tracker add jira:IPG --remote-url https://tribe.jibit.cloud/browse/IPG
    """
    from . import store_sqlite as sq
    tid = trackers.normalize_id(tracker)
    try:
        vendor = sq.normalize_vendor(vendor)
    except ValueError as e:
        raise HarnessError(str(e), exit_code=2) from e
    remote_url = remote_url.strip()
    if not remote_url:
        raise HarnessError("--remote-url is required (a real tracker web URL, "
                           "e.g. https://tribe.jibit.cloud/browse/IPG)", exit_code=2)
    if store._sqlite_path() is None:
        from . import store_sqlite as _sqm
        v, _u = _sqm._tracker_meta(tid)
        cfg = store.load_config()
        entry = cfg.setdefault("trackers", {}).setdefault(tid, {"repos": []})
        # config.json has no vendor columns: keep explicit flags in the
        # entry so pre/post-migration runs of the same command agree.
        if vendor:
            entry["vendor"] = vendor
        else:
            entry.setdefault("vendor", v)
        entry["remote_url"] = remote_url
        if fetch is not None:
            entry["fetch_enabled"] = bool(fetch)
        store.save_config(cfg)
        _print_result({"tracker": tid, "repos": entry.get("repos", [])}, json_output)
        return
    row = sq.upsert_tracker(sq.db_path(), tid, vendor=vendor, remote_url=remote_url,
                            fetch_enabled=fetch)
    _print_result(row, json_output)


@tracker_app.command("update")
@_catch_harness_errors
def tracker_update(
    tracker: str = typer.Argument(..., help="Tracker id to update (must already exist)."),
    vendor: str = typer.Option("", "--vendor", help="New vendor: jira or github (blank keeps current)."),
    remote_url: str = typer.Option("", "--remote-url", help="New tracker web URL (blank keeps current)."),
    fetch: Optional[bool] = typer.Option(None, "--fetch/--no-fetch",
        help="Fetch this tracker's issues for Candidates/Launch."),
    enabled: Optional[bool] = typer.Option(None, "--enable/--disable",
        help="Enable or disable this tracker (disabled trackers are skipped by fetch)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Update an existing issue tracker (remote URL, vendor, fetch, enabled).

    Only the flags given change; everything else keeps its stored value.
    Disabled trackers (--disable) are skipped when fetching issues/PRs.
    Example:

      workagent tracker update jira:IPG --remote-url https://tribe.jibit.cloud/browse/IPG --disable
    """
    from . import store_sqlite as sq
    tid = trackers.normalize_id(tracker)
    if vendor:
        try:
            vendor = sq.normalize_vendor(vendor)
        except ValueError as e:
            raise HarnessError(str(e), exit_code=2) from e
    if store._sqlite_path() is None:
        cfg = store.load_config()
        entry = (cfg.get("trackers", {}) or {}).get(tid)
        if entry is None:
            _fail(f"unknown tracker: {tid}", EXIT_USAGE)
        if vendor:
            entry["vendor"] = vendor
        if remote_url.strip():
            entry["remote_url"] = remote_url.strip()
        if fetch is not None:
            entry["fetch_enabled"] = bool(fetch)
        if enabled is not None:
            entry["is_enabled"] = bool(enabled)
        store.save_config(cfg)
        _print_result({"tracker": tid, **entry}, json_output)
        return
    db = sq.db_path()
    cur = sq.load_trackers(db).get(tid)
    if cur is None:
        _fail(f"unknown tracker: {tid}", EXIT_USAGE)
    row = sq.upsert_tracker(db, tid,
                            vendor=vendor or str(cur.get("vendor", "") or ""),
                            remote_url=remote_url.strip() or str(cur.get("remote_url", "") or ""),
                            fetch_enabled=fetch if fetch is not None else bool(cur.get("fetch_enabled", True)),
                            is_enabled=enabled if enabled is not None else bool(cur.get("is_enabled", True)))
    _print_result(row, json_output)


@tracker_app.command("list")
def tracker_list(
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    csv_output: bool = typer.Option(False, "--csv", help="Output as CSV (stdout; logs go to stderr)."),
) -> None:
    """List issue trackers with their linked repo counts.

    Example: workagent tracker list --json
    """
    from . import store_sqlite as sq
    if store._sqlite_path() is None:
        items = [{"key": t, "vendor": "", "remote_url": "",
                  "repos": len((v or {}).get("repos", [])),
                  "is_enabled": bool((v or {}).get("is_enabled", True))}
                 for t, v in store.load_trackers().items()]
    else:
        items = sq.load_tracker_rows(sq.db_path())
    _print_rows(items, json_output, csv_output, ["key", "vendor", "remote_url", "repos", "is_enabled"],
                "Issue trackers", "(no trackers)")


@tracker_app.command("remove")
@_catch_harness_errors
def tracker_remove(
    tracker: str = typer.Argument(..., help="Tracker id to delete (links cascade)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Delete an issue tracker (its repo links cascade).

    Example: workagent tracker remove jira:IPG
    """
    from . import store_sqlite as sq
    tid = trackers.normalize_id(tracker)
    if store._sqlite_path() is None:
        if not store.remove_tracker_repo(tid):
            _fail(f"unknown tracker: {tid}", EXIT_USAGE)
    elif not sq.delete_tracker(sq.db_path(), tid):
        _fail(f"unknown tracker: {tid}", EXIT_USAGE)
    _print_result({"removed": tid}, json_output)


@link_app.command("list")
def link_list(
    worktree: bool = typer.Option(False, "--worktree", help="Show the worktree column in worktree links."),
    refresh_pr: bool = typer.Option(False, "--refresh-pr", help="Fetch origin, then re-query PR status instead of using the cache."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    csv_output: bool = typer.Option(False, "--csv", help="Output as CSV (stdout; logs go to stderr)."),
    include_deleted: bool = typer.Option(False, "--include-deleted", help="Include soft-deleted worktree links."),
) -> None:
    """List tracker↔repo relations and worktree links.

    Example:
      workagent link list
      workagent link list --json
    """
    from . import cli as _cli  # shim: status fns stay in cli.py
    trackers_map = store.load_trackers()
    links = store.load_links(include_deleted=include_deleted)
    _cli._fetch_origins(links, refresh_pr)
    if json_output:
        print(json.dumps({"trackers": trackers_map,
                          "worktrees": {k: _cli._enrich_entry(k, v, refresh_pr)
                                        for k, v in links.items()}},
                         indent=2, ensure_ascii=False))
        return
    rows = [{"tracker": t, "vendor": v.get("vendor", ""), "remote_url": v.get("remote_url", ""),
             "repos": ", ".join(v.get("repos", []))}
            for t, v in trackers_map.items()]
    _print_rows(rows, json_output, csv_output, ["tracker", "vendor", "remote_url", "repos"],
                "Tracker links", "(no tracker links)")
    srows, scolumns = _cli._session_rows(links, worktree, refresh_pr)
    _print_rows(srows, json_output, csv_output, scolumns,
                "Worktree links", "(no worktree links)",
                colorize=_cli._colorize_session)


@link_app.command("set")
@_catch_harness_errors
def link_set(
    tracker: str = typer.Argument(..., help="Tracker id (e.g. jira:IPG, github:OWNER/REPO) or bare Jira prefix / OWNER/REPO."),
    repo: str = typer.Argument(..., help="Repo path or registered name to link."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Link a tracker to a repo (persists the relation).

    Example:
      workagent link set jira:IPG ~/projects/projectx
      workagent link set github:OWNER/REPO my-checkout
    """
    tid = trackers.normalize_id(tracker)
    target = repos.resolve_repo(repo, Path.cwd())
    recorded = store.add_tracker_repo(tid, str(target.expanduser().resolve()))
    current = store.load_trackers().get(tid, {"repos": []})
    if not recorded:
        eprint(f"note: {target} already linked to {tid}")
    _print_result({"tracker": tid, "repos": current["repos"]}, json_output)


@link_app.command("remove")
@_catch_harness_errors
def link_remove(
    ref: str = typer.Argument(..., help="Tracker id or worktree key (issue/PR ref, branch, or worktree path)."),
    repo: Optional[str] = typer.Option(None, "--repo", help="Only remove this repo from the tracker mapping."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    hard_delete: bool = typer.Option(False, "--hard-delete", help="Drop the worktree row immediately (skip the 7-day soft-delete recovery window)."),
) -> None:
    """Remove a tracker mapping or soft-delete a worktree DB row.

    Worktree rows are stamped deleted_at (recoverable for 7 days via
    `link undelete`) — files, branch and PR are left untouched.
    Runs survive soft-delete; GC after 7 days purges them with their transcripts.

    Example:
      workagent link remove jira:IPG
      workagent link remove jira:IPG --repo ~/projects/other
      workagent link remove o/r#22
    """
    tid = trackers.normalize_id(ref)
    if tid in store.load_trackers():
        if repo:
            target = str(repos.resolve_repo(repo, Path.cwd()).expanduser().resolve())
            if not store.remove_tracker_repo(tid, target):
                _fail(f"repo {repo} not linked to tracker {tid}", EXIT_USAGE)
            _print_result({"removed": tid, "repo": target}, json_output)
        else:
            store.remove_tracker_repo(tid)
            _print_result({"removed": tid}, json_output)
        return
    resolved = worktrees.resolve_worktree(ref, store.load_links(include_inactive=True,
                                                                include_deleted=True))
    if resolved is None:
        _fail(f"no tracker mapping or worktree link for {ref}", EXIT_USAGE)
    links = store.load_links(include_inactive=True, include_deleted=True)
    if resolved in links:
        if hard_delete:
            from .cli_cleanup_gc import _format_cascade_items, _remove_harness_runs
            t_count = _remove_harness_runs(resolved) or 0
            cascaded = store.delete_worktree_row(resolved)
            details = [f"worktree row {resolved}",
                       *_format_cascade_items(cascaded, t_count)]
            _print_result({"removed": resolved, "mode": "hard-delete",
                           "cascaded": cascaded,
                           "transcripts_removed": t_count,
                           "details": details if json_output else ", ".join(details)},
                          json_output)
        else:
            deleted_at = store.soft_delete_worktree(resolved)
            _print_result({"removed": resolved, "mode": "soft-delete",
                           "deleted_at": deleted_at,
                           "recover": "workagent link undelete " + resolved}, json_output)
        return


@link_app.command("deactivate")
@_catch_harness_errors
def link_deactivate(
    ref: str = typer.Argument(..., help="Worktree key (issue/PR ref, branch, or worktree path)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Deactivate a worktree link (pure DB flag; files/branch/PR untouched)."""
    resolved = worktrees.resolve_worktree(ref, store.load_links(include_inactive=True))
    if resolved is None:
        _fail(f"no worktree link for {ref}", EXIT_USAGE)
    store.set_worktree_active(resolved, False)
    _print_result({"deactivated": resolved}, json_output)


@link_app.command("reactivate")
@_catch_harness_errors
def link_reactivate(
    ref: str = typer.Argument(..., help="Worktree key (issue/PR ref, branch, or worktree path)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Reactivate a deactivated worktree link (pure DB flag flip)."""
    resolved = worktrees.resolve_worktree(ref, store.load_links(include_inactive=True))
    if resolved is None:
        _fail(f"no worktree link for {ref}", EXIT_USAGE)
    store.set_worktree_active(resolved, True)
    _print_result({"reactivated": resolved}, json_output)


@link_app.command("gc")
@_catch_harness_errors
def link_gc(
    dry_run: bool = typer.Option(False, "--dry-run", help="List rows that would be purged without acting."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Purge worktree rows soft-deleted more than 7 days ago (worktree dir + local branch + row)."""
    from . import cli_cleanup as _cleanup
    rows = _cleanup.gc_soft_deleted(dry_run=dry_run, include_report=True)
    if json_output:
        print(json.dumps({"results": rows}, indent=2, ensure_ascii=False))
        return
    acted = sum(1 for r in rows if r.get("status") in ("purged", "gc-dry-run"))
    skipped = len(rows) - acted
    label = "would purge" if dry_run else "purged"
    _print_rows(rows, json_output, False, ["key", "branch", "status", "removed"],
                "GC (soft-deleted)", "(nothing to purge)",
                caption=f"{acted} {label}, {skipped} skipped" if rows else None,
                colorize=_cleanup._format_removed_col)


@link_app.command("purge-orphans")
@_catch_harness_errors
def link_purge_orphans(
    dry_run: bool = typer.Option(False, "--dry-run", help="Report orphaned records without deleting."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Delete records whose worktree row no longer exists.

    Removes dangling runs (pre-FK leftovers) and their harness transcripts,
    plus flows, message worktree links, and child parent labels that point
    at a missing worktree. Runs automatically at serve startup.

    Example: workagent link purge-orphans --dry-run
    """
    from . import cli_cleanup as _cleanup
    out = _cleanup.purge_orphans(dry_run=dry_run)
    counts = {k: v for k, v in out.items() if k != "transcripts"}
    counts["transcripts"] = len(out.get("transcripts") or [])
    if json_output:
        print(json.dumps({"orphans": counts}, indent=2, ensure_ascii=False))
        return
    _print_result(counts, False)


@link_app.command("prune-worktrees")
@_catch_harness_errors
def link_prune_worktrees(
    repo: Optional[str] = typer.Option(None, "--repo", help="Limit scan to a single registered repo name or path."),
    min_age_days: int = typer.Option(0, "--min-age-days", help="Only remove untracked worktrees older than N days (default 0 = remove all clean untracked worktrees regardless of age)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="List stale git worktrees without removing them."),
    force: bool = typer.Option(False, "--force", help="Also remove dirty or locked untracked worktrees."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for scripting parity; prune-worktrees never prompts."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Find and remove stale git worktrees not tracked by workagent.

    Prunes missing/prunable git worktree metadata and removes clean untracked
    worktrees across registered repos. By default (--min-age-days 0), all
    clean untracked worktrees regardless of age are removed; pass
    --min-age-days N to keep recent ones. Tracked (active, inactive, or
    soft-deleted) worktrees and main repo directories are never touched.
    """
    from . import cli_cleanup as _cleanup
    _ = yes
    rows = _cleanup.prune_stale_worktrees(
        repo_filter=repo, min_age_days=min_age_days, dry_run=dry_run, force=force,
    )
    if json_output:
        print(json.dumps({"results": rows}, indent=2, ensure_ascii=False))
        return
    acted = sum(1 for r in rows if r.get("status") in ("pruned", "removed", "dry-run"))
    skipped = len(rows) - acted
    label = "would clean" if dry_run else "cleaned"
    _print_rows(rows, json_output, False, ["repo", "path", "branch", "status", "reason"],
                "Stale git worktrees", "(no stale git worktrees found)",
                caption=f"{acted} {label}, {skipped} skipped" if rows else None)


@link_app.command("destroy-deleted")
@_catch_harness_errors
def link_destroy_deleted(
    ref: Optional[str] = typer.Argument(None, help="Worktree key (issue/PR ref, branch, or worktree path); omit with --all."),
    all_rows: bool = typer.Option(False, "--all", help="Destroy every soft-deleted row."),
    dry_run: bool = typer.Option(False, "--dry-run", help="List rows that would be destroyed without acting."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
    yes: bool = typer.Option(False, "--yes", help="Accepted for scripting parity; destroy never prompts."),
) -> None:
    """Permanently destroy soft-deleted rows: worktree dir + local branch + row.

    Tears down surviving local state (gitsmith wt cleanup + branch -D) then drops
    the row. Runs are purged with it. Remote branches are NOT touched.
    """
    from . import cli_cleanup as _cleanup
    links = store.load_links(include_inactive=True, include_deleted=True)
    targets: list[str] = []
    if all_rows:
        targets = sorted(k for k, v in links.items()
                         if isinstance(v, dict) and v.get("deleted_at"))
    elif ref:
        resolved = worktrees.resolve_worktree(ref, links)
        if resolved is None:
            _fail(f"no worktree link for {ref}", EXIT_USAGE)
        targets = [resolved]
    else:
        _fail("pass a ref, or use --all to destroy every soft-deleted row.", EXIT_USAGE)
    rows = _cleanup.destroy_deleted(targets, dry_run=dry_run, include_report=True)
    if json_output:
        print(json.dumps({"results": rows}, indent=2, ensure_ascii=False))
        return
    acted = sum(1 for r in rows if r.get("status") in ("destroyed", "destroy-dry-run"))
    skipped = len(rows) - acted
    label = "would destroy" if dry_run else "destroyed"
    _print_rows(rows, json_output, False, ["key", "branch", "status", "removed"],
                "Destroy deleted", "(nothing to destroy)",
                caption=f"{acted} {label}, {skipped} skipped" if rows else None,
                colorize=_cleanup._format_removed_col)


@link_app.command("undelete")
@_catch_harness_errors
def link_undelete(
    ref: str = typer.Argument(..., help="Worktree key (issue/PR ref, branch, or worktree path)."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Restore a soft-deleted worktree link (clears deleted_at)."""
    resolved = worktrees.resolve_worktree(ref, store.load_links(include_inactive=True,
                                                                include_deleted=True))
    if resolved is None:
        _fail(f"no worktree link for {ref}", EXIT_USAGE)
    store.undelete_worktree(resolved)
    _print_result({"undeleted": resolved}, json_output)


from .cli_repo_util import (  # noqa: F401,E402
    _CI_STYLES,
    _CI_SYMBOLS,
    _DB_CACHE,
    _PR_STYLES,
    _repo_default_branch,
    _repo_tool,
)



