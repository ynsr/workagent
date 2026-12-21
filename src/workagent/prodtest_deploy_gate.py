"""Workagent-owned deployment verification gates for `prodtest run` (issue #316).

Two pre-flight gates run once per release before any AI harness is spawned:
1. Release-branch pipeline gate: polls pipelines scoped strictly to
   ``(ref=release_branch, sha=release_sha)`` so FF-only merges never
   falsely match pre-merge default-branch CI.
2. Deployed version gate: reads ``.workagent/prodtest.yaml`` ``version_check``
   (HTTP ``url:`` or shell ``command:`` probe) and polls until ``consecutive``
   reads match the expected release version. Fails closed when missing unless
   ``skip_version_gate=True``.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from . import env as _env
from .cli_core import eprint
from . import refs as _refs  # noqa: F401
from .refs_ci import (
    _GH_RUNNING,
    _GLAB_RUNNING,
    _matches_ci_ignore,
    _repo_ci_ignore,
    _split_remote,
)

DEFAULT_DEPLOY_TIMEOUT_S = 1200  # 20m
DEFAULT_PIPELINE_GRACE_S = 60
_CMD_ATTEMPT_TIMEOUT_S = 30

_GLAB_WAIT_STATES = _GLAB_RUNNING | {"manual", "waiting_for_resource", "scheduled", "preparing"}
_GH_WAIT_STATUSES = _GH_RUNNING | {"QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED"}
_GH_FAIL_CONCLUSIONS = {"failure", "timed_out", "action_required", "startup_failure"}


def _pipeline_grace_s(override: int | None = None) -> int:
    if override is not None:
        return max(0, int(override))
    raw = os.environ.get("WORKAGENT_DEPLOY_PIPELINE_GRACE_S", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return DEFAULT_PIPELINE_GRACE_S


def _origin_remote(repo_path: str) -> str:
    merged = _env.merged_env()
    try:
        res = subprocess.run(
            ["git", "-C", repo_path, "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=30, env=merged,
        )
        return (res.stdout or "").strip()
    except Exception:
        return ""


def _probe_glab_release_pipeline(
    repo_path: str, release_branch: str, release_sha: str
) -> tuple[str, str]:
    """Return (status, url) for pipelines matching (ref=release_branch, sha=release_sha)."""
    remote = _origin_remote(repo_path)
    host, proj = _split_remote(remote)
    if not proj:
        return "not_started", ""
    host = host or "gitlab.com"
    merged = _env.merged_env()
    encoded_proj = quote(proj, safe="")
    encoded_ref = quote(release_branch, safe="")
    encoded_sha = quote(release_sha, safe="")
    res = subprocess.run(
        [
            "glab", "api",
            f"projects/{encoded_proj}/pipelines?ref={encoded_ref}&sha={encoded_sha}",
            "--hostname", host,
        ],
        capture_output=True, text=True, timeout=60, env=merged,
    )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()[:200]
        eprint(f"warning: glab pipelines probe failed (exit {res.returncode}): {detail}")
        return "not_started", ""
    out = res.stdout
    try:
        pipelines = json.loads(out or "[]")
    except json.JSONDecodeError:
        pipelines = []
    if not isinstance(pipelines, list):
        pipelines = []
    matching = [
        p for p in pipelines
        if isinstance(p, dict)
        and str(p.get("ref") or "") == release_branch
        and (not release_sha or str(p.get("sha") or "") == release_sha)
    ]
    if not matching:
        return "not_started", ""

    # Deduplicate to the newest run (highest id) per workflow_id/name so re-runs win.
    latest_by_wf: dict[str, dict[str, Any]] = {}
    for r in sorted(matching, key=lambda item: int(item.get("id") or 0)):
        wf_key = str(r.get("workflow_id") or r.get("name") or "")
        latest_by_wf[wf_key] = r
    matching = list(latest_by_wf.values())
    matching.sort(key=lambda p: int(p.get("id") or 0), reverse=True)
    latest = matching[0]
    pid = latest.get("id")
    p_status = str(latest.get("status") or "").lower()
    p_url = str(latest.get("web_url") or "")

    # Inspect jobs when available so allow_failure and ci_ignore are respected.
    ignore_patterns = _repo_ci_ignore(repo_path)
    jobs: list[dict[str, Any]] = []
    if pid is not None:
        jres = subprocess.run(
            [
                "glab", "api",
                f"projects/{encoded_proj}/pipelines/{pid}/jobs?per_page=100",
                "--hostname", host,
            ],
            capture_output=True, text=True, timeout=60, env=merged,
        )
        if jres.returncode != 0:
            detail = (jres.stderr or jres.stdout or "").strip()[:200]
            eprint(f"warning: glab pipeline jobs probe failed (exit {jres.returncode}): {detail}")
            jout = ""
        else:
            jout = jres.stdout
        try:
            raw_jobs = json.loads(jout or "[]")
            if isinstance(raw_jobs, list):
                jobs = [j for j in raw_jobs if isinstance(j, dict)]
        except json.JSONDecodeError:
            jobs = []

    if jobs:
        # Keep latest job per name (retries produce multiple jobs with same name).
        latest_by_name: dict[str, dict[str, Any]] = {}
        for j in sorted(jobs, key=lambda item: int(item.get("id") or 0)):
            name = str(j.get("name") or "")
            if ignore_patterns and _matches_ci_ignore(name, ignore_patterns):
                continue
            latest_by_name[name] = j
        active_jobs = list(latest_by_name.values())
        if active_jobs:
            req_failed = [
                j for j in active_jobs
                if str(j.get("status") or "").lower() == "failed"
                and not bool(j.get("allow_failure", False))
            ]
            if req_failed:
                return "failure", str(req_failed[0].get("web_url") or p_url)
            req_manual = [
                j for j in active_jobs
                if str(j.get("status") or "").lower() == "manual"
                and not bool(j.get("allow_failure", False))
            ]
            if req_manual:
                return "manual", str(req_manual[0].get("web_url") or p_url)
            req_running = [
                j for j in active_jobs
                if str(j.get("status") or "").lower() in _GLAB_WAIT_STATES
            ]
            if req_running:
                return "running", str(req_running[0].get("web_url") or p_url)
            if all(
                bool(j.get("allow_failure", False))
                or str(j.get("status") or "").lower() in {"success", "passed", "skipped"}
                for j in active_jobs
            ):
                return "success", p_url

    if p_status == "failed":
        return "failure", p_url
    if p_status in ("canceled", "cancelled"):
        return "cancelled", p_url
    if p_status in ("success", "passed"):
        return "success", p_url
    if p_status == "manual":
        return "manual", p_url
    if p_status in _GLAB_WAIT_STATES:
        return "running", p_url
    return "running", p_url


def _probe_gh_release_pipeline(
    repo_path: str, release_branch: str, release_sha: str
) -> tuple[str, str]:
    """Return (status, url) for GitHub Actions runs matching (branch, head_sha)."""
    remote = _origin_remote(repo_path)
    _, proj = _split_remote(remote)
    if not proj:
        return "not_started", ""
    merged = _env.merged_env()
    encoded_branch = quote(release_branch, safe="")
    encoded_sha = quote(release_sha, safe="")
    res = subprocess.run(
        [
            "gh", "api",
            f"repos/{proj}/actions/runs?branch={encoded_branch}&head_sha={encoded_sha}",
        ],
        capture_output=True, text=True, timeout=60, env=merged,
    )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()[:200]
        eprint(f"warning: gh workflow runs probe failed (exit {res.returncode}): {detail}")
        return "not_started", ""
    out = res.stdout
    try:
        payload = json.loads(out or "{}")
    except json.JSONDecodeError:
        payload = {}
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else []
    if not isinstance(runs, list):
        runs = []
    matching = [
        r for r in runs
        if isinstance(r, dict)
        and str(r.get("head_branch") or "") == release_branch
        and (not release_sha or str(r.get("head_sha") or "") == release_sha)
    ]
    ignore_patterns = _repo_ci_ignore(repo_path)
    if ignore_patterns:
        matching = [
            r for r in matching
            if not _matches_ci_ignore(str(r.get("name") or ""), ignore_patterns)
        ]
    if not matching:
        return "not_started", ""

    # Deduplicate to the newest run (highest id) per workflow_id/name so re-runs win.
    latest_by_wf: dict[str, dict[str, Any]] = {}
    for r in sorted(matching, key=lambda item: int(item.get("id") or 0)):
        wf_key = str(r.get("workflow_id") or r.get("name") or "")
        latest_by_wf[wf_key] = r
    matching = list(latest_by_wf.values())

    conclusions = {str(r.get("conclusion") or "").lower() for r in matching}
    statuses = {str(r.get("status") or "").upper() for r in matching}

    def _pick_url(target_conclusions: set[str]) -> str:
        for r in matching:
            if str(r.get("conclusion") or "").lower() in target_conclusions:
                u = str(r.get("html_url") or "")
                if u:
                    return u
        return str(matching[0].get("html_url") or "")

    if conclusions & _GH_FAIL_CONCLUSIONS:
        return "failure", _pick_url(_GH_FAIL_CONCLUSIONS)
    if statuses & _GH_WAIT_STATUSES:
        return "running", str(matching[0].get("html_url") or "")
    if conclusions & {"success"}:
        return "success", _pick_url({"success"})
    if conclusions & {"cancelled", "canceled"}:
        return "cancelled", _pick_url({"cancelled", "canceled"})
    return "running", str(matching[0].get("html_url") or "")


def probe_release_pipeline(
    tool: str, repo_path: str, release_branch: str, release_sha: str
) -> tuple[str, str]:
    """Dispatch release-branch pipeline probe by host CLI tool."""
    if tool == "glab":
        return _probe_glab_release_pipeline(repo_path, release_branch, release_sha)
    if tool == "gh":
        return _probe_gh_release_pipeline(repo_path, release_branch, release_sha)
    return "not_started", ""


def wait_for_release_pipeline(
    tool: str,
    repo_path: str,
    release_branch: str,
    release_sha: str,
    *,
    timeout_s: int = DEFAULT_DEPLOY_TIMEOUT_S,
    grace_s: int | None = None,
    _probe: Callable[[str, str, str, str], tuple[str, str]] | None = None,
    _now: Callable[[], float] = time.monotonic,
    _sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Poll the release-branch pipeline for (release_branch, release_sha)."""
    probe = _probe or probe_release_pipeline
    grace = _pipeline_grace_s(grace_s)
    start = _now()
    deadline = start + max(0, int(timeout_s))
    wait = 5.0
    attempts = 0
    last_status = "not_started"
    last_url = ""

    while True:
        attempts += 1
        status, url = probe(tool, repo_path, release_branch, release_sha)
        last_status = status
        if url:
            last_url = url
        waited = int(max(0.0, _now() - start))

        if status == "success":
            return {"status": "success", "url": last_url, "waited_s": waited, "attempts": attempts}
        if status == "failure":
            return {
                "status": "failure", "url": last_url, "waited_s": waited, "attempts": attempts,
                "error": f"release pipeline failed on {release_branch} for {release_sha[:12]}",
            }
        if status == "cancelled":
            return {
                "status": "cancelled", "url": last_url, "waited_s": waited, "attempts": attempts,
                "error": f"release pipeline cancelled on {release_branch} for {release_sha[:12]}",
            }
        if status == "not_started" and waited >= grace:
            return {
                "status": "not_started", "url": last_url, "waited_s": waited, "attempts": attempts,
                "error": (
                    f"no pipeline started on {release_branch} for {release_sha[:12]} "
                    f"within {grace}s grace window"
                ),
            }
        if _now() + wait > deadline:
            rem = max(0.0, deadline - _now())
            if rem > 0:
                _sleep(rem)
            attempts += 1
            status, url = probe(tool, repo_path, release_branch, release_sha)
            last_status = status
            if url:
                last_url = url
            waited = int(max(0.0, _now() - start))
            if status == "success":
                return {"status": "success", "url": last_url, "waited_s": waited, "attempts": attempts}
            return {
                "status": "timeout", "url": last_url, "waited_s": waited, "attempts": attempts,
                "error": (
                    f"release pipeline timed out on {release_branch} for {release_sha[:12]} "
                    f"after {timeout_s}s (last status: {last_status})"
                ),
            }
        if status == "manual" and attempts == 1:
            eprint(f"release pipeline on {release_branch} is waiting on a manual job; polling up to {timeout_s}s…")
        _sleep(wait)
        wait = min(wait * 2.0, 30.0)


