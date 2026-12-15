# Fork PR & Multi-Remote Support — Design Spec (Issue #301)

**Date:** 2026-12-16  
**Issue:** https://github.com/ynsr/workagent/issues/301  
**Status:** Approved

## 1. Problem Statement

When a user works in a fork checkout (e.g., `origin` → `github:ynsr/GemBridge`, `upstream` → `github:mingzi206-gh/GemBridge`) and registers or reviews an upstream PR (`https://github.com/mingzi206-gh/GemBridge/pull/49`) with `--repo GemBridge`, `workagent start` / `review` fails with exit code 2:

```
error: tracker github:mingzi206-gh/GemBridge does not match repo remote (github:ynsr/GemBridge).
  Pass --repo with a repo linked to github:mingzi206-gh/GemBridge, or record github:ynsr/GemBridge instead.
```

Root cause: `trackers._guard_host_scoped_tracker` checks `tid` strictly against `default_tracker_for_repo(repo)`, which only reads `git remote get-url origin`.

Additionally:
- In the reverse direction (maintainer's `origin` is upstream, reviewing a contributor's fork PR), the tracker matches `origin`, but `gitwt._ensure_local_branch` fails trying to fetch `refs/heads/<head_ref>` from `origin` because the branch only exists on the contributor's fork (or `refs/pull/<N>/head`).
- Once a cross-repo PR is registered, `workagent status` runs `gh pr list --head <branch>` against `origin`, missing the upstream PR and leaving the row with empty state (`state=""`) and no live CI/review data.

## 2. Scope & Topologies

Two fork PR topologies are in scope:

| Topology | Local `origin` | PR URL lives on | Head branch lives on | Local branch name | Upstream tracking |
|---|---|---|---|---|---|
| **Topology A** (Contributor fork → Upstream PR/issue) | Fork (`ynsr/GemBridge`) | Upstream (`mingzi206-gh/GemBridge`) | `origin` (`ynsr/GemBridge`) | `head_ref` (unchanged) | `origin/<head_ref>` (unchanged) |
| **Topology B** (Maintainer upstream ← Contributor fork PR) | Upstream (`ynsr/GemBridge`) | Upstream (`ynsr/GemBridge`) | Contributor fork (`contrib/GemBridge`) | `pr/<N>--<head_ref>` | Unset (read-only PR ref) |

- **Multi-remote guard** is host-agnostic, so GitLab fork setups with an `upstream` remote work naturally for Topology A.
- **GitHub fork-parent fallback** (`gh repo view <origin> --json isFork,parent`) allows Topology A even when the local checkout has no `upstream` git remote configured (works for both upstream PRs and upstream issues).
- **Persistence**: Validated upstream tracker↔repo links are persisted in `tracker_repos` via `check_or_record`, so subsequent upstream PRs/issues auto-resolve without `--repo` (and prompt/require `--repo` if multiple repos are linked).
- **Out of scope**: Teaching `sync --merge` to merge `upstream/<default>` or `candidates` to scan `upstream` remotes (deferred).

## 3. Architecture & Component Design

### 3.1 Multi-Remote Helpers & Host-Scoped Guard (`repos.py`, `trackers.py`)
- `repos.all_remote_urls(path: Path) -> dict[str, str]`: parses `git -C <path> remote -v` fetch URLs, returning `{name: url}` with `origin` first if present (`{}` on error).
- `trackers.tracker_for_remote_url(url: str, tool: str | None = None) -> str`: shared URL→canonical tracker id helper extracted from `default_tracker_for_repo`.
- `trackers.all_trackers_for_repo(path: str | Path, tool: str | None = None) -> list[str]`: derives canonical trackers for all configured remotes (`origin` first, deduplicated).
- `trackers._github_fork_parent_tracker(origin_tid: str, repo: str) -> str`: runs `gh repo view <O/R> --json isFork,parent` (cwd=`repo`, soft-fails to `""`); returns `github:<parent.owner.login>/<parent.name>` when `isFork` is true.
- `trackers._guard_host_scoped_tracker(tid: str, repo: str) -> None`:
  1. Compute `all_tids = all_trackers_for_repo(repo)`. Empty → return.
  2. If `tid` matches any entry in `all_tids` (case-insensitive) → allow.
  3. Else if both `tid` and `all_tids[0]` start with `github:` and `_github_fork_parent_tracker(all_tids[0], repo).lower() == tid.lower()` → allow.
  4. Else raise `HarnessError(..., exit_code=2)` preserving the `tracker {tid} does not match repo remote ({derived}).` prefix and hinting to pass `--repo` or add an `upstream` remote.
