"""Flow step runners (split from cli_flow_util.py: 500-line cap)."""
from __future__ import annotations

from .cli_flow_util import (
    ACTION_FLAGS,
    CLEANUP_FLAGS,
    FIX_CI_FLAGS,
    INSTALL_FLAGS,
    PRODTEST_PLAN_FLAGS,
    PRODTEST_RUN_FLAGS,
    RELEASE_FLAGS,
    REVIEW_FLAGS,
    START_FLAGS,
    SYNC_FLAGS,
    flag_argv,
    has_banned,
    resolve_registered_repo,
)


def pick(config: dict, *names: str) -> dict:
    """Config subset for runner kwargs."""
    return {n: config[n] for n in names if n in config}


def _call(fn, *args, **kwargs):
    """Call a runner's ``__wrapped__`` with real bool/int/str values.

    Click/typer stores ``OptionInfo(default=...)`` sentinels as defaults, and
    those objects are truthy — forwarding them raw turns every omitted
    ``terminal``/``dry_run`` into True inside the runner's guards. Unwrap
    them to their declared defaults so headless flow steps really run
    headless.
    """
    import inspect as _inspect
    import typer.models
    fixed = {k: (v.default if isinstance(v, typer.models.OptionInfo) else v)
             for k, v in kwargs.items()}
    try:
        sig = _inspect.signature(fn)
        for name, param in sig.parameters.items():
            if name in fixed:
                continue
            d = param.default
            if isinstance(d, typer.models.OptionInfo):
                fixed[name] = d.default
    except (TypeError, ValueError):
        pass
    return fn(*args, **fixed)
# ── step runners (live here to keep cli_flow.py at its 500-line cap) ──
# Lazy imports throughout: this module must never import runner modules
# at top level (circular). Callers pass spawn/manual step callbacks.
def _start_target(ref: str, key: str) -> str:
    """Issue ref to hand ``start`` for a flow step.

    Flows launched from a worktree selection pass the link key as *ref*
    (``branch:feat/x``, ``gitlab:host/g/r#3``, ``jira:KEY@repo``); ``start``
    parses its argument first, so a key reaches "cannot parse issue/PR
    ref". Fall back to the link's recorded issue (issue #109: late/repeated
    starts would otherwise be unreachable from the FlowsMenu).
    """
    from . import refs as _refs
    from . import store as _store
    from .errors import HarnessError as _HE
    try:
        _refs.parse_ref(ref)
        return ref
    except _HE:
        pass
    entry = (_store.load_links(include_deleted=True).get(key, {}) or {})
    fallback = str(entry.get("issue_url") or entry.get("issue") or "")
    if not fallback:
        fallback = _refs.issue_url(key) or ""
    try:
        _refs.parse_ref(fallback)
    except _HE:
        raise _HE(
            f"start step: {ref!r} is not an issue/PR ref and the link "
            f"records no issue — cannot start a harness from it",
            exit_code=2) from None
    return fallback


