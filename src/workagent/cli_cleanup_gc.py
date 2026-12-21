"""GC helpers for soft-deleted worktrees (moved verbatim from cli_cleanup)."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from . import gitsmith, store
from .cli_core import eprint
from .errors import HarnessError


def _resolve_repo(worktree_path: str, repo_str: str) -> Path | None:
    """Best-effort main repo for teardown: the live worktree wins over the recorded repo."""
    from . import worktrees as _wt
    try:
        repo = _wt.effective_repo_for_entry(
            {"worktree": worktree_path or "", "repo": repo_str or ""}, default=None)
    except HarnessError:
        return None
    if repo is not None and Path(repo).expanduser().is_dir():
        return Path(repo).expanduser()
    return None


def _harness_run_info(key: str) -> tuple[set[str], set[str]]:
    """Return (targets, scoped_session_dirs) recorded for *key*.

    Read this BEFORE the store purge — ``runs_for_worktree`` returns nothing
    once the runs rows go. *scoped_session_dirs* holds ``metadata.session_dir``
    paths that have a non-empty ``branch_path`` (dedicated to that branch,
    safe to ``shutil.rmtree`` even if unrecorded session files remain).
    """
    try:
        from . import store_sqlite as _sq
        rows = _sq.runs_for_worktree(_sq.db_path(), key,
                                     include_deleted_worktrees=True)
    except Exception:
        return set(), set()
    targets: set[str] = set()
    scoped_dirs: set[str] = set()
    for r in rows:
        fp = str(r.get("file_path", "") or "")
        if fp:
            targets.add(fp)
        meta = r.get("metadata") or {}
        sd = str(meta.get("session_dir", "") or "")
        if sd:
            targets.add(sd)
            if meta.get("branch_path"):
                scoped_dirs.add(sd)
    return targets, scoped_dirs


def _harness_run_targets(key: str) -> set[str]:
    """Transcript paths recorded for *key*: run file_path + metadata session_dir.

    Read this BEFORE the store purge — ``runs_for_worktree`` returns nothing
    once the runs rows go.
    """
    targets, _ = _harness_run_info(key)
    return targets


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def _format_cascade_items(cascaded: dict | None, transcripts_removed: int = 0) -> list[str]:
    """Return compact human-readable labels for non-zero cascaded DB/transcript counts."""
    items: list[str] = []
    c = cascaded or {}
    for field, singular, plural in (
        ("runs", "run", "runs"),
        ("flows", "flow", "flows"),
        ("messages", "message link", "message links"),
        ("parent_links", "parent link", "parent links"),
    ):
        n = int(c.get(field) or 0)
        if n > 0:
            items.append(_plural(n, singular, plural))
    if transcripts_removed > 0:
        items.append(_plural(transcripts_removed, "transcript", "transcripts"))
    return items


def _remove_transcripts(targets: set[str], key: str = "",
                        scoped_dirs: set[str] | None = None) -> int:
    """Delete the transcript files/dirs in *targets* + prune emptied parents.

    Files live under ~/.config/workagent/runs/<harness>/<branch-path>/ (or
    the legacy ``sessions/`` tree) — prune empty parents up to (not incl.)
    either transcript root. Targets outside those roots are skipped with a
    warning: ``file_path`` can name any file (``--session-file <existing
    file>`` is stored verbatim), and the orphan sweep runs unattended at
    serve startup. Best effort, never raises (issue #102). Returns count of
    removed transcript files/scoped dirs.
    """
    if not targets:
        return 0
    removed_count = 0
    scoped_resolved: set[Path] = set()
    for sd in (scoped_dirs or ()):
        sp = Path(sd).expanduser()
        try:
            scoped_resolved.add(sp.resolve())
        except OSError:
            scoped_resolved.add(sp)
    try:
        from . import store_sqlite as _sq
        config = store.config_dir()
        roots: list[Path] = []
        for name in (_sq.RUNS_DIRNAME, _sq.LEGACY_SESSIONS_DIRNAME):
            root = config / name
            try:
                roots.append(root.resolve())
            except OSError:
                roots.append(root)
        for raw in sorted(targets):
            try:
                p = Path(raw).expanduser()
                try:
                    resolved = p.resolve()
                except OSError:
                    resolved = p
                under = next((r for r in roots
                              if resolved == r or r in resolved.parents), None)
                if under is None:
                    eprint(f"warning: skipping transcript cleanup outside the"
                           f" transcript tree for {key}: {raw}")
                    continue
                if p.is_file():
                    p.unlink()
                    removed_count += 1
                    p = p.parent
                elif p.is_dir() and resolved in scoped_resolved and resolved != under:
                    shutil.rmtree(p)
                    removed_count += 1
                    p = p.parent
                if not p.is_dir():
                    continue
                cur = p.resolve() if p.exists() else p
                while cur != under:
                    try:
                        cur.rmdir()
                    except OSError:
                        break
                    cur = cur.parent
            except Exception as e:
                eprint(f"warning: harness transcript cleanup failed for {key}: {e}")
    except Exception as e:
        eprint(f"warning: harness transcript cleanup failed for {key}: {e}")
    return removed_count


def _remove_harness_runs(key: str) -> int:
    """Delete harness transcript files + emptied branch dirs for one worktree."""
    targets, scoped_dirs = _harness_run_info(key)
    return _remove_transcripts(targets, key, scoped_dirs=scoped_dirs)


def purge_orphans(dry_run: bool = False) -> dict:
    """Delete records whose worktree row no longer exists, plus transcripts.

    ``store.purge_orphans`` drops the DB rows (dangling runs, flows, message
    worktree links, child parent labels) and returns the orphan runs'
    transcript targets; the .jsonl files/dirs are deleted here. *dry_run*
    reports the same counts without deleting anything.
    """
    out = store.purge_orphans(dry_run=dry_run)
    if dry_run:
        return out
    _remove_transcripts(
        set(out.get("transcripts") or []),
        "orphans",
        scoped_dirs=set(out.get("scoped_dirs") or []),
    )
    return out


def _worktree_for_branch(repo: Path | None, branch: str) -> Path | None:
    """Return the worktree path where *branch* is currently checked out, or None."""
    if repo is None or not branch:
        return None
    from . import cli as _cli
    target = f"refs/heads/{branch}"
    try:
        out = _cli.run_cmd("git", "-C", str(repo), "worktree", "list",
                           "--porcelain", check=False) or ""
    except Exception:
        return None
    cur_wt: Path | None = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            cur_wt = Path(line[len("worktree "):])
        elif line == f"branch {target}" and cur_wt is not None:
            return cur_wt
        elif not line.strip():
            cur_wt = None
    return None


def _is_main_repo_path(wt: Path, repo: Path | None) -> bool:
    """True when *wt* is a main repo folder (or ancestor/root) that must never be deleted."""
    try:
        wt_res = wt.resolve()
    except OSError:
        wt_res = wt
    for guard in (Path("/"), Path.home()):
        try:
            g_res = guard.resolve()
        except OSError:
            g_res = guard
        if wt_res == g_res or wt_res in g_res.parents:
            return True
    if (wt / ".git").is_dir():
        return True
    if repo is not None:
        try:
            repo_res = repo.resolve()
        except OSError:
            repo_res = repo
        if wt_res == repo_res or wt_res in repo_res.parents:
            return True
        from . import cli as _cli
        try:
            out = _cli.run_cmd("git", "-C", str(repo), "worktree", "list",
                               "--porcelain", check=False) or ""
            for line in out.splitlines():
                if line.startswith("worktree "):
                    main_wt = Path(line[len("worktree "):])
                    try:
                        main_res = main_wt.resolve()
                    except OSError:
                        main_res = main_wt
                    if wt_res == main_res or wt_res in main_res.parents:
                        return True
                    break
        except Exception:
            pass
    try:
        reg = store.load_repos() or {}
    except Exception:
        reg = {}
    for info in reg.values():
        rp = str((info or {}).get("path", "") or "")
        if not rp:
            continue
        rp_path = Path(rp).expanduser()
        try:
            rp_res = rp_path.resolve()
        except OSError:
            rp_res = rp_path
        if wt_res == rp_res or wt_res in rp_res.parents:
            return True
    return False


def _teardown_local(key: str, branch: str, repo_str: str, worktree_path: str = "") -> dict:
    """Remove the worktree dir + git worktree entry + local branch (best effort, never raises)."""
    from . import cli as _cli
    repo = _resolve_repo(worktree_path or "", repo_str or "")
    branch = str(branch or "")
    wt = Path(str(worktree_path or "")).expanduser() if worktree_path else None
    result = {"worktree_removed": False, "local_branch_deleted": False,
              "worktree_path": str(wt) if wt else "", "branch": branch,
              "skipped": ""}
    guard_path = wt if wt is not None else _worktree_for_branch(repo, branch)
    if guard_path is not None and _is_main_repo_path(guard_path, repo):
        eprint(f"warning: refusing to delete main repo folder {guard_path} for {key}")
        result["skipped"] = "main-repo"
        return result
    wt_existed = bool(wt is not None and wt.exists())
    if repo is not None and branch:
        try:
            gitsmith.cleanup_worktree(repo, branch, delete_branch=False,
                                   force=True, yes=True)
            if wt is not None and not wt.exists() and wt_existed:
                result["worktree_removed"] = True
        except HarnessError as e:
            eprint(f"warning: gitsmith wt cleanup failed for {key}: {e}")
        try:
            _cli.run_cmd("git", "-C", str(repo), "branch", "-D", branch)
            result["local_branch_deleted"] = True
        except HarnessError:
            pass
    # Fallback: the recorded worktree dir may survive a stale-repo cleanup.
    if wt is not None and wt.exists():
        if repo is not None:
            try:
                _cli.run_cmd("git", "-C", str(repo), "worktree", "remove",
                             "--force", str(wt))
                if not wt.exists():
                    result["worktree_removed"] = True
            except HarnessError:
                pass
            try:
                _cli.run_cmd("git", "-C", str(repo), "worktree", "prune")
            except HarnessError:
                pass
        if wt.exists():
            if _is_main_repo_path(wt, repo):
                eprint(f"warning: refusing to delete main repo folder {wt} for {key}")
                result["skipped"] = "main-repo"
                return result
            try:
                shutil.rmtree(wt)
                result["worktree_removed"] = True
            except OSError as e:
                eprint(f"warning: worktree dir removal failed for {key}: {e}")
    if repo is not None:
        try:
            _cli.run_cmd("git", "-C", str(repo), "worktree", "prune")
        except HarnessError:
            pass
    if repo is None and (branch or worktree_path):
        eprint(f"warning: partial purge for {key}: unknown repo — row dropped, leftovers may remain")
    return result


def _local_removed_items(key: str, teardown: dict | None,
                        cascaded: dict | None, t_count: int) -> list[str]:
    items: list[str] = []
    td = teardown or {}
    if td.get("worktree_removed") and td.get("worktree_path"):
        items.append(f"worktree dir {td['worktree_path']}")
    if td.get("local_branch_deleted") and td.get("branch"):
        items.append(f"local branch {td['branch']}")
    items.append(f"worktree row {key}")
    items.extend(_format_cascade_items(cascaded, t_count))
    return items


def _dry_run_local_items(key: str, branch: str, worktree_path: str) -> list[str]:
    items: list[str] = []
    if worktree_path:
        items.append(f"worktree dir {worktree_path}")
    if branch:
        items.append(f"local branch {branch}")
    items.append(f"worktree row {key}")
    return items


def gc_soft_deleted(retention_days: int = 7, dry_run: bool = False,
                    include_report: bool = False) -> list[dict]:
    """Purge worktree rows soft-deleted longer than *retention_days* ago.

    For each expired row: gitsmith wt cleanup (worktree dir + git worktree entry
    + local branch via `branch -D`), plus a recorded-path fallback (direct
    `worktree remove --force` + rmtree) when the repo is stale, then drop
    the row (the store-level GC removes it and purges its runs rows) and
    delete the transcript files the runs named (targets are snapshotted
    before that purge — the rows are gone afterwards).
    Remote branches are NOT touched: the merge-or-close at cleanup time
    already decided their fate. Returns per-row status dicts.
    Rows blocked by a pending/running prodtest item are never deleted
    (the store-level GC skips them) and are reported here as
    `skipped:prodtest-pending` (row and files survive).
    Dry-run reports without deleting rows or touching disk.
    """
    from . import cli_cleanup as _cc
    links = store.load_links(include_inactive=True, include_deleted=True)
    blocked = {k for k, e in links.items()
               if e.get("deleted_at") and _cc._prodtest_blocked(k, e)}
    rows = []
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    if dry_run:
        for key in sorted(links):
            e = links[key]
            if not e.get("deleted_at") or not e["deleted_at"] < cutoff:
                continue
            if key in blocked:
                row = {"key": key,
                       "branch": str(e.get("branch", "")),
                       "status": "skipped:prodtest-pending"}
                if include_report:
                    row["would_remove"] = []
                rows.append(row)
            else:
                branch = str(e.get("branch", ""))
                row = {"key": key, "branch": branch,
                       "status": "gc-dry-run"}
                if include_report:
                    row["would_remove"] = _dry_run_local_items(
                        key, branch, str(e.get("worktree", "") or ""))
                rows.append(row)
        return rows
    # Snapshot the transcript targets before the store GC purges the runs
    # rows (runs_for_worktree then returns nothing) — the .jsonl files are
    # ours to delete.
    run_info = {key: _harness_run_info(key) for key in links
                if key not in blocked and links[key].get("deleted_at")
                and links[key]["deleted_at"] < cutoff}
    expired = store.gc_soft_deleted(retention_days=retention_days)
    expired_keys = {r["ref_key"] for r in expired}
    # Blocked-but-expired rows: the store GC skips them, so they never
    # appear in `expired` — re-emit here so live output matches dry-run.
    for key in sorted(links):
        e = links[key] or {}
        if not e.get("deleted_at") or not e["deleted_at"] < cutoff:
            continue
        if key in blocked and key not in expired_keys:
            row = {"key": key, "branch": str(e.get("branch", "")),
                   "status": "skipped:prodtest-pending"}
            if include_report:
                row["removed"] = []
            rows.append(row)
    for r in expired:
        key = r["ref_key"]
        branch = str(r.get("branch", "") or "")
        repo = str(r.get("repo", "") or "")
        worktree_path = str(r.get("path", "") or "")
        if key in blocked:
            # Store-level GC already skips prodtest-blocked rows, but a
            # same-run plan change can slip one through — report, don't drop.
            row = {"key": key, "branch": branch,
                   "status": "skipped:prodtest-pending"}
            if include_report:
                row["removed"] = []
            rows.append(row)
            continue
        teardown = _teardown_local(key, branch, repo, worktree_path)
        t_set, s_set = run_info.get(key, (set(), set()))
        t_count = _remove_transcripts(t_set, key, scoped_dirs=s_set) or 0
        row = {"key": key, "branch": branch, "status": "purged"}
        if include_report:
            row["removed"] = _local_removed_items(
                key, teardown, r.get("cascaded"), t_count)
        rows.append(row)
    return rows


def stale_worktree_min_age_days() -> int:
    """Return configured minimum age in days for automatic stale worktree pruning."""
    raw = os.environ.get("WORKAGENT_STALE_WT_DAYS", "7").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 7


def destroy_deleted(keys: list[str], dry_run: bool = False,
                    include_report: bool = False) -> list[dict]:
    """Permanently destroy soft-deleted rows: worktree dir + branches + row.

    Tears down surviving local state: gitsmith wt cleanup (worktree dir), local
    branch delete, then row drop. The worktree's runs rows are purged with
    the row and the harness transcripts are deleted from disk.
    Remote branches are NOT touched. Returns per-key status dicts.
    Keys blocked by a pending/running prodtest item are refused with
    `skipped:prodtest-pending`. Never raises for unknown keys.
    """
    from . import cli_cleanup as _cc
    links = store.load_links(include_inactive=True, include_deleted=True)
    rows: list[dict] = []
    repo_row_idx: dict[Path, int] = {}
    for key in keys:
        entry = links.get(key, {})
        if not entry or not entry.get("deleted_at"):
            row = {"key": key, "branch": str(entry.get("branch", "")),
                   "status": "skipped:not-deleted"}
            if include_report:
                row["would_remove" if dry_run else "removed"] = []
            rows.append(row)
            continue
        if _cc._prodtest_blocked(key, entry):
            row = {"key": key, "branch": str(entry.get("branch", "")),
                   "status": "skipped:prodtest-pending"}
            if include_report:
                row["would_remove" if dry_run else "removed"] = []
            rows.append(row)
            continue
        branch = str(entry.get("branch", "") or "")
        repo = str(entry.get("repo", "") or "")
        worktree_path = str(entry.get("worktree", "") or "")
        resolved_repo = _resolve_repo(worktree_path, repo)
        if resolved_repo is not None:
            try:
                resolved_repo = resolved_repo.resolve()
            except OSError:
                pass
        if dry_run:
            row = {"key": key, "branch": branch, "status": "destroy-dry-run"}
            if include_report:
                row["would_remove"] = _dry_run_local_items(key, branch, worktree_path)
            if resolved_repo is not None:
                repo_row_idx[resolved_repo] = len(rows)
            rows.append(row)
            continue
        teardown = _teardown_local(key, branch, repo, worktree_path)
        t_count = _remove_harness_runs(key) or 0
        cascaded = store.delete_worktree_row(key)
        removed_items = _local_removed_items(key, teardown, cascaded, t_count)
        row = {"key": key, "branch": branch, "status": "destroyed"}
        if include_report:
            row["removed"] = removed_items
        if resolved_repo is not None:
            repo_row_idx[resolved_repo] = len(rows)
        rows.append(row)

    if repo_row_idx and (not dry_run or include_report):
        min_age = stale_worktree_min_age_days()
        report_key = "would_remove" if dry_run else "removed"
        target_statuses = ("dry-run",) if dry_run else ("pruned", "removed")
        for repo_path, idx in repo_row_idx.items():
            stale_rows = prune_stale_worktrees(
                repo_filter=str(repo_path), min_age_days=min_age,
                dry_run=dry_run, force=False,
            )
            if include_report:
                for sr in stale_rows:
                    if sr.get("status") in target_statuses:
                        rows[idx][report_key].append(f"stale worktree {sr['path']}")
    return rows


def _parse_worktree_porcelain(out: str) -> list[dict]:
    """Parse `git worktree list --porcelain` into entry dicts."""
    entries: list[dict] = []
    cur: dict = {}
    for line in out.splitlines():
        if not line.strip():
            if cur.get("path"):
                entries.append(cur)
            cur = {}
            continue
        if line.startswith("worktree "):
            if cur.get("path"):
                entries.append(cur)
            cur = {"path": line[len("worktree "):].strip(), "branch": "",
                   "locked": False, "prunable": False}
        elif line.startswith("branch refs/heads/"):
            cur["branch"] = line[len("branch refs/heads/"):].strip()
        elif line.startswith("locked"):
            cur["locked"] = True
        elif line.startswith("prunable"):
            cur["prunable"] = True
    if cur.get("path"):
        entries.append(cur)
    return entries


def _resolve_linked_gitdir(wt_path: Path) -> Path | None:
    """Resolve the gitdir path from a linked worktree's `.git` pointer file."""
    dot_git = wt_path / ".git"
    if not dot_git.is_file():
        return None
    try:
        first_line = dot_git.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
    except (OSError, IndexError):
        return None
    if not first_line.startswith("gitdir:"):
        return None
    raw_dir = first_line[len("gitdir:"):].strip()
    if not raw_dir:
        return None
    gitdir = Path(raw_dir)
    if not gitdir.is_absolute():
        gitdir = wt_path / gitdir
    return gitdir


def _worktree_mtime(wt_path: Path) -> float:
    """Best-effort most recent modification time of a worktree directory."""
    candidates: list[Path] = [wt_path, wt_path / ".git"]
    gitdir = _resolve_linked_gitdir(wt_path)
    if gitdir is not None:
        candidates.extend([gitdir / "HEAD", gitdir / "logs" / "HEAD"])
    latest = 0.0
    for candidate in candidates:
        try:
            st = candidate.stat()
            if st.st_mtime > latest:
                latest = st.st_mtime
        except OSError:
            pass
    return latest


def prune_stale_worktrees(
    repo_filter: str | None = None,
    min_age_days: int = 0,
    dry_run: bool = False,
    force: bool = False,
) -> list[dict]:
    """Find and remove stale git worktrees across registered repos.

    A git worktree is considered stale if it is NOT the main worktree, NOT
    tracked by any workagent link (active, inactive, or soft-deleted), and is
    either prunable/missing on disk or an untracked clean worktree older than
    *min_age_days*. Locked or dirty worktrees are skipped unless *force* is
    True. Never raises.
    """
    from . import cli as _cli

    links = store.load_links(include_inactive=True, include_deleted=True)
    tracked_paths: set[Path] = set()
    tracked_branches: set[tuple[Path, str]] = set()
    for entry in links.values():
        if not isinstance(entry, dict):
            continue
        wp = str(entry.get("worktree", "") or "")
        if wp:
            p = Path(wp).expanduser()
            try:
                tracked_paths.add(p.resolve())
            except OSError:
                tracked_paths.add(p)
        br = str(entry.get("branch", "") or "")
        rp = _resolve_repo(wp, str(entry.get("repo", "") or ""))
        if rp is not None and br:
            try:
                tracked_branches.add((rp.resolve(), br))
            except OSError:
                tracked_branches.add((rp, br))

    reg = store.load_repos() or {}
    targets: list[tuple[str, Path]] = []
    seen_repos: set[Path] = set()
    filter_path: Path | None = None
    if repo_filter:
        fp = Path(repo_filter).expanduser()
        try:
            filter_path = fp.resolve()
        except OSError:
            filter_path = fp

    for name, info in sorted(reg.items()):
        rp_str = str((info or {}).get("path", "") or "")
        if not rp_str:
            continue
        rp = Path(rp_str).expanduser()
        if not rp.is_dir():
            continue
        try:
            rp_res = rp.resolve()
        except OSError:
            rp_res = rp
        if repo_filter and name != repo_filter and rp_res != filter_path:
            continue
        if rp_res not in seen_repos:
            seen_repos.add(rp_res)
            targets.append((name, rp_res))

    if repo_filter and not targets and filter_path is not None and filter_path.is_dir():
        targets.append((filter_path.name, filter_path))

    now = time.time()
    cutoff_seconds = max(0, int(min_age_days)) * 86400
    rows: list[dict] = []

    for repo_name, repo_path in targets:
        try:
            out = _cli.run_cmd("git", "-C", str(repo_path), "worktree", "list",
                               "--porcelain", check=False) or ""
        except Exception:
            continue
        entries = _parse_worktree_porcelain(out)
        if len(entries) <= 1:
            continue
        needs_prune = False
        for entry in entries[1:]:
            raw_path = entry["path"]
            branch = entry.get("branch", "")
            wt_path = Path(raw_path).expanduser()
            try:
                wt_res = wt_path.resolve()
            except OSError:
                wt_res = wt_path

            if _is_main_repo_path(wt_path, repo_path):
                continue
            if wt_res in tracked_paths or (branch and (repo_path, branch) in tracked_branches):
                continue

            if entry.get("prunable") or not wt_path.exists():
                if dry_run:
                    rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                                 "status": "dry-run", "reason": "prunable"})
                else:
                    needs_prune = True
                    rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                                 "status": "pruned", "reason": "prunable"})
                continue

            if entry.get("locked") and not force:
                rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                             "status": "skipped:locked", "reason": "locked"})
                continue

            if not force:
                try:
                    dirty_out = _cli.run_cmd("git", "-C", str(wt_path), "status",
                                             "--porcelain", check=True) or ""
                except Exception:
                    rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                                 "status": "skipped:dirty", "reason": "status-failed"})
                    continue
                if dirty_out.strip():
                    rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                                 "status": "skipped:dirty", "reason": "dirty"})
                    continue

            if cutoff_seconds > 0:
                mtime = _worktree_mtime(wt_path)
                if mtime > 0 and (now - mtime) < cutoff_seconds:
                    rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                                 "status": "skipped:recent", "reason": "recent"})
                    continue

            if dry_run:
                rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                             "status": "dry-run", "reason": "stale"})
                continue

            removed = False
            try:
                rm_args = ["git", "-C", str(repo_path), "worktree", "remove", "--force"]
                if entry.get("locked") and force:
                    rm_args.append("--force")
                rm_args.append(str(wt_path))
                _cli.run_cmd(*rm_args)
                if not wt_path.exists():
                    removed = True
            except HarnessError:
                pass
            if not removed and wt_path.exists() and not _is_main_repo_path(wt_path, repo_path):
                try:
                    shutil.rmtree(wt_path)
                    removed = True
                except OSError as e:
                    eprint(f"warning: stale worktree removal failed for {wt_path}: {e}")
            if removed:
                needs_prune = True
                rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                             "status": "removed", "reason": "stale"})
            else:
                rows.append({"repo": repo_name, "path": raw_path, "branch": branch,
                             "status": "failed", "reason": "remove-failed"})

        if needs_prune and not dry_run:
            try:
                _cli.run_cmd("git", "-C", str(repo_path), "worktree", "prune", check=False)
            except Exception:
                pass

    return rows