- `trackers.default_repo_for_ref(issue_ref: str) -> str`:
  - Add **Rule 1c** right after Rule 1b (`_repo_by_exact_url`): `_repo_by_any_remote_url(host, repo_path)` checks `repos.all_remote_urls(Path(rp))` across registered repos for an exact `(host, path)` match, returning `""` on 0 or 2+ matches.

### 3.2 Fork PR Metadata & Direct URL Lookup (`refs.py`)
- `refs.fetch_pr_info(parsed, cwd=None)`: for `tool == "gh"`, expand `--json` to `title,headRefName,body,isCrossRepository,headRepository,headRepositoryOwner`. Return `is_cross_repo: bool` and `head_repo: str` (preferring `headRepository.nameWithOwner`, falling back to `headRepositoryOwner.login + "/" + headRepository.name`). Fully backward-compatible with payloads omitting the new fields.
- `refs.fetch_pr_by_url(pr_url: str, cwd: str | None = None, timeout: int | None = None) -> tuple[dict | None, str | None]`: fetches a single GitHub PR (`gh pr view <url> --json number,state,title,author,createdAt,url,baseRefName`) or GitLab MR (`glab mr view <url> -F json`) normalized to the exact dict shape returned by `fetch_pr_list_for_branch`.

### 3.3 Topology B Checkout & Review Refresh (`gitwt.py`, `sync.py`, `cli_review.py`, `cli_start.py`)
- `gitwt.start_worktree(..., pr_number: str | None = None, set_upstream: bool = True)`:
  - When `pr_number` is set and `refs/heads/<branch>` does not exist locally, `_ensure_local_branch` fetches `git fetch origin +refs/pull/<pr_number>/head:refs/heads/<branch>`.
  - When `set_upstream=False`, skips `_ensure_upstream(result, base)` so upstream remains unset and accidental `git push` cannot push a contributor's branch to `origin`.
- `sync.pull_pr_ref(worktree: Path, pr_number: str) -> str`: fetches `origin refs/pull/<pr_number>/head` and fast-forwards or merges `FETCH_HEAD` into `HEAD` (returns `"up-to-date" | "fast-forward" | "merged"`).
- `cli_review._resolve_pr_checkout(repo_dir, parsed, info, head_ref) -> tuple[str, str | None, bool]`:
  - Returns `(f"pr/{parsed['number']}--{head_ref}", str(parsed["number"]), False)` when `parsed["tool"] == "gh"` and `info["is_cross_repo"]` and `info["head_repo"]` differs from `default_tracker_for_repo(repo_dir)` (Topology B).
  - Otherwise returns `(head_ref, None, True)` (Topology A / same-repo / GitLab).
- Wired into `cli_start._start_from_pr`, `cli_review.auto_register_pr_worktree`, and `cli_review.review` (including `pull_pr_ref` on Topology B worktree reuse).

### 3.4 Cross-Repo Live PR Lookup in `status` (`cli_status.py`)
- `_is_cross_repo_pr(repo: str, pr_url: str) -> bool`: True when `pr_url` parses as a PR/MR whose canonical tracker id differs (case-insensitively) from `default_tracker_for_repo(repo)`.
- `_query_pr(repo: str, branch: str, pr_url: str = "")`: when `pr_url` is cross-repo, calls `refs.fetch_pr_by_url(pr_url, cwd=repo, timeout=refs.STATUS_TIMEOUT)` directly instead of `fetch_pr_list_for_branch`. Same-repo / absent `pr_url` keeps the existing path unchanged.

## 4. Testing Strategy
- Unit & integration tests (all offline/isolated using `tmp_path` and real `git init` repos):
  - `tests/test_repos.py`: `all_remote_urls` ordering and error handling.
  - `tests/test_trackers.py`: multi-remote guard (GitHub & GitLab, case-insensitivity), GitHub `isFork,parent` fallback, unrelated-repo rejection, `tracker_repos` persistence, Rule 1c prefill & ambiguity.
  - `tests/test_refs.py`: `fetch_pr_info` fork fields + legacy compatibility, `fetch_pr_by_url` GitHub & GitLab.
  - `tests/test_gitwt.py` & `tests/test_sync.py`: `refs/pull/<N>/head` materialization, unset upstream, `pull_pr_ref` up-to-date & fast-forward.
  - `tests/test_cli_start.py` & `tests/test_cli_review.py`: Topology A & B end-to-end registration/review + Topology B reuse refresh.
  - `tests/test_cli_status.py`: cross-repo `pr_url` live lookup vs same-repo list lookup.