def _resolve_start_step_repo(target: str, config: dict) -> dict:
    """Override a mismatched start-step repo when the ref's repo is detectable.

    Flow templates often carry a default ``repo`` for multi-repo Jira trackers.
    When launched on a host-scoped GitHub/GitLab ref whose own repo is uniquely
    known, use that detected repo instead of failing the tracker guard (#312).
    """
    raw_repo = str(config.get("repo", "") or "").strip()
    if not raw_repo:
        return config
    from pathlib import Path
    from . import refs as _refs
    from . import repos as _repos
    from . import trackers as _trackers
    from .cli_core import eprint
    from .errors import HarnessError as _HE
    try:
        parsed = _refs.parse_ref(target)
    except _HE:
        return config
    tid = _trackers.tracker_id(parsed)
    if not tid.startswith(("github:", "gitlab:")):
        return config
    try:
        repo_dir = _repos.resolve_repo(raw_repo, Path.cwd())
    except _HE:
        return config
    try:
        _trackers._guard_host_scoped_tracker(tid, str(repo_dir))
        return config
    except _HE:
        pass
    detected = _trackers.default_repo_for_ref(target)
    if not detected:
        return config
    try:
        _trackers._guard_host_scoped_tracker(tid, detected)
    except _HE:
        return config
    updated = {**config, "repo": detected}
    raw_related = config.get("related_repo")
    if raw_related:
        items = (
            [str(x).strip() for x in raw_related if str(x).strip()]
            if isinstance(raw_related, (list, tuple))
            else [p.strip() for p in str(raw_related).split(",") if p.strip()]
        )
        det_resolved = str(Path(detected).expanduser().resolve())
        det_name = Path(detected).name.lower()
        kept: list[str] = []
        for item in items:
            if item.lower() == det_name or item == detected:
                continue
            try:
                item_path = str(_repos.resolve_repo(item, Path.cwd()).expanduser().resolve())
            except _HE:
                item_path = str(Path(item).expanduser().resolve()) if "/" in item else ""
            if item_path and item_path == det_resolved:
                continue
            kept.append(item)
        if kept:
            updated["related_repo"] = kept
        else:
            updated.pop("related_repo", None)
    eprint(f"note: ignoring mismatched start-step repo {raw_repo!r} for {tid}; "
           f"using detected repo {detected}")
    return updated


def run_start_step(ref: str, key: str, config: dict,
                   json_output: bool, spawn, manual) -> dict:
    """Start step: adopt the worktree when it exists, else start the ref."""
    from . import cli_start as _mod
    target = _start_target(ref, key)
    config = _resolve_start_step_repo(target, config)
    extra = flag_argv(config, *START_FLAGS)
    if bool(config.get("terminal", False)):
        from . import store as _store
        harness = str(config.get("harness", "") or _store.default_harness())
        return spawn("start", [target, *extra], branch="", harness=harness)
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("start", [target, *extra])
    # Pass the original issue ref: start resolves links itself and adopts
    # the existing worktree (pre-resolving to a key breaks parse_ref).
    out = _call(_mod.start.__wrapped__, target, yes=True, launch=True,
                no_tty=True, json_output=json_output,
                **pick(config, "repo", "related_repo", "depth",
                       "base", "harness", "model", "effort",
                       "no_tty", "session_file",
                       "env_file", "extra_prompt", "no_status",
                       "no_review", "plan"))
    if isinstance(out, dict) and out.get("preview"):
        return out
    # start returns None (prints its own result): recover the recorded
    # link key so downstream steps get a key, not the raw issue URL
    # (flow #71: {"key": <url>} re-resolved to [jira:IPG-1069@..,
    # github:o/r#69] and the review step died "ambiguous ref" under
    # --yes). Canonical key first, else whatever resolve_worktree finds;
    # only live rows (not soft-deleted, with a worktree) count.
    from . import cli_flow_util as _futil
    from . import refs as _refs
    from . import store as _store
    from . import worktrees as _wt
    from .errors import HarnessError as _HarnessError
    new_key = key or ""
    want_repo_raw = str(config.get("repo", "") or "").strip()
    want_repo = _futil.resolve_repo_str(want_repo_raw) if want_repo_raw else ""

    def _matches_repo(entry: dict) -> bool:
        return _futil.entry_matches_repo(entry, want_repo_raw, want_repo)

    try:
        links = _store.load_links()
        parsed = _refs.parse_ref(target)
        canon = _refs.issue_key(parsed)
        hit = links.get(canon, {}) or {}
        if hit.get("worktree") and not hit.get("deleted_at") and _matches_repo(hit):
            new_key = canon
        else:
            kin = [k for k in _refs.matching_issue_keys(canon, links)
                   if (links.get(k) or {}).get("worktree")
                   and not (links.get(k) or {}).get("deleted_at")
                   and _matches_repo(links.get(k) or {})]
            if len(kin) == 1:
                new_key = kin[0]
            else:
                resolved = _wt.resolve_worktree(target, links)
                if (isinstance(resolved, str)
                        and (links.get(resolved) or {}).get("worktree")
                        and not (links.get(resolved) or {}).get("deleted_at")
                        and _matches_repo(links.get(resolved) or {})):
                    new_key = resolved
                elif isinstance(resolved, list) and want_repo:
                    repo_hits = [k for k in resolved
                                 if (links.get(k) or {}).get("worktree")
                                 and not (links.get(k) or {}).get("deleted_at")
                                 and _matches_repo(links.get(k) or {})]
                    if len(repo_hits) == 1:
                        new_key = repo_hits[0]
        if want_repo and new_key:
            rec = links.get(new_key)
            if rec is not None and not _matches_repo(rec):
                new_key = ""
    except _HarnessError:
        pass
    return {"key": new_key or ref, "ref": ref, "status": "started"}



