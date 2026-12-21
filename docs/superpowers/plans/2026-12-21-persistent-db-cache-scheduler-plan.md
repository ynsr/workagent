# Persistent DB Cache & Background Refresh Scheduler Implementation Plan

> Spec: [`docs/superpowers/specs/2026-12-21-persistent-db-cache-scheduler-design.md`](../specs/2026-12-21-persistent-db-cache-scheduler-design.md)
> Issue: [#315](https://github.com/ynsr/workagent/issues/315)

## Execution Steps

1. **Schema & migrations (`src/workagent/store_sqlite.py`)**
   - Preserve existing `NOT NULL` canonical timestamp columns on existing tables (`pr_cache.checked_at`, `issue_cache.fetched_at`, `pr_candidates_cache.fetched_at`, `release_diff_cache.fetched_at` / `ci_fetched_at`, `pr_checks.updated_at`, `pr_review_threads.updated_at`) without adding duplicate `updated_at` columns.
   - Extend `release_diff_cache` via an idempotent SQLite table-rebuild migration (`CREATE TABLE release_diff_cache_new` with `PRIMARY KEY (repo_key, default_branch, release_branch)`, copy existing rows, `DROP TABLE release_diff_cache`, `ALTER TABLE release_diff_cache_new RENAME TO release_diff_cache`): reuse existing `default_branch`, `release_branch`, `ci_json`, and `ci_fetched_at` columns, and add `has_remote_diff INTEGER NOT NULL DEFAULT 1` and `behind INTEGER NOT NULL DEFAULT 0`.
   - Keep `release_diff_cache`'s CDC `row_key` as `repo_key` (matching `CDC_TABLES`'s `CAST(NEW.<col> AS TEXT)` trigger template and `useServerEvents.ts`'s `["release"]` invalidation), and ensure CDC triggers are recreated after the `release_diff_cache` table rebuild.
   - Add new persistent tables: `release_caps(cache_key TEXT PRIMARY KEY NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL)` and `harness_options(harness TEXT PRIMARY KEY NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL)`.
   - Add the two new tables (`release_caps`, `harness_options`) to `CDC_TABLES` (the other 8 cache/metadata tables are already in `store_sqlite.CDC_TABLES`).
   - Verify: `uv run pytest tests/test_store_sqlite.py -q`

2. **Store helpers & pruning (`src/workagent/store.py`, new module `src/workagent/store_cache.py`)**
   - Create `src/workagent/store_cache.py` (new module) with atomic upsert/read/clear/stats helpers (normalizing canonical timestamp columns to `updated_at`) for all managed cache tables, including `release_caps` and `harness_options` (migrating away from `harness_options_cache.json`).
   - Ensure all write helpers uphold the error-safety invariant (never overwrite valid non-empty cached rows with `[]` on error and never bump canonical timestamps on stale fallback).
   - Add remaining pruning/invalidation hooks (building on existing `delete_pr_cache_entry` / `prune_orphan_pr_cache`): delete `release_diff_cache` rows on repo removal; mark a repo's `pr_cache` CI rows soft-stale and enqueue refresh when `ci_ignore` changes on `repo update`.
   - Verify: `uv run pytest tests/test_store.py -q`

3. **Background cache scheduler (`src/workagent/cache_scheduler.py`)**
   - Create `CacheScheduler` class with registered `CacheSpec` entries (`name`, `label`, `poll_interval_s`, `freshness_threshold_s`, `refresh_fn`, `row_count_fn`, `last_updated_fn`, `clear_fn`), including default parameterized key sets for `issue_cache`, `release_caps`, and `harness_options`.
   - Implement per-cache and per-worktree single-flight locking, error recording without updating canonical timestamps, in-memory `force_stale` soft reset (`soft_refresh(name)`), hard reset (`clear_and_refresh(name)`), coupled `pr_checks`/`pr_review_threads` clear/refresh semantics, and `status_snapshot()` (returning unambiguous `remaining_seconds = max(0, freshness_threshold_s - age_s)`, `next_refresh_at`, `status`, `last_error`).
   - Read freshness thresholds from existing `WORKAGENT_*_TTL_SECONDS` env vars and poll intervals from `WORKAGENT_*_POLL_INTERVAL_SECONDS` env vars with defaults from the spec (including `5m` poll / `10m` threshold for `release_diff_cache` branch CI).
   - Coordinate `watcher.py` with `CacheScheduler` so per-worktree PR/CI/review refreshes share single-flight locks and never duplicate concurrent `gh`/`glab` calls.
   - Start/stop `CacheScheduler` inside `workagent serve` (`webapp.py`).
   - Verify: `uv run pytest tests/test_cache_scheduler.py -q`

4. **Decouple Web GET endpoints & expose Cache Status API**
   - `cli_status.py` / `webapp.py`: `/api/status` reads strictly from DB in web mode; returns freshness metadata (`updated_at`, `stale`, `refreshing`).
   - `cli_candidates.py` / `webapp.py`: `/api/candidates`, `/api/candidates/prs`, `/api/candidates/issues`, `/api/candidates/worktrees`, and `/api/issues` read strictly from DB; on cold miss for parameterized keys, return empty with `updated_at: null, stale: true, refreshing: true` and enqueue a single-flight background fetch.
   - `repos_release.py` / `webapp.py`: `/api/release/status` reads strictly from DB (including cached `behind`, `has_remote_diff`, and `ci_json`/`ci_fetched_at`) with zero synchronous git/CI subprocess calls.
   - `release_caps.py` & `web_runs_routes.py`: `GET /api/harnesses/{name}/options` and `release_caps` read from SQLite `harness_options` / `release_caps` tables (enqueuing background refresh on cold miss).
   - Keep `?force=true` / `?refresh=true` on existing GET endpoints as deprecated non-blocking aliases that enqueue a single-flight background refresh and return immediately from SQLite with `refreshing: true`.
   - Add `GET /api/caches`, `POST /api/caches/{name}/refresh`, and `POST /api/caches/{name}/clear` endpoints in `webapp.py`.
   - Update `web/API_CONTRACT.md` for the new cache endpoints, metadata fields, and deprecated `?force`/`?refresh` non-blocking semantics.
   - Verify: `uv run pytest tests/test_webapp_data.py -q`

5. **Frontend CDC, query consolidation & Cache Status Dialog (`web/src/`)**
   - Extend `useServerEvents.ts` (already handling the 8 existing tables with 150ms debouncing) with cases for `release_caps`, `harness_options`, and invalidation of `queryKeys.caches`.
   - Consolidate `Dashboard.tsx`'s 3 simultaneous `/api/status` calls (`useStatusAll`, `useStatusInactive`, `useStatusDeleted`) into a single `/api/status?include_inactive=true&include_deleted=true` query with `select` projections.
   - Wire manual Refresh buttons in `CandidatesCard.tsx`, `Dashboard.tsx`, and `ReleaseCard.tsx` to `POST /api/caches/{name}/refresh` with consistent refreshing indicators.
   - Add `CacheStatusDialog` component and top-bar trigger button in `AppLayout.tsx`: shows each cache's status badge, row count, last updated time, live ticking **remaining freshness time** (`remaining_seconds` + `next_refresh_at`), **Refresh now** button, and **Clear** button.
   - Add colocated tests for `CacheStatusDialog` and updated `useServerEvents`.
   - Verify: `cd web && npm test -- --run && npx eslint . && npm run build`

6. **Full verification & end-to-end check**
   - Run full backend test suite: `uv run pytest -q`
   - Run frontend build & tests: `cd web && npm test -- --run && npm run build`
   - Verify instant UI load with external CLIs unavailable/mocked slow while `state.db` is populated.
   - Update `CHANGELOG.md` and `docs/caches.md`.