def _version_matches(observed: str, expect: str, mode: str) -> bool:
    if mode == "exact":
        return observed.strip() == expect
    if mode == "regex":
        return re.search(expect, observed) is not None
    return expect in observed


def resolve_expected_version(
    repo_path: str, release_sha: str, version_check_cfg: dict[str, Any]
) -> str:
    """Resolve the expected version string from version_check.expect_from."""
    expect_from = str(version_check_cfg.get("expect_from") or "release_sha_short").strip()
    if expect_from == "literal":
        val = str(version_check_cfg.get("expect_literal") or "").strip()
        if not val:
            raise ValueError("version_check.expect_from='literal' requires expect_literal")
        return val
    if expect_from == "release_sha":
        return release_sha.strip()
    if expect_from == "release_tag":
        res = subprocess.run(
            ["git", "-C", repo_path, "describe", "--tags", "--exact-match", release_sha],
            capture_output=True, text=True, timeout=15,
        )
        tag = (res.stdout or "").strip()
        if res.returncode != 0 or not tag:
            raise ValueError(f"no exact git tag found at {release_sha[:12]} for expect_from=release_tag")
        return tag
    # Default: release_sha_short
    length = int(version_check_cfg.get("short_len") or 7)
    return release_sha.strip()[:max(4, length)]


