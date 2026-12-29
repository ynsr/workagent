"""Shared AI harness prompt helpers: skill formatting and top context headers."""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_ISSUE_HEADER_RE = re.compile(r"^Issue:\s+(?:https?://\S+|[A-Za-z0-9_.:/#@-]+)\s+—\s+\S")
_PR_HEADER_RE = re.compile(r"^PR/MR:\s+https?://\S+\s+—\s+\S")
_NON_ISSUE_KEY_PREFIXES = ("pr:", "branch:", "msg:", "open:", "adhoc:", "flow:", "release:")


def _is_context_header_line(line: str) -> bool:
    return bool(_ISSUE_HEADER_RE.match(line) or _PR_HEADER_RE.match(line))


def is_gmd_harness(harness_name: str | None) -> bool:
    """Return True when *harness_name* (or the default harness) is Gemini Web (`gmd`)."""
    from .gmd_harness import GmdHarness

    name = (harness_name or "").strip().lower()
    if not name:
        try:
            from . import store
            name = (store.default_harness() or "").strip().lower()
        except Exception as exc:
            logger.debug("prompts: failed to read default harness: %s", exc)
            name = ""
    return name == GmdHarness.name


def skill_ref(skill_name: str, harness_name: str | None = None) -> str:
    """Format a skill reference: `@<name>` for `gmd`, `<name>` for other harnesses."""
    clean = (skill_name or "").strip().lstrip("@")
    if not clean:
        return ""
    return f"@{clean}" if is_gmd_harness(harness_name) else clean


