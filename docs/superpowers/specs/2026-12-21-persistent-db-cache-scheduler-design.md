# Persistent DB Cache & Background Refresh Scheduler Design

> Issue: [#315](https://github.com/ynsr/workagent/issues/315)
> Date: 2026-12-21
> Status: Proposed (Plan Mode)

## 1. Intent & Goals

Replace the expiring TTL/SWR hard-expiry caching model with **non-expiring persistent SQLite read tables** where cached rows are always served immediately on read, paired with a **background refresh scheduler** owned by `workagent serve`.

- **Zero live external calls on Web UI GETs**: Every UI read endpoint returns immediately from `state.db` with `updated_at` and freshness metadata.
- **Background refresh scheduler**: Periodically refreshes each cache table on configurable per-table intervals, reusing the existing background thread model in `workagent serve`.
- **Freshness tracking (not expiry)**: Rows never expire on read; each table's canonical timestamp column (aliased as `updated_at` in API responses) + per-table `freshness_threshold_seconds` determine whether a row is `fresh` or `stale`.
- **Reconciliation & pruning**: Non-expiring on read does not mean unbounded growth—deleted worktrees/repos prune their cache rows, and authoritative full refreshes reconcile lists without overwriting good data with `[]` on error.
- **Cache Status Dialog**: Collapsed dialog opened from a top-bar button displaying all managed caches, their row counts, last updated time, freshness status, **remaining freshness time** (`remaining_seconds`), and both **Refresh now** (soft reset) and **Clear** (hard reset) actions.
- **CLI compatibility**: Short-lived CLI commands read the same SQLite tables and only run synchronous live fetches on cache miss or explicit `--refresh-pr` / `--force`.

## 2. Scope

### Managed Persistent DB Caches
1. **`pr_cache`** — PR metadata, CI summary, review counts, linked issue status per `(repo, branch)`.
2. **`pr_checks`** — Normalized per-check CI rows per worktree (refreshed alongside `pr_cache` CI).
3. **`pr_review_threads`** — Normalized PR review threads per worktree (refreshed alongside `pr_cache` reviews).
4. **`issue_cache`** — Cached tracker issues per `(source, scope, days)`.
5. **`pr_candidates_cache`** — Open PR/MR candidates across registered repos (filtering linked sets on read).
6. **`release_diff_cache`** — Release diff count, `behind`, `has_remote_diff`, and branch CI status (`ci_json` / `ci_fetched_at`) per `(repo_key, default_branch, release_branch)`.
7. **`release_caps`** — New SQLite table consolidating in-memory `release_caps._CACHE` (branch protection / merge strategy probes), keyed by `(tool, path, release_branch)`.
8. **`harness_options`** — New SQLite table consolidating `web_runs_routes._OPTIONS_CACHE` (600s) and `harness_options_cache.json` (3600s) into one source of truth.

### Canonical Timestamp Strategy
Existing cache tables keep their `TEXT NOT NULL` timestamp columns without adding duplicate columns:
- `pr_cache.checked_at`
- `issue_cache.fetched_at`
- `pr_candidates_cache.fetched_at`
- `release_diff_cache.fetched_at` (and `ci_fetched_at` for branch CI)
- `pr_checks.updated_at`, `pr_review_threads.updated_at`
- New tables (`release_caps`, `harness_options`) use `updated_at TEXT NOT NULL`.

All cache status APIs and response metadata normalize these canonical columns to a single `updated_at` ISO-8601 UTC field.

### Explicitly Out of Scope (Remain In-Memory)
- `store_sqlite._INIT_CACHE` (internal schema init flag)
- `env._SOURCED_CACHE` (process env sourcing cache)
- `backend.HARNESSES` (singleton registry)
- `web_runs.Registry` (live run log buffer)

## 3. Refresh Intervals, Freshness Thresholds & Environment Variables

Existing `WORKAGENT_*_TTL_SECONDS` environment variables remain supported and map directly to **Freshness Threshold**; matching `WORKAGENT_*_POLL_INTERVAL_SECONDS` variables override background **Poll Interval**.

| Cache | Sub-type / Condition | Poll Interval (Default / Env Var) | Freshness Threshold (Default / Env Var) |
|---|---|---|---|
| `pr_cache` | Active worktree / open PR | `5m` (`300s`) / `WORKAGENT_STATUS_OPEN_POLL_INTERVAL_SECONDS` | `10m` (`600s`) / `WORKAGENT_STATUS_OPEN_TTL_SECONDS` |
| `pr_cache` | Active harness run on worktree | `30s` / `WORKAGENT_ACTIVE_ACTION_POLL_INTERVAL_SECONDS` | `30s` / `WORKAGENT_ACTIVE_ACTION_TTL_SECONDS` |
| `pr_cache` | Terminal PR (merged/closed) | `24h` (`86400s`) / `WORKAGENT_STATUS_POLL_INTERVAL_SECONDS` | `3d` (`259200s`) / `WORKAGENT_STATUS_TTL_SECONDS` |
| `pr_cache` | Negative (no PR found) | `30m` (`1800s`) / `WORKAGENT_NEGATIVE_POLL_INTERVAL_SECONDS` | `30m` (`1800s`) / `WORKAGENT_NEGATIVE_TTL_SECONDS` |
| `pr_checks` / `pr_review_threads` | Coupled to `pr_cache` CI/reviews | `5m` (`300s`) / `WORKAGENT_CI_POLL_INTERVAL_SECONDS` (`30s` when running) | `10m` (`600s`) / `WORKAGENT_CI_TTL_SECONDS` (`30s` via `WORKAGENT_CI_RUNNING_TTL_SECONDS`) |
| `issue_cache` | Per tracker/scope/days | `30m` (`1800s`) / `WORKAGENT_ISSUES_POLL_INTERVAL_SECONDS` | `1h` (`3600s`) / `WORKAGENT_ISSUES_TTL_SECONDS` |
| `pr_candidates_cache` | Open PR/MR list | `10m` (`600s`) / `WORKAGENT_PRS_CACHE_POLL_INTERVAL_SECONDS` | `10m` (`600s`) / `WORKAGENT_PRS_CACHE_TTL_SECONDS` |
| `release_diff_cache` | Diff count, `behind` & `has_remote_diff` | `15m` (`900s`) / `WORKAGENT_RELEASE_DIFF_POLL_INTERVAL_SECONDS` | `1h` (`3600s`) / `WORKAGENT_RELEASE_DIFF_TTL_SECONDS` |
| `release_diff_cache` | Branch CI status (`ci_json`) | `5m` (`300s`) / `WORKAGENT_RELEASE_CI_POLL_INTERVAL_SECONDS` | `10m` (`600s`) / `WORKAGENT_CI_TTL_SECONDS` |
| `release_caps` | Merge strategy capabilities | `1h` (`3600s`) / `WORKAGENT_RELEASE_CAPS_POLL_INTERVAL_SECONDS` | `6h` (`21600s`) / `WORKAGENT_RELEASE_CAPS_TTL_SECONDS` |
| `harness_options` | Per harness (`agy`, `omp`) | `1h` (`3600s`) / `WORKAGENT_OPTIONS_POLL_INTERVAL_SECONDS` | `24h` (`86400s`) / `WORKAGENT_OPTIONS_TTL_SECONDS` |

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
- All Web `GET` endpoints read exclusively from SQLite (zero synchronous external CLI calls):
  - `GET /api/status`
  - `GET /api/candidates`, `GET /api/candidates/prs`, `GET /api/candidates/issues`, `GET /api/candidates/worktrees`
  - `GET /api/issues`
  - `GET /api/release/status`
  - `GET /api/worktrees/{ref}/timeline`
  - `GET /api/harnesses/{name}/options`
- Responses include freshness metadata (`updated_at`, `stale: bool`, `refreshing: bool`) without blocking on external CLIs.
- **Cold-miss behavior (including parameterized keys)**: When a requested row (such as an unpopulated `issue_cache` key `(source, scope, days)` or `release_caps` key `(tool, path, release_branch)`) is absent from SQLite, the GET endpoint immediately returns an empty payload with `updated_at: null`, `stale: true`, `refreshing: true` and enqueues a single-flight background fetch for that key via `CacheScheduler`. Once the fetch writes to SQLite, CDC pushes the change over `/api/events` (SSE) so the UI populates automatically.
- **Query param compatibility (`?force=true` / `?refresh=true`)**: Existing GET query parameters (`?force=true`, `?refresh=true`) are kept as **deprecated non-blocking compatibility aliases**—they enqueue a single-flight background refresh (identical to `POST /api/caches/{name}/refresh`) and still return immediately from SQLite with `refreshing: true`, never blocking on external CLIs.
- Manual Refresh buttons call `POST /api/caches/{name}/refresh` (returning `202 Accepted`).
- CDC triggers on **all** managed cache tables push updates over `GET /api/events` (SSE), coalesced on the frontend.

### 4.2 Background Cache Scheduler (`workagent serve`)
- Runs inside `workagent serve` alongside existing `watcher.py` / `scheduler.py` threads.
- Registers one job spec per cache table with: `name`, `label`, `poll_interval_s`, `freshness_threshold_s`, `refresh_fn`, `row_count_fn`, `last_updated_fn`, `clear_fn`.
- **Pre-populated default key sets for parameterized caches**:
  - `issue_cache`: for each registered tracker, polls `(source, mine=True, days=90)` (initial dashboard view) and `(source, mine=True, days=365)` ("Last year" view). Ad-hoc combinations (e.g., `mine=False`) are populated on cold miss and kept fresh if present.
  - `release_caps`: for each registered repo with a configured `release_branch` and host `tool` (`gh`/`glab`), polls `(tool, path, release_branch)`.
  - `harness_options`: polls each registered harness (`agy`, `omp`).
- **Coordination with `watcher.py`**: `watcher.py` already polls per-worktree `pr_cache`, `pr_checks`, and `pr_review_threads`. To prevent duplicate concurrent `gh`/`glab` calls, `CacheScheduler` owns the per-worktree single-flight lock for PR/CI/review refreshes and `watcher.py` delegates its refresh step through `CacheScheduler` (reusing fresh rows populated within the watcher interval rather than invoking `gh`/`glab` directly).
- **Coupled caches (`pr_checks` and `pr_review_threads`)**: Exposed in `GET /api/caches` so row counts, freshness, and clear/refresh actions are visible per table, while sharing the `pr_cache` single-flight CI/review refresh pipeline:
  - `POST /api/caches/pr_checks/refresh` (or `pr_review_threads/refresh`) marks that cache soft-stale and enqueues a single-flight CI/review refresh even when `pr_cache` PR metadata is fresh.
  - `POST /api/caches/pr_checks/clear` (or `pr_review_threads/clear`) deletes only that table's rows, marks CI/reviews soft-stale in `CacheScheduler`, and immediately enqueues a single-flight refresh.
- Tracks per-cache runtime state: `last_attempt_at`, `last_success_at`, `last_error`, `refreshing`, `force_stale`, `next_run_at`.
- **Error safety**: On subprocess/network error, keep existing DB rows untouched, do NOT bump the canonical timestamp column, record `last_error`, and log the failure.
- **Remaining open cache gaps to close alongside the scheduler** (existing foundations already on `main`—`watcher.py` `lookup_pr_cache`, `repos_release.py` branch CI SWR, `cli_candidates.py`/`trackers.py` empty-list & error preservation + `_linked_sets()` read filtering, `store_sqlite.py` `_INIT_CACHE` `_file_sig` & retry fix & `delete_pr_cache_entry`/`prune_orphan_pr_cache`—are preserved as-is):
  - Persist `has_remote_diff` and `behind` in `release_diff_cache` (reusing existing `ci_json`/`ci_fetched_at` columns) and rebuild the table to composite PK `(repo_key, default_branch, release_branch)` so `/api/release/status` runs zero synchronous git/CI subprocesses.
  - Prune `release_diff_cache` rows on repo removal.
  - Invalidate a repo's `pr_cache` CI freshness when `ci_ignore` is updated via `repo update` and enqueue an immediate refresh.

### 4.3 Cache Status & Reset API + Dialog
- **`GET /api/caches`** returns an array of cache descriptors:
  - `name`: string (e.g. `pr_cache`, `pr_checks`, `pr_review_threads`, `issue_cache`, `pr_candidates_cache`, `release_diff_cache`, `release_caps`, `harness_options`)
  - `label`: human-readable label
  - `row_count`: integer
  - `updated_at`: ISO-8601 UTC timestamp from the table's canonical timestamp column, or `null` when empty
  - `freshness_threshold_s`: integer
  - `poll_interval_s`: integer
  - `remaining_seconds`: integer — unambiguously `max(0, freshness_threshold_s - age_s)` (`0` when stale, empty, or soft-invalidated via `force_stale`)
  - `next_refresh_at`: ISO-8601 UTC timestamp of the scheduler's next planned poll, or `null`
  - `status`: `"fresh" | "stale" | "refreshing" | "error" | "empty"`
  - `last_error`: string or `null`
- **`POST /api/caches/{name}/refresh`** — Soft reset: sets the scheduler's in-memory `force_stale = True` flag for that cache (keeping existing DB rows and their `NOT NULL` canonical timestamps intact so the UI keeps displaying data and last-updated time while refreshing) and immediately enqueues a single-flight background refresh (`202 Accepted`).
- **`POST /api/caches/{name}/clear`** — Hard reset: deletes all rows in that cache table (never nulling `NOT NULL` columns) and immediately enqueues a single-flight background refresh (`202 Accepted`).
- **Top-bar Cache Status Dialog (`web/src/`)**:
  - Compact button in the top bar (e.g. database/cache icon with badge if any cache is stale/error/refreshing).
  - Opens a collapsed dialog/popover listing each cache with status badge, row count, last updated time, **remaining freshness time** (live ticking countdown derived from `remaining_seconds`, e.g. `8m 42s`, plus `next_refresh_at` tooltip), **Refresh now** button, and **Clear** button (single-click since cache rebuilds automatically).

### 4.4 Frontend Refresh & CDC Review
- Consolidate `Dashboard.tsx`'s 3 simultaneous `/api/status` calls (`useStatusAll`, `useStatusInactive`, `useStatusDeleted`) into a single `include_inactive=true&include_deleted=true` query with `select` projections.
- Rewire manual Refresh buttons in `CandidatesCard.tsx`, `Dashboard.tsx`, and `ReleaseCard.tsx` to call `POST /api/caches/{name}/refresh` instead of blocking `GET ...?force=true` / `?refresh=true`.
- Extend `CDC_TABLES` in `store_sqlite.py` and `useServerEvents.ts` (which already handles the existing 8 cache/metadata tables with 150ms debouncing) to add the 2 new tables: `release_caps` and `harness_options` (plus invalidate `queryKeys.caches` on cache table changes so the Cache Status dialog stays live).
- Add consistent row/card refreshing indicators across `StatusTable`, `CandidatesCard`, and `ReleaseCard`.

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
