# Fork PR & Multi-Remote Support Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allow `workagent start`, `review`, `auto_register_pr_worktree`, and `status` to seamlessly handle both contributor-fork → upstream PRs (Topology A) and maintainer-upstream ← contributor-fork PRs (Topology B).

**Architecture:** Extend `repos.py` and `trackers.py` to inspect all configured local git remotes (with a read-only GitHub `isFork,parent` fallback), expand `refs.py` to return fork metadata and fetch PRs by URL, add `refs/pull/<N>/head` checkout & unset-upstream support to `gitwt.py` and `sync.py`, wire Topology A/B resolution into `cli_review.py` and `cli_start.py`, and route cross-repo `status` PR lookups through `fetch_pr_by_url`.

**Tech Stack:** Python 3.10+, Typer, pytest, git, `gh` / `glab` CLIs.

**Spec:** `docs/superpowers/specs/2026-12-16-fork-pr-multi-remote-design.md`

## Global Constraints
- Python `>=3.10`, run tests via `uv run pytest`.
- All tests must be strictly offline and isolated (`tmp_path`, `isolated_config`, real `git init` repos, mocked `gh`/`glab`).
- Keep `gitwt.start_worktree` backward-compatible when called with default kwargs (`pr_number=None, set_upstream=True`) so existing monkeypatches do not break.
- Preserve `"does not match repo remote"` in `_guard_host_scoped_tracker` error messages.
- Append-only `CHANGELOG.md` edit under `## Unreleased`, ≤150 chars, ending with `[301]`.

## Review Focus
- Case-insensitive GitHub/GitLab owner/repo comparison (e.g., `github:Ynsr/GemBridge` vs `github:ynsr/gembridge`).
- Contributor fork PR opened from `main` (`headRefName == "main"`) must never collide with local `main` (namespaced `pr/<N>--main`).
- Legacy `fetch_pr_info` mocks returning only `{title, headRefName, body}` must default safely to `is_cross_repo=False, head_repo=""`.
- `default_repo_for_ref` Rule 1c must return `""` when 2+ registered repos share the same `upstream` remote (no silent wrong pick).
- Topology B worktree reuse in `review` must refresh via `refs/pull/<N>/head` instead of failing on missing `origin/pr/<N>--<head>`.

---

### Task 1: Multi-Remote Helpers, Fork-Parent Guard & Rule 1c Prefill

**Files:**
- Modify: `src/workagent/repos.py:80-90`
- Modify: `src/workagent/trackers.py:20-110,179-260`
- Test: `tests/test_repos.py`, `tests/test_trackers.py`

**Interfaces:**
- Produces:
  - `repos.all_remote_urls(path: Path) -> dict[str, str]`
  - `trackers.tracker_for_remote_url(url: str, tool: str | None = None) -> str`
  - `trackers.all_trackers_for_repo(path: str | Path, tool: str | None = None) -> list[str]`
  - `trackers._github_fork_parent_tracker(origin_tid: str, repo: str) -> str`

- [ ] **Step 1: Write failing tests** in `tests/test_repos.py` (`all_remote_urls`) and `tests/test_trackers.py` (multi-remote guard, GitHub fork-parent fallback, unrelated-repo rejection, `tracker_repos` persistence, Rule 1c prefill & ambiguity).
- [ ] **Step 2: Run tests to verify failure**: `uv run pytest tests/test_repos.py tests/test_trackers.py -v`
- [ ] **Step 3: Implement** `repos.all_remote_urls`, `trackers.tracker_for_remote_url`, `trackers.all_trackers_for_repo`, `_github_fork_parent_tracker`, updated `_guard_host_scoped_tracker`, and `_repo_by_any_remote_url` (Rule 1c).
- [ ] **Step 4: Run tests to verify pass**: `uv run pytest tests/test_repos.py tests/test_trackers.py -v`

---

### Task 2: Fork PR Metadata (`fetch_pr_info`) & Direct PR-by-URL Lookup (`fetch_pr_by_url`)

**Files:**
- Modify: `src/workagent/refs.py:315-340,520-535`
- Test: `tests/test_refs.py`

**Interfaces:**
- Produces:
  - `refs.fetch_pr_info(parsed: dict, cwd: str | None = None) -> dict` (adds `is_cross_repo: bool`, `head_repo: str`)
  - `refs.fetch_pr_by_url(pr_url: str, cwd: str | None = None, timeout: int | None = None) -> tuple[dict | None, str | None]`