def _clean_single_line(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return " ".join(text.split())


def format_context_header(
    *,
    issue_ref: str = "",
    issue_title: str = "",
    pr_url: str = "",
    pr_title: str = "",
) -> str:
    """Build the top-of-prompt Issue summary and PR/MR title header lines."""
    iref = _clean_single_line(issue_ref)
    ititle = _clean_single_line(issue_title)
    purl = _clean_single_line(pr_url)
    ptitle = _clean_single_line(pr_title)

    # Guard against bare keys echoed as title (e.g., fallback worktree key).
    if ititle and iref and ititle == iref:
        ititle = ""
    if ptitle and purl and ptitle == purl:
        ptitle = ""

    lines: list[str] = []
    if ititle:
        lines.append(f"Issue: {iref} — {ititle}" if iref else f"Issue: {ititle}")
    if ptitle:
        lines.append(f"PR/MR: {purl} — {ptitle}" if purl else f"PR/MR: {ptitle}")
    return "\n".join(lines)


def _split_leading_context(prompt: str) -> tuple[list[str], str]:
    """Split an existing leading Issue:/PR/MR: header block from *prompt*."""
    text = prompt or ""
    if not text:
        return [], ""
    lines = text.splitlines()
    header: list[str] = []
    idx = 0
    while idx < len(lines) and _is_context_header_line(lines[idx]):
        header.append(lines[idx])
        idx += 1
    if not header:
        return [], text
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    return header, "\n".join(lines[idx:])


def prepend_context_header(
    prompt: str,
    *,
    issue_ref: str = "",
    issue_title: str = "",
    pr_url: str = "",
    pr_title: str = "",
) -> str:
    """Prepend Issue summary and PR/MR title lines to *prompt* idempotently."""
    existing_lines, rest = _split_leading_context(prompt)
    has_issue = any(ln.startswith("Issue: ") for ln in existing_lines)
    has_pr = any(ln.startswith("PR/MR: ") for ln in existing_lines)

    new_header = format_context_header(
        issue_ref="" if has_issue else issue_ref,
        issue_title="" if has_issue else issue_title,
        pr_url="" if has_pr else pr_url,
        pr_title="" if has_pr else pr_title,
    )
    if not new_header:
        return prompt

    new_lines = new_header.splitlines()
    merged: list[str] = []
    # Keep Issue line(s) before PR/MR line(s) at the very top.
    for prefix in ("Issue: ", "PR/MR: "):
        for ln in existing_lines:
            if ln.startswith(prefix):
                merged.append(ln)
        for ln in new_lines:
            if ln.startswith(prefix):
                merged.append(ln)

    header_block = "\n".join(merged)
    if not rest:
        return header_block
    return f"{header_block}\n\n{rest}"


def _candidate_issue_ref(entry: dict, key: str) -> str:
    from . import refs

    for cand in (
        entry.get("issue_url"),
        entry.get("issue"),
        key,
    ):
        val = _clean_single_line(cand)
        if not val:
            continue
        if val.startswith(_NON_ISSUE_KEY_PREFIXES):
            continue
        if not val.startswith(("http://", "https://")):
            val = refs.split_issue_key(val)[0]
        if val.startswith("jira:"):
            return val.split(":", 1)[1]
        return val
    return ""


def _best_effort_fetch_issue_title(issue_ref: str) -> str:
    try:
        from . import refs
        parsed = refs.parse_ref(issue_ref)
        if parsed.get("kind") not in ("issue", "issue_or_pr"):
            return ""
        info = refs.fetch_issue(parsed)
        return _clean_single_line((info or {}).get("title"))
    except Exception as exc:
        logger.debug("prompts: live issue title fetch failed for %s: %s", issue_ref, exc)
        return ""


def _best_effort_fetch_pr_title(pr_url: str, repo: str = "") -> str:
    try:
        from . import refs
        parsed = refs.parse_ref(pr_url)
        if parsed.get("kind") not in ("pr", "mr"):
            return ""
        info = refs.fetch_pr_info(parsed, cwd=repo or None)
        return _clean_single_line((info or {}).get("title"))
    except Exception as exc:
        logger.debug("prompts: live PR/MR title fetch failed for %s: %s", pr_url, exc)
        return ""


def resolve_worktree_context(
    *,
    run_key: str | None = None,
    entry: dict | None = None,
    branch: str = "",
    repo: str = "",
    pr_url: str = "",
    issue_ref: str = "",
    issue_title: str = "",
    pr_title: str = "",
    allow_fetch: bool = True,
) -> dict[str, str]:
    """Resolve issue summary and PR/MR title from args, links, pr_cache, or live CLI."""
    from . import store

    key = _clean_single_line(run_key)
    loaded_entry: dict | None = dict(entry) if isinstance(entry, dict) else None
    link_exists = False
    if loaded_entry is None and key:
        try:
            links = store.load_links()
            if isinstance(links, dict) and key in links and isinstance(links[key], dict):
                loaded_entry = dict(links[key])
                link_exists = True
        except Exception as exc:
            logger.debug("prompts: store.load_links failed for %s: %s", key, exc)
            loaded_entry = None
    elif loaded_entry is not None and key:
        try:
            links = store.load_links()
            link_exists = isinstance(links, dict) and key in links
        except Exception as exc:
            logger.debug("prompts: store.load_links failed for %s: %s", key, exc)
            link_exists = False

    ent = loaded_entry or {}
    eff_branch = _clean_single_line(branch or ent.get("branch"))
    eff_repo = _clean_single_line(repo or ent.get("repo"))
    eff_issue_ref = _clean_single_line(issue_ref or _candidate_issue_ref(ent, key))
    eff_issue_title = _clean_single_line(issue_title or ent.get("issue_title"))
    eff_pr_url = _clean_single_line(pr_url or ent.get("pr_url"))
    eff_pr_title = _clean_single_line(pr_title or ent.get("pr_title"))

    if eff_branch and (not eff_pr_title or not eff_pr_url):
        try:
            cached = store.lookup_pr_cache(eff_branch, eff_repo)
        except Exception as exc:
            logger.debug("prompts: store.lookup_pr_cache failed for %s (%s): %s", eff_branch, eff_repo, exc)
            cached = None
        if isinstance(cached, dict):
            pr_obj = cached.get("pr")
            if isinstance(pr_obj, dict):
                if not eff_pr_url:
                    eff_pr_url = _clean_single_line(pr_obj.get("url"))
                if not eff_pr_title:
                    eff_pr_title = _clean_single_line(pr_obj.get("title"))

    if eff_issue_title and eff_issue_ref and eff_issue_title == eff_issue_ref:
        eff_issue_title = ""

    cache_updates: dict[str, str] = {}
    if allow_fetch:
        if not eff_issue_title and eff_issue_ref:
            fetched_issue = _best_effort_fetch_issue_title(eff_issue_ref)
            if fetched_issue:
                eff_issue_title = fetched_issue
                cache_updates["issue_title"] = fetched_issue
        if not eff_pr_title and eff_pr_url:
            fetched_pr = _best_effort_fetch_pr_title(eff_pr_url, eff_repo)
            if fetched_pr:
                eff_pr_title = fetched_pr
                cache_updates["pr_title"] = fetched_pr

    if cache_updates and link_exists and key:
        try:
            store.record_link(key, cache_updates)
        except Exception as exc:
            logger.debug("prompts: store.record_link failed for %s: %s", key, exc)

    return {
        "issue_ref": eff_issue_ref,
        "issue_title": eff_issue_title,
        "pr_url": eff_pr_url,
        "pr_title": eff_pr_title,
    }


def ensure_prompt_context(
    prompt: str,
    *,
    run_key: str | None = None,
    result: dict | None = None,
    worktree: str = "",
    fallback_dir: str = "",
    allow_fetch: bool = True,
) -> str:
    """Resolve worktree issue/PR titles and prepend the context header to *prompt*."""
    res = result if isinstance(result, dict) else {}
    key = _clean_single_line(run_key or res.get("key"))
    branch = _clean_single_line(res.get("branch"))
    pr_url = _clean_single_line(res.get("pr_url"))
    issue_ref = _clean_single_line(res.get("issue_ref"))
    issue_title = _clean_single_line(res.get("issue_title"))
    pr_title = _clean_single_line(res.get("pr_title"))
    repo = _clean_single_line(res.get("repo") or fallback_dir or worktree)

    if not any((key, branch, pr_url, issue_ref, issue_title, pr_title)):
        return prompt

    ctx = resolve_worktree_context(
        run_key=key or None,
        branch=branch,
        repo=repo,
        pr_url=pr_url,
        issue_ref=issue_ref,
        issue_title=issue_title,
        pr_title=pr_title,
        allow_fetch=allow_fetch,
    )
    return prepend_context_header(
        prompt,
        issue_ref=ctx["issue_ref"],
        issue_title=ctx["issue_title"],
        pr_url=ctx["pr_url"],
        pr_title=ctx["pr_title"],
    )


def orchestrator_capability_prompt(harness_name: str | None = None) -> str:
    """Compact directive enabling orchestrator capabilities for eligible sessions."""
    orch_skill = skill_ref("workagent-orchestrate", harness_name)
    return (
        f"Orchestrator capability: Use {orch_skill} whenever you need to file issues, "
        "spawn follow-up worktrees/flows/pipelines, or coordinate multi-step work."
    )


def ensure_orchestrator_prompt(prompt: str, harness_name: str | None = None) -> str:
    """Append the orchestrator capability directive idempotently."""
    text = prompt or ""
    if (
        "Orchestrator capability:" in text
        or "Use workagent-orchestrate" in text
        or "Use @workagent-orchestrate" in text
    ):
        return text
    directive = orchestrator_capability_prompt(harness_name)
    if not text.strip():
        return directive
    return f"{text.rstrip()}\n\n{directive}"
