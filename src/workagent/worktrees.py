"""Worktree identity: unique by ref key, branch name, and path."""
from __future__ import annotations

import time
from pathlib import Path

from . import pick as _pick
from . import refs, store
from .cli_core import eprint
from .errors import HarnessError


def _norm_path(p: str) -> str:
    from .store_sqlite import _norm
    return _norm(p)


def recorded_key(worktree: str, branch: str, links: dict, repo: str = "") -> str | None:
    """Link key already recording this worktree/branch, else None.

    Branch is the worktree identity *within one repo* (exact match first,
    mirroring UNIQUE (repo_key, branch)); the normalized path is the
    fallback. A branch name alone is not unique across repos (e.g.
    feat/IPG-1002--x in both projectx and ipg-commons), so a branch hit
    only counts when the recorded repo matches ``repo`` — or when either
    side has no repo recorded (legacy rows, path fallback). Reusing the
    recorded row keeps review from inserting a second row for the same
    path/(repo, branch) (which collides on the UNIQUE keys).
    """
    want_repo = _norm_path(repo)
    for k, v in links.items():
        if isinstance(v, dict) and branch and branch == (v.get("branch", "") or ""):
            recorded_repo = _norm_path(v.get("repo", "") or "")
            if want_repo and recorded_repo and want_repo != recorded_repo:
                continue
            return k
    want = _norm_path(worktree)
    if want:
        for k, v in links.items():
            if isinstance(v, dict) and want == _norm_path(v.get("worktree", "") or ""):
                rec_branch = v.get("branch", "") or ""
                if branch and rec_branch and branch != rec_branch:
                    continue
                recorded_repo = _norm_path(v.get("repo", "") or "")
                if want_repo and recorded_repo and want_repo != recorded_repo:
                    continue
                return k
    return None


def resolve_worktree(ref: str, links: dict) -> str | list[str] | None:
    """Resolve ref to a worktree key via key, branch, or path.

    Exact ref key first, then parseable issue/PR refs, then branch-name
    match, then path match, then substring over keys/branches/paths.
    Returns the key, a list on ambiguity, or None.
    """
    if not ref or not ref.strip():
        return None
    if ref in links:
        return ref
    norm_ref = refs.normalize_pr_url(ref)
    if norm_ref:
        url_hits = [k for k, v in links.items()
                    if isinstance(v, dict)
                    and (refs.normalize_pr_url(str(v.get("issue_url", "") or "")) == norm_ref
                         or refs.normalize_pr_url(str(v.get("pr_url", "") or "")) == norm_ref)
                    and v.get("worktree")]
        if len(url_hits) == 1:
            # A stored issue_url/pr_url match wins outright: the substring scan
            # (bare "69" matching "IPG-1069", "69" in branch slugs, ...)
            # must not dilute it into an ambiguous list (flow #71, #188).
            return url_hits[0]
        if len(url_hits) > 1:
            return sorted(url_hits)
        norm_ref = refs.normalize_pr_url(ref) if ref.startswith("http") else ""
        pr_hits = [k for k, v in links.items()
                   if isinstance(v, dict) and v.get("worktree")
                   and (v.get("pr_url") == ref
                        or (norm_ref and v.get("pr_url")
                            and refs.normalize_pr_url(str(v["pr_url"])) == norm_ref))]
        if len(pr_hits) == 1:
            return pr_hits[0]
    try:
        parsed = refs.parse_ref(ref)
    except HarnessError:
        parsed = None
    needle = ref
    exact: str | None = None
    if parsed is not None:
        key = refs.issue_key(parsed)
        pr_key = f"pr:{parsed['url']}" if parsed.get("repo") else key
        if key in links:
            exact = key
        elif pr_key in links:
            exact = pr_key
        else:
            kin = [k for k in refs.matching_issue_keys(key, links)
                   if (links.get(k) or {}).get("worktree")]
            if len(kin) == 1:
                exact = kin[0]
            elif kin:
                return sorted(kin)
        if parsed.get("repo"):
            # Host-scoped GitHub/GitLab refs carry a bare numeric issue/PR
            # number (e.g. "11"). Falling through to substring matching on
            # that bare number collides with unrelated worktrees across other
            # trackers/repos (e.g. jira:IPG-1146@projectx; issue #312).
            return exact
        needle = parsed.get("number", "") or ref
    for k, v in links.items():
        if needle and needle == (v.get("branch", "") or ""):
            return k
    if needle:
        want = _norm_path(needle)
        for k, v in links.items():
            if want and want == _norm_path(v.get("worktree", "") or ""):
                return k
    matches: list[str] = []
    if needle:
        matches = [k for k, v in links.items()
                   if needle in k
                   or needle in (v.get("worktree", "") or "")
                   or needle in (v.get("branch", "") or "")]
        if not matches:
            bare = needle.split("/")[-1].split("--")[0].strip()
            if bare and bare != needle:
                matches = [k for k, v in links.items()
                           if bare in k
                           or bare in (v.get("worktree", "") or "")
                           or bare in (v.get("branch", "") or "")]
    if exact is not None and exact not in matches:
        matches = [exact, *matches]
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    if exact is not None:
        exact_entry = links.get(exact, {}) or {}
        stored_urls = {refs.normalize_pr_url(str(exact_entry.get("issue_url", "") or "")),
                       refs.normalize_pr_url(str(exact_entry.get("pr_url", "") or ""))} - {""}
        cand_urls = ({norm_ref} if norm_ref else set()) | (
            {refs.normalize_pr_url(str(parsed.get("url", "") or ""))} - {""} if parsed else set()
        )
        if stored_urls & cand_urls:
            # The canonical row's own stored issue_url/pr_url confirms this URL ref:
            # hand it back instead of the ambiguous substring list (flow #71, #188).
            return exact
    return matches