def _flow_repo(key: str, config: dict) -> str:
    """Repo the flow already resolved for *key* ("" when unknown).

    The start step records it on the link row; the review step inherits
    it so a template that sets ``--repo`` once does not re-resolve from
    a fuzzy worktree lookup per step (issue #91: the review step pinned
    an unrelated repo whose number collided as a substring, tripping the
    host-scoped tracker guard). Sync resolves from its own link row via
    ``_sync_one`` and inherits nothing. An explicit per-step ``repo``
    always wins.
    """
    if str(config.get("repo", "") or ""):
        return ""
    try:
        from . import store as _store
        got = (_store.load_links(include_deleted=True).get(key, {})
               or {}).get("repo", "")
    except Exception:
        return ""
    return str(got or "")


def run_review_step(key: str, config: dict, fix_comments: bool,
                    json_output: bool, spawn, manual) -> dict:
    """Review (or Fix-comments) step with merged flags."""
    from . import cli_review as _mod
    from . import store as _store
    if not config.get("repo"):
        fb = _flow_repo(key, config)
        if fb:
            config = {**config, "repo": fb}
    fix = bool(fix_comments or config.get("fix_comments", False))
    if not fix and config.get("then_fix_comments") is None:
        config = {**config, "then_fix_comments": True}
    elif fix and "then_fix_comments" in config:
        config = {k: v for k, v in config.items() if k != "then_fix_comments"}
    fix_argv = ["--fix-comments"] if fix else []
    extra = flag_argv(config, *REVIEW_FLAGS)
    if bool(config.get("terminal", False)):
        harness = str(config.get("harness", "") or _store.default_harness())
        links = _store.load_links(include_deleted=True)
        branch = str((links.get(key, {}) or {}).get("branch", "") or "")
        return spawn("review", [key, *fix_argv, *extra],
                     branch=branch, harness=harness)
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("review", [key, *fix_argv, *extra])
    _call(_mod.review.__wrapped__, key, yes=True, launch=True, no_tty=True,
          json_output=json_output, fix_comments=fix,
          **pick(config, "repo", "depth", "harness", "model", "effort",
                 "no_tty",
                 "then_fix_comments", "use_review_session", "session_file",
                 "env_file", "extra_prompt", "no_status"))
    return {"key": key, "status": "reviewed", "fix_comments": fix_comments}


def run_sync_step(key: str, config: dict, json_output: bool,
                  spawn, manual) -> dict:
    """Sync step with merged flags."""
    from . import cli_sync as _mod
    from . import store as _store
    extra = flag_argv(config, *SYNC_FLAGS)
    if bool(config.get("terminal", False)):
        links = _store.load_links()
        wt = str((links.get(key, {}) or {}).get("worktree", "") or "")
        harness = str(config.get("harness", "") or _store.default_harness())
        dlinks = _store.load_links(include_deleted=True)
        branch = str((dlinks.get(key, {}) or {}).get("branch", "") or "")
        return spawn("sync", [key, *extra], wt, branch=branch, harness=harness)
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("sync", [key, *extra])
    _call(_mod.sync_cmd.__wrapped__, key, yes=True, json_output=json_output,
          **pick(config, "merge", "rebase", "harness", "model", "effort",
                 "session_file", "env_file",
                 "extra_prompt"))
    return {"key": key, "status": "synced"}


