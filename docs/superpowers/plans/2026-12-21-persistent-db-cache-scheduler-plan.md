# Persistent DB Cache & Background Refresh Scheduler Implementation Plan

> Spec: [`docs/superpowers/specs/2026-12-21-persistent-db-cache-scheduler-design.md`](../specs/2026-12-21-persistent-db-cache-scheduler-design.md)
> Issue: [#315](https://github.com/ynsr/workagent/issues/315)

## Execution Steps

1. **Schema & migrations (`src/workagent/store_sqlite.py`)**
   - Ensure all managed cache tables have `updated_at TEXT` (preserving existing columns via idempotent migrations): `pr_cache`, `issue_cache`, `pr_candidates_cache`, `release_diff_cache` (add `has_remote_diff`, `branch_ci_json`, `branch_ci_updated_at`, composite key `(repo_key, default_branch, release_branch)`).
   - Add new persistent tables: `release_caps(cache_key TEXT PRIMARY KEY, payload TEXT, updated_at TEXT)` and `harness_options(harness TEXT PRIMARY KEY, payload TEXT, updated_at TEXT)`.
   - Add CDC triggers for all managed cache tables (`issue_cache`, `pr_candidates_cache`, `release_diff_cache`, `release_caps`, `harness_options`, `pr_checks`, `pr_review_threads`).
   - Fix `_INIT_CACHE` fast path (avoid ~20 PRAGMAs per call) and `raise None` lock-retry bug.
   - Verify: `uv run pytest tests/test_store_sqlite.py -q`

2. **Store helpers & pruning (`src/workagent/store.py`, `src/workagent/store_cache.py`)**
   - Add atomic upsert/read/clear/stats helpers for `release_caps` and `harness_options` (migrate away from `harness_options_cache.json`).
   - Fix empty-list `[]` checks (`cached is not None and updated_at`) for `issue_cache` and `pr_candidates_cache`.
   - Ensure write helpers never overwrite valid non-empty cached rows with `[]` on error and never bump `updated_at` on stale fallback.
   - Add pruning hooks: delete `pr_cache` row on worktree cleanup/hard-delete; delete `release_diff_cache` row on repo remove; invalidate repo's `pr_cache` CI `updated_at` on `ci_ignore` change.
   - Verify: `uv run pytest tests/test_store.py -q`

3. **Background cache scheduler (`src/workagent/cache_scheduler.py`)**
   - Create `CacheScheduler` class with registered `CacheSpec` entries (`name`, `label`, `poll_interval_s`, `freshness_threshold_s`, `refresh_fn`, `row_count_fn`, `last_updated_fn`, `clear_fn`).
   - Implement per-cache single-flight lock, error recording without updating `updated_at`, `soft_refresh(name)`, `clear_and_refresh(name)`, and `status_snapshot()` (including `remaining_seconds`, `next_refresh_at`, `status`, `last_error`).
   - Read intervals and freshness thresholds from `WORKAGENT_*` env vars with defaults from the spec.
   - Start/stop `CacheScheduler` inside `workagent serve` (`webapp.py`).
   - Verify: `uv run pytest tests/test_cache_scheduler.py -q`

4. **Decouple Web GET endpoints & fix existing cache bugs**
   - `cli_status.py` / `webapp.py`: `/api/status` reads strictly from DB in web mode; returns freshness metadata.
   - `cli_candidates.py` / `webapp.py`: `/api/candidates` and `/api/candidates/prs` read strictly from DB; filter `_linked_sets()` on read.
   - `repos_release.py` / `webapp.py`: `/api/release/status` reads strictly from DB (including `has_remote_diff` and branch CI); no synchronous `git fetch` or `fetch_branch_ci`.
   - `release_caps.py` & `web_runs_routes.py`: read from `release_caps` and `harness_options` DB tables.
   - `watcher.py`: fix `store.lookup_pr_cache(branch, repo)` and `cached["pr"]["url"]` lookup bug.
   - Add `GET /api/caches`, `POST /api/caches/{name}/refresh`, and `POST /api/caches/{name}/clear` endpoints in `webapp.py`.
   - Update `web/API_CONTRACT.md` for the new cache endpoints and metadata fields.
   - Verify: `uv run pytest tests/test_webapp_data.py -q`

5. **Frontend CDC, query consolidation & Cache Status Dialog (`web/src/`)**
   - Expand `useServerEvents.ts` to handle CDC invalidations for all managed cache tables with trailing-edge debounce.
   - Consolidate `Dashboard.tsx` to a single `/api/status?include_inactive=true&include_deleted=true` query with `select` projections.
   - Remove `force=true` on `CandidatesCard.tsx` for broad ranges and remove the 0ms `prsStale` loop; wire manual Refresh buttons to `POST /api/caches/{name}/refresh`.
   - Add `CacheStatusDialog` component and top-bar trigger button in `AppLayout.tsx`: shows each cache's status badge, row count, last updated time, live ticking **remaining time to invalidate**, **Refresh now** button, and **Clear** button.
   - Add colocated tests for `CacheStatusDialog` and updated `useServerEvents`.
   - Verify: `cd web && npm test -- --run && npx eslint . && npm run build`

6. **Full verification & end-to-end check**
   - Run full backend test suite: `uv run pytest -q`
   - Run frontend build & tests: `cd web && npm test -- --run && npm run build`
   - Verify instant UI load with external CLIs unavailable/mocked slow while `state.db` is populated.
   - Update `CHANGELOG.md` and `docs/caches.md`.