class NoLinkedState(HarnessError):
    """Raised when a ref matches no linked worktree (cli maps to _fail)."""

    def __init__(self, msg: str):
        super().__init__(msg, exit_code=2)


def resolve_any(ref: str, links: dict) -> tuple[str, dict, dict | None]:
    """Resolve *ref* to (key, entry, parsed): linked worktree first, else parse.

    Shared by cd/open/cleanup/sync/status-detail preambles. Raises
    NoLinkedState when neither resolution succeeds; `parsed` is None when
    the ref is a pure worktree ref (key/branch/path), else the parse_ref
    dict. Callers needing "PR/MR-only" still check parsed["kind"].
    """
    resolved = resolve_worktree(ref, links)
    if resolved is not None:
        key = pick_worktree(ref, resolved, links)
        entry = links.get(key, {})
        try:
            parsed = refs.parse_ref(ref)
        except HarnessError:
            parsed = None
        return key, entry, parsed
    try:
        parsed = refs.parse_ref(ref)
    except HarnessError:
        raise NoLinkedState(f"no linked state for {ref}")
    return "", {}, parsed


def pick_worktree(ref: str, resolved: str | list[str], links: dict | None = None) -> str:
    """Disambiguate multiple fuzzy matches interactively."""
    import sys

    from .cli import _fail, EXIT_USAGE
    if isinstance(resolved, str):
        return resolved
    if not ref or not ref.strip() or not resolved:
        _fail(f"no linked state for {ref}", EXIT_USAGE)
    if not sys.stdin.isatty():
        _fail(f"ambiguous ref {ref!r} matches: {', '.join(resolved)}.\n"
              "  Re-run with the exact worktree key.", EXIT_USAGE)
    options = [(k, (links or {}).get(k, {}).get("branch", "")) for k in resolved]
    idx = _pick.pick(f"multiple worktrees match {ref!r}:", options)
    if idx is None:
        _fail("aborted", EXIT_USAGE)
    return resolved[idx]


def effective_repo_for_entry(entry: dict, default: Path | None = None) -> Path | None:
    """Authoritative main repo for a link entry.

    A live worktree resolves via ``--git-common-dir`` to its real main
    checkout, which wins over the recorded ``repo`` (links created while
    the server cwd was an unrelated checkout record the wrong repo).
    Falls back to *default* (or the recorded repo) when no worktree.
    """
    from . import repos
    wt = (entry.get("worktree", "") or "")
    if wt and Path(wt).expanduser().is_dir():
        try:
            return repos.main_repo_root(Path(wt).expanduser())
        except HarnessError:
            pass
    rec = (entry.get("repo", "") or "")
    if rec:
        return Path(rec).expanduser()
    return default