def run_action_step(key: str, action_label: str, config: dict,
                    json_output: bool, spawn, manual) -> dict:
    """Custom-action step (live label re-check for races)."""
    from . import cli_action as _mod
    from . import release_gates as _gates
    from . import store as _store
    from .errors import HarnessError as _HE
    if _store.get_action(action_label) is None:
        raise _HE(f"unknown action_label {action_label!r}", exit_code=2)
    extra = flag_argv(config, *ACTION_FLAGS)
    if bool(config.get("terminal", False)):
        links = _store.load_links()
        wt = str((links.get(key, {}) or {}).get("worktree", "") or "")
        harness = str(config.get("harness", "") or _store.default_harness())
        dlinks = _store.load_links(include_deleted=True)
        branch = str((dlinks.get(key, {}) or {}).get("branch", "") or "")
        return spawn("action", ["run", action_label, key, *extra], wt,
                     branch=branch, harness=harness)
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("action", ["run", action_label, key, *extra])
    try:
        out = _call(_mod.action_run.__wrapped__, action_label, key,
                    launch=True, yes=True, json_output=json_output,
                    **pick(config, "harness", "model", "effort",
                           "extra_prompt", "env_file",
                           "session_file"))
    except _gates.SkippedGate as e:
        return {"key": key, "label": action_label, "status": "skipped",
                "detail": e.reason}
    if isinstance(out, dict) and out.get("skipped"):
        return {"key": key, "label": action_label, "status": "skipped",
                "detail": str(out["skipped"])}
    return {"key": key, "label": action_label, "status": "acted"}


def run_prodtest_plan_step(key: str, config: dict, json_output: bool,
                           spawn, manual) -> dict:
    """Prodtest-plan step: generate/update the plan for the flow worktree."""
    from . import cli_prodtest as _mod
    from . import store as _store
    extra = flag_argv(config, *PRODTEST_PLAN_FLAGS)
    if bool(config.get("terminal", False)):
        links = _store.load_links()
        wt = str((links.get(key, {}) or {}).get("worktree", "") or "")
        harness = str(config.get("harness", "") or _store.default_harness())
        dlinks = _store.load_links(include_deleted=True)
        branch = str((dlinks.get(key, {}) or {}).get("branch", "") or "")
        return spawn("prodtest", ["plan", key, *extra], wt,
                     branch=branch, harness=harness)
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("prodtest", ["plan", key, *extra])
    _call(_mod.prodtest_plan.__wrapped__, key, yes=True, launch=True,
          no_tty=True, json_output=json_output,
          **pick(config, "update", "harness", "model", "effort",
                 "env_file",
                 "session_file", "extra_prompt"))
    return {"key": key, "status": "prodtest-planned"}


def run_fix_ci_step(key: str, config: dict, json_output: bool,
                    spawn, manual) -> dict:
    """Fix-CI step: wait for CI, run the Fix CI prompt only when it failed."""
    from . import cli_fix_ci as _mod
    from . import store as _store
    extra = flag_argv(config, *FIX_CI_FLAGS)
    if bool(config.get("terminal", False)):
        links = _store.load_links()
        wt = str((links.get(key, {}) or {}).get("worktree", "") or "")
        harness = str(config.get("harness", "") or _store.default_harness())
        dlinks = _store.load_links(include_deleted=True)
        branch = str((dlinks.get(key, {}) or {}).get("branch", "") or "")
        return spawn("fix-ci", [key, *extra], wt, branch=branch, harness=harness)
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("fix-ci", [key, *extra])
    out = _call(_mod.fix_ci.__wrapped__, key, yes=True, launch=True,
                json_output=json_output,
                **pick(config, "ci_timeout", "harness", "model", "effort",
                       "env_file", "session_file", "extra_prompt"))
    if isinstance(out, dict) and out.get("status") == "skipped":
        return {"key": key, "status": "skipped", "detail": str(out.get("detail") or "ci-green")}
    return {"key": key, "status": "fixed_ci"}


