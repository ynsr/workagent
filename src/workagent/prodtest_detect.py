"""Detect and persist prodtest plans from local worktrees, git refs, and PRs/MRs."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any
from urllib.parse import quote

from . import store
from .cli_core import eprint

PLANS_REL_DIR = ".workagent/prodtest/plans"
DEFAULT_MAX_PLAN_BYTES = 512 * 1024
_DEFAULT_REMOTE_TTL_S = 300.0
_SUBPROC_TIMEOUT_S = 10


@dataclass(frozen=True)
class DetectedPlan:
    issue_key: str
    plan_path: str
    plan_revision: int = 0
    plan_risk: str = ""
    plan_diff_hash: str = ""
    plan_source: str = ""
    plan_ref: str = ""
    repo_key: str = ""
    release_sha: str = ""
    released_at: str = ""


def _remote_ttl_s() -> float:
    raw = os.environ.get("WORKAGENT_PRODTEST_REMOTE_TTL_S", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return _DEFAULT_REMOTE_TTL_S


def _is_yaml_plan_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("/")
    if not norm.startswith(f"{PLANS_REL_DIR}/"):
        return False
    lower = norm.lower()
    return lower.endswith(".yaml") or lower.endswith(".yml")


def parse_plan_metadata(raw_bytes: bytes, rel_path: str) -> dict[str, Any] | None:
    """Parse YAML plan bytes into issue_key, revision, risk, and diff_hash."""
    if not raw_bytes:
        return None
    try:
        import yaml  # type: ignore[import-untyped]
        text = raw_bytes[:DEFAULT_MAX_PLAN_BYTES].decode("utf-8", errors="replace")
        loaded = yaml.safe_load(text)
    except Exception as exc:
        eprint(f"warning: failed to parse prodtest plan {rel_path}: {exc}")
        return None
    if not isinstance(loaded, dict):
        return None

    raw_issue = loaded.get("issue") or loaded.get("issue_key") or ""
    if isinstance(raw_issue, dict):
        raw_issue = raw_issue.get("key") or raw_issue.get("id") or ""
    issue_key = str(raw_issue or "").strip()
    if not issue_key:
        issue_key = Path(rel_path).stem.strip()
    if not issue_key:
        return None

    rev_raw = loaded.get("revision")
    try:
        revision = int(rev_raw) if rev_raw not in (None, "") else 0
    except (TypeError, ValueError):
        revision = 0

    risk_raw = loaded.get("risk") or ""
    if isinstance(risk_raw, dict):
        risk_raw = risk_raw.get("level") or ""
    risk = str(risk_raw or "").strip()

    base_obj = loaded.get("base")
    base_diff = base_obj.get("diff_hash") if isinstance(base_obj, dict) else ""
    diff_hash = str(loaded.get("diff_hash") or base_diff or "").strip()

    return {
        "issue_key": issue_key,
        "plan_revision": revision,
        "plan_risk": risk,
        "plan_diff_hash": diff_hash,
    }


def detect_in_local_dir(
    base_dir: Path,
    repo_key: str,
    plan_ref: str = "",
) -> list[DetectedPlan]:
    """Scan ``<base_dir>/.workagent/prodtest/plans/*.{yaml,yml}`` on local disk."""
    plans_dir = Path(base_dir) / PLANS_REL_DIR
    if not plans_dir.is_dir():
        return []
    found: list[DetectedPlan] = []
    for cand in sorted(plans_dir.iterdir()):
        if not cand.is_file() or cand.suffix.lower() not in (".yaml", ".yml"):
            continue
        try:
            raw = cand.read_bytes()[: DEFAULT_MAX_PLAN_BYTES + 1]
        except Exception as exc:
            eprint(f"warning: failed to read {cand}: {exc}")
            continue
        meta = parse_plan_metadata(raw, cand.name)
        if not meta:
            continue
        found.append(
            DetectedPlan(
                issue_key=meta["issue_key"],
                plan_path=str(cand),
                plan_revision=meta["plan_revision"],
                plan_risk=meta["plan_risk"],
                plan_diff_hash=meta["plan_diff_hash"],
                plan_source="local",
                plan_ref=plan_ref or str(base_dir),
                repo_key=repo_key,
            )
        )
    return found


def detect_in_git_ref(
    repo_dir: str,
    ref_sha: str,
    repo_key: str,
    *,
    release_sha: str = "",
    released_at: str = "",
) -> list[DetectedPlan]:
    """Scan ``.workagent/prodtest/plans/*.{yaml,yml}`` in a local git commit/ref."""
    if not repo_dir or not ref_sha or not Path(repo_dir).is_dir():
        return []
    try:
        ls = subprocess.run(
            ["git", "-C", repo_dir, "ls-tree", "-r", "--name-only", ref_sha, PLANS_REL_DIR],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception as exc:
        eprint(f"warning: git ls-tree failed for {repo_key}@{ref_sha}: {exc}")
        return []
    if ls.returncode != 0 or not ls.stdout.strip():
        return []

    found: list[DetectedPlan] = []
    for line in sorted(ls.stdout.splitlines()):
        rel_path = line.strip()
        if not _is_yaml_plan_path(rel_path):
            continue
        try:
            show = subprocess.run(
                ["git", "-C", repo_dir, "show", f"{ref_sha}:{rel_path}"],
                capture_output=True,
                timeout=5,
                check=False,
            )
        except Exception:
            continue
        if show.returncode != 0 or not show.stdout:
            continue
        meta = parse_plan_metadata(show.stdout, rel_path)
        if not meta:
            continue
        found.append(
            DetectedPlan(
                issue_key=meta["issue_key"],
                plan_path=rel_path,
                plan_revision=meta["plan_revision"],
                plan_risk=meta["plan_risk"],
                plan_diff_hash=meta["plan_diff_hash"],
                plan_source="git",
                plan_ref=release_sha or ref_sha,
                repo_key=repo_key,
                release_sha=release_sha,
                released_at=released_at,
            )
        )
    return found


from .prodtest_remote import detect_in_remote_prs, fetch_remote_plan_bytes  # noqa: F401, E402


def record_detected_plan(detected: DetectedPlan, *, force_release: bool = False) -> str:
    """Upsert a detected plan into ``prodtest_items``, preserving existing status."""
    existing = store.get_prodtest(detected.issue_key)
    if existing is None:
        status = "pending_prodtest" if detected.release_sha else "pending"
        fields: dict[str, Any] = {
            "plan_path": detected.plan_path,
            "plan_revision": detected.plan_revision,
            "plan_risk": detected.plan_risk,
            "plan_diff_hash": detected.plan_diff_hash,
            "plan_source": detected.plan_source,
            "plan_ref": detected.plan_ref,
            "repo_key": detected.repo_key,
            "status": status,
        }
        if detected.release_sha:
            fields["release_sha"] = detected.release_sha
        if detected.released_at:
            fields["released_at"] = detected.released_at
        store.upsert_prodtest(detected.issue_key, **fields)
        return "discovered"

    updates: dict[str, Any] = {}
    stored_path = str(existing.get("plan_path") or "")
    stored_rev = int(existing.get("plan_revision") or 0)
    stored_hash = str(existing.get("plan_diff_hash") or "")
    stored_source = str(existing.get("plan_source") or "")
    stored_ref = str(existing.get("plan_ref") or "")
    stored_repo = str(existing.get("repo_key") or "")

    metadata_missing = not stored_path
    newer_rev = detected.plan_revision > stored_rev
    changed_hash = bool(detected.plan_diff_hash and detected.plan_diff_hash != stored_hash)

    if metadata_missing or newer_rev or changed_hash:
        updates["plan_path"] = detected.plan_path
        updates["plan_revision"] = detected.plan_revision
        updates["plan_risk"] = detected.plan_risk
        updates["plan_diff_hash"] = detected.plan_diff_hash
        updates["plan_source"] = detected.plan_source
        updates["plan_ref"] = detected.plan_ref
        if detected.repo_key:
            updates["repo_key"] = detected.repo_key
    else:
        if not stored_source and detected.plan_source:
            updates["plan_source"] = detected.plan_source
        if not stored_ref and detected.plan_ref:
            updates["plan_ref"] = detected.plan_ref
        if detected.plan_source == "git" and detected.release_sha and stored_source in ("", "pr", "mr", "local"):
            updates["plan_source"] = detected.plan_source
            updates["plan_ref"] = detected.plan_ref
        if not stored_repo and detected.repo_key:
            updates["repo_key"] = detected.repo_key

    if detected.release_sha and (force_release or not str(existing.get("release_sha") or "")):
        updates["release_sha"] = detected.release_sha
        if detected.released_at:
            updates["released_at"] = detected.released_at
        if force_release or str(existing.get("status") or "") == "pending":
            updates["status"] = "pending_prodtest"

    if not updates:
        return "unchanged"

    store.upsert_prodtest(detected.issue_key, **updates)
    return "updated"


def _resolve_release_tip(repo_dir: str, release_branch: str) -> str:
    """Resolve ``origin/<release_branch>`` or ``<release_branch>`` to a commit SHA."""
    if not repo_dir or not release_branch:
        return ""
    for ref in (f"origin/{release_branch}", release_branch):
        try:
            proc = subprocess.run(
                ["git", "-C", repo_dir, "rev-parse", "--verify", ref],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            continue
    return ""


def sync_prodtests(
    repo_names: list[str] | None = None,
    *,
    local_only: bool = False,
) -> dict[str, Any]:
    """Scan registered repos (worktrees, release branch tips, open PRs/MRs) and upsert plans."""
    repos_map = store.load_repos() or {}
    links = store.load_links(include_deleted=False) or {}
    target_names = repo_names if repo_names else sorted(repos_map.keys())

    discovered: list[str] = []
    updated: list[str] = []
    unchanged: list[str] = []
    warnings: list[str] = []

    def _record(plans: list[DetectedPlan]) -> None:
        for plan in plans:
            try:
                outcome = record_detected_plan(plan)
            except Exception as exc:
                warnings.append(f"{plan.issue_key}: {exc}")
                continue
            if outcome == "discovered":
                discovered.append(plan.issue_key)
            elif outcome == "updated":
                updated.append(plan.issue_key)
            else:
                unchanged.append(plan.issue_key)

    for name in target_names:
        rec = repos_map.get(name)
        if not isinstance(rec, dict):
            warnings.append(f"unknown repo: {name}")
            continue
        repo_path = str(rec.get("path") or "")
        if not repo_path or not Path(repo_path).is_dir():
            warnings.append(f"repo path missing: {name}")
            continue

        # 1. Local repo checkout & linked worktrees
        _record(detect_in_local_dir(Path(repo_path), repo_key=name, plan_ref=repo_path))
        for _lk, entry in links.items():
            if not isinstance(entry, dict):
                continue
            wt = str(entry.get("worktree") or "")
            if wt and Path(wt).is_dir() and str(entry.get("repo") or "") in (repo_path, name):
                _record(detect_in_local_dir(Path(wt), repo_key=name, plan_ref=wt))

        # 2. Release branch tip
        release_branch = str(rec.get("release_branch") or "")
        if release_branch:
            tip = _resolve_release_tip(repo_path, release_branch)
            if tip:
                _record(detect_in_git_ref(repo_path, tip, repo_key=name, release_sha=tip))

        # 3. Remote open PRs/MRs
        if not local_only:
            tool = str(rec.get("tool") or "")
            if tool in ("gh", "glab"):
                _record(detect_in_remote_prs(repo_path, repo_key=name, tool=tool))

    return {
        "discovered": sorted(set(discovered)),
        "updated": sorted(set(updated)),
        "unchanged": sorted(set(unchanged)),
        "warnings": warnings,
    }
