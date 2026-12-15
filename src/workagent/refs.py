"""Issue/PR link parsing and fetching via jira/gh/glab.

Supported inputs:
  - Jira key:          IPG-980 or jira:IPG-980 (issue_key() emits the prefixed form)
  - Jira URL:          https://tribe.jibit.cloud/browse/IPG-980
  - GitHub issue URL:  https://github.com/OWNER/REPO/issues/22
  - GitHub PR URL:     https://github.com/OWNER/REPO/pull/33
  - GitLab issue URL:  https://<host>/GROUP/REPO/-/issues/430
  - GitLab MR URL:     https://<host>/GROUP/REPO/-/merge_requests/55
  - Shorthand:         OWNER/REPO#22 (GitHub issue/PR number)
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, urlparse

from .errors import HarnessError, run_cmd

_GITHUB_ISSUE = re.compile(r"^https?://github\.com/([^/]+/[^/]+)/issues/(\d+)/*$")
_GITHUB_PR = re.compile(r"^https?://github\.com/([^/]+/[^/]+)/pull/(\d+)/*$")
_GITLAB_ISSUE = re.compile(r"^https?://([^/]+)/(.+)/-/issues/(\d+)/*$")
_GITLAB_MR = re.compile(r"^https?://([^/]+)/(.+)/-/merge_requests/(\d+)/*$")
_JIRA_URL = re.compile(r"^https?://[^/]+/browse/([A-Z][A-Z0-9_]*-\d+)/*$")
_JIRA_KEY = re.compile(r"^(?:jira:)?([A-Z][A-Z0-9_]*-\d+)$")
_SHORTHAND = re.compile(r"^(?:github:)?([^/\s]+/[^/\s#]+)#(\d+)$")

#: Short timeout for status-table host calls (Dashboard polls every 15s;
#: a hung gh at the 60s default stalls every row sequentially).
#: Overridable via WORKAGENT_STATUS_TIMEOUT (seconds; unset/invalid → 12).
def _status_timeout() -> int:
    """Host-CLI per-call timeout (default 12s; WORKAGENT_STATUS_TIMEOUT)."""
    import os
    raw = str(os.environ.get("WORKAGENT_STATUS_TIMEOUT", "")).strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            pass
        else:
            if value > 0:
                return value
    return 12


STATUS_TIMEOUT = _status_timeout()
def parse_ref(ref: str) -> dict:
    """Parse an issue/PR ref into {kind, tool, repo, number, url}."""
    m = _JIRA_URL.match(ref)
    if m:
        return {"kind": "issue", "tool": "jira", "repo": "", "number": m.group(1), "url": ref}
    m = _JIRA_KEY.match(ref)
    if m:
        return {"kind": "issue", "tool": "jira", "repo": "", "number": m.group(1), "url": ref}
    m = _GITHUB_ISSUE.match(ref)
    if m:
        return {"kind": "issue", "tool": "gh", "repo": m.group(1), "number": m.group(2), "url": ref}
    m = _GITHUB_PR.match(ref)
    if m:
        return {"kind": "pr", "tool": "gh", "repo": m.group(1), "number": m.group(2), "url": ref}
    m = _GITLAB_ISSUE.match(ref)
    if m:
        return {"kind": "issue", "tool": "glab", "repo": m.group(2), "number": m.group(3), "url": ref}
    m = _GITLAB_MR.match(ref)
    if m:
        return {"kind": "mr", "tool": "glab", "repo": m.group(2), "number": m.group(3), "url": ref}
    m = _SHORTHAND.match(ref)
    if m:
        return {"kind": "issue_or_pr", "tool": "gh", "repo": m.group(1), "number": m.group(2), "url": ref}
    # Bare number: GitHub issue/PR in cwd repo context
    if re.fullmatch(r"\d+", ref):
        return {"kind": "issue_or_pr", "tool": "gh", "repo": "", "number": ref, "url": ref}
    raise HarnessError(
        f"cannot parse issue/PR ref: {ref}\n"
        "  Supported: Jira key/URL, GitHub issue/PR URL, GitLab issue/MR URL, OWNER/REPO#NUM, or a bare number",
        exit_code=2,
    )


_KEY_REPO_SEP = "@"


def slugify_repo(name: str) -> str:
    """Slug a repo/checkout name for use as a key suffix (branch-slug rule)."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (name or "").lower()).strip("-")
    return re.sub(r"-{2,}", "-", slug)