def run_cleanup_step(key: str, config: dict, json_output: bool,
                     spawn, manual) -> dict:
    """Cleanup step (fixed squash + soft-delete; overrides rejected)."""
    from . import cli_cleanup as _mod
    from . import store as _store
    from . import store_flows as _sfx
    from .errors import HarnessError as _HE
    cfg = dict(config or {})
    merge_only = bool(cfg.pop("merge_only", False))
    run_tests_explicit = cfg.get("run_tests") is True
    auto_fix_explicit = cfg.get("auto_fix_tests") is True
    auto_sync = True if cfg.get("auto_sync") is None else bool(cfg.get("auto_sync"))
    auto_fix_tests = True if cfg.get("auto_fix_tests") is None else bool(cfg.get("auto_fix_tests"))
    run_tests = True if cfg.get("run_tests") is None else bool(cfg.get("run_tests"))
    if cfg.get("run_tests") is False and auto_fix_explicit:
        raise _HE("--no-run-tests cannot be combined with --auto-fix-tests.", exit_code=2)
    if not run_tests and not auto_fix_explicit:
        auto_fix_tests = False
    elif auto_fix_tests:
        run_tests = True
    test_timeout = str(cfg.get("test_timeout") or "10m")
    from . import cleanup_recovery as _cr
    from .release_util import parse_duration as _parse_dur

    def _build_recovery(rt: bool, af: bool, asy: bool):
        if not (asy or af):
            return None
        return _cr.RecoveryConfig(
            auto_sync=asy,
            auto_fix_tests=af,
            run_tests=rt,
            max_sync_retries=max(1, int(cfg.get("max_sync_retries") or 2)),
            max_fix_retries=max(1, int(cfg.get("max_fix_retries") or 2)),
            ci_timeout_s=_parse_dur(str(cfg.get("ci_timeout") or "15m")),
            test_timeout=test_timeout,
            harness=cfg.get("harness") or None,
            model=cfg.get("model") or None,
            effort=cfg.get("effort") or None,
            run_mode="headless",
            env_file=cfg.get("env_file") or None,
            extra_prompt=cfg.get("extra_prompt") or None,
            json_output=json_output,
        )

    def _resolve_tests_for_entry(ent: dict) -> tuple[bool, bool]:
        rt, af = run_tests, auto_fix_tests
        if rt and not (run_tests_explicit or auto_fix_explicit):
            from . import cleanup_tests as _ct
            if not _ct.can_run_default_tests(key, dict(ent)):
                return False, False
        return rt, af

    cleanup_extra = flag_argv(config, *CLEANUP_FLAGS)
    if has_banned(cfg, _sfx._BANNED_CLEANUP_FLAGS):
        raise _HE("cleanup is fixed to squash + soft-delete — "
                  "hard-delete/no-squash overrides rejected", exit_code=2)
    if merge_only:
        # Merge-PR-only mode: squash-merge the open PR, keep worktree /
        # branch / link. Mirrors `cleanup --merge-only`.
        if bool(config.get("terminal", False)):
            wt = str((_store.load_links().get(key, {}) or {}).get("worktree", "") or "")
            return spawn("cleanup", [key, *cleanup_extra], wt)
        if not (bool(config.get("launch", True))
                and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
            return manual("cleanup", [key, *cleanup_extra])
        entry = _store.load_links().get(key) or {}
        if not key or not entry:
            raise _HE(f"no linked state for {key}", exit_code=2)
        eff_rt, eff_af = _resolve_tests_for_entry(entry)
        recovery_cfg = _build_recovery(eff_rt, eff_af, auto_sync)
        if eff_rt:
            if recovery_cfg and recovery_cfg.auto_fix_tests:
                _cr.run_tests_with_autofix(key=key, entry=dict(entry), cfg=recovery_cfg)
            else:
                _mod._run_cleanup_tests(key, dict(entry), test_timeout)
        if recovery_cfg is not None:
            _mod._merge_only_one(key, dict(entry), bool(config.get("force", False)),
                                 json_output, squash=True, recovery=recovery_cfg)
        else:
            _mod._merge_only_one(key, dict(entry), bool(config.get("force", False)),
                                 json_output, squash=True)
        return {"key": key, "status": "merged", "merge_only": True}
    if bool(config.get("terminal", False)):
        wt = str((_store.load_links().get(key, {}) or {}).get("worktree", "") or "")
        return spawn("cleanup", [key, *flag_argv(config, *CLEANUP_FLAGS[1:])], wt)
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("cleanup", [key, *flag_argv(config, *CLEANUP_FLAGS[1:])])
    entry = _store.load_links().get(key) or {}
    if not key or not entry:
        raise _HE(f"no linked state for {key}", exit_code=2)
    eff_rt, eff_af = _resolve_tests_for_entry(entry)
    recovery_cfg = _build_recovery(eff_rt, eff_af, auto_sync)
    if eff_rt:
        if recovery_cfg and recovery_cfg.auto_fix_tests:
            _cr.run_tests_with_autofix(key=key, entry=dict(entry), cfg=recovery_cfg)
        else:
            _mod._run_cleanup_tests(key, dict(entry), test_timeout)
    if recovery_cfg is not None:
        res = _mod._cleanup_one(key, dict(entry), bool(config.get("force", False)),
                                True, False, json_output,
                                squash=True, merge=None, hard_delete=False,
                                recovery=recovery_cfg)
    else:
        res = _mod._cleanup_one(key, dict(entry), bool(config.get("force", False)),
                                True, False, json_output,
                                squash=True, merge=None, hard_delete=False)
    out = {"key": key, "status": "cleaned"}
    if isinstance(res, dict):
        if "removed" in res:
            out["removed"] = res["removed"]
        if "remote_deleted" in res:
            out["remote_deleted"] = res["remote_deleted"]
        if "deleted_at" in res:
            out["deleted_at"] = res["deleted_at"]
    return out


def run_release_step(repo_snapshot: dict, config: dict, json_output: bool,
                     spawn, manual) -> dict:
    """Release step from the flow's repo snapshot (never links)."""
    from . import release_lock as _lock
    from . import release_util as _util
    from .errors import HarnessError as _HE
    raw_repo = str((repo_snapshot or {}).get("repo", "") or "").strip()
    if not raw_repo:
        raise _HE("flow has no repo snapshot — cannot release", exit_code=2)
    repo, _ = resolve_registered_repo(raw_repo)
    extra = flag_argv(config, *RELEASE_FLAGS)
    if bool(config.get("terminal", False)):
        return spawn("release", [repo, *extra])
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("release", [repo, *extra])
    lock = _lock.lock_path(str(_util.worktree_base()), repo)
    if _lock.locked(lock):
        return {"skipped": "release-locked", "repo": repo}
    from . import cli_release as _mod
    out = _mod.run_release(repo, yes=True, dry_run=False,
                           json_output=json_output,
                           **pick(config, "checks", "diff",
                                  "pre_release_timeout", "ci_timeout",
                                  "env_file", "no_status"))
    return {"repo": repo,
            "status": str((out or {}).get("status") or "released"),
            **(out or {})}


def run_prodtest_run_step(repo_snapshot: dict, config: dict, json_output: bool,
                          spawn, manual) -> dict:
    """Repo-scoped post-release prodtest_run step (runs once after release)."""
    from .errors import HarnessError as _HE
    raw_repo = str((repo_snapshot or {}).get("repo", "") or "").strip()
    if not raw_repo:
        raise _HE("flow has no repo snapshot — cannot run prodtests", exit_code=2)
    repo, _ = resolve_registered_repo(raw_repo)
    last_rel = (repo_snapshot or {}).get("last_release") or {}
    if not isinstance(last_rel, dict):
        last_rel = {}
    release_sha = str(last_rel.get("pinned_sha") or "")
    old_tip = str(last_rel.get("old_tip") or "")
    mr_url = str(last_rel.get("mr_url") or "")
    argv = ["run", "--repo", repo]
    if release_sha:
        argv += ["--release-sha", release_sha]
    if old_tip:
        argv += ["--old-tip", old_tip]
    if mr_url:
        argv += ["--mr-url", mr_url]
    extra = flag_argv(config, *PRODTEST_RUN_FLAGS)
    if bool(config.get("terminal", False)):
        from . import store as _store
        harness = str(config.get("harness", "") or _store.default_harness())
        return spawn("prodtest", [*argv, *extra], harness=harness)
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("prodtest", [*argv, *extra])
    from . import prodtest_release as _pt_rel
    out = _pt_rel.run_release_prodtests(
        repo,
        release_sha=release_sha,
        old_tip=old_tip,
        mr_url=mr_url,
        launch=True,
        no_tty=True,
        json_output=json_output,
        **pick(config, "fix_mode", "deploy_timeout", "skip_version_gate",
               "harness", "model", "effort",
               "env_file", "session_file", "extra_prompt"),
    )
    status = str((out or {}).get("status") or "").lower()
    if status == "skipped":
        return {"repo": repo, "status": "skipped", "detail": str(out.get("reason") or "no-plans"), **out}
    if status in ("failed", "blocked"):
        raise _HE(
            f"release prodtest {status.upper()} for {repo}@{str(out.get('release_sha', ''))[:12]}",
            exit_code=1,
        )
    return {"repo": repo, "status": status or "passed", **(out or {})}


def run_rollback_step(repo_snapshot: dict, config: dict, json_output: bool,
                      spawn, manual) -> dict:
    """Repo-scoped rollback step (standalone or post-release/prodtest on_failure)."""
    from . import release_lock as _lock
    from . import release_util as _util
    from .errors import HarnessError as _HE
    raw_repo = str((repo_snapshot or {}).get("repo", "") or "").strip()
    if not raw_repo:
        raise _HE("flow has no repo snapshot — cannot rollback", exit_code=2)
    repo, _ = resolve_registered_repo(raw_repo)
    last_rel = (repo_snapshot or {}).get("last_release") or {}
    if not isinstance(last_rel, dict):
        last_rel = {}
    target = str((config or {}).get("ref") or "").strip() or str(last_rel.get("old_tip") or "").strip()
    if not target:
        raise _HE(
            "rollback step has no target ref and no last_release.old_tip",
            exit_code=2,
        )
    lock = _lock.lock_path(str(_util.worktree_base()), repo)
    if _lock.locked(lock):
        return {"skipped": "release-locked", "repo": repo}
    from . import cli_rollback as _rb
    out = _rb.run_rollback_apply(
        repo,
        target,
        var=(str(config.get("var")).strip() if config.get("var") else None),
        workflow=(str(config.get("workflow")).strip() if config.get("workflow") else None),
        raw=bool(config.get("raw", False)),
        wait=bool(config.get("wait", True)),
        timeout=str(config.get("timeout") or "15m"),
        yes=True,
        dry_run=False,
        json_output=json_output,
        allow_prompt=False,
        skip_run_insert=True,
    )
    return {
        **(out or {}),
        "repo": repo,
        "status": str((out or {}).get("pipeline_status") or (out or {}).get("status") or "rolled_back"),
    }


def run_install_step(repo_snapshot: dict, config: dict, json_output: bool,
                     spawn, manual) -> dict:
    """Repo-scoped local install step (after cleanup or standalone)."""
    from .errors import HarnessError as _HE
    raw_repo = str((repo_snapshot or {}).get("repo", "") or "").strip()
    if not raw_repo:
        raise _HE("flow has no repo snapshot — cannot install", exit_code=2)
    repo, info = resolve_registered_repo(raw_repo)
    install_cmd = str(((info.get("commands") or {}).get("install") or "")).strip()
    if not install_cmd and bool((config or {}).get("skip_if_unconfigured", False)):
        return {"repo": repo, "status": "skipped", "detail": "install-unconfigured"}
    extra = flag_argv(config, *INSTALL_FLAGS)
    if bool(config.get("terminal", False)):
        return spawn("install", [repo, *extra])
    if not (bool(config.get("launch", True))
            and not any(config.get(k) for k in ("preview", "dry_run", "terminal"))):
        return manual("install", [repo, *extra])
    from . import cli_install as _mod
    install_kwargs = pick(config, "no_pull", "timeout", "env_file")
    if bool((config or {}).get("skip_release", False)):
        install_kwargs["no_release"] = True
    if "timeout" in install_kwargs and not str(install_kwargs["timeout"] or "").strip():
        install_kwargs.pop("timeout", None)
    if "env_file" in install_kwargs and not str(install_kwargs["env_file"] or "").strip():
        install_kwargs.pop("env_file", None)
    out = _mod.run_install(
        repo,
        yes=True,
        dry_run=False,
        json_output=json_output,
        allow_prompt=False,
        skip_run_insert=True,
        acquire_lock=False,
        schedule_deferred_restart=False,
        **install_kwargs,
    )
    return {
        "repo": repo,
        "status": str((out or {}).get("status") or "installed"),
        **(out or {}),
    }


def run_repo_command(repo_name: str, phase: str, command: str, cwd: str) -> None:
    """Pre/post-execution repo command (600s cap; shared with cli_flow)."""
    from . import release_gates as _gates
    _gates.run_repo_command(repo_name, phase, command, cwd, 600, None)


def _tagged_flow(row: dict) -> int | None:
    """Flow a run row belongs to: column first, then the metadata history."""
    fid = row.get("flow_id")
    if fid is not None:
        return int(fid)
    meta = row.get("metadata")
    mfid = meta.get("flow_id") if isinstance(meta, dict) else None
    try:
        return int(mfid) if mfid is not None else None
    except (TypeError, ValueError):
        return None


def tag_flow_run(key: str, flow_id: int) -> None:
    """Best-effort: stamp flow_id onto the step's execution run.

    The run row carries the flow column plus the metadata history field,
    so the Runs page can group a flow's steps and history rows keep the
    mapping after the flow is gone. Headless validation-attempt rows are
    newer and attributed to the worktree too, but only the execution row
    owns the transcript: prefer the newest row with a ``file_path`` so
    later runs of that transcript inherit the flow (``insert_run``'s
    file_path lookup). Rows already tagged with a different flow are
    never this step's (steps that launch no harness leave only
    transcriptless rows): skipping them keeps a cleanup/release/sync tag
    from overwriting an earlier flow's attribution. A terminal/manual
    pause row carries its flow only in ``metadata.flow_id`` (the column
    stays NULL), so the metadata counts as ownership too.
    """
    try:
        from . import store_sqlite as _sq
        db = _sq.db_path()
        rows = _sq.runs_for_worktree(db, key, include_deleted_worktrees=True)
        owned = [r for r in rows if _tagged_flow(r) in (None, flow_id)]
        row = next((r for r in owned if str(r.get("file_path") or "")),
                   owned[0] if owned else None)
        if row is not None:
            _sq.set_run_flow_id(db, int(row["id"]), flow_id)
    except Exception as e:
        import sys as _sys
        print(f"flow run tagging skipped: {e}", file=_sys.stderr)