def is_valid_worktree(path: str) -> bool:
    """True when path exists and is a live git worktree."""
    from .errors import run_cmd
    p = Path(path).expanduser()
    if not path or not p.is_dir():
        return False
    if run_cmd("git", "-C", str(p), "rev-parse", "--git-common-dir",
               check=False) is None:
        return False
    common = run_cmd("git", "-C", str(p), "rev-parse",
                     "--path-format=absolute", "--git-common-dir",
                     check=False)
    if not common:
        return False
    out = run_cmd("git", "-C", str(p), "worktree", "list", "--porcelain",
                  check=False) or ""
    want = str(p.resolve())
    listed = [ln[9:] for ln in out.splitlines() if ln.startswith("worktree ")]
    return any(str(Path(x).resolve()) == want for x in listed)


def _repo_tool_for_pr_lookup(repo: str) -> str | None:
    """Host CLI for the live PR lookup (seam: tests stub this, not cli)."""
    from .cli import _repo_tool
    return _repo_tool(repo)


def _sleep_for_pr_retry(secs: float) -> None:
    """Sleep seam: tests stub this, keeps the retry offline."""
    time.sleep(secs)


# Substrings marking a host-CLI failure as transient (timeout/proxy/TLS/
# DNS/connection blips — issue #60). Anything else (bad auth, unparsable
# output, unsupported tool) is permanent: fail fast, no retry.
_TRANSIENT_PR_ERRORS = ("timed out", "timeout", "timedout", "connection",
                        "connect", "tls", "ssl", "dns", "proxy", "reset",
                        "refused", "unreachable", "temporar", "econn",
                        "socket", "network", ": eof", "unexpected eof",
                        "broken pipe", "deadline exceeded", "stream error",
                        "502", "503", "504")


def _transient_pr_error(err: Exception) -> bool:
    msg = str(err).lower()
    return any(mark in msg for mark in _TRANSIENT_PR_ERRORS)


def worktree_pr_url(key: str, entry: dict, attempts: int = 3) -> str | None:
    """Recorded PR/MR URL; falls back to a live branch query.

    The live query retries transient host-CLI failures (cold gh under the
    egress proxy, TLS/DNS blips — issue #60): the first success stamps
    pr_url and wins. Permanent failures (bad auth, unparsable output)
    return None on the first attempt — no 3x timeout penalty. A persistent
    transient failure still returns None, with the last error echoed so
    the caller's "no recorded PR/MR" is not mystery. Genuinely PR-less
    branches return None fast (empty list, first try). Non-HarnessError
    crashes (malformed payload, OSError) also resolve to None so
    review --all skips the worktree instead of crashing.
    """
    if entry.get("pr_url"):
        return entry["pr_url"]
    repo = entry.get("repo", "")
    branch = entry.get("branch", "")
    if not (repo and branch and Path(repo).exists()):
        return None
    tool = _repo_tool_for_pr_lookup(repo)
    if not tool:
        return None
    last_err: Exception | None = None
    pr = None
    total = max(1, attempts)
    for attempt in range(total):
        try:
            pr = refs.latest_pr(refs.fetch_pr_list_for_branch(tool, branch, cwd=repo))
        except HarnessError as e:
            last_err = e
            if not _transient_pr_error(e):
                break
            if attempt + 1 < total:
                _sleep_for_pr_retry(0.5 * (2 ** attempt))
            continue
        except Exception as e:  # noqa: BLE001 — best-effort lookup; skip, don't crash
            last_err = e
            break
        last_err = None
        break
    if last_err is not None:
        eprint(f"note: live PR lookup for branch {branch!r} failed: {last_err}")
        return None
    if pr:
        store.record_link(key, {"pr_url": pr["url"]})
        return pr["url"]
    return None
