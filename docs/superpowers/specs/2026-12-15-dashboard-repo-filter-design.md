# Dashboard Repository Filter Expansion & UX Redesign

**Issue:** [#284](https://github.com/ynsr/workagent/issues/284)  
**Date:** 2026-12-15  
**Status:** Approved design (ready for implementation plan)

---

## 1. Problem & Goal

On the Dashboard page (`web/src/pages/Dashboard.tsx`), the current repository filter (`useRepoTabs` + `RepoTabsRow` / `StatusTable` inner pill tabs) has two core limitations:

1. **Narrow scope:** Selecting a repository only filters active worktrees inside `WorktreeBoard` and `StatusTable`. `DeactivatedTable`, `DeletedTable`, `CandidatesCard` (unlinked PR/MRs, recent issues, unregistered worktrees), `ReleaseCard`, `WorktreeFilterForm` suggestions, page-level banners (`pausedCount`, `invalidCount`), bulk actions, and JSON/CSV exports all ignore `?repo=`.
2. **Low discoverability and weak visual hierarchy:** The repo pills sit *below* `WorktreeFilterForm` and *inside* the active-worktrees section, with muted styling that blends into the page background. They also disappear completely when active worktrees are empty, even if the user has candidates, deleted worktrees, or release-ready repos.

**Goal:** Expand the `?repo=` filter to govern every component, banner, export, and bulk action on the Dashboard, and elevate it into a prominent, clutter-free page-level scope bar aligned with `web/DESIGN.md`.

---

## 2. Architecture & Data Flow

### Approach: Dashboard-owned scope + explicit props

`Dashboard.tsx` owns the single URL-backed `?repo=` state via a new `useDashboardRepoScope` hook (`web/src/lib/useDashboardRepoScope.ts`) and passes `repoFilter` (and `repos` where needed) explicitly to child components.

- **No backend changes required:** Every API endpoint already returns the repository metadata needed for client-side scoping (`worktree.repo`, `pr.repo_name ?? pr.repo`, `issue.repo_hint`, `candidateWorktree.repo` + `path`, `flow.repo_snapshot.repo`, `repo.release_branch`).
- **Zero extra network requests:** `Dashboard.tsx` reads the same React Query hooks (`useCandidatesPrs`, `useCandidatesIssues(false, 90, true)`, `useCandidatesWorktrees`, `useRepos`, `useStatusAll`, `useStatusInactive`, `useStatusDeleted`, `useFlows`) that `CandidatesCard` and `ReleaseCard` already subscribe to; React Query deduplicates identical query keys.
- **No React Context indirection:** Passing optional `repoFilter?: string` and `repos?: Repo[]` props matches the existing `filter={sharedFilter}` pattern and keeps every child component independently testable and reusable.
- `Dashboard.tsx` passes pre-filtered `scopedWorktrees` to `WorktreeBoard` and `StatusTable` and omits `repoTabs` on Dashboard so only `<RepoScopeBar />` renders. `StatusTable` accepts an optional `repos?: Repo[]` prop (`repos ?? repoTabs?.repos ?? []`) so per-repo `overlayHiddenByRow` keeps working without `repoTabs`. `RepoTabsRow` and `useRepoTabs` remain intact for `Runs.tsx`.

### Repository membership & counting (`useDashboardRepoScope`)

A registered repo appears in the Dashboard scope bar if it has **≥1 item anywhere on the Dashboard**:
- Active worktree (`useStatusAll`)
- Deactivated worktree (`useStatusInactive`, excluding active and deleted)
- Soft-deleted worktree (`useStatusDeleted`, where `deleted_at` is set)
- Candidate unlinked PR/MR (`useCandidatesPrs`)
- Candidate recent issue with matching `repo_hint` (`useCandidatesIssues(false, 90, true)`)
- Candidate unregistered worktree (`useCandidatesWorktrees`)
- Configured `release_branch` (`useRepos`)

Per-repo metadata returned by `useDashboardRepoScope`:
- `name`: registered repo name
- `activeCount`: count of active worktrees (displayed on the pill)
- `breakdown`: `{ active, deactivated, deleted, candidatePrs, candidateIssues, candidateWorktrees, hasReleaseBranch }` (displayed in the hover/focus tooltip and overflow picker)
- `otherCount`: count of active/deactivated/deleted worktrees that do not match any registered repo (`"(other)"` bucket; shown only when `otherCount > 0`)

Sorting: repos are ordered by `activeCount` descending, then `name.localeCompare` ascending.

**Stale `?repo=` URL handling:** While `repos` is still `undefined` (initial load), preserve the raw `?repo=` param rather than resetting it to `""`, so deep links (`/?repo=workagent`) never flash-reset on load. Once `repos` has loaded, if `raw` is non-empty, not `"(other)"`, and not in the computed repo list, fall back to `""` (`All repos`).

---

## 3. Redesigned `<RepoScopeBar />` UX

Component: `web/src/components/RepoScopeBar.tsx`, aligned with `web/DESIGN.md` (dark-first, near-neutral, token-led, compact density, sentence case, semantic color only, functional motion ≤150ms, no layout shift).

### Placement & visibility
- Rendered directly beneath `<PageHeader />`, **above** the paused-flows banner, invalid-worktree alert, and `WorktreeFilterForm`.
- Always rendered whenever `entries.length > 0 || otherCount > 0` — even when active worktrees are empty.
- `WorktreeBoard` and `StatusTable` omit `repoTabs` on Dashboard (receiving pre-filtered `scopedWorktrees` + `repos` on `StatusTable`) so only one repo selector appears on the Dashboard.

### Visual structure
- **Container:** `role="region" aria-label="Repository filter"` strip:
  - Unfiltered: `rounded-lg border border-border/80 bg-muted/35 px-2.5 py-2`
  - Filtered (`repoFilter !== ""`): `rounded-lg border border-primary/40 bg-primary/[0.04] px-2.5 py-2`
- **Left anchor:** `<FolderGit2 className="size-4 text-muted-foreground" aria-hidden />` + `<span className="text-xs font-medium text-muted-foreground">Repo</span>`.
- **1-click pills (hybrid row):**
  - `All repos` pill showing total active worktree count across all repos.
  - Up to **6** visible repo pills (`MAX_VISIBLE_REPOS = 6`). If the currently selected `repoFilter` is outside the top 6, replace the 6th slot with the selected repo so the active filter is always visible in the row.
  - **Active pill:** `bg-primary text-primary-foreground font-medium shadow-xs` with a `tabular-nums` count badge (`bg-primary-foreground/20 text-primary-foreground`).
  - **Inactive pill:** `border border-border/60 bg-background/70 text-foreground/90 hover:bg-background hover:text-foreground` with a `tabular-nums` active-worktree count badge (`text-muted-foreground` when `activeCount === 0`).
  - **`(other)` pill:** rendered only when `otherCount > 0`.
  - **Tooltip (`@/components/ui/tooltip`):** on hover/focus of each repo pill, displays a concise breakdown (e.g., `3 active · 1 deactivated · 2 PRs · 1 issue · release branch`), omitting zero sections.
- **Searchable overflow (`More (+N)`):**
  - Shown when `entries.length > MAX_VISIBLE_REPOS`.
  - Uses `Popover` (`@/components/ui/popover`) + `Command` (`@/components/ui/command`: `CommandInput`, `CommandList`, `CommandEmpty`, `CommandItem`) listing all repos with a checkmark on the active repo, active count, and compact section breakdown.
- **Clear button:**
  - When `repoFilter !== ""`, a right-aligned `Clear` button (`variant="quiet"`, `size="xs"`, `<X className="size-3.5" aria-hidden />`) resets `?repo=` to `""`.

---

## 4. Component-by-Component Filtering & Bulk Actions

When `repoFilter` is non-empty (a repo name or `"(other)"`):

| Component / Surface | Behavior |
|---|---|
| **Active worktrees (`WorktreeBoard` / `StatusTable`)** | Filtered via `repoKeyForItem(entry, repos) === repoFilter`. If 0 active worktrees match the selected repo, render an in-section empty state (`No active worktrees in <repo>` with a `Show all repos` button) instead of hiding `DeactivatedTable`, `DeletedTable`, `CandidatesCard`, and `ReleaseCard`. |
| **`WorktreeFilterForm`** | Receives the repo-scoped union of active + deactivated + deleted worktrees so issue-status and author dropdown options reflect only the selected repo. |
| **`DeactivatedTable`** | Receives repo-filtered deactivated worktrees from `Dashboard.tsx`, so the collapsed header count (`Show deactivated worktrees (N)`) and rows reflect the selected repo. |
| **`DeletedTable`** | Receives repo-filtered deleted worktrees from `Dashboard.tsx`, so the collapsed header count (`Show deleted worktrees (N)`) and rows reflect the selected repo. `Prune stale worktrees` remains available (confirm dialog explicitly states it prunes across registered repos). |
| **`CandidatesCard`** | Accepts optional `repoFilter?: string` and `repos?: Repo[]`:<br>• **Unlinked PR/MRs:** `repoKeyForItem({ repo: pr.repo_name ?? pr.repo }, repos) === repoFilter`.<br>• **Recent issues:** matched by `issue.repo_hint === repoFilter`. Issues with empty/missing `repo_hint` are counted separately (`unmappedCount`). `IssuesTab` receives `scopedIssues` (not unscoped `issues`) so `IssuesFilterForm` totals match the repo scope. When `repoFilter` is active and `unmappedCount > 0`, show an inline toggle (`Show N unmapped issues`, off by default, resets to `false` whenever `repoFilter` changes) — kept visible even when `scopedIssues.length === 0`.<br>• **Worktrees (unregistered):** `repoKeyForItem({ repo: wt.repo, worktree: wt.path }, repos) === repoFilter`.<br>• Tab counts, empty states, and `CardDescription` reflect the active repo scope. |
| **`ReleaseCard`** | Accepts optional `repoFilter?: string`: filters `branched` repos to `r.name === repoFilter` (or empty when `repoFilter === "(other)"`). When a selected repo has no release branch, renders a concise empty state (`<repo> has no release branch configured`). `Refresh` refreshes only the visible repo(s). |
| **Banners (`invalidCount`, `pausedCount`)** | `invalidCount` counts only invalid worktrees in the repo-scoped active map. `pausedCount` counts only paused flows whose `repoKeyForItem({ repo: f.repo_snapshot?.repo, worktree: worktrees?.[f.worktree_ref]?.worktree }, repos) === repoFilter`. |
| **Selections (`selected`, `deletedSel`)** | Pruned automatically against the repo-scoped active/deleted key sets whenever `repoFilter` changes, preventing hidden selections from leaking into bulk actions. |
| **Bulk actions (`Sync`, `Review`, `Fix`, `Close released`, `Cleanup merged`)** | When checkboxes are selected (`selCount > 0`, or `scopeKeys.length > 0` for `Close released`), operate on checked rows (already pruned to the active repo). When 0 checkboxes are selected and `repoFilter` is active:<br>• Labels show the repo scope (e.g., `Sync <repo> (3)` instead of `Sync all`).<br>• Confirm dialogs state the repo scope.<br>• `Sync`, `Review`, `Fix`, and `Close released` run per-key for the repo's scoped keys instead of passing `--all` / global `--released`.<br>• **`Cleanup merged`** filters `scopedWorktrees` client-side to eligible merged/closed entries (`prStatusOf(entry)` in `["merged", "closed"]`, `!entry.harness`, `entry.wt_valid !== false`) before invoking `cleanup <key>` per-key (never running `cleanup <key>` on open-PR or live-harness worktrees); if 0 entries are eligible, disables the action / shows an informational message. |
| **Exports (`Copy JSON`, `Download CSV`)** | Export only the repo-scoped active worktrees when `repoFilter` is active. |

---

## 5. Testing & Verification Strategy

- **Unit tests:** `web/src/lib/useDashboardRepoScope.test.ts` — aggregation across all 7 data sources, sorting, breakdown counts, `(other)` bucket, deep-link `?repo=` preservation before `repos` loads, stale `?repo=` fallback after load.
- **Component tests:**
  - `web/src/components/RepoScopeBar.test.tsx` — pill rendering, active styling & `aria-pressed`, active-repo promotion when >6 repos, `More (+N)` searchable popover, tooltip breakdown, `Clear` button.
  - `web/src/components/CandidatesCard.test.tsx` — repo filtering on PRs, issues (`repo_hint`), unregistered worktrees, and `Show N unmapped issues` toggle (default off, toggle on, resets on `repoFilter` change).
  - `web/src/components/ReleaseCard.test.tsx` — repo filtering, empty state when selected repo has no release branch, scoped refresh.
  - `web/src/pages/Dashboard.test.tsx` — page-level `RepoScopeBar` placement, no duplicate inner repo tabs, filtering of active/deactivated/deleted/banners/exports, selection pruning on repo switch, repo-scoped bulk actions, 0-active-worktrees-in-selected-repo empty state.
- **Quality gates:** `cd web && npm test && npm run typecheck && npm run lint && npm run build` and `uv run pytest -q`.
