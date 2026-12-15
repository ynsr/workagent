"""Prodtest YAML plan reader for the web UI."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
from typing import Any

from . import store

DEFAULT_MAX_PLAN_BYTES = 512 * 1024
_RELEASE_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


class PlanPathError(ValueError):
    """Raised when a requested plan path is not a readable YAML file."""


def _candidate_repo_dirs(entry: dict[str, Any], item: dict[str, Any] | None = None) -> list[str]:
    """Return unique existing repo checkout directories to search for plans."""
    from .cli_prodtest import _resolve_repo_dir

    candidates: list[str] = []
    seen: set[str] = set()

    def _add(raw: Any) -> None:
        val = str(raw or "").strip()
        if not val:
            return
        try:
            p = Path(val).expanduser()
            if not p.is_dir():
                return
            key = str(p.resolve())
        except Exception:
            return
        if key not in seen:
            seen.add(key)
            candidates.append(str(p))

    _add(entry.get("repo"))
    try:
        _add(_resolve_repo_dir(entry))
    except Exception:
        pass
    try:
        repos = store.load_repos() or {}
        if isinstance(repos, dict):
            rk = str((item or {}).get("repo_key") or "").strip()
            if rk and isinstance(repos.get(rk), dict):
                _add(repos[rk].get("path"))
            for rec in repos.values():
                if isinstance(rec, dict):
                    _add(rec.get("path"))
    except Exception:
        pass
    return candidates


def _read_plan_bytes(
    key: str,
    entry: dict[str, Any],
    item: dict[str, Any],
    max_bytes: int,
) -> tuple[str, bytes]:
    """Resolve and read raw plan bytes from disk or ``release_sha`` git blob."""
    from .cli_prodtest import _plan_filename_for, _resolve_plan_file

    stored_path_str = str(item.get("plan_path") or "").strip()
    expanded_stored = ""
    if stored_path_str:
        stored_path = Path(stored_path_str).expanduser()
        if stored_path.suffix.lower() not in (".yaml", ".yml"):
            raise PlanPathError(f"plan_path is not a YAML file: {stored_path_str!r}")
        expanded_stored = str(stored_path)

    plan_path = _resolve_plan_file(entry, key, expanded_stored)
    filename = ""
    repo_dirs: list[str] = []

    if plan_path is None:
        filename = _plan_filename_for(key)
        repo_dirs = _candidate_repo_dirs(entry, item)
        for repo_dir in repo_dirs:
            cand = Path(repo_dir) / ".workagent" / "prodtest" / "plans" / filename
            if cand.is_file():
                plan_path = cand
                break

    if plan_path is not None:
        if plan_path.suffix.lower() not in (".yaml", ".yml"):
            raise PlanPathError(f"plan_path is not a YAML file: {str(plan_path)!r}")
        with plan_path.open("rb") as fh:
            return str(plan_path), fh.read(max_bytes + 1)

    plan_source = str(item.get("plan_source") or "").strip()
    plan_ref = str(item.get("plan_ref") or "").strip()
    rel_path = (
        stored_path_str.replace("\\", "/").lstrip("/")
        if stored_path_str and stored_path_str.replace("\\", "/").lstrip("/").startswith(".workagent/prodtest/plans/")
        else f".workagent/prodtest/plans/{filename}"
    )

    git_refs: list[str] = []
    release_sha = str(item.get("release_sha") or "").strip()
    if release_sha and _RELEASE_SHA_RE.fullmatch(release_sha):
        git_refs.append(release_sha)
    if plan_source == "git" and plan_ref and plan_ref not in git_refs and _RELEASE_SHA_RE.fullmatch(plan_ref):
        git_refs.append(plan_ref)

    for git_ref in git_refs:
        for repo_dir in repo_dirs:
            try:
                proc = subprocess.run(
                    ["git", "-C", repo_dir, "show", f"{git_ref}:{rel_path}"],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            except Exception:
                continue
            if proc.returncode == 0 and proc.stdout:
                return f"{git_ref[:12]}:{rel_path}", proc.stdout[: max_bytes + 1]

    if plan_source in ("pr", "mr") and plan_ref:
        from . import prodtest_detect
        repo_dir = repo_dirs[0] if repo_dirs else ""
        remote_bytes = prodtest_detect.fetch_remote_plan_bytes(repo_dir, plan_source, plan_ref, rel_path)
        if remote_bytes:
            return f"{plan_source}:{rel_path}", remote_bytes[: max_bytes + 1]

    if stored_path_str:
        raise FileNotFoundError(f"plan file not found on disk: {stored_path_str}")
    raise FileNotFoundError(f"no plan file found for prodtest {key!r}")


def _extract_plan_risk(item: dict[str, Any], parsed: dict[str, Any] | None) -> str:
    raw = item.get("plan_risk") or (parsed or {}).get("risk") or ""
    if isinstance(raw, dict):
        raw = raw.get("level") or ""
    return str(raw)


def _extract_plan_diff_hash(item: dict[str, Any], parsed: dict[str, Any] | None) -> str:
    base_obj = (parsed or {}).get("base")
    base_diff = base_obj.get("diff_hash") if isinstance(base_obj, dict) else ""
    return str(item.get("plan_diff_hash") or (parsed or {}).get("diff_hash") or base_diff or "")


def read_prodtest_plan(
    issue_key: str,
    max_bytes: int = DEFAULT_MAX_PLAN_BYTES,
) -> dict[str, Any]:
    """Read and parse the prodtest YAML plan for *issue_key*.

    Raises ``FileNotFoundError`` when no prodtest item or plan file exists, or
    ``PlanPathError`` if the stored path is not a readable YAML file.
    """
    from .cli_prodtest import _prodtest_key_for_status, _resolve_issue_context

    entry: dict[str, Any] = {}
    try:
        key, entry, _parsed, _link = _resolve_issue_context(issue_key)
    except Exception:
        try:
            key = _prodtest_key_for_status(issue_key)
        except Exception:
            key = issue_key
    item = store.get_prodtest(key)
    if item is None:
        raise FileNotFoundError(f"unknown prodtest item: {issue_key!r}")

    if not entry.get("worktree") and item.get("worktree_ref"):
        try:
            links = store.load_links(include_deleted=True)
            linked = links.get(str(item["worktree_ref"]))
            if isinstance(linked, dict):
                entry = dict(linked)
        except Exception:
            pass

    resolved_plan_path, raw_bytes = _read_plan_bytes(key, entry, item, max_bytes)
    truncated = len(raw_bytes) > max_bytes
    yaml_text = raw_bytes[:max_bytes].decode("utf-8", errors="replace")

    parsed: dict[str, Any] | None = None
    parse_error: str | None = None
    if not truncated:
        try:
            import yaml  # type: ignore[import-untyped]
            loaded = yaml.safe_load(yaml_text)
            if isinstance(loaded, dict):
                parsed = loaded
            elif loaded is not None:
                parse_error = "plan YAML root must be a mapping"
        except Exception as exc:
            parse_error = str(exc)

    cases_raw = (parsed or {}).get("cases") if isinstance((parsed or {}).get("cases"), list) else []
    pre_raw = (parsed or {}).get("preconditions") if isinstance((parsed or {}).get("preconditions"), list) else []
    stored_rev = item.get("plan_revision")
    plan_revision = stored_rev if stored_rev not in (None, 0, "") else (parsed or {}).get("revision")

    return {
        "issue_key": key,
        "status": str(item.get("status") or ""),
        "plan_path": resolved_plan_path,
        "plan_source": str(item.get("plan_source") or ""),
        "plan_ref": str(item.get("plan_ref") or ""),
        "repo_key": str(item.get("repo_key") or ""),
        "plan_revision": plan_revision,
        "plan_risk": _extract_plan_risk(item, parsed),
        "plan_diff_hash": _extract_plan_diff_hash(item, parsed),
        "release_sha": str(item.get("release_sha") or ""),
        "last_run_id": str(item.get("last_run_id") or ""),
        "updated_at": str(item.get("updated_at") or ""),
        "truncated": truncated,
        "yaml": yaml_text,
        "parse_error": parse_error,
        "summary": str((parsed or {}).get("summary") or (parsed or {}).get("title") or ""),
        "preconditions": pre_raw,
        "cases": cases_raw,
        "metadata": {
            k: v
            for k, v in (parsed or {}).items()
            if k not in ("cases", "preconditions") and isinstance(v, (str, int, float, bool, list))
        },
    }