- [ ] **Step 1: Write failing tests** in `tests/test_refs.py` for `fetch_pr_info` fork fields + legacy payload compatibility, and `fetch_pr_by_url` for GitHub PRs and GitLab MRs.
- [ ] **Step 2: Run tests to verify failure**: `uv run pytest tests/test_refs.py -v`
- [ ] **Step 3: Implement** `fetch_pr_info` expansion and `fetch_pr_by_url` in `src/workagent/refs.py`.
- [ ] **Step 4: Run tests to verify pass**: `uv run pytest tests/test_refs.py -v`

---

### Task 3: `gitwt.start_worktree` Topology B Fetch/Upstream & `sync.pull_pr_ref`

**Files:**
- Modify: `src/workagent/gitwt.py:19-95`
- Modify: `src/workagent/sync.py:555-575`
- Test: `tests/test_gitwt.py`, `tests/test_sync.py`

**Interfaces:**
- Produces:
  - `gitwt.start_worktree(..., pr_number: str | None = None, set_upstream: bool = True) -> dict`
  - `sync.pull_pr_ref(worktree: Path, pr_number: str) -> str`

- [ ] **Step 1: Write failing tests** in `tests/test_gitwt.py` (`refs/pull/50/head` fetch, `set_upstream=False`) and `tests/test_sync.py` (`pull_pr_ref` up-to-date and fast-forward).
- [ ] **Step 2: Run tests to verify failure**: `uv run pytest tests/test_gitwt.py tests/test_sync.py -v`
- [ ] **Step 3: Implement** `pr_number`/`set_upstream` in `src/workagent/gitwt.py` and `pull_pr_ref` in `src/workagent/sync.py`.
- [ ] **Step 4: Run tests to verify pass**: `uv run pytest tests/test_gitwt.py tests/test_sync.py -v`

---

### Task 4: Wire Topology A & B in `cli_review.py` and `cli_start.py`

**Files:**
- Modify: `src/workagent/cli_review.py:500-605,835-945`
- Modify: `src/workagent/cli_start.py:442-490`
- Test: `tests/test_cli_start.py`, `tests/test_cli_review.py`

**Interfaces:**
- Consumes: `refs.fetch_pr_info` (`is_cross_repo`, `head_repo`), `trackers.default_tracker_for_repo`, `gitwt.start_worktree(pr_number=..., set_upstream=...)`, `sync.pull_pr_ref`
- Produces: `cli_review._resolve_pr_checkout(repo_dir: Path, parsed: dict, info: dict, head_ref: str) -> tuple[str, str | None, bool]`

- [ ] **Step 1: Write failing tests** in `tests/test_cli_start.py` and `tests/test_cli_review.py` for Topology A registration/review, Topology B `pr/<N>--<head_ref>` checkout, and Topology B reuse refresh via `pull_pr_ref`.
- [ ] **Step 2: Run tests to verify failure**: `uv run pytest tests/test_cli_start.py tests/test_cli_review.py -v`
- [ ] **Step 3: Implement** `_resolve_pr_checkout` and wire into `_ensure_branch_worktree`, `auto_register_pr_worktree`, `review`, and `_start_from_pr`.
- [ ] **Step 4: Run tests to verify pass**: `uv run pytest tests/test_cli_start.py tests/test_cli_review.py -v`

---

### Task 5: Cross-Repo Live PR Lookup in `status`

**Files:**
- Modify: `src/workagent/cli_status.py:235-397`
- Test: `tests/test_cli_status.py`

**Interfaces:**
- Consumes: `refs.fetch_pr_by_url`, `trackers.default_tracker_for_repo`, `trackers.tracker_id`

- [ ] **Step 1: Write failing tests** in `tests/test_cli_status.py` for cross-repo `pr_url` live lookup vs same-repo branch list lookup.
- [ ] **Step 2: Run tests to verify failure**: `uv run pytest tests/test_cli_status.py -v`
- [ ] **Step 3: Implement** `_is_cross_repo_pr` and update `_query_pr` + its 3 call sites in `_pr_cells`.
- [ ] **Step 4: Run tests to verify pass**: `uv run pytest tests/test_cli_status.py -v`

---

### Task 6: Changelog, Full Verification, Subagent Review, Push & PR

- [ ] **Step 1**: Append a single bullet under `## Unreleased` in `CHANGELOG.md` ending with `[301]`.
- [ ] **Step 2**: Run `uv run pytest -q` and confirm all tests pass.
- [ ] **Step 3**: Dispatch a subagent to review the full `git diff` against the spec; fix any issues and re-run `uv run pytest -q`.
- [ ] **Step 4**: Commit implementation, push to `origin/301--workagent-start-fails-with-exit-code-2-due-to-gith`, open PR referencing `Closes #301`, and update issue #301 via `tracker.sh`.