def _adf_text(node) -> str:
    """Best-effort plain text from a Jira ADF description node/dict."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_adf_text(n) for n in node)
    if isinstance(node, dict):
        if node.get("type") == "text":
            return str(node.get("text", ""))
        parts = [_adf_text(node.get("content", []))]
        if node.get("type") == "hardBreak":
            return "\n"
        text = "".join(parts)
        if node.get("type") in ("paragraph", "heading", "blockquote"):
            return text + "\n"
        if node.get("type") == "listItem":
            return "- " + text + "\n"
        return text
    return str(node)


def issue_key(parsed: dict, repo: str = "") -> str:
    """Stable key for links.json, e.g. 'jira:IPG-980' or 'github:owner/repo#22'.

    Jira keys take an optional repo suffix — ``jira:IPG-980@saman-ipg`` —
    so one issue can fan out to one worktree per repo. The suffix is a
    branch-style slug of the repo/checkout name. GitHub/GitLab keys already
    embed the repo, so *repo* is ignored for them.
    """
    if parsed["tool"] == "jira":
        base = f"jira:{parsed['number']}"
        suffix = slugify_repo(Path(repo).name if "/" in repo else repo) if repo else ""
        return f"{base}{_KEY_REPO_SEP}{suffix}" if suffix else base
    host = "gitlab" if parsed["tool"] == "glab" else "github"
    r = parsed["repo"] or "local"
    return f"{host}:{r}#{parsed['number']}"


def related_issue_key(parsed: dict, repo: str = "") -> str:
    """Child worktree key for a related repo: always appends ``@<slug>``.

    Jira keys delegate to :func:`issue_key` (which already appends ``@<slug>``).
    GitHub/GitLab keys append ``@<slug>`` to ``issue_key(parsed)`` so related
    repos do not collide with the parent issue's key.
    """
    if parsed["tool"] == "jira":
        return issue_key(parsed, repo)
    base = issue_key(parsed)
    suffix = slugify_repo(Path(repo).name if ("/" in repo or "\\" in repo) else repo) if repo else ""
    return f"{base}{_KEY_REPO_SEP}{suffix}" if suffix else base


def branch_key(branch: str, repo: "str | Path" = "") -> str:
    """Worktree ref key for a PR/MR-initiated branch: ``<branch>@<repo-slug>``."""
    r = str(repo or "")
    name = Path(r).name if ("/" in r or "\\" in r) else r
    suffix = slugify_repo(name) if name else ""
    return f"{branch}{_KEY_REPO_SEP}{suffix}" if (branch and suffix) else branch


def split_issue_key(key: str) -> tuple[str, str | None]:
    """Split a link key into ``(base_key, repo_suffix | None)``."""
    host, _, ident = key.partition(":")
    if host not in ("jira", "github", "gitlab") or not ident or _KEY_REPO_SEP not in ident:
        return key, None
    issue, _, suffix = ident.rpartition(_KEY_REPO_SEP)
    if not issue or not suffix:
        return key, None
    return f"{host}:{issue}", suffix

def matching_issue_keys(want: str, links: dict) -> list[str]:
    """Keys in *links* for issue *want* (exact hit, else bare/suffixed kin).

    Dual-resolve: a suffixed query also matches its bare legacy row and
    vice versa, so pre-suffix worktrees keep resolving.
    """
    if want in links:
        return [want]
    base, _ = split_issue_key(want)
    kin = [k for k in links
           if k == base or split_issue_key(k)[0] == base]
    if base in kin:
        kin.sort(key=lambda k: (k != base, k))
    else:
        kin.sort()
    return kin


_JIRA_CONFIGS = (
    Path.home() / ".config" / ".jira" / ".config.yml",
    Path.home() / ".config" / "jira-cli" / "config.json",
    Path.home() / ".jira-cli.json",
)


def _jira_site_from_yaml(path: Path) -> str | None:
    """Extract `server:` from the new jira CLI YAML config (no yaml dep)."""
    try:
        for line in path.read_text().splitlines():
            m = re.match(r"\s*server\s*:\s*(\S+)", line)
            if m:
                return m.group(1).strip().strip("\"'").rstrip("/")
    except OSError:
        return None
    return None


def jira_site() -> str | None:
    """Base site URL from jira's config; None when unset/invalid.

    Prefers the new CLI YAML (`~/.config/.jira/.config.yml`, `server:` key),
    falls back to the legacy jira-cli JSON (`url` key).
    """
    yaml_site = _jira_site_from_yaml(_JIRA_CONFIGS[0])
    if yaml_site:
        return yaml_site
    for path in _JIRA_CONFIGS[1:]:
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        site = str(data.get("url") or "").strip().rstrip("/")
        if site:
            return site
    return None


def issue_url(key: str, stored: str | None = None) -> str | None:
    """Full issue URL for a session key; a stored http URL wins.

    jira:KEY[@repo] → <site>/browse/KEY (repo suffix stripped; site from
    jira config)
    github:r#N[@repo] → https://github.com/r/issues/N
    gitlab:…#N → None (the key does not carry the host)
    """
    if stored and stored.startswith("http"):
        return stored
    host, _, ident = key.partition(":")
    if host == "jira" and ident:
        ident = split_issue_key(key)[0].partition(":")[2] or ident
        site = jira_site()
        return f"{site}/browse/{ident}" if site else None
    if host == "github" and "#" in ident:
        ident = split_issue_key(key)[0].partition(":")[2] or ident
        repo, num = ident.rsplit("#", 1)
        if repo and repo != "local":
            return f"https://github.com/{repo}/issues/{num}"
    return None


def fetch_issue(parsed: dict) -> dict:
    """Return {title, body} for an issue ref via jira/gh/glab."""
    if parsed["tool"] == "jira":
        out = run_cmd("jira", "issue", "view", parsed["number"], "--raw")
        try:
            data = json.loads(out or "{}")
        except json.JSONDecodeError:
            raise HarnessError(f"cannot parse jira output for {parsed['number']}")
        fields = data.get("fields", data) if isinstance(data, dict) else {}
        if not isinstance(fields, dict):
            fields = {}
        summary = fields.get("summary", data.get("summary", "") if isinstance(data, dict) else "")
        desc = fields.get("description", "")
        if isinstance(desc, dict):
            desc = _adf_text(desc)
        return {"title": str(summary or ""), "body": str(desc or "")}
    if parsed["tool"] == "gh":
        target = parsed["url"] if parsed["repo"] else parsed["number"]
        args = ["gh", "issue", "view", target, "--json", "title,body"]
        if parsed["repo"] and parsed["kind"] == "issue_or_pr":
            args = ["gh", "issue", "view", parsed["number"], "--repo", parsed["repo"],
                    "--json", "title,body"]
        out = run_cmd(*args)
        try:
            data = json.loads(out or "{}")
        except json.JSONDecodeError:
            raise HarnessError(f"cannot parse gh output for {parsed['url']}")
        return {"title": data.get("title", ""), "body": data.get("body", "") or ""}
    # glab
    target = parsed["url"] if parsed["repo"] else parsed["number"]
    out = run_cmd("glab", "issue", "view", target, "-F", "json")
    try:
        data = json.loads(out or "{}")
        if isinstance(data, list):
            data = data[0] if data else {}
    except json.JSONDecodeError:
        raise HarnessError(f"cannot parse glab output for {parsed['url']}")
    return {"title": data.get("title", ""), "body": data.get("description", "") or ""}


_NOT_A_PULL_REQUEST = ("could not resolve to a pullrequest",
                       "no pull request", "not found", "404")


def pr_url_for_number(repo: str, number: str) -> str:
    """Canonical PR URL for a GitHub ``OWNER/REPO#NUM`` shorthand.

    Raises HarnessError (exit 2) when NUM is not a pull request — e.g. it
    names an issue instead (review needs a PR/MR URL; `start` from the
    issue is the fix), or when gh cannot resolve it. Transient gh
    failures (auth/network/rate-limit) surface raw instead of claiming
    the number is not a pull request.
    """
    try:
        out = run_cmd("gh", "pr", "view", number, "--repo", repo,
                      "--json", "url")
    except HarnessError as e:
        squashed = str(e).lower().replace(" ", "").replace("-", "")
        if not any(s.replace(" ", "").replace("-", "") in squashed
                   for s in _NOT_A_PULL_REQUEST):
            raise HarnessError(
                f"cannot resolve github:{repo}#{number} via gh ({e}).",
                exit_code=2,
            )
        raise HarnessError(
            f"github:{repo}#{number} is not a pull request ({e}).\n"
            f"  Pass the PR URL (https://github.com/{repo}/pull/NUM)"
            " or `start` from the issue first.",
            exit_code=2,
        )

def fetch_pr_info(parsed: dict, cwd: str | None = None) -> dict:
    """Return {title, head_ref, body, is_cross_repo, head_repo} for a PR/MR ref (best effort).

    ``cwd`` must be the repo dir so gh/glab resolve the right host/remote —
    without it glab fails with "Not a git repository" outside a checkout.
    """
    if parsed["tool"] == "gh":
        out = run_cmd(
            "gh", "pr", "view", parsed["url"], "--json",
            "title,headRefName,body,isCrossRepository,headRepository,headRepositoryOwner",
            cwd=cwd,
        )
        try:
            data = json.loads(out or "{}")
        except json.JSONDecodeError:
            raise HarnessError(f"cannot parse gh output for {parsed['url']}")
        head_repo_obj = data.get("headRepository") or {}
        head_repo = ""
        if isinstance(head_repo_obj, dict):
            head_repo = str(head_repo_obj.get("nameWithOwner") or "").strip()
            if not head_repo:
                owner = str(((data.get("headRepositoryOwner") or {}).get("login") or "")).strip()
                name = str(head_repo_obj.get("name") or "").strip()
                if owner and name:
                    head_repo = f"{owner}/{name}"
        return {"title": data.get("title", ""),
                "head_ref": data.get("headRefName", ""),
                "body": data.get("body", "") or "",
                "is_cross_repo": bool(data.get("isCrossRepository")),
                "head_repo": head_repo}
    out = run_cmd("glab", "mr", "view", parsed["url"], "-F", "json", cwd=cwd)
    try:
        data = json.loads(out or "{}")
    except json.JSONDecodeError:
        raise HarnessError(f"cannot parse glab output for {parsed['url']}")
    return {"title": data.get("title", ""),
            "head_ref": data.get("source_branch", ""),
            "body": data.get("description", "") or "",
            "is_cross_repo": False,
            "head_repo": ""}


def require_head_ref(parsed: dict, repo_dir, ref: str) -> tuple[dict, str]:
    """fetch_pr_info + missing-branch guard shared by start/review/sync.

    Returns (info, head_ref); raises HarnessError with the standard
    "git fetch origin … check gh/glab auth" hint when the source branch
    cannot be determined. `repo_dir` may be a Path or str.
    """
    pr_url = parsed["url"]
    cwd = str(repo_dir)
    try:
        info = fetch_pr_info(parsed, cwd=cwd)
    except HarnessError as e:
        raise HarnessError(
            f"could not determine the source branch for {pr_url}: {e}",
            exit_code=2,
        )
    head_ref = (info or {}).get("head_ref", "")
    if not head_ref:
        raise HarnessError(
            f"could not determine the source branch for {pr_url}.\n"
            f"  Run `git fetch origin` in {cwd} and check `gh`/`glab` auth for that host.",
            exit_code=2,
        )
    return info, head_ref


_ISSUE_URL_IN_TEXT = re.compile(
    r"https?://[^\s)>]+?(?:/browse/[A-Z][A-Z0-9_]*-\d+|/-/issues/\d+|/issues/\d+)"
)
_CLOSES_GH_ISSUE = re.compile(
    r"\b(?:closes|fixes|resolves)\s+#(\d+)\b", re.IGNORECASE
)
_JIRA_KEY_IN_TEXT = re.compile(r"\b([A-Z][A-Z0-9_]+-\d+)\b")
_JIRA_KEY_IN_BRANCH = re.compile(r"\b([a-zA-Z][a-zA-Z0-9_]+-\d+)\b")
_NON_ISSUE_PREFIXES = frozenset({
    "UTF", "SHA", "MD", "ISO", "HTTP", "HTTPS", "RFC", "CVE", "CWE",
    "TLS", "SSL", "AES", "RSA", "CRC", "IEEE", "ANSI", "POSIX", "ECMA",
    "PEP", "PSR", "JDK", "JRE", "ECDSA", "HSTS", "CORS", "UUID",
})


def derive_issue_url(head_ref: str, info: dict | None = None,
                     pr_parsed: dict | None = None) -> str:
    """Best-effort issue URL from a PR/MR branch name, title, or body.

    Returns ``""`` when no issue reference can be inferred.
    """
    title = str((info or {}).get("title") or "")
    body = str((info or {}).get("body") or "")
    for text in (body, title):
        m = _ISSUE_URL_IN_TEXT.search(text)
        if m:
            return m.group(0).rstrip(".,;:")
    if pr_parsed and pr_parsed.get("tool") == "gh" and pr_parsed.get("repo"):
        for text in (body, title):
            m = _CLOSES_GH_ISSUE.search(text)
            if m:
                url = issue_url(f"github:{pr_parsed['repo']}#{m.group(1)}")
                if url:
                    return url
    for text, pattern in (
        (head_ref or "", _JIRA_KEY_IN_BRANCH),
        (title, _JIRA_KEY_IN_TEXT),
        (body, _JIRA_KEY_IN_TEXT),
    ):
        for m in pattern.finditer(text):
            candidate = m.group(1).upper()
            if candidate.split("-", 1)[0] in _NON_ISSUE_PREFIXES:
                continue
            url = issue_url(f"jira:{candidate}")
            if url:
                return url
    return ""


def hostname(url: str) -> str:
    return urlparse(url).netloc.lower()


def pr_key(url: str) -> str:
    """Canonical PR/MR key for *url*: github:o/r#N or gitlab:host/g/r#N;
    "" when the URL is not a PR/MR."""
    m = _GITHUB_PR.match(url or "")
    if m:
        return f"github:{m.group(1)}#{m.group(2)}"
    m = _GITLAB_MR.match(url or "")
    if m:
        return f"gitlab:{m.group(1)}/{m.group(2)}#{m.group(3)}"
    return ""


def normalize_pr_url(url: str) -> str:
    """Linked-vs-candidate URL comparison: strip trailing slashes and a
    trailing `.git` (clone-URL paste / hand-added slash must still match)."""
    norm = (url or "").strip().rstrip("/")
    if norm.lower().endswith(".git"):
        norm = norm[:-4].rstrip("/")
    return norm


def fetch_open_prs(tool: str, cwd: str | None = None) -> list[dict]:
    """All open PRs/MRs of the repo at *cwd*, normalized.

    Returns [{number, title, branch, target_branch, updated, url,
    author, state:"OPEN"}] (author is the login string, "" when unknown —
    old glab output may lack author fields entirely). Raises HarnessError
    when the host CLI fails (caller decides).
    """
    if tool == "gh":
        out = run_cmd("gh", "pr", "list", "--state", "open", "--limit", "100",
                      "--json",
                      "number,title,headRefName,baseRefName,updatedAt,url,author",
                      cwd=cwd)
        try:
            data = json.loads(out or "[]")
        except json.JSONDecodeError:
            raise HarnessError("cannot parse gh pr list output")
        return [{"number": p["number"], "title": p.get("title", ""),
                 "branch": p.get("headRefName", ""),
                 "target_branch": p.get("baseRefName", ""),
                 "updated": p.get("updatedAt", ""), "url": p.get("url", ""),
                 "author": (p.get("author") or {}).get("login", ""),
                 "state": "OPEN"} for p in data]
    if tool == "glab":
        try:
            out = run_cmd("glab", "mr", "list", "--state", "opened", "-F", "json",
                          "--per-page", "100", cwd=cwd)
        except HarnessError:
            # glab ≥1.x mr list has no --state flag; it defaults to open MRs.
            out = run_cmd("glab", "mr", "list", "-F", "json",
                          "--per-page", "100", cwd=cwd)
        try:
            data = json.loads(out or "[]")
        except json.JSONDecodeError:
            raise HarnessError("cannot parse glab mr list output")
        return [{"number": m["iid"], "title": m.get("title", ""),
                 "branch": m.get("source_branch", ""),
                 "target_branch": m.get("target_branch", ""),
                 "updated": m.get("updated_at", ""),
                 "url": m.get("web_url", ""),
                 "author": (((m.get("author") or {})
                             if isinstance(m.get("author"), dict) else {})
                            .get("username", "")
                            or str(m.get("author", "") or "")),
                 "state": "OPEN"} for m in data]
    raise HarnessError(f"unsupported host CLI: {tool}")


# fail fast: cold gh under proxy takes ~30s, warm ~0.02s;
# the persistent pr_cache serves rows while gh is slow.
# (STATUS_TIMEOUT is defined once near the top of this module.)


def fetch_pr_list_for_branch(tool: str, branch: str, cwd: str | None = None,
                             timeout: int | None = None) -> list[dict]:
    """All PRs/MRs for a head branch (any state), normalized.

    Returns [{number, state, title, author, created_at, url, target_branch}]
    with state in open|merged/closed. `cwd` should be the repo path so
    gh/glab find the right host/remote. `timeout` bounds the host calls
    (status path passes STATUS_TIMEOUT); None keeps the run_cmd default.
    """
    if tool == "gh":
        out = run_cmd("gh", "pr", "list", "--head", branch, "--state", "all",
                      "--limit", "50", "--json",
                      "number,state,title,author,createdAt,url,baseRefName",
                      cwd=cwd, timeout=timeout or 60)
        try:
            data = json.loads(out or "[]")
        except json.JSONDecodeError:
            raise HarnessError("cannot parse gh pr list output")
        state_map = {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}
        return [{"number": p["number"], "state": state_map.get(p["state"], "open"),
                 "title": p.get("title", ""), "author": (p.get("author") or {}).get("login", ""),
                 "created_at": p.get("createdAt", ""), "url": p.get("url", ""),
                 "target_branch": p.get("baseRefName", "")} for p in data]
    out = run_cmd("glab", "mr", "list", "--source-branch", branch, "--all", "-F", "json",
                  cwd=cwd, timeout=timeout or 60)
    try:
        data = json.loads(out or "[]")
    except json.JSONDecodeError:
        raise HarnessError("cannot parse glab mr list output")
    state_map = {"opened": "open", "merged": "merged", "closed": "closed"}
    return [{"number": m["iid"], "state": state_map.get(m["state"], "open"),
             "title": m.get("title", ""), "author": (m.get("author") or {}).get("username", ""),
             "created_at": m.get("created_at", ""), "url": m.get("web_url", ""),
             "target_branch": m.get("target_branch", "")} for m in data]



def fetch_pr_by_url(pr_url: str, cwd: str | None = None,
                    timeout: int | None = None) -> tuple[dict | None, str | None]:
    """Fetch a single PR/MR by URL, normalized to the ``fetch_pr_list_for_branch`` shape.

    Returns ``(pr_dict, tool)`` or ``(None, None)`` when *pr_url* is not a
    GitHub PR or GitLab MR URL. Raises ``HarnessError`` on host CLI failure.
    """
    if _GITHUB_PR.match(pr_url or ""):
        out = run_cmd(
            "gh", "pr", "view", pr_url, "--json",
            "number,state,title,author,createdAt,url,baseRefName",
            cwd=cwd, timeout=timeout or 60,
        )
        try:
            p = json.loads(out or "{}")
        except json.JSONDecodeError:
            raise HarnessError(f"cannot parse gh output for {pr_url}")
        if not isinstance(p, dict) or p.get("number") is None:
            return None, "gh"
        state_map = {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}
        return {
            "number": p["number"],
            "state": state_map.get(str(p.get("state") or "").upper(), "open"),
            "title": p.get("title", ""),
            "author": (p.get("author") or {}).get("login", ""),
            "created_at": p.get("createdAt", ""),
            "url": p.get("url", "") or pr_url,
            "target_branch": p.get("baseRefName", ""),
        }, "gh"
    if _GITLAB_MR.match(pr_url or ""):
        out = run_cmd("glab", "mr", "view", pr_url, "-F", "json",
                      cwd=cwd, timeout=timeout or 60)
        try:
            m = json.loads(out or "{}")
        except json.JSONDecodeError:
            raise HarnessError(f"cannot parse glab output for {pr_url}")
        if not isinstance(m, dict) or m.get("iid") is None:
            return None, "glab"
        state_map = {"opened": "open", "merged": "merged", "closed": "closed"}
        author = m.get("author") or {}
        author_name = author.get("username", "") if isinstance(author, dict) else str(author or "")
        return {
            "number": m["iid"],
            "state": state_map.get(str(m.get("state") or "").lower(), "open"),
            "title": m.get("title", ""),
            "author": author_name,
            "created_at": m.get("created_at", ""),
            "url": m.get("web_url", "") or pr_url,
            "target_branch": m.get("target_branch", ""),
        }, "glab"
    return None, None


def fetch_pr_merge_state(pr_url: str, cwd: str | None = None) -> dict:
    """Fresh {state, mergeable} for a PR/MR URL; raises HarnessError on failure.

    GitHub: state in OPEN|MERGED|CLOSED, mergeable in MERGEABLE|CONFLICTING|UNKNOWN.
    GitLab: state in opened|merged|closed (+ detailed_merge_status / has_conflicts).
    A deleted/missing PR (404) surfaces as HarnessError with "404"/"not found"
    in the message so callers can keep the remote branch and the link.
    """
    m = _GITHUB_PR.match(pr_url or "")
    if m:
        out = run_cmd("gh", "pr", "view", pr_url, "--json",
                      "state,mergeable,mergeStateStatus,autoMergeRequest", cwd=cwd)
        try:
            data = json.loads(out or "{}")
        except json.JSONDecodeError:
            raise HarnessError(f"cannot parse gh output for {pr_url}")
        auto = data.get("autoMergeRequest") or {}
        return {"state": str(data.get("state") or ""),
                "mergeable": str(data.get("mergeable") or ""),
                "merge_state": str(data.get("mergeStateStatus") or ""),
                "squash": str(auto.get("mergeMethod") or "").upper() == "SQUASH"}
    m = _GITLAB_MR.match(pr_url or "")
    if m:
        # -F json: without it glab prints human text and the JSON parse
        out = run_cmd("glab", "mr", "view", pr_url, "-F", "json", cwd=cwd)
        try:
            data = json.loads(out or "{}")
        except json.JSONDecodeError:
            raise HarnessError(f"cannot parse glab output for {pr_url}")
        return {"state": str(data.get("state") or ""),
                "mergeable": str(data.get("detailed_merge_status") or ""),
                "merge_state": "conflicts" if data.get("has_conflicts") else "",
                "squash": bool(data.get("squash"))}
    raise HarnessError(f"not a PR/MR URL: {pr_url}")


def latest_pr(prs: list[dict]) -> dict | None:
    """Most recent PR by creation date, or None."""
    if not prs:
        return None
    return max(prs, key=lambda p: p.get("created_at", ""))


def pick_branch_pr(prs: list[dict]) -> dict | None:
    """PR/MR to act on for a source branch: latest open, else latest.

    A branch can source several PRs/MRs over time (closed superseded ones
    plus the live one). Only an open PR is live — prefer the newest open
    one. With no open PR, the latest (merged/closed) row still identifies
    the branch's fate for remote-branch deletion. Returns None for an
    empty list.
    """
    if not prs:
        return None
    live = [p for p in prs if (p.get("state") or "").lower() == "open"]
    pool = live or prs
    return max(pool, key=lambda p: p.get("created_at", ""))

from .refs_ci import (  # noqa: F401,E402
    _ci_gh,
    _ci_glab,
    fetch_ci,
    fetch_ci_details,
    fetch_ci_job_log,
    fetch_ci_status,
    populate_failing_check_logs,
)

from .refs_reviews import (  # noqa: F401,E402
    _bot_comment_resolved,
    _gh_bot_comment_resolved,
    _review_comments_gh,
    _review_comments_glab,
    fetch_pr_comment_stats,
    fetch_pr_review_details,
)