def _default_fetch_url(url: str) -> str:
    req = urllib.request.Request(
        url, headers={"Cache-Control": "no-cache", "User-Agent": "workagent-prodtest"}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read(4096).decode("utf-8", "replace").strip()


def _default_run_version_cmd(command: str, cwd: str, env_file: str | None = None) -> str:
    merged = _env.merged_env()
    script = command
    if env_file and Path(env_file).is_file():
        script = f"set -a; . {shlex.quote(env_file)}; set +a; {command}"
    proc = subprocess.Popen(
        ["bash", "-lc", script],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=merged,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=_CMD_ATTEMPT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        raise RuntimeError(f"version_check command timed out after {_CMD_ATTEMPT_TIMEOUT_S}s")
    if proc.returncode != 0:
        detail = (err or out or "").strip()[:160]
        raise RuntimeError(f"version_check command exited {proc.returncode}: {detail}")
    return (out or "").strip()


def wait_for_deployed_version(
    repo_path: str,
    release_sha: str,
    manifest: dict[str, Any] | None,
    *,
    skip_version_gate: bool = False,
    env_file: str | None = None,
    _now: Callable[[], float] = time.monotonic,
    _sleep: Callable[[float], None] = time.sleep,
    _fetch_url: Callable[[str], str] | None = None,
    _run_cmd: Callable[[str, str, str | None], str] | None = None,
) -> dict[str, Any]:
    """Verify the deployed app version via manifest version_check (url or command)."""
    vc = (manifest or {}).get("version_check") if isinstance(manifest, dict) else None
    if not isinstance(vc, dict) or (not vc.get("url") and not vc.get("command")):
        if skip_version_gate:
            return {
                "status": "skipped", "confidence": "low",
                "observed": "", "waited_s": 0, "attempts": 0,
            }
        return {
            "status": "blocked",
            "observed": "",
            "waited_s": 0,
            "attempts": 0,
            "error": (
                "missing version_check in .workagent/prodtest.yaml "
                "(configure version_check or pass --skip-version-gate)"
            ),
        }

    url = str(vc.get("url") or "").strip()
    command = str(vc.get("command") or "").strip()
    if url and command:
        return {
            "status": "error", "observed": "", "waited_s": 0, "attempts": 0,
            "error": "version_check cannot set both url and command",
        }
    if url and not url.startswith("https://"):
        return {
            "status": "error", "observed": "", "waited_s": 0, "attempts": 0,
            "error": "version_check.url must use https://",
        }

    try:
        expect = resolve_expected_version(repo_path, release_sha, vc)
    except Exception as exc:
        return {
            "status": "error", "observed": "", "waited_s": 0, "attempts": 0,
            "error": str(exc),
        }

    mode = str(vc.get("match") or "contains").strip()
    if mode not in ("contains", "exact", "regex"):
        mode = "contains"
    interval_s = max(1, int(vc.get("interval_s") or 15))
    timeout_s = max(1, int(vc.get("timeout_s") or 900))
    consecutive = max(1, int(vc.get("consecutive") or 3))

    fetch_fn = _fetch_url or _default_fetch_url
    cmd_fn = _run_cmd or _default_run_version_cmd

    start = _now()
    streak = 0
    attempts = 0
    observed = ""
    while True:
        attempts += 1
        try:
            observed = fetch_fn(url) if url else cmd_fn(command, repo_path, env_file)
            streak = streak + 1 if _version_matches(observed, expect, mode) else 0
        except (urllib.error.URLError, OSError, RuntimeError, Exception) as exc:
            observed = f"<error: {exc}>"
            streak = 0
        waited = int(max(0.0, _now() - start))
        if streak >= consecutive:
            return {
                "status": "matched",
                "expected": expect,
                "observed": observed[:200],
                "waited_s": waited,
                "attempts": attempts,
            }
        if waited + interval_s > timeout_s:
            return {
                "status": "timeout",
                "expected": expect,
                "observed": observed[:200],
                "waited_s": waited,
                "attempts": attempts,
                "error": (
                    f"version_check timed out after {timeout_s}s "
                    f"(expected {expect!r}, last observed {observed[:120]!r})"
                ),
            }
        _sleep(interval_s)
