# Persistent DB Cache & Background Refresh Scheduler Design

> Issue: [#315](https://github.com/ynsr/workagent/issues/315)
> Date: 2026-12-21
> Status: Proposed (Plan Mode)

## 1. Intent & Goals

Replace the expiring TTL/SWR hard-expiry caching model with **non-expiring persistent SQLite read tables** where cached rows are always served immediately on read, paired with a **background refresh scheduler** owned by `workagent serve`.

- **Zero live external calls on Web UI GETs**: Every UI read endpoint returns immediately from `state.db` with `updated_at` and freshness metadata.
- **Background refresh scheduler**: Periodically refreshes each cache table on configurable per-table intervals, reusing the existing background thread model in `workagent serve`.
- **Freshness tracking (not expiry)**: Rows never expire on read; `updated_at` + per-table `freshness_threshold_seconds` determine whether a row is `fresh` or `stale`.
- **Reconciliation & pruning**: Non-expiring on read does not mean unbounded growth—deleted worktrees/repos prune their cache rows, and authoritative full refreshes reconcile lists without overwriting good data with `[]` on error.
- **Cache Status Dialog**: Collapsed dialog opened from a top-bar button displaying all managed caches, their row counts, last updated time, freshness status, **remaining time until next invalidation/refresh**, and both **Refresh now** (soft reset) and **Clear** (hard reset) actions.
- **CLI compatibility**: Short-lived CLI commands read the same SQLite tables and only run synchronous live fetches on cache miss or explicit `--refresh-pr` / `--force`.

## 2. Scope

### Managed Persistent DB Caches
1. **`pr_cache`** — PR metadata, CI summary, review counts, linked issue status per `(repo, branch)`.
2. **`pr_checks`** — Normalized per-check CI rows per worktree (refreshed alongside `pr_cache` CI).
3. **`pr_review_threads`** — Normalized PR review threads per worktree (refreshed alongside `pr_cache` reviews).
4. **`issue_cache`** — Cached tracker issues per `(source, scope, days)`.
5. **`pr_candidates_cache`** — Open PR/MR candidates across registered repos (filtering linked sets on read).
6. **`release_diff_cache`** — Release diff count, `has_remote_diff`, and branch CI status per `(repo_key, default_branch, release_branch)`.
7. **`release_caps`** — New SQLite table consolidating in-memory `release_caps._CACHE` (branch protection / merge strategy probes).
8. **`harness_options`** — New SQLite table consolidating `web_runs_routes._OPTIONS_CACHE` (600s) and `harness_options_cache.json` (3600s) into one source of truth.

### Explicitly Out of Scope (Remain In-Memory)
- `store_sqlite._INIT_CACHE` (internal schema init flag)
- `env._SOURCED_CACHE` (process env sourcing cache)
- `backend.HARNESSES` (singleton registry)
- `web_runs.Registry` (live run log buffer)

## 3. Refresh Intervals & Freshness Thresholds

All values are env-overridable via `WORKAGENT_*` variables.

| Cache | Sub-type / Condition | Poll Interval | Freshness Threshold |
|---|---|---|---|
| `pr_cache` | Active worktree / open PR | `5m` (`300s`) | `10m` (`600s`) |
| `pr_cache` | Active harness run on worktree | `30s` | `30s` |
| `pr_cache` | Terminal PR (merged/closed) | `24h` (`86400s`) | `3d` (`259200s`) |
| `pr_cache` | Negative (no PR found) | `30m` (`1800s`) | `30m` (`1800s`) |
| `pr_checks` / `pr_review_threads` | Coupled to `pr_cache` CI/reviews | `5m` (`300s`) | `10m` (`600s`) |
| `issue_cache` | Per tracker/scope/days | `30m` (`1800s`) | `1h` (`3600s`) |
| `pr_candidates_cache` | Open PR/MR list | `10m` (`600s`) | `10m` (`600s`) |
| `release_diff_cache` | Diff count & `has_remote_diff` | `15m` (`900s`) | `1h` (`3600s`) |
| `release_diff_cache` | Branch CI status | `15m` (`900s`) | `10m` (`600s`) |
| `release_caps` | Merge strategy capabilities | `1h` (`3600s`) | `6h` (`21600s`) |
| `harness_options` | Per harness (`agy`, `omp`) | `1h` (`3600s`) | `24h` (`86400s`) |

## 4. Architecture & Data Flow

```mermaid
flowchart LR
    UI["React SPA\n(TanStack Query)"] -- "GET /api/*\n(DB read-only)" --> API["FastAPI (webapp.py)"]
    UI -- "POST /api/caches/{name}/refresh|clear" --> API
    API -- "SSE /api/events\n(CDC change_log)" --> UI
    API --> DB["SQLite state.db\n(non-expiring cache tables\n+ updated_at)"]
    SCHED["Background Cache Scheduler\n(inside workagent serve)"] -- "poll per table interval\n+ single-flight" --> EXT["Host CLIs\n(gh / glab / jira / git / acp)"]
    EXT -- "atomic upsert on success\n(never overwrite with [] on error)" --> DB
    CLI["CLI (workagent *)"] -- "read DB; live fetch only\non miss or --refresh-pr/--force" --> DB
```

### 4.1 Strictly Decoupled Web Reads
- All Web `GET` endpoints (`/api/status`, `/api/candidates`, `/api/candidates/prs`, `/api/issues`, `/api/release/status`, `/api/worktrees/{ref}/timeline`, `/api/harness/options`) read exclusively from SQLite.
- Responses include freshness metadata (`updated_at`, `stale: bool`, `refreshing: bool`) without blocking on external CLIs.
- Manual Refresh buttons call `POST /api/.../refresh` (or `POST /api/caches/{name}/refresh`), which enqueues a single-flight background refresh and returns `202 Accepted`.
- CDC triggers on **all** managed cache tables push updates over `GET /api/events` (SSE), coalesced on the frontend.

### 4.2 Background Cache Scheduler (`workagent serve`)
- Runs inside `workagent serve` alongside existing `watcher.py` / `scheduler.py` threads.
- Registers one job spec per cache table with: `name`, `poll_interval_s`, `freshness_threshold_s`, `refresh_fn`, `row_count_fn`, `last_updated_fn`, `clear_fn`.
- Uses per-cache single-flight locking so manual refresh and scheduled poll never run duplicate external CLI calls concurrently.
- Tracks per-cache runtime state: `last_attempt_at`, `last_success_at`, `last_error`, `refreshing`, `next_run_at`.
- **Error safety**: On subprocess/network error, keep existing DB rows untouched, do NOT bump `updated_at`, record `last_error`, and log the failure.
- **Fixes bundled from `docs/caches.md`**:
  - Fix `watcher.py` to use `store.lookup_pr_cache(branch, repo)` and `cached["pr"]["url"]`.
  - Fix `repos_release.py` to stop triggering `git fetch` when fresh and stop calling uncached `fetch_branch_ci` synchronously.
  - Fix empty-list `[]` negative-cache checks (`cached is not None and updated_at`).
  - Fix `pr_candidates_cache` to filter `_linked_sets()` on read rather than before caching.
  - Fix `ci_ignore` updates to mark that repo's `pr_cache` CI rows stale for immediate refresh.

### 4.3 Cache Status & Reset API + Dialog
- **`GET /api/caches`** returns an array of cache descriptors:
  - `name`: string (e.g. `pr_cache`, `issue_cache`, …)
  - `label`: human-readable label
  - `row_count`: integer
  - `updated_at`: ISO timestamp or `null`
  - `freshness_threshold_s`: integer
  - `poll_interval_s`: integer
  - `remaining_seconds`: integer (`max(0, freshness_threshold_s - age)` or countdown to next scheduled invalidation/refresh; `0` when stale/empty)
  - `next_refresh_at`: ISO timestamp or `null`
  - `status`: `"fresh" | "stale" | "refreshing" | "error" | "empty"`
  - `last_error`: string or `null`
- **`POST /api/caches/{name}/refresh`** — Soft reset: marks `updated_at = NULL` (or leaves data visible and flags stale) and immediately enqueues a background refresh (`202`).
- **`POST /api/caches/{name}/clear`** — Hard reset: deletes all rows in that cache table and immediately enqueues a background refresh (`202`).
- **Top-bar Cache Status Dialog (`web/src/`)**:
  - Compact button in the top bar (e.g. database/cache icon with badge if any cache is stale/error/refreshing).
  - Opens a collapsed dialog/popover listing each cache with status badge, row count, last updated time, **remaining time to invalidate** (live ticking countdown e.g. `8m 42s`), **Refresh now** button, and **Clear** button (with confirmation for destructive clear or simple single-click clear since cache rebuilds automatically).

### 4.4 Frontend Refresh & CDC Review
- Consolidate Dashboard's 3 simultaneous `/api/status` calls into a single `include_inactive=true&include_deleted=true` query with `select` projections.
- Remove `force=true` on `CandidatesCard` for "Last year" / "All Issues" and remove the 0ms `prsStale` auto-refetch loop.
- Expand `CDC_TABLES` in backend and `useServerEvents.ts` to cover: `pr_cache`, `issue_cache`, `pr_candidates_cache`, `release_diff_cache`, `release_caps`, `harness_options`, `pr_checks`, `pr_review_threads`, `repos`, `trackers`.
- Apply trailing-edge debounce coalescing on CDC invalidations across all cache tables.
- Add consistent Refresh button + row/card refreshing indicator across `StatusTable`, `CandidatesCard`, and `ReleaseCard`.

## 5. Verification Strategy
- Backend unit & integration tests verifying:
  - Web GET endpoints make **zero** subprocess calls (`gh`/`glab`/`jira`/`git fetch`) even when cache rows are stale or empty.
  - Background scheduler refreshes each cache according to its interval and preserves existing rows on error.
  - Soft reset (`refresh`) keeps rows visible while refreshing; hard reset (`clear`) deletes rows and triggers refresh.
  - `GET /api/caches` returns accurate `remaining_seconds`, `status`, and `row_count`.
- Frontend tests verifying:
  - Cache Status dialog renders all caches, countdown timer (`remaining_seconds`), and calls refresh/clear endpoints.
  - Instant UI load with loading/refreshing indicators and SSE update handling.
- End-to-end verification checklist before closing the implementation PR:
  - Confirm `workagent serve` starts cleanly and populates caches in the background.
  - Open Web UI with network/CLIs blocked or slow and verify instant load from `state.db`.
