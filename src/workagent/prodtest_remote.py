"""Remote PR/MR prodtest plan fetching and disk caching."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import quote

from . import store
from .prodtest_detect import (
    DEFAULT_MAX_PLAN_BYTES,
    DetectedPlan,
    _DEFAULT_REMOTE_TTL_S,
    _SUBPROC_TIMEOUT_S,
    _is_yaml_plan_path,
    parse_plan_metadata,
)


def _remote_ttl_s() -> float:
    raw = os.environ.get("WORKAGENT_PRODTEST_REMOTE_TTL_S", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return _DEFAULT_REMOTE_TTL_S


def _cache_file_for(cache_key: str) -> Path:
    digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:32]
    return Path(store.config_dir()) / "cache" / "prodtest_plans" / f"{digest}.yaml"


def _read_cache(cache_key: str) -> bytes | None:
    ttl = _remote_ttl_s()
    if ttl <= 0:
        return None
    p = _cache_file_for(cache_key)
    try:
        st = p.stat()
        if (time.time() - st.st_mtime) <= ttl:
            return p.read_bytes()
    except Exception:
        pass
    return None


def _write_cache(cache_key: str, data: bytes) -> None:
    try:
        p = _cache_file_for(cache_key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    except Exception:
        pass


def _parse_github_pr_url(url: str) -> tuple[str, str, str] | None:
    m = re.match(r"^https?://[^/]+/([^/]+)/([^/]+)/pull/(\d+)", url or "")
    if not m:
        return None
    return m.group(1), m.group(2), m.group(3)


def _parse_gitlab_mr_url(url: str) -> tuple[str, str] | None:
    m = re.match(r"^https?://[^/]+/(.+?)/-/merge_requests/(\d+)", url or "")
    if not m:
        return None
    return m.group(1), m.group(2)


def fetch_remote_plan_bytes(
    repo_dir: str,
    plan_source: str,
    plan_ref: str,
    plan_path: str,
    *,
    head_sha: str = "",
) -> bytes | None:
    """Fetch raw plan YAML bytes from a remote GitHub PR or GitLab MR (cached)."""
    cache_key = f"{plan_source}|{plan_ref}|{head_sha}|{plan_path}"
    cached = _read_cache(cache_key)
    if cached is not None:
        return cached

    rel_path = plan_path.replace("\\", "/").lstrip("/")
    cwd = repo_dir if repo_dir and Path(repo_dir).is_dir() else None
    raw: bytes | None = None

    if plan_source == "pr":
        parsed = _parse_github_pr_url(plan_ref)
        if not parsed:
            return None
        owner, repo, number = parsed
        ref = head_sha
        if not ref:
            try:
                view = subprocess.run(
                    ["gh", "pr", "view", number, "--repo", f"{owner}/{repo}", "--json", "headRefOid"],
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    timeout=_SUBPROC_TIMEOUT_S,
                    check=False,
                )
                if view.returncode == 0 and view.stdout.strip():
                    ref = str(json.loads(view.stdout).get("headRefOid") or "")
            except Exception:
                ref = ""
        if not ref:
            return None
        endpoint = f"repos/{owner}/{repo}/contents/{quote(rel_path, safe='/')}?ref={quote(ref, safe='')}"
        try:
            proc = subprocess.run(
                ["gh", "api", "-H", "Accept: application/vnd.github.raw", endpoint],
                cwd=cwd,
                capture_output=True,
                timeout=_SUBPROC_TIMEOUT_S,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                raw = proc.stdout[: DEFAULT_MAX_PLAN_BYTES + 1]
        except Exception:
            return None

    elif plan_source == "mr":
        parsed = _parse_gitlab_mr_url(plan_ref)
        if not parsed:
            return None
        project_path, iid = parsed
        encoded_proj = quote(project_path, safe="")
        ref = head_sha
        if not ref:
            try:
                mr_proc = subprocess.run(
                    ["glab", "api", f"projects/{encoded_proj}/merge_requests/{iid}"],
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    timeout=_SUBPROC_TIMEOUT_S,
                    check=False,
                )
                if mr_proc.returncode == 0 and mr_proc.stdout.strip():
                    data = json.loads(mr_proc.stdout)
                    ref = str(data.get("sha") or data.get("source_branch") or "")
            except Exception:
                ref = ""
        if not ref:
            return None
        encoded_path = quote(rel_path, safe="")
        endpoint = f"projects/{encoded_proj}/repository/files/{encoded_path}/raw?ref={quote(ref, safe='')}"
        try:
            proc = subprocess.run(
                ["glab", "api", endpoint],
                cwd=cwd,
                capture_output=True,
                timeout=_SUBPROC_TIMEOUT_S,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                raw = proc.stdout[: DEFAULT_MAX_PLAN_BYTES + 1]
        except Exception:
            return None

    if raw is not None:
        _write_cache(cache_key, raw)
    return raw


def detect_in_remote_prs(repo_dir: str, repo_key: str, tool: str) -> list[DetectedPlan]:
    """Scan open PRs (gh) or MRs (glab) for ``.workagent/prodtest/plans/*.{yaml,yml}``."""
    if not repo_dir or not Path(repo_dir).is_dir() or tool not in ("gh", "glab"):
        return []
    found: list[DetectedPlan] = []
    if tool == "gh":
        try:
            proc = subprocess.run(
                ["gh", "pr", "list", "--state", "open", "--json", "number,url,headRefName,headRefOid,files"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                timeout=_SUBPROC_TIMEOUT_S,
                check=False,
            )
        except Exception as exc:
            eprint(f"warning: gh pr list failed for {repo_key}: {exc}")
            return []
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        try:
            prs = json.loads(proc.stdout)
        except Exception:
            return []
        for pr in prs if isinstance(prs, list) else []:
            if not isinstance(pr, dict):
                continue
            pr_url = str(pr.get("url") or "")
            head_sha = str(pr.get("headRefOid") or "")
            files = pr.get("files") or []
            for f in files if isinstance(files, list) else []:
                rel_path = str(f.get("path") if isinstance(f, dict) else f or "")
                if not _is_yaml_plan_path(rel_path):
                    continue
                raw = fetch_remote_plan_bytes(repo_dir, "pr", pr_url, rel_path, head_sha=head_sha)
                if not raw:
                    continue
                meta = parse_plan_metadata(raw, rel_path)
                if not meta:
                    continue
                found.append(
                    DetectedPlan(
                        issue_key=meta["issue_key"],
                        plan_path=rel_path,
                        plan_revision=meta["plan_revision"],
                        plan_risk=meta["plan_risk"],
                        plan_diff_hash=meta["plan_diff_hash"],
                        plan_source="pr",
                        plan_ref=pr_url,
                        repo_key=repo_key,
                    )
                )
    elif tool == "glab":
        try:
            proc = subprocess.run(
                ["glab", "mr", "list", "--output", "json"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                timeout=_SUBPROC_TIMEOUT_S,
                check=False,
            )
        except Exception as exc:
            eprint(f"warning: glab mr list failed for {repo_key}: {exc}")
            return []
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        try:
            mrs = json.loads(proc.stdout)
        except Exception:
            return []
        for mr in mrs if isinstance(mrs, list) else []:
            if not isinstance(mr, dict):
                continue
            mr_url = str(mr.get("web_url") or "")
            iid = str(mr.get("iid") or "")
            head_sha = str(mr.get("sha") or mr.get("source_branch") or "")
            parsed = _parse_gitlab_mr_url(mr_url)
            if not parsed or not iid:
                continue
            encoded_proj = quote(parsed[0], safe="")
            try:
                ch = subprocess.run(
                    ["glab", "api", f"projects/{encoded_proj}/merge_requests/{iid}/changes"],
                    cwd=repo_dir,
                    capture_output=True,
                    text=True,
                    timeout=_SUBPROC_TIMEOUT_S,
                    check=False,
                )
            except Exception:
                continue
            if ch.returncode != 0 or not ch.stdout.strip():
                continue
            try:
                changes = (json.loads(ch.stdout) or {}).get("changes") or []
            except Exception:
                changes = []
            for c in changes if isinstance(changes, list) else []:
                if isinstance(c, dict) and c.get("deleted_file"):
                    continue
                rel_path = str((c.get("new_path") if isinstance(c, dict) else "") or "")
                if not _is_yaml_plan_path(rel_path):
                    continue
                raw = fetch_remote_plan_bytes(repo_dir, "mr", mr_url, rel_path, head_sha=head_sha)
                if not raw:
                    continue
                meta = parse_plan_metadata(raw, rel_path)
                if not meta:
                    continue
                found.append(
                    DetectedPlan(
                        issue_key=meta["issue_key"],
                        plan_path=rel_path,
                        plan_revision=meta["plan_revision"],
                        plan_risk=meta["plan_risk"],
                        plan_diff_hash=meta["plan_diff_hash"],
                        plan_source="mr",
                        plan_ref=mr_url,
                        repo_key=repo_key,
                    )
                )
    return found


