"""Core tool-bug reporting, deduplication, masking, rate limiting, and persistence."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from . import store, store_pipelines, store_tool_bugs
from .errors import HarnessError
from .tool_bug_autofix import trigger_auto_fix
from .tool_bug_registry import (
    ToolRepoResolutionError,
    find_create_github_issue_skill_dir,
    format_bug_issue_body,
    load_skill_config,
    mask_text_with_skill,
    resolve_tool_repo,
)

VALID_CATEGORIES = ("tool_bug", "target_repo_error", "transient_external")
VALID_CONFIDENCES = ("high", "medium", "low")
MAX_LOG_EXCERPT_CHARS = 16_384
_TRUNCATION_MARKER = "[... truncated ...]\n"

_GH_ISSUE_URL_RE = re.compile(
    r"https?://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/(\d+)"
)


def _truncate_log_excerpt(text: str, limit: int = MAX_LOG_EXCERPT_CHARS) -> str:
    if not text or len(text) <= limit:
        return text
    return f"{_TRUNCATION_MARKER}{text[-limit:]}"


def _norm_title(title: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", (title or "").lower())).strip()


def _parse_issue_url(url: str) -> tuple[str, int]:
    m = _GH_ISSUE_URL_RE.search((url or "").strip())
    if not m:
        raise HarnessError(f"invalid GitHub issue URL: {url!r}", exit_code=2)
    return m.group(1), int(m.group(2))


def _default_run_gh(args: list[str]) -> subprocess.CompletedProcess[str]:
    cmd = ["gh", *args]
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            cmd, 124, stdout="", stderr=f"gh command timed out after {exc.timeout}s"
        )
    except (FileNotFoundError, OSError) as exc:
        return subprocess.CompletedProcess(cmd, 127, stdout="", stderr=str(exc))


def _find_duplicate_issue(
    repo_slug: str,
    fingerprint: str,
    title: str,
    run_gh: Callable[[list[str]], subprocess.CompletedProcess[str]],
) -> dict[str, Any] | None:
    norm_title = _norm_title(title)
    fp_lower = (fingerprint or "").strip().lower()
    queries = [fingerprint] if fingerprint else []
    if norm_title:
        kw = " ".join(norm_title.split()[:5])
        if kw and kw not in queries:
            queries.append(kw)
    seen: set[int] = set()
    for q in queries:
        proc = run_gh([
            "issue", "list", "--repo", repo_slug, "--state", "open",
            "--search", q, "--json", "number,title,url,body", "--limit", "10",
        ])
        if proc.returncode != 0 or not (proc.stdout or "").strip():
            continue
        try:
            items = json.loads(proc.stdout)
        except json.JSONDecodeError:
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            num = item.get("number")
            if not isinstance(num, int) or num in seen:
                continue
            seen.add(num)
            i_title = str(item.get("title") or "")
            i_body = str(item.get("body") or "")
            if fp_lower and (fp_lower in i_title.lower() or fp_lower in i_body.lower()):
                return item
            if norm_title and _norm_title(i_title) == norm_title:
                return item
    return None


def _intersect_labels(
    repo_slug: str,
    desired: list[str],
    run_gh: Callable[[list[str]], subprocess.CompletedProcess[str]],
) -> list[str]:
    if not desired:
        return []
    proc = run_gh(["label", "list", "--repo", repo_slug, "--json", "name", "--limit", "100"])
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return []
    try:
        raw = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return []
    available = {str(x.get("name") or "").strip().lower(): str(x.get("name") or "").strip()
                 for x in raw if isinstance(x, dict)}
    chosen: list[str] = []
    for label in desired:
        hit = available.get(label.strip().lower())
        if hit and hit not in chosen:
            chosen.append(hit)
    return chosen


def _with_temp_body_file(content: str, fn: Callable[[str], subprocess.CompletedProcess[str]]) -> subprocess.CompletedProcess[str]:
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="wa-bug-body-", suffix=".md")
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        return fn(str(tmp_path))
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _resolve_auto_fix_requested(
    explicit: bool | None,
    pipeline_id: str,
    db: Path | None = None,
) -> bool:
    if explicit is not None:
        return bool(explicit)
    if pipeline_id:
        pipe = store_pipelines.get_pipeline(pipeline_id, db=db)
        if pipe is not None:
            return bool(pipe.get("auto_fix_tool_bugs", False))
    return bool(store.tool_bug_config().get("auto_fix_enabled", False))


def report_tool_bug(
    *,
    tool_name: str,
    title: str,
    fingerprint: str,
    root_cause: str,
    command: str = "",
    exit_code: int | None = None,
    expected: str = "",
    actual: str = "",
    workaround: str = "",
    log_excerpt: str = "",
    category: str = "tool_bug",
    confidence: str = "high",
    pipeline_id: str = "",
    wave_index: int | None = None,
    pipeline_item_id: str = "",
    source_flow_id: int | None = None,
    source_run_id: int | None = None,
    issue_url: str = "",
    auto_fix: bool | None = None,
    dry_run: bool = False,
    run_gh: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
    spawn_fn: Callable[[list[str], dict[str, str]], int | None] | None = None,
    search_dirs: tuple[Path, ...] | list[Path] | None = None,
    db: Path | None = None,
) -> dict[str, Any]:
    """Deterministically validate, mask, deduplicate, file, and optionally auto-fix a tool bug."""
    if source_run_id is None:
        env_rid = str(os.environ.get("WORKAGENT_PARENT_RUN_ID") or "").strip()
        if env_rid.isdigit():
            source_run_id = int(env_rid)

    skill_dir = find_create_github_issue_skill_dir(search_dirs=search_dirs)

    def _mask(val: str) -> str:
        if not val:
            return val
        return mask_text_with_skill(val, skill_dir=skill_dir, search_dirs=search_dirs)[0]

    bounded_excerpt = _truncate_log_excerpt(log_excerpt or "")
    masked_excerpt, mask_summary = mask_text_with_skill(
        bounded_excerpt, skill_dir=skill_dir, search_dirs=search_dirs
    )
    masked_title = _mask(title)
    masked_command = _mask(command)
    masked_root_cause = _mask(root_cause)
    masked_expected = _mask(expected)
    masked_actual = _mask(actual)
    masked_workaround = _mask(workaround)

    common: dict[str, Any] = {
        "tool_name": tool_name or "unknown",
        "title": masked_title,
        "fingerprint": fingerprint,
        "category": category or "tool_bug",
        "confidence": confidence or "high",
        "command": masked_command,
        "exit_code": exit_code,
        "root_cause": masked_root_cause,
        "expected": masked_expected,
        "actual": masked_actual,
        "workaround": masked_workaround,
        "log_excerpt": masked_excerpt,
        "pipeline_id": pipeline_id,
        "wave_index": wave_index,
        "pipeline_item_id": pipeline_item_id,
        "source_flow_id": source_flow_id,
        "source_run_id": source_run_id,
        "mask_summary": mask_summary,
        "db": db,
    }

    rec_origin = store_tool_bugs.is_auto_fix_origin(
        flow_id=source_flow_id, run_id=source_run_id, db=db
    )
    if rec_origin:
        bug = store_tool_bugs.create_tool_bug(
            **{**common, "title": masked_title or "(blocked recursion)", "fingerprint": fingerprint or "recursion:blocked"},
            status="blocked_recursion",
            auto_fix_status="blocked_recursion",
            auto_fix_error=f"blocked recursion from auto-fix origin {rec_origin}",
            error=f"hard-blocked: cannot file tool bug from auto-fix origin {rec_origin}",
        )
        return {
            "tool_bug": bug,
            "action": "blocked_recursion",
            "blocked_recursion": True,
            "message": bug["error"],
        }

    missing = [
        name for name, val in (
            ("tool_name", tool_name),
            ("title", title),
            ("fingerprint", fingerprint),
            ("root_cause", root_cause),
        ) if not str(val or "").strip()
    ]
    if missing:
        raise HarnessError(f"missing required tool-bug field(s): {', '.join(missing)}", exit_code=2)

    norm_cat = (category or "tool_bug").strip().lower()
    norm_conf = (confidence or "medium").strip().lower()
    if norm_cat not in VALID_CATEGORIES:
        raise HarnessError(
            f"invalid category {category!r} (expected one of {', '.join(VALID_CATEGORIES)})",
            exit_code=2,
        )
    if norm_conf not in VALID_CONFIDENCES:
        raise HarnessError(
            f"invalid confidence {confidence!r} (expected one of {', '.join(VALID_CONFIDENCES)})",
            exit_code=2,
        )

    common["category"] = norm_cat
    common["confidence"] = norm_conf
    auto_fix_requested = _resolve_auto_fix_requested(auto_fix, pipeline_id, db=db)

    if norm_cat != "tool_bug" or norm_conf != "high":
        reason = (
            f"escalated to user: category={norm_cat}, confidence={norm_conf} "
            "(only high-confidence tool_bug reports auto-file)"
        )
        bug = store_tool_bugs.create_tool_bug(
            **common, status="escalated", auto_fix_requested=auto_fix_requested, error=reason
        )
        return {"tool_bug": bug, "action": "escalated", "message": reason}

    if issue_url:
        repo_slug, issue_num = _parse_issue_url(issue_url)
        issue_ref = f"github:{repo_slug}#{issue_num}"
        if dry_run:
            return {
                "action": "recorded",
                "dry_run": True,
                "target_repo": repo_slug,
                "repo_source": "issue_url",
                "issue_url": issue_url.strip(),
                "issue_number": issue_num,
                "issue_ref": issue_ref,
                "auto_fix_requested": auto_fix_requested,
            }
        bug = store_tool_bugs.create_tool_bug(
            **common, target_repo=repo_slug, status="filed",
            issue_url=issue_url.strip(), issue_number=issue_num, issue_ref=issue_ref,
            auto_fix_requested=auto_fix_requested,
        )
        af_result = trigger_auto_fix(bug["id"], dry_run=dry_run, spawn_fn=spawn_fn, db=db) if auto_fix_requested else None
        if af_result is not None:
            bug = af_result["tool_bug"]
        return {"tool_bug": bug, "action": "recorded", "repo_source": "issue_url", "auto_fix": af_result}

    try:
        repo_slug, repo_source = resolve_tool_repo(
            tool_name, skill_dir=skill_dir, search_dirs=search_dirs
        )
    except ToolRepoResolutionError:
        raise

    raw_body = format_bug_issue_body(
        tool_name=tool_name,
        fingerprint=fingerprint,
        root_cause=masked_root_cause,
        command=masked_command,
        exit_code=exit_code,
        expected=masked_expected,
        actual=masked_actual,
        workaround=masked_workaround,
        log_excerpt=masked_excerpt,
    )
    masked_body, body_mask_summary = mask_text_with_skill(
        raw_body, skill_dir=skill_dir, search_dirs=search_dirs
    )
    common["mask_summary"] = body_mask_summary or mask_summary
    gh = run_gh or _default_run_gh
    dup = _find_duplicate_issue(repo_slug, fingerprint, masked_title, gh)

    if dup is not None:
        issue_num = int(dup["number"])
        dup_url = str(dup.get("url") or f"https://github.com/{repo_slug}/issues/{issue_num}")
        issue_ref = f"github:{repo_slug}#{issue_num}"
        if dry_run:
            return {
                "action": "comment", "dry_run": True, "target_repo": repo_slug,
                "repo_source": repo_source, "issue_url": dup_url, "issue_number": issue_num,
                "issue_ref": issue_ref, "body": masked_body, "auto_fix_requested": auto_fix_requested,
            }
        comment_body = (
            f"Automated triage saw another occurrence matching `{fingerprint}`.\n\n"
            f"**Root cause:** {masked_root_cause.strip()}\n\n"
            f"<details><summary>Logs & evidence (redacted)</summary>\n\n```text\n{masked_excerpt}\n```\n</details>\n"
        )
        proc = _with_temp_body_file(
            comment_body,
            lambda path: gh(["issue", "comment", str(issue_num), "--repo", repo_slug, "--body-file", path]),
        )
        status = "commented" if proc.returncode == 0 else "failed"
        err = "" if proc.returncode == 0 else (proc.stderr or proc.stdout or "gh issue comment failed").strip()
        bug = store_tool_bugs.create_tool_bug(
            **common, target_repo=repo_slug, status=status,
            issue_url=dup_url, issue_number=issue_num, issue_ref=issue_ref,
            auto_fix_requested=auto_fix_requested, error=err,
        )
        af_result = trigger_auto_fix(bug["id"], dry_run=False, spawn_fn=spawn_fn, db=db) if (auto_fix_requested and status == "commented") else None
        if af_result is not None:
            bug = af_result["tool_bug"]
        return {"tool_bug": bug, "action": status, "repo_source": repo_source, "auto_fix": af_result}

    # New issue path: enforce 24h rate limit
    max_per_24h = int(store.tool_bug_config().get("max_issues_per_24h", 5))
    filed_count = store_tool_bugs.count_filed_last_24h(db=db)
    if filed_count >= max_per_24h:
        reason = f"24h new-issue rate limit reached ({filed_count}/{max_per_24h})"
        bug = store_tool_bugs.create_tool_bug(
            **common, target_repo=repo_slug, status="rate_limited",
            auto_fix_requested=auto_fix_requested, error=reason,
        )
        return {"tool_bug": bug, "action": "rate_limited", "message": reason}

    if dry_run:
        return {
            "action": "create", "dry_run": True, "target_repo": repo_slug,
            "repo_source": repo_source, "body": masked_body, "auto_fix_requested": auto_fix_requested,
        }

    skill_cfg = load_skill_config(skill_dir, search_dirs=search_dirs)
    desired_labels = list(skill_cfg.get("default_labels") or ["ai-created"])
    bug_label = str((skill_cfg.get("label_map") or {}).get("bug") or "bug")
    if bug_label not in desired_labels:
        desired_labels.append(bug_label)
    labels = _intersect_labels(repo_slug, desired_labels, gh)

    def _create(body_path: str) -> subprocess.CompletedProcess[str]:
        cmd = ["issue", "create", "--repo", repo_slug, "--title", masked_title, "--body-file", body_path]
        for lbl in labels:
            cmd.extend(["--label", lbl])
        return gh(cmd)

    proc = _with_temp_body_file(masked_body, _create)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "gh issue create failed").strip()
        bug = store_tool_bugs.create_tool_bug(
            **common, target_repo=repo_slug, status="failed",
            auto_fix_requested=auto_fix_requested, error=err,
        )
        return {"tool_bug": bug, "action": "failed", "repo_source": repo_source, "error": err}

    created_url = (proc.stdout or "").strip().splitlines()[-1].strip() if (proc.stdout or "").strip() else ""
    issue_num_val: int | None = None
    issue_ref_val = ""
    if created_url:
        m = _GH_ISSUE_URL_RE.search(created_url)
        if m:
            created_url = m.group(0)
            issue_num_val = int(m.group(2))
            issue_ref_val = f"github:{m.group(1)}#{issue_num_val}"

    bug = store_tool_bugs.create_tool_bug(
        **common, target_repo=repo_slug, status="filed",
        issue_url=created_url, issue_number=issue_num_val, issue_ref=issue_ref_val,
        auto_fix_requested=auto_fix_requested,
    )
    af_result = trigger_auto_fix(bug["id"], dry_run=False, spawn_fn=spawn_fn, db=db) if (auto_fix_requested and issue_ref_val) else None
    if af_result is not None:
        bug = af_result["tool_bug"]
    return {
        "tool_bug": bug, "action": "filed", "repo_source": repo_source,
        "labels": labels, "auto_fix": af_result,
    }
