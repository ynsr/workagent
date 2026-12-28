"""Release-scoped multi-feature prodtest runner and overall report generator (issue #316)."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from . import prodtest_deploy_gate as _gate
from . import prodtest_detect as _detect
from . import prodtest_lock as _lock
from . import prodtest_redact as _redact
from . import refs as _refs
from . import store
from .cli_core import eprint
from .cli_harness import is_exec_mode
from .errors import HarnessError


def _safe_slug(text: str) -> str:
    s = "".join(c if (c.isalnum() or c in ("-", "_")) else "-" for c in (text or "").strip())
    return s.strip("-") or "unknown"


def _git_stdout(repo_path: str, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", repo_path, *args],
        capture_output=True, text=True, timeout=30,
    )
    if res.returncode != 0:
        return ""
    return (res.stdout or "").strip()


def _load_manifest_at_sha(repo_path: str, release_sha: str, checkout: Path | None) -> dict[str, Any]:
    """Read `.workagent/prodtest.yaml` at *release_sha* (empty dict when absent/invalid)."""
    import yaml
    raw = ""
    if checkout is not None:
        p = checkout / ".workagent" / "prodtest.yaml"
        if p.is_file():
            try:
                raw = p.read_text(encoding="utf-8")
            except OSError:
                raw = ""
    if not raw:
        raw = _git_stdout(repo_path, "show", f"{release_sha}:.workagent/prodtest.yaml")
    if not raw:
        return {}
    try:
        parsed = yaml.safe_load(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception as exc:
        eprint(f"warning: failed to parse .workagent/prodtest.yaml at {release_sha[:12]}: {exc}")
        return {}


def collect_release_plans(
    repo_name: str,
    repo_path: str,
    release_sha: str,
    old_tip: str = "",
) -> tuple[list[_detect.DetectedPlan], list[str]]:
    """Collect prodtest plans strictly belonging to this release.

    Sources:
    1. Issues discovered in ``old_tip..release_sha`` via ``discover_released_refs``.
    2. Plan files added/modified in ``old_tip..release_sha`` under ``.workagent/prodtest/plans/``.
    3. ``prodtest_items`` rows for ``(repo_name, release_sha)`` with ``status='pending_prodtest'``.

    Returns ``(sorted_unique_plans, uncovered_commit_subjects)``.
    """
    from . import issue_status as _st

    all_at_sha = _detect.detect_in_git_ref(
        repo_path, release_sha, repo_key=repo_name, release_sha=release_sha
    )
    by_issue: dict[str, _detect.DetectedPlan] = {p.issue_key: p for p in all_at_sha}
    by_path: dict[str, _detect.DetectedPlan] = {
        p.plan_path.replace("\\", "/").lstrip("/"): p for p in all_at_sha
    }

    selected: dict[str, _detect.DetectedPlan] = {}
    subjects: list[str] = []

    if old_tip and old_tip != release_sha:
        # 1. Issues referenced in commit range old_tip..release_sha
        try:
            for ref in _st.discover_released_refs(repo_path, old_tip, release_sha) or []:
                plan = by_issue.get(ref)
                if plan is not None:
                    selected[plan.issue_key] = plan
        except Exception as exc:
            eprint(f"warning: release ref discovery failed: {exc}")

        # 2. Plan files added/modified in old_tip..release_sha
        diff_out = _git_stdout(
            repo_path, "diff", "--name-only", "--diff-filter=AM",
            f"{old_tip}..{release_sha}", "--", ".workagent/prodtest/plans",
        )
        for line in diff_out.splitlines():
            norm = line.strip().replace("\\", "/").lstrip("/")
            plan = by_path.get(norm)
            if plan is not None:
                selected[plan.issue_key] = plan

        # Collect commit subjects for uncovered-commit reporting
        subj_out = _git_stdout(
            repo_path, "log", "--format=%s", "--reverse", f"{old_tip}..{release_sha}"
        )
        subjects = [s.strip() for s in subj_out.splitlines() if s.strip()]

    # 3. pending_prodtest rows already recorded for (repo_name, release_sha)
    try:
        for row in store.list_prodtests() or []:
            if not isinstance(row, dict):
                continue
            if str(row.get("repo_key") or "") != repo_name:
                continue
            if str(row.get("release_sha") or "") != release_sha:
                continue
            if str(row.get("status") or "") != "pending_prodtest":
                continue
            ik = str(row.get("issue_key") or "").strip()
            plan = by_issue.get(ik)
            if plan is not None:
                selected[plan.issue_key] = plan
    except Exception:
        pass

    # Fallback when no old_tip was provided and no pending_prodtest rows exist:
    # check plan files added/modified in release_sha itself (single tip commit).
    if not old_tip and not selected:
        tip_diff = _git_stdout(
            repo_path, "diff-tree", "--no-commit-id", "--name-only", "-r",
            "--diff-filter=AM", release_sha, "--", ".workagent/prodtest/plans",
        )
        for line in tip_diff.splitlines():
            norm = line.strip().replace("\\", "/").lstrip("/")
            plan = by_path.get(norm)
            if plan is not None:
                selected[plan.issue_key] = plan

    selected_keys = sorted(selected)
    plans = [selected[k] for k in selected_keys]

    import re as _re
    uncovered = [
        subj for subj in subjects
        if not any(
            k and _re.search(rf"(?<![A-Za-z0-9-]){_re.escape(k)}(?![0-9])", subj)
            for k in selected_keys
        )
    ]
    return plans, uncovered


def rollup_overall_status(feature_results: list[dict[str, Any]], *, gate_blocked: bool = False) -> str:
    """Roll up overall verdict: failed > blocked > passed > skipped."""
    if gate_blocked:
        return "blocked"
    if not feature_results:
        return "skipped"
    statuses = {str(r.get("status") or "").lower() for r in feature_results}
    if "failed" in statuses:
        return "failed"
    if "blocked" in statuses:
        return "blocked"
    return "passed"


_STATUS_ICON = {
    "passed": "✅ PASS",
    "failed": "❌ FAIL",
    "blocked": "⛔ BLOCKED",
    "skipped": "⏭️ SKIPPED",
    "running": "⏳ RUNNING",
}


def render_overall_report(summary: dict[str, Any]) -> str:
    """Render deterministic, redacted Markdown overall release prodtest report."""
    status = str(summary.get("status") or "blocked").lower()
    badge = _STATUS_ICON.get(status, status.upper())
    repo = summary.get("repo_key") or summary.get("repo") or ""
    branch = summary.get("release_branch") or ""
    sha = str(summary.get("release_sha") or "")
    lines = [
        f"<!-- workagent:prodtest-release-summary v1 repo={repo} sha={sha[:12]} -->",
        f"## Release Production Test {badge} — `{repo}` (`{branch}` @ `{sha[:12]}`)",
        f"- **Started:** {summary.get('started_at', '')} · **Finished:** {summary.get('finished_at', '')}",
    ]
    if summary.get("mr_url"):
        lines.append(f"- **Release MR/PR:** {summary['mr_url']}")

    # Deployment verification section
    p_status = summary.get("pipeline_status") or "n/a"
    p_url = summary.get("pipeline_url") or ""
    vg = summary.get("version_gate") or {}
    lines.append("")
    lines.append("### Deployment Verification")
    p_line = f"- **Release pipeline:** `{p_status}`"
    if p_url:
        p_line += f" ({p_url})"
    lines.append(p_line)
    vg_status = vg.get("status") or "n/a"
    vg_obs = str(vg.get("observed") or "")[:80]
    vg_wait = vg.get("waited_s", 0)
    vg_line = f"- **Version gate:** `{vg_status}` (waited {vg_wait}s"
    if vg_obs:
        vg_line += f", observed `{vg_obs}`"
    vg_line += ")"
    if vg.get("error"):
        vg_line += f" — {vg['error']}"
    lines.append(vg_line)
    if summary.get("plan_binding_skipped"):
        lines.append("- **Plan/release binding:** `skipped` (`--skip-plan-binding`)")
    if summary.get("gate_error"):
        lines.append(f"- **Gate error:** {summary['gate_error']}")

    features = summary.get("feature_results") or []
    lines.append("")
    lines.append("### Feature Results")
    if not features:
        reason = summary.get("reason") or "no prodtest plans matched this release"
        lines.append(f"No feature prodtest plans executed ({reason}).")
    else:
        lines.append("| Feature | Risk | Rev | Verdict | Report | Gaps |")
        lines.append("|---|---|---|---|---|---|")
        for f in features:
            st = str(f.get("status") or "blocked").lower()
            st_lbl = _STATUS_ICON.get(st, st.upper())
            rep = f.get("report_file") or "—"
            gaps = f.get("gaps_file") or "—"
            lines.append(
                f"| `{f.get('issue_key', '')}` | {f.get('plan_risk') or '—'} | "
                f"r{f.get('plan_revision', 0)} | {st_lbl} | `{rep}` | `{gaps}` |"
            )

    uncovered = summary.get("uncovered_subjects") or []
    if uncovered:
        lines.append("")
        lines.append("### Uncovered Release Commits")
        for subj in uncovered:
            lines.append(f"- {subj}")

    return _redact.redact("\n".join(lines) + "\n")


def _write_summary_files(out_dir: Path, summary: dict[str, Any]) -> tuple[str, str]:
    import yaml
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_file = out_dir / "summary.yaml"
    report_file = out_dir / "overall-report.md"
    summary_yaml = _redact.redact(yaml.safe_dump(summary, sort_keys=False))
    report_md = render_overall_report(summary)
    summary_file.write_text(summary_yaml, encoding="utf-8")
    report_file.write_text(report_md, encoding="utf-8")
    return str(summary_file), str(report_file)


def _post_mr_summary(mr_url: str, report_md: str) -> None:
    if not mr_url or not report_md:
        return
    try:
        from . import issue_comments as _ic
        from .cli_prodtest_checks import _cap_report
        _ic.post_issue_comment(mr_url, _cap_report(report_md))
    except Exception as exc:
        eprint(f"warning: release MR summary comment failed: {exc}")


def run_release_prodtests(
    repo: str,
    *,
    release_sha: str = "",
    old_tip: str = "",
    mr_url: str = "",
    fix_mode: str = "report-only",
    deploy_timeout: str = "20m",
    skip_version_gate: bool = False,
    skip_plan_binding: bool = False,
    run_dir: Optional[str] = None,
    launch: bool = True,
    terminal: bool = False,
    no_tty: bool = True,
    dry_run: bool = False,
    json_output: bool = False,
    harness: Optional[str] = None,
    acp: bool = False,
    run_mode: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    env_file: Optional[str] = None,
    extra_prompt: Optional[str] = None,
    session_file: Optional[str] = None,
) -> dict[str, Any]:
    """Execute release-scoped deployment gates and all matching prodtest plans."""
    from . import cli_prodtest_checks as _checks
    from . import cli_prodtest_run as _run_mod
    from . import release_worktree as _rwt
    from .release_util import parse_duration, validate_unique_repo_names, worktree_base

    registry = store.load_repos() or {}
    info = validate_unique_repo_names(registry, repo)
    repo_name = str(info.get("name") or repo)
    repo_path = str(info.get("path") or "")
    release_branch = str(info.get("release_branch") or "")
    tool = str(info.get("tool") or "glab")

    if not repo_path or not Path(repo_path).is_dir():
        raise HarnessError(f"{repo_name}: repo path not found ({repo_path!r})", exit_code=2)
    if not release_branch:
        raise HarnessError(
            f"{repo_name}: no release_branch configured (run `repo update {repo_name} --release-branch <branch>`)",
            exit_code=2,
        )

    sha = (release_sha or "").strip()
    if not sha:
        subprocess.run(
            ["git", "-C", repo_path, "fetch", "origin", release_branch],
            capture_output=True, text=True, timeout=60,
        )
        sha = _git_stdout(repo_path, "rev-parse", f"origin/{release_branch}")
        if not sha:
            raise HarnessError(f"{repo_name}: could not resolve origin/{release_branch}", exit_code=1)

    plans, uncovered = collect_release_plans(repo_name, repo_path, sha, old_tip=old_tip)

    started_at = datetime.now(timezone.utc).isoformat()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    parent_dir = (
        Path(run_dir) if run_dir
        else Path(repo_path) / ".workagent" / "prodtest" / "runs" / f"{ts}-release-{sha[:7]}"
    )

    if dry_run:
        return {
            "repo": repo_name,
            "release_branch": release_branch,
            "release_sha": sha,
            "old_tip": old_tip,
            "run_dir": str(parent_dir),
            "plans": [p.issue_key for p in plans],
            "uncovered_subjects": uncovered,
            "fix_mode": fix_mode,
            "deploy_timeout": deploy_timeout,
            "skip_version_gate": skip_version_gate,
            "skip_plan_binding": skip_plan_binding,
            "dry_run": True,
        }

    deploy_timeout_s = parse_duration(deploy_timeout or "20m")
    lock_base = str(store.config_dir())

    with _lock.held_release_lock(lock_base, repo_name):
        release_run_id = store.insert_prodtest_release_run(
            repo_key=repo_name,
            release_branch=release_branch,
            release_sha=sha,
            old_tip=old_tip,
            mr_url=mr_url,
            status="running",
            run_dir=str(parent_dir),
            uncovered_subjects=uncovered,
            started_at=started_at,
        )
        try:
            # Zero plans -> clean skipped exit 0
            if not plans:
                finished_at = datetime.now(timezone.utc).isoformat()
                summary: dict[str, Any] = {
                    "release_run_id": release_run_id,
                    "repo_key": repo_name,
                    "release_branch": release_branch,
                    "release_sha": sha,
                    "old_tip": old_tip,
                    "mr_url": mr_url,
                    "status": "skipped",
                    "reason": "no-plans",
                    "pipeline_status": "skipped",
                    "pipeline_url": "",
                    "version_gate": {"status": "skipped"},
                    "feature_results": [],
                    "uncovered_subjects": uncovered,
                    "run_dir": str(parent_dir),
                    "started_at": started_at,
                    "finished_at": finished_at,
                }
                summary_file, report_file = _write_summary_files(parent_dir, summary)
                summary["summary_file"] = summary_file
                summary["report_file"] = report_file
                store.update_prodtest_release_run(
                    release_run_id,
                    status="skipped",
                    pipeline_status="skipped",
                    version_gate=summary["version_gate"],
                    report_file=report_file,
                    feature_results=[],
                    uncovered_subjects=uncovered,
                    finished_at=finished_at,
                )
                if uncovered:
                    eprint(f"warning: no prodtest plans for {repo_name}@{sha[:12]}; {len(uncovered)} uncovered commit(s)")
                return summary

            # Prepare shared read-only checkout at release_sha
            checkout: Path | None = None
            dest = Path(str(worktree_base())) / f"prodtest-release-{_safe_slug(repo_name)}"
            try:
                checkout = _rwt.prepare(repo_path, dest, sha)
            except HarnessError as exc:
                eprint(f"warning: shared checkout at {sha[:12]} failed: {exc}")

            # Gate 1: Release-branch pipeline
            eprint(f"waiting for {release_branch} pipeline on {repo_name}@{sha[:12]} (timeout {deploy_timeout})…")
            pipe_res = _gate.wait_for_release_pipeline(
                tool, repo_path, release_branch, sha, timeout_s=deploy_timeout_s
            )
            p_status = str(pipe_res.get("status") or "")
            p_url = str(pipe_res.get("url") or "")
            store.update_prodtest_release_run(
                release_run_id, pipeline_status=p_status, pipeline_url=p_url
            )

            if p_status != "success":
                finished_at = datetime.now(timezone.utc).isoformat()
                gate_err = str(pipe_res.get("error") or f"release pipeline {p_status}")
                feature_blocked = [
                    {
                        "issue_key": p.issue_key,
                        "plan_path": p.plan_path,
                        "plan_revision": p.plan_revision,
                        "plan_risk": p.plan_risk,
                        "status": "blocked",
                        "error": gate_err,
                        "report_file": "",
                        "gaps_file": "",
                    }
                    for p in plans
                ]
                for p in plans:
                    _checks._mark_blocked(p.issue_key, gate_err)
                summary = {
                    "release_run_id": release_run_id,
                    "repo_key": repo_name,
                    "release_branch": release_branch,
                    "release_sha": sha,
                    "old_tip": old_tip,
                    "mr_url": mr_url,
                    "status": "blocked",
                    "gate_error": gate_err,
                    "pipeline_status": p_status,
                    "pipeline_url": p_url,
                    "version_gate": {"status": "skipped", "reason": "pipeline-not-green"},
                    "feature_results": feature_blocked,
                    "uncovered_subjects": uncovered,
                    "run_dir": str(parent_dir),
                    "started_at": started_at,
                    "finished_at": finished_at,
                }
                summary_file, report_file = _write_summary_files(parent_dir, summary)
                summary["summary_file"] = summary_file
                summary["report_file"] = report_file
                store.update_prodtest_release_run(
                    release_run_id,
                    status="blocked",
                    version_gate=summary["version_gate"],
                    report_file=report_file,
                    feature_results=feature_blocked,
                    finished_at=finished_at,
                )
                _post_mr_summary(mr_url, Path(report_file).read_text(encoding="utf-8"))
                return summary

            # Gate 2: Deployed version check
            manifest = _load_manifest_at_sha(repo_path, sha, checkout)
            vg_res = _gate.wait_for_deployed_version(
                repo_path, sha, manifest, skip_version_gate=skip_version_gate, env_file=env_file
            )
            store.update_prodtest_release_run(release_run_id, version_gate=vg_res)
            if vg_res.get("status") not in ("matched", "skipped"):
                finished_at = datetime.now(timezone.utc).isoformat()
                gate_err = str(vg_res.get("error") or f"version gate {vg_res.get('status')}")
                feature_blocked = [
                    {
                        "issue_key": p.issue_key,
                        "plan_path": p.plan_path,
                        "plan_revision": p.plan_revision,
                        "plan_risk": p.plan_risk,
                        "status": "blocked",
                        "error": gate_err,
                        "report_file": "",
                        "gaps_file": "",
                    }
                    for p in plans
                ]
                for p in plans:
                    _checks._mark_blocked(p.issue_key, gate_err)
                summary = {
                    "release_run_id": release_run_id,
                    "repo_key": repo_name,
                    "release_branch": release_branch,
                    "release_sha": sha,
                    "old_tip": old_tip,
                    "mr_url": mr_url,
                    "status": "blocked",
                    "gate_error": gate_err,
                    "pipeline_status": p_status,
                    "pipeline_url": p_url,
                    "version_gate": vg_res,
                    "feature_results": feature_blocked,
                    "uncovered_subjects": uncovered,
                    "run_dir": str(parent_dir),
                    "started_at": started_at,
                    "finished_at": finished_at,
                }
                summary_file, report_file = _write_summary_files(parent_dir, summary)
                summary["summary_file"] = summary_file
                summary["report_file"] = report_file
                store.update_prodtest_release_run(
                    release_run_id,
                    status="blocked",
                    report_file=report_file,
                    feature_results=feature_blocked,
                    finished_at=finished_at,
                )
                _post_mr_summary(mr_url, Path(report_file).read_text(encoding="utf-8"))
                return summary

            # Execute each feature plan sequentially (continue-on-failure)
            headless = bool(is_exec_mode(launch, acp, run_mode, harness=harness, terminal=terminal) and no_tty and not terminal)
            feature_results: list[dict[str, Any]] = []
            links = store.load_links(include_deleted=True) or {}
            for plan in plans:
                ik = plan.issue_key
                sub_dir = parent_dir / _safe_slug(ik)
                sub_dir.mkdir(parents=True, exist_ok=True)
                entry = {"issue": ik, "worktree": "", "branch": "", "repo": repo_path, "issue_url": ""}
                link_key: str | None = None
                for lk, lval in links.items():
                    if isinstance(lval, dict) and str(lval.get("issue") or "") == ik:
                        entry = {**entry, **lval, "repo": repo_path}
                        link_key = lk
                        break
                plan_file = (checkout / plan.plan_path) if (checkout is not None and (checkout / plan.plan_path).is_file()) else None
                issue_url = str(entry.get("issue_url") or "")
                if not issue_url:
                    try:
                        issue_url = _refs.issue_url(ik) or ""
                    except Exception:
                        issue_url = ""
                timeout_s = _run_mod._run_timeout_s(plan_file, skip_version_gate=True)
                item = store.get_prodtest(ik)
                error_msg = ""
                try:
                    with _lock.held_issue_lock(lock_base, ik):
                        _checks._run_locked(
                            ik, entry, plan_file, sha, issue_url,
                            fix_mode, True, sub_dir, timeout_s,
                            launch, terminal, no_tty, json_output,
                            harness, env_file, extra_prompt, session_file,
                            item=item, link_key=link_key,
                            acp=acp, run_mode=run_mode, model=model, effort=effort,
                            shared_checkout=checkout,
                            verified_version_gate=vg_res,
                            skip_plan_binding=skip_plan_binding,
                        )
                except (HarnessError, SystemExit, Exception) as exc:
                    error_msg = str(exc)
                    eprint(f"feature prodtest {ik} ended with error: {error_msg}")

                updated_item = store.get_prodtest(ik) or {}
                item_status = str(updated_item.get("status") or "").lower()
                if not headless:
                    f_status = "blocked" if error_msg else "preview"
                elif error_msg:
                    f_status = "failed" if item_status == "failed" else "blocked"
                elif item_status in ("passed", "failed", "blocked"):
                    f_status = item_status
                else:
                    f_status = "blocked"
                rep_path = str(sub_dir / "report.md") if (sub_dir / "report.md").is_file() else ""
                gaps_path = str(sub_dir / "prodtest-gaps.md") if (sub_dir / "prodtest-gaps.md").is_file() else ""
                feat_entry: dict[str, Any] = {
                    "issue_key": ik,
                    "plan_path": plan.plan_path,
                    "plan_revision": plan.plan_revision,
                    "plan_risk": plan.plan_risk,
                    "status": f_status,
                    "report_file": rep_path,
                    "gaps_file": gaps_path,
                    "run_dir": str(sub_dir),
                    "error": error_msg,
                }
                if skip_plan_binding:
                    feat_entry["plan_binding_skipped"] = True
                    if headless and not error_msg:
                        raw_rr = updated_item.get("run_results")
                        if isinstance(raw_rr, str) and raw_rr.strip():
                            try:
                                parsed_rr = json.loads(raw_rr)
                                if (
                                    isinstance(parsed_rr, dict)
                                    and parsed_rr.get("plan_binding_skipped")
                                    and parsed_rr.get("plan_binding_warning")
                                    and str(parsed_rr.get("release_sha") or "") in ("", sha)
                                ):
                                    feat_entry["plan_binding_warning"] = str(parsed_rr["plan_binding_warning"])
                            except Exception:
                                pass
                feature_results.append(feat_entry)

            if not headless:
                overall = "blocked" if any(f["status"] == "blocked" for f in feature_results) else "preview"
            else:
                overall = rollup_overall_status(feature_results)
            finished_at = datetime.now(timezone.utc).isoformat()
            summary = {
                "release_run_id": release_run_id,
                "repo_key": repo_name,
                "release_branch": release_branch,
                "release_sha": sha,
                "old_tip": old_tip,
                "mr_url": mr_url,
                "status": overall,
                "pipeline_status": p_status,
                "pipeline_url": p_url,
                "version_gate": vg_res,
                "feature_results": feature_results,
                "uncovered_subjects": uncovered,
                "run_dir": str(parent_dir),
                "started_at": started_at,
                "finished_at": finished_at,
            }
            if skip_plan_binding:
                summary["plan_binding_skipped"] = True
            summary_file, report_file = _write_summary_files(parent_dir, summary)
            summary["summary_file"] = summary_file
            summary["report_file"] = report_file
            store.update_prodtest_release_run(
                release_run_id,
                status=overall,
                report_file=report_file,
                feature_results=feature_results,
                uncovered_subjects=uncovered,
                finished_at=finished_at,
            )
            if headless:
                _post_mr_summary(mr_url, Path(report_file).read_text(encoding="utf-8"))
            return summary
        except BaseException:
            store.update_prodtest_release_run(
                release_run_id,
                status="blocked",
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
            raise
