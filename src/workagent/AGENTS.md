---
trigger: glob
globs:
  - "src/workagent/**/*"
---

# Backend scope — `src/workagent/`

Applies to all Python backend edits under this dir.

## Tracker / repo resolution
- Canonical ids host-scoped: `jira:PREFIX`, `github:O/R`, `gitlab:<host>/<group>/<repo>`. Bare `group/repo` not portable — persist via `trackers.normalize_id`.
- Picker `trackers.resolve_for_tracker`: `--repo` wins; cwd-linked silent; unlinked-cwd y/N with fallthrough; else linked-repo pick/manual. Persists tracker↔repo relation.
- Host CLI per repo `repos._detect_host_cli(path)`: match origin host vs gh `~/.config/gh/hosts.yml` top keys and glab `~/.config/glab-cli/config.yml` `hosts:` keys; fallback auth probe. Stored as `repos.<name>.tool`; re-detect on `remote` change.

## Status / CI / harness cells (`cli_status.py`, `cli_status_cells.py`, `refs_ci.py`)
- Source of truth `_status_cells(key, entry, refresh_pr)`; `pr_cache` table in `state.db`. Reuse PR while both tips match and age within SWR window (max(fresh TTL*10, 1 day): 30d cached PR, 1d no-PR). Repeat `status` ≈ 2× `git rev-parse` per worktree. `--refresh-pr` re-queries PR + CI.
- Recorded `pr_url` seeds PR cell for display only — never drives sync strategy.
- `rich.markup.escape` all user content (PR titles contain `[`). Detail panel issue URL via `refs.issue_url(key, stored)` (jira site from `~/.config/.jira/.config.yml`, legacy `~/.config/jira-cli/config.json`; stored `issue_url`/http wins). Missing PR → `create_hint` (GitHub URL or `glab mr create`).
- `ci`: `success|failure|running|cancelled|not_started` via `refs.fetch_ci_status` (soft-fail `None` + stderr, never cached). `cancelled`/`canceled` (GitLab) and `CANCELLED` (GitHub) mean a superseded run, never `failure` (#283). A `cancelled` GitLab pipeline still escalates to `failure` when a required job failed (GitLab keeps job statuses on cancel). Side-CI guard: `merge_request_event` pipelines with only security/trivy jobs never shadow main. Per-repo `ci_ignore` globs (`repo update --ci-ignore "trivy:*,security/*"`).
- `harness`: `"<name> <pid>"` live via `_harness_cell` over `store.active_harness` (cross-key fallback), else `—`.
- Shared picker `pick.py` for every multi-choice prompt: stderr render, ↑/↓ + j/k + Enter, q/Esc aborts, `None` on non-TTY (caller owns non-TTY path), raw-mode-safe `\r\n`; testable via `read`/`stream` seams.
- ACP harness (`acp_harness.py` + `agy_harness.py`): `AcpClient` stdio JSON-RPC; `launch_acp` (`--acp` runs, `ACP:` events, question/input.jsonl loop, transcript mirror); `Omp`/`Agy` model/effort discovery, yolo/auto-approve; web options/input endpoints + `pending_question`.

## Jira transitions (`issue_status.py::_jira_state_variants`)
IPG states: `To Do`/`In Progress`/`Review`/`Product Test`/`Blocked`/`Done` (`Code Review`, `Ready to Release`, `Released` deleted). Map: `in progress→In Progress,In progress`; `code review→Review`; `ready to release→Product Test,Product test`; `released→Product Test,Product test,Done`; `done→Done`. Show all `jira issue move` attempts; on first-variant fail narrow to `Available states`.

## Flows
- `start`: default branch → title/body → `gitsmith wt start` → `record_link` → harness prompt (`--no-tty` adds commit/push/MR suffix, `omp -p`).
- `review`: PR/MR worktree ensure → `pr:<url>` link → one-live-harness guard → reviewer prompt. `--all` fans non-TTY children parallel (`--sequential` serial); skip reviewed-at-tip/no-PR/invalid/live (stderr each; zero → exit 0). `reviewed`/`reviewed_at`=tip; resets on tip move. `--fix-comments` typing in `cli_review.py`.
- `sync`: dirty check (abort 1, name files) → cached PR lookup (none → local merge) → default host rebase (`gh pr update-branch --rebase`/`glab mr rebase`) + `pull_rebased` ff or patch-id reset → rebase fail falls back to `-m/--merge` `_sync_local_merge` (auto-push; CHANGELOG `##Unreleased` auto-union else TTY prompt / `--harness` interactive / `--yes` `omp -p --auto-approve`; non-TTY w/o either → 2). `--all` = all worktrees `--yes` semantics, continue-on-fail. Up-to-date → exit 0.
- `cleanup`: fuzzy key (exact→parsed→substring; pick on ambiguity; miss=`no linked state`) → confirm → `gitsmith wt cleanup --delete-branch` → close issue/PR (already-closed ok) → drop link. `--merged --yes` loops `_status_cells(refresh_pr=True)`; non-merged/live/invalid → `skipped:<reason>` rows. `--dry-run`/`--json`.
- `open`: same fuzzy resolver → refuse invalid (exit 1) → detached opener (`start_new_session`), print path. No confirm (`open:<ref>`).
- `register <path>`: linked worktree only (`--git-common-dir`≠`--absolute-git-dir`; exit 2 otherwise). `--key` default `jira:<KEY>` from branch else `branch:<branch>`; `--issue` sets key + `issue_url`; `--repo` override; `--force`/`--yes` overwrite.
- Hard delete/orphans: `runs.worktree_ref→worktrees(ref_key)` `ON DELETE CASCADE` (`NULL`=repo-scoped, `''` on read). All teardowns (`cleanup --hard-delete`, `link remove --hard-delete`, `link destroy-deleted`, `link gc`, serve GC, repo removal) drop worktree+runs+flows+`messages.worktrees`+`parent_key_ref`. `link purge-orphans [--dry-run]` clears pre-v26 leftovers (outside `runs/`/`sessions/` skipped+warned, emptied dirs pruned). `prodtest_items.worktree_ref` not cascaded (ledger survives).
- `store.record_link` stamps `added_at` once, never bumps.

## Conventions
- Pre-exec hook contract (custom actions): last stdout line JSON with `append_prompt` on exit 0; exit 10 = skip.
- ONE completion system: `completions show|install` (Click-generated order) + `autocompletion=` callbacks (filter `incomplete`, `[]` on failure). `cd <ref>` prints root only; `workagent-cd` shell fn changes dirs.
- New/renamed flags: `BOOL_FLAGS`/`VAL_FLAGS` + `_validate_args` + `API_CONTRACT.md` + `FEATURE_INVENTORY.md` + frontend + `tests/test_cli*.py` + `tests/test_webapp*.py` same PR.
