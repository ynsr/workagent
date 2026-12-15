# Dashboard Repository Filter Expansion & UX Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expand the Dashboard `?repo=` filter to every Dashboard component, banner, export, and bulk action, and replace the buried inner repo pills with a prominent, clutter-free page-level `<RepoScopeBar />`.

**Architecture:** `Dashboard.tsx` owns `?repo=` via a new `useDashboardRepoScope` hook that aggregates repo membership and per-section counts across active/deactivated/deleted worktrees, candidates (PRs, issues, unregistered worktrees), and release-branch repos (reusing existing React Query caches with zero extra API calls). `Dashboard.tsx` renders `<RepoScopeBar />` directly under `<PageHeader />`, suppresses inner repo tabs in `WorktreeBoard`/`StatusTable`, and passes explicit `repoFilter` props down to every section.

**Tech Stack:** React 18, TypeScript 5.9 (`strict`), Tailwind CSS, Radix UI (`@radix-ui/react-popover`, `@radix-ui/react-tooltip`), `cmdk`, TanStack React Query, Vitest + React Testing Library.

**Spec:** `docs/superpowers/specs/2026-12-15-dashboard-repo-filter-design.md`

## Global Constraints

- No backend or API contract changes; all repo metadata is already returned by existing endpoints.
- Follow `web/DESIGN.md`: dark-first, token-led, sentence case everywhere, semantic color only, functional motion ≤150ms, no layout shift on refresh, dark + light theme support.
- Keep `RepoTabsRow` (`web/src/components/RepoTabs.tsx`) and `useRepoTabs` (`web/src/lib/useRepoTabs.ts`) intact for `Runs.tsx`.
- Keep new/rewritten source files ≤~500 lines, split by responsibility.
- Gates before completion: `cd web && npm test && npm run typecheck && npm run lint && npm run build` and `uv run pytest -q`.

## Review Focus

1. **Deep-link `?repo=foo` before `repos` resolves:** `useDashboardRepoScope` must NOT clear an unrecognized `?repo=` while `repos === undefined`, otherwise direct links flash-reset to `All repos` on load. (Pinned in Task 1)
2. **Selection leakage across repo switches:** Switching `?repo=` while rows are checked in `selected` or `deletedSel` must prune hidden keys before any bulk action can fire. (Pinned in Task 6)
3. **Repo with 0 active worktrees but ≥1 candidate/release item:** Must still appear in `RepoScopeBar` with muted `0`, and selecting it must NOT hide `CandidatesCard`/`ReleaseCard` behind the page-level "No linked worktrees yet" empty state. (Pinned in Tasks 1 & 6)
4. **`CandidatesCard` unmapped issues toggle lifecycle:** Must be hidden when `repoFilter === ""`, default to `false` when a repo is selected, and reset to `false` when `repoFilter` switches to another repo. (Pinned in Task 4)
5. **Repo-scoped bulk actions with 0 checkboxes:** `Sync`, `Review`, `Fix`, and `Close released` (keyed off `scopeKeys.length === 0`) must run per-key for the selected repo rather than sending `--all` / global `--released`; `Cleanup merged` must filter `scopedWorktrees` client-side to eligible merged/closed entries (`prStatusOf` in `["merged", "closed"]`, `!entry.harness`, `entry.wt_valid !== false`) before running `cleanup <key>`, never touching open-PR or live-harness worktrees. (Pinned in Task 6)

---

### Task 1: `useDashboardRepoScope` hook

**Files:**
- Create: `web/src/lib/useDashboardRepoScope.ts`
- Test: `web/src/lib/useDashboardRepoScope.test.ts`

**Interfaces:**
- Consumes: `repoKeyForItem` from `@/lib/useRepoTabs`; `CandidatePr`, `CandidateWorktree`, `IssueRow`, `Repo`, `WorktreeMap` from `@/lib/api`.
- Produces:
  - `export interface RepoSectionBreakdown { active: number; deactivated: number; deleted: number; candidatePrs: number; candidateIssues: number; candidateWorktrees: number; hasReleaseBranch: boolean }`
  - `export interface DashboardRepoEntry { name: string; activeCount: number; breakdown: RepoSectionBreakdown }`
  - `export interface DashboardRepoScope { repoFilter: string; setRepo: (next: string) => void; entries: DashboardRepoEntry[]; totalActive: number; otherCount: number; isReady: boolean }`
  - `export function useDashboardRepoScope(input: { repos: Repo[] | undefined; active?: WorktreeMap; deactivated?: WorktreeMap; deleted?: WorktreeMap; candidatePrs?: CandidatePr[]; candidateIssues?: IssueRow[]; candidateWorktrees?: CandidateWorktree[] }): DashboardRepoScope`

- [ ] **Step 1: Write the failing test**

Create `web/src/lib/useDashboardRepoScope.test.ts`:

```ts
import { describe, expect, it } from "vitest"
import { renderHook, act } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import type { ReactNode } from "react"
import { useDashboardRepoScope } from "@/lib/useDashboardRepoScope"
import type { Repo, WorktreeMap } from "@/lib/api"

const REPOS: Repo[] = [
  { name: "alpha", path: "/repos/alpha", release_branch: "release" },
  { name: "beta", path: "/repos/beta" },
  { name: "gamma", path: "/repos/gamma" },
]

function wrapper(initialEntry = "/") {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <MemoryRouter initialEntries={[initialEntry]}>{children}</MemoryRouter>
  }
}

describe("useDashboardRepoScope", () => {
  it("includes repos with any Dashboard item and sorts by activeCount desc then name asc", () => {
    const active: WorktreeMap = {
      "b-1": { repo: "/repos/beta", branch: "feat/1" },
      "b-2": { repo: "/repos/beta", branch: "feat/2" },
    }
    const { result } = renderHook(
      () =>
        useDashboardRepoScope({
          repos: REPOS,
          active,
          candidatePrs: [{ key: "1", number: 1, title: "PR", url: "https://x/1", branch: "b", updated: "", state: "open", repo: "/repos/gamma", repo_name: "gamma" }],
        }),
      { wrapper: wrapper() },
    )
    expect(result.current.entries.map((e) => [e.name, e.activeCount])).toEqual([
      ["beta", 2],
      ["alpha", 0], // included because release_branch is set
      ["gamma", 0], // included because candidatePrs has 1 item
    ])
    expect(result.current.entries[1]?.breakdown.hasReleaseBranch).toBe(true)
    expect(result.current.entries[2]?.breakdown.candidatePrs).toBe(1)
    expect(result.current.totalActive).toBe(2)
  })

  it("preserves ?repo= deep-link while repos is undefined and clears unknown repo once loaded", () => {
    const { result, rerender } = renderHook(
      ({ repos }: { repos: Repo[] | undefined }) =>
        useDashboardRepoScope({ repos, active: {} }),
      {
        initialProps: { repos: undefined as Repo[] | undefined },
        wrapper: wrapper("/?repo=unknown"),
      },
    )
    expect(result.current.isReady).toBe(false)
    expect(result.current.repoFilter).toBe("unknown")

    rerender({ repos: REPOS })
    expect(result.current.isReady).toBe(true)
    expect(result.current.repoFilter).toBe("")
  })

  it("tracks (other) worktrees and updates ?repo= via setRepo", () => {
    const active: WorktreeMap = {
      "x-1": { repo: "/unregistered/foo", branch: "feat/x" },
    }
    const { result } = renderHook(
      () => useDashboardRepoScope({ repos: REPOS, active }),
      { wrapper: wrapper() },
    )
    expect(result.current.otherCount).toBe(1)
    act(() => result.current.setRepo("(other)"))
    expect(result.current.repoFilter).toBe("(other)")
    act(() => result.current.setRepo(""))
    expect(result.current.repoFilter).toBe("")
  })
})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npx vitest run src/lib/useDashboardRepoScope.test.ts`
Expected: FAIL (cannot resolve `@/lib/useDashboardRepoScope`).

- [ ] **Step 3: Write minimal implementation**

Create `web/src/lib/useDashboardRepoScope.ts`:

```ts
import { useMemo } from "react"
import { useSearchParams } from "react-router-dom"
import type { CandidatePr, CandidateWorktree, IssueRow, Repo, WorktreeMap } from "@/lib/api"
import { repoKeyForItem } from "@/lib/useRepoTabs"

export interface RepoSectionBreakdown {
  active: number
  deactivated: number
  deleted: number
  candidatePrs: number
  candidateIssues: number
  candidateWorktrees: number
  hasReleaseBranch: boolean
}

export interface DashboardRepoEntry {
  name: string
  activeCount: number
  breakdown: RepoSectionBreakdown
}

export interface DashboardRepoScope {
  repoFilter: string
  setRepo: (next: string) => void
  entries: DashboardRepoEntry[]
  totalActive: number
  otherCount: number
  isReady: boolean
}

export interface DashboardRepoScopeInput {
  repos: Repo[] | undefined
  active?: WorktreeMap
  deactivated?: WorktreeMap
  deleted?: WorktreeMap
  candidatePrs?: CandidatePr[]
  candidateIssues?: IssueRow[]
  candidateWorktrees?: CandidateWorktree[]
}

function emptyBreakdown(hasReleaseBranch: boolean): RepoSectionBreakdown {
  return {
    active: 0,
    deactivated: 0,
    deleted: 0,
    candidatePrs: 0,
    candidateIssues: 0,
    candidateWorktrees: 0,
    hasReleaseBranch,
  }
}

function hasAnyItem(b: RepoSectionBreakdown): boolean {
  return (
    b.active > 0 ||
    b.deactivated > 0 ||
    b.deleted > 0 ||
    b.candidatePrs > 0 ||
    b.candidateIssues > 0 ||
    b.candidateWorktrees > 0 ||
    b.hasReleaseBranch
  )
}

export function useDashboardRepoScope({
  repos,
  active,
  deactivated,
  deleted,
  candidatePrs,
  candidateIssues,
  candidateWorktrees,
}: DashboardRepoScopeInput): DashboardRepoScope {
  const [params, setParams] = useSearchParams()
  const isReady = repos !== undefined
  const list = repos ?? []

  const { entries, totalActive, otherCount } = useMemo(() => {
    const byName = new Map<string, RepoSectionBreakdown>()
    for (const r of list) {
      byName.set(r.name, emptyBreakdown(Boolean(r.release_branch)))
    }
    let other = 0
    let activeTotal = 0

    for (const entry of Object.values(active ?? {})) {
      activeTotal += 1
      const key = repoKeyForItem(entry, list)
      const bucket = byName.get(key)
      if (bucket) bucket.active += 1
      else other += 1
    }
    for (const entry of Object.values(deactivated ?? {})) {
      const key = repoKeyForItem(entry, list)
      const bucket = byName.get(key)
      if (bucket) bucket.deactivated += 1
      else other += 1
    }
    for (const entry of Object.values(deleted ?? {})) {
      const key = repoKeyForItem(entry, list)
      const bucket = byName.get(key)
      if (bucket) bucket.deleted += 1
      else other += 1
    }
    for (const pr of candidatePrs ?? []) {
      const key = repoKeyForItem({ repo: pr.repo_name ?? pr.repo }, list)
      const bucket = byName.get(key)
      if (bucket) bucket.candidatePrs += 1
    }
    for (const issue of candidateIssues ?? []) {
      const hint = (issue.repo_hint ?? "").trim()
      if (!hint) continue
      const bucket = byName.get(hint)
      if (bucket) bucket.candidateIssues += 1
    }
    for (const wt of candidateWorktrees ?? []) {
      const key = repoKeyForItem({ repo: wt.repo, worktree: wt.path }, list)
      const bucket = byName.get(key)
      if (bucket) bucket.candidateWorktrees += 1
    }

    const result: DashboardRepoEntry[] = []
    for (const [name, breakdown] of byName.entries()) {
      if (!hasAnyItem(breakdown)) continue
      result.push({ name, activeCount: breakdown.active, breakdown })
    }
    result.sort((a, b) => {
      if (b.activeCount !== a.activeCount) return b.activeCount - a.activeCount
      return a.name.localeCompare(b.name)
    })
    return { entries: result, totalActive: activeTotal, otherCount: other }
  }, [list, active, deactivated, deleted, candidatePrs, candidateIssues, candidateWorktrees])

  const raw = (params.get("repo") ?? "").trim()
  const known =
    raw === "" ||
    (raw === "(other)" && otherCount > 0) ||
    entries.some((e) => e.name === raw)
  const repoFilter = !isReady ? raw : known ? raw : ""

  function setRepo(next: string) {
    const p = new URLSearchParams(params)
    if (next) p.set("repo", next)
    else p.delete("repo")
    setParams(p, { replace: true })
  }

  return { repoFilter, setRepo, entries, totalActive, otherCount, isReady }
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && npx vitest run src/lib/useDashboardRepoScope.test.ts`
Expected: PASS (3/3 tests).

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/useDashboardRepoScope.ts web/src/lib/useDashboardRepoScope.test.ts
git commit -m "[284] Add useDashboardRepoScope hook for page-wide Dashboard repo filtering"
```

---

### Task 2: `<RepoScopeBar />` component

**Files:**
- Create: `web/src/components/RepoScopeBar.tsx`
- Test: `web/src/components/RepoScopeBar.test.tsx`

**Interfaces:**
- Consumes: `DashboardRepoEntry`, `DashboardRepoScope`, `RepoSectionBreakdown` from `@/lib/useDashboardRepoScope`; `Button` from `@/components/ui/button`; `Tooltip`, `TooltipProvider` from `@/components/ui/tooltip`; `Popover`, `PopoverTrigger`, `PopoverContent` from `@/components/ui/popover`; `Command`, `CommandInput`, `CommandList`, `CommandEmpty`, `CommandItem` from `@/components/ui/command`; `Check`, `ChevronDown`, `FolderGit2`, `X` from `@/components/ui/icon`.
- Produces: `export function RepoScopeBar({ scope }: { scope: DashboardRepoScope }): JSX.Element | null`, `export function formatRepoBreakdown(b: RepoSectionBreakdown): string`.

- [ ] **Step 1: Write the failing test**

Create `web/src/components/RepoScopeBar.test.tsx`:

```tsx
import { describe, expect, it, vi } from "vitest"
import { render, screen, fireEvent } from "@testing-library/react"
import { RepoScopeBar, formatRepoBreakdown } from "@/components/RepoScopeBar"
import type { DashboardRepoEntry, DashboardRepoScope } from "@/lib/useDashboardRepoScope"

function makeEntry(name: string, active: number, extra: Partial<DashboardRepoEntry["breakdown"]> = {}): DashboardRepoEntry {
  return {
    name,
    activeCount: active,
    breakdown: {
      active,
      deactivated: 0,
      deleted: 0,
      candidatePrs: 0,
      candidateIssues: 0,
      candidateWorktrees: 0,
      hasReleaseBranch: false,
      ...extra,
    },
  }
}

function makeScope(overrides: Partial<DashboardRepoScope> = {}): DashboardRepoScope {
  return {
    repoFilter: "",
    setRepo: vi.fn(),
    entries: [makeEntry("alpha", 3), makeEntry("beta", 0, { candidatePrs: 2 })],
    totalActive: 3,
    otherCount: 0,
    isReady: true,
    ...overrides,
  }
}

describe("RepoScopeBar", () => {
  it("formats breakdown tooltip cleanly omitting zero sections", () => {
    expect(
      formatRepoBreakdown({
        active: 3,
        deactivated: 1,
        deleted: 0,
        candidatePrs: 2,
        candidateIssues: 1,
        candidateWorktrees: 0,
        hasReleaseBranch: true,
      }),
    ).toBe("3 active · 1 deactivated · 2 PRs · 1 issue · release branch")
  })

  it("renders All repos + repo pills, marks active with aria-pressed, and shows Clear when filtered", () => {
    const setRepo = vi.fn()
    render(<RepoScopeBar scope={makeScope({ repoFilter: "alpha", setRepo })} />)
    expect(screen.getByRole("region", { name: "Repository filter" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /alpha/i })).toHaveAttribute("aria-pressed", "true")
    const clearBtn = screen.getByRole("button", { name: /clear repository filter/i })
    fireEvent.click(clearBtn)
    expect(setRepo).toHaveBeenCalledWith("")
  })

  it("promotes active repo beyond top 6 into visible row and renders More (+N) overflow", () => {
    const entries = Array.from({ length: 8 }, (_, i) => makeEntry(`repo-${i + 1}`, 8 - i))
    render(<RepoScopeBar scope={makeScope({ entries, repoFilter: "repo-8", totalActive: 36 })} />)
    expect(screen.getByRole("button", { name: /repo-8/i })).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("button", { name: /more \(\+2\)/i })).toBeInTheDocument()
  })

  it("returns null when there are no repos and no (other) items", () => {
    const { container } = render(<RepoScopeBar scope={makeScope({ entries: [], otherCount: 0 })} />)
    expect(container.firstChild).toBeNull()
  })
})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npx vitest run src/components/RepoScopeBar.test.tsx`
Expected: FAIL (cannot resolve `@/components/RepoScopeBar`).

- [ ] **Step 3: Write minimal implementation**

Create `web/src/components/RepoScopeBar.tsx`:

```tsx
import { useMemo, useState } from "react"
import { Check, ChevronDown, FolderGit2, X } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/components/ui/command"
import { Tooltip, TooltipProvider } from "@/components/ui/tooltip"
import type { DashboardRepoEntry, DashboardRepoScope, RepoSectionBreakdown } from "@/lib/useDashboardRepoScope"
import { cn } from "@/lib/utils"

const MAX_VISIBLE_REPOS = 6

export function formatRepoBreakdown(b: RepoSectionBreakdown): string {
  const parts: string[] = []
  if (b.active > 0) parts.push(`${b.active} active`)
  if (b.deactivated > 0) parts.push(`${b.deactivated} deactivated`)
  if (b.deleted > 0) parts.push(`${b.deleted} deleted`)
  if (b.candidatePrs > 0) parts.push(`${b.candidatePrs} ${b.candidatePrs === 1 ? "PR" : "PRs"}`)
  if (b.candidateIssues > 0) parts.push(`${b.candidateIssues} ${b.candidateIssues === 1 ? "issue" : "issues"}`)
  if (b.candidateWorktrees > 0) parts.push(`${b.candidateWorktrees} unregistered`)
  if (b.hasReleaseBranch) parts.push("release branch")
  return parts.join(" · ") || "No items"
}

function pillClass(active: boolean): string {
  return cn(
    "inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-xs transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
    active
      ? "bg-primary font-medium text-primary-foreground shadow-xs"
      : "border border-border/60 bg-background/70 text-foreground/90 hover:bg-background hover:text-foreground",
  )
}

function countClass(active: boolean, count: number): string {
  return cn(
    "rounded px-1 py-0.5 font-mono text-[11px] leading-none tabular-nums",
    active
      ? "bg-primary-foreground/20 text-primary-foreground"
      : count > 0
        ? "bg-muted text-foreground/80"
        : "text-muted-foreground",
  )
}

export function RepoScopeBar({ scope }: { scope: DashboardRepoScope }) {
  const [moreOpen, setMoreOpen] = useState(false)
  const { repoFilter, setRepo, entries, totalActive, otherCount } = scope

  const { visible, overflowCount } = useMemo(() => {
    if (entries.length <= MAX_VISIBLE_REPOS) {
      return { visible: entries, overflowCount: 0 }
    }
    const top = entries.slice(0, MAX_VISIBLE_REPOS)
    const activeInTop = !repoFilter || repoFilter === "(other)" || top.some((e) => e.name === repoFilter)
    if (activeInTop) {
      return { visible: top, overflowCount: entries.length - MAX_VISIBLE_REPOS }
    }
    const activeEntry = entries.find((e) => e.name === repoFilter)
    if (!activeEntry) {
      return { visible: top, overflowCount: entries.length - MAX_VISIBLE_REPOS }
    }
    return {
      visible: [...entries.slice(0, MAX_VISIBLE_REPOS - 1), activeEntry],
      overflowCount: entries.length - MAX_VISIBLE_REPOS,
    }
  }, [entries, repoFilter])

  if (entries.length === 0 && otherCount === 0) return null

  const isFiltered = repoFilter !== ""

  return (
    <TooltipProvider>
      <div
        role="region"
        aria-label="Repository filter"
        className={cn(
          "mb-4 flex flex-wrap items-center gap-2 rounded-lg border px-2.5 py-2 transition-colors duration-150",
          isFiltered ? "border-primary/40 bg-primary/[0.04]" : "border-border/80 bg-muted/35",
        )}
      >
        <span className="inline-flex items-center gap-1.5 pr-1 text-xs font-medium text-muted-foreground">
          <FolderGit2 className="size-3.5 shrink-0" aria-hidden />
          Repo
        </span>

        <div className="flex flex-1 flex-wrap items-center gap-1.5">
          <button
            type="button"
            aria-pressed={!isFiltered}
            onClick={() => setRepo("")}
            className={pillClass(!isFiltered)}
          >
            <span>All repos</span>
            <span className={countClass(!isFiltered, totalActive)}>{totalActive}</span>
          </button>

          {visible.map((entry: DashboardRepoEntry) => {
            const active = repoFilter === entry.name
            return (
              <Tooltip key={entry.name} label={formatRepoBreakdown(entry.breakdown)}>
                <button
                  type="button"
                  aria-pressed={active}
                  onClick={() => setRepo(active ? "" : entry.name)}
                  className={pillClass(active)}
                >
                  <span className="max-w-[160px] truncate">{entry.name}</span>
                  <span className={countClass(active, entry.activeCount)}>{entry.activeCount}</span>
                </button>
              </Tooltip>
            )
          })}

          {otherCount > 0 ? (
            <button
              type="button"
              aria-pressed={repoFilter === "(other)"}
              onClick={() => setRepo(repoFilter === "(other)" ? "" : "(other)")}
              className={pillClass(repoFilter === "(other)")}
            >
              <span>(other)</span>
              <span className={countClass(repoFilter === "(other)", otherCount)}>{otherCount}</span>
            </button>
          ) : null}

          {overflowCount > 0 ? (
            <Popover open={moreOpen} onOpenChange={setMoreOpen}>
              <PopoverTrigger asChild>
                <Button variant="outline" size="xs" className="h-7 gap-1 text-xs">
                  More (+{overflowCount})
                  <ChevronDown className="size-3" aria-hidden />
                </Button>
              </PopoverTrigger>
              <PopoverContent align="start" className="w-72 p-0">
                <Command>
                  <CommandInput placeholder="Filter repositories…" />
                  <CommandList className="max-h-64">
                    <CommandEmpty>No matching repository.</CommandEmpty>
                    {entries.map((entry) => {
                      const active = repoFilter === entry.name
                      return (
                        <CommandItem
                          key={entry.name}
                          value={entry.name}
                          onSelect={() => {
                            setRepo(active ? "" : entry.name)
                            setMoreOpen(false)
                          }}
                          className="flex items-center justify-between gap-2 px-2.5 py-1.5 text-xs"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <Check className={cn("size-3.5 shrink-0", active ? "opacity-100" : "opacity-0")} aria-hidden />
                              <span className="truncate font-medium">{entry.name}</span>
                            </div>
                            <p className="truncate pl-5 text-[11px] text-muted-foreground">
                              {formatRepoBreakdown(entry.breakdown)}
                            </p>
                          </div>
                          <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                            {entry.activeCount}
                          </span>
                        </CommandItem>
                      )
                    })}
                  </CommandList>
                </Command>
              </PopoverContent>
            </Popover>
          ) : null}
        </div>

        {isFiltered ? (
          <Button
            variant="quiet"
            size="xs"
            onClick={() => setRepo("")}
            aria-label="Clear repository filter"
            className="h-7 gap-1 text-xs"
          >
            <X className="size-3.5" aria-hidden />
            Clear
          </Button>
        ) : null}
      </div>
    </TooltipProvider>
  )
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && npx vitest run src/components/RepoScopeBar.test.tsx`
Expected: PASS (4/4 tests).

- [ ] **Step 5: Commit**

```bash
git add web/src/components/RepoScopeBar.tsx web/src/components/RepoScopeBar.test.tsx
git commit -m "[284] Add redesigned RepoScopeBar with searchable overflow and tooltips"
```

---

### Task 3: Support standalone `repos` prop on `StatusTable` (omitting `repoTabs` on Dashboard)

**Files:**
- Modify: `web/src/components/StatusTableMain.tsx:100-120,169`
- Test: `web/src/components/StatusTableMain.test.tsx`

**Interfaces:**
- Produces:
  - `StatusTable` accepts optional `repos?: Repo[]` prop; `StatusTableMain.tsx:169` resolves `const repos = reposProp ?? repoTabs?.repos ?? []` so per-repo `overlayHiddenByRow` continues to work when `Dashboard.tsx` omits `repoTabs` (and passes pre-filtered `scopedWorktrees`).

- [ ] **Step 1: Write failing test in `StatusTableMain.test.tsx`**

Add a test in `web/src/components/StatusTableMain.test.tsx` asserting that passing `repos={[...]}` without `repoTabs` does not render `"Filter by repo"` pills while still applying per-repo `overlayHiddenByRow` settings.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npx vitest run src/components/StatusTableMain.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Add optional `repos?: Repo[]` prop to `StatusTableMain.tsx`**

In `web/src/components/StatusTableMain.tsx`:
- Add `repos?: Repo[]` to `StatusTable` props.
- Update line 169 from `const repos = repoTabs?.repos ?? []` to `const repos = reposProp ?? repoTabs?.repos ?? []` (and include `reposProp` in the `useMemo` dependency array).

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && npx vitest run src/components/StatusTableMain.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/StatusTableMain.tsx web/src/components/StatusTableMain.test.tsx
git commit -m "[284] Accept standalone repos prop on StatusTable without repoTabs"
```

---

### Task 4: Repo filtering + unmapped issues toggle in `CandidatesCard`

**Files:**
- Modify: `web/src/components/CandidatesCard.tsx:41-205`
- Test: `web/src/components/CandidatesCard.test.tsx`

**Interfaces:**
- Consumes: `repoKeyForItem` from `@/lib/useRepoTabs`; `Repo` from `@/lib/api`.
- Produces: `export function CandidatesCard({ repoFilter = "", repos = [] }: { repoFilter?: string; repos?: Repo[] } = {})`.

- [ ] **Step 1: Write failing tests in `CandidatesCard.test.tsx`**

Add tests covering:
1. When `repoFilter="alpha"` is passed:
   - Unlinked PR/MRs tab shows only PRs matching `alpha`.
   - Worktrees tab shows only unregistered worktrees matching `alpha`.
   - Recent issues tab shows only issues with `repo_hint === "alpha"`, and displays a `Show N unmapped issues` toggle when issues have no `repo_hint`.
2. Clicking `Show N unmapped issues` reveals unmapped issues; switching `repoFilter` to `"beta"` resets the toggle to `false`.
3. When `repoFilter=""` (All repos), all items show and no unmapped toggle is rendered.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npx vitest run src/components/CandidatesCard.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement repo filtering in `CandidatesCard.tsx`**

In `web/src/components/CandidatesCard.tsx`:
- Accept `{ repoFilter = "", repos = [] }: { repoFilter?: string; repos?: Repo[] } = {}`.
- Add `const [showUnmappedIssues, setShowUnmappedIssues] = useState(false)` and `useEffect(() => { setShowUnmappedIssues(false) }, [repoFilter])`.
- Filter `prs`:
  ```ts
  const allPrs = prsQuery.data?.prs ?? []
  const prs = useMemo(
    () => (repoFilter ? allPrs.filter((pr) => repoKeyForItem({ repo: pr.repo_name ?? pr.repo }, repos) === repoFilter) : allPrs),
    [allPrs, repoFilter, repos],
  )
  ```
- Filter `scanned` worktrees:
  ```ts
  const allScanned = worktreesQuery.data?.worktrees ?? []
  const scanned = useMemo(
    () => (repoFilter ? allScanned.filter((wt) => repoKeyForItem({ repo: wt.repo, worktree: wt.path }, repos) === repoFilter) : allScanned),
    [allScanned, repoFilter, repos],
  )
  ```
- Partition `issues` before passing into `filterIssues`:
  ```ts
  const { scopedIssues, unmappedIssueCount } = useMemo(() => {
    if (!repoFilter) return { scopedIssues: issues, unmappedIssueCount: 0 }
    let unmapped = 0
    const matched: IssueRow[] = []
    for (const issue of issues) {
      const hint = (issue.repo_hint ?? "").trim()
      if (!hint) {
        unmapped += 1
        if (showUnmappedIssues) matched.push(issue)
      } else if (hint === repoFilter) {
        matched.push(issue)
      }
    }
    return { scopedIssues: matched, unmappedIssueCount: unmapped }
  }, [issues, repoFilter, showUnmappedIssues])
  ```
- Feed `scopedIssues` into both `filter.filtered` AND `IssuesTab`'s `issues` prop (so `IssuesFilterForm`'s `total` reflects `scopedIssues.length` rather than unscoped `issues.length`). Render the compact inline toggle button inside `IssuesTab` whenever `repoFilter && unmappedIssueCount > 0` (even when `scopedIssues.length === 0`):
  `Show ${unmappedIssueCount} unmapped ${unmappedIssueCount === 1 ? "issue" : "issues"}` / `Hide unmapped issues`.
- Update `CardDescription` to note `for ${repoFilter}` when `repoFilter` is non-empty.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && npx vitest run src/components/CandidatesCard.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/CandidatesCard.tsx web/src/components/CandidatesCard.test.tsx
git commit -m "[284] Filter CandidatesCard by selected repo with unmapped issues toggle"
```

---

### Task 5: Repo filtering in `ReleaseCard`

**Files:**
- Modify: `web/src/components/ReleaseCard.tsx:53-170`
- Test: `web/src/components/ReleaseCard.test.tsx`

**Interfaces:**
- Produces: `export function ReleaseCard({ repoFilter = "" }: { repoFilter?: string } = {})`.

- [ ] **Step 1: Write failing tests in `ReleaseCard.test.tsx`**

Add tests covering:
1. When `repoFilter="alpha"` is passed and both `alpha` and `beta` have release branches, only `alpha` renders and `Refresh` only refreshes `alpha`.
2. When `repoFilter="beta"` is passed and `beta` has no release branch, renders empty state `beta has no release branch configured`.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npx vitest run src/components/ReleaseCard.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement repo filtering in `ReleaseCard.tsx`**

In `web/src/components/ReleaseCard.tsx`:
- Accept `{ repoFilter = "" }: { repoFilter?: string } = {}`.
- Compute `branched`:
  ```ts
  const allBranched = (repos ?? []).filter((r) => r.release_branch)
  const branched = repoFilter ? allBranched.filter((r) => r.name === repoFilter) : allBranched
  const branchedNames = branched.map((r) => r.name)
  ```
- When `branched.length === 0 && repoFilter`: render `EmptyState` with title `"No release branch"` and description `` `${repoFilter} has no release branch configured.` ``.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && npx vitest run src/components/ReleaseCard.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/ReleaseCard.tsx web/src/components/ReleaseCard.test.tsx
git commit -m "[284] Filter ReleaseCard by selected repo"
```

---

### Task 6: Full `Dashboard.tsx` integration (scope bar, banners, selections, exports, bulk actions)

**Files:**
- Modify: `web/src/pages/Dashboard.tsx`
- Test: `web/src/pages/Dashboard.test.tsx`

**Interfaces:**
- Consumes: `useDashboardRepoScope` from `@/lib/useDashboardRepoScope`; `RepoScopeBar` from `@/components/RepoScopeBar`; `repoKeyForItem` from `@/lib/useRepoTabs`; `useCandidatesIssues`, `useCandidatesPrs`, `useCandidatesWorktrees` from `@/lib/queries`.

- [ ] **Step 1: Write failing tests in `Dashboard.test.tsx`**

Add tests covering:
1. `RepoScopeBar` renders directly under `PageHeader`, and no duplicate inner `"Filter by repo"` bar renders inside `WorktreeBoard`/`StatusTable`.
2. Selecting a repo filters active worktrees, `DeactivatedTable` count, `DeletedTable` count, `invalidCount` banner, `pausedCount` banner, `CandidatesCard`, and `ReleaseCard`.
3. Selecting a repo with 0 active worktrees (e.g., only a release branch or candidate PR) renders `No active worktrees in <repo>` with a `Show all repos` button while keeping `CandidatesCard` and `ReleaseCard` visible.
4. Switching `?repo=` prunes `selected` and `deletedSel` so hidden keys cannot be sent to bulk actions.
5. With `repoFilter="alpha"` and 0 checkboxes checked, clicking `Sync` / `Review` / `Fix` / `Close released` / `Cleanup merged` scopes labels and confirm dialog to `alpha` and dispatches per-key runs for `alpha` instead of `--all` / global `--merged` / global `--released`.
6. `Copy JSON` and `Download CSV` export only the repo-scoped active worktrees.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npx vitest run src/pages/Dashboard.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Wire `Dashboard.tsx`**

In `web/src/pages/Dashboard.tsx`:
1. Subscribe to `useCandidatesPrs()`, `useCandidatesIssues(false, 90, true)`, and `useCandidatesWorktrees()` (deduplicated with `CandidatesCard` via React Query).
2. Compute `inactiveMap` (`inactiveAll` minus active and deleted) and `deletedMap` (`deletedAll` where `deleted_at` is set).
3. Replace `useRepoTabs(...)` with `repoScope = useDashboardRepoScope({ repos, active: worktrees, deactivated: inactiveMap, deleted: deletedMap, candidatePrs: prsQuery.data?.prs, candidateIssues: issuesQuery.data?.issues, candidateWorktrees: candidateWtsQuery.data?.worktrees })`.
4. Derive repo-scoped maps (`scopedWorktrees`, `scopedInactive`, `scopedDeleted`) using `repoKeyForItem(entry, repos ?? []) === repoScope.repoFilter` when `repoScope.repoFilter !== ""`.
5. Compute `activeKeys` from `scopedWorktrees` and `deletedKeys` from `scopedDeleted` — the existing `pruneSet` effects automatically prune `selected` and `deletedSel` whenever `repoScope.repoFilter` changes.
6. Scope `invalidCount` to `scopedWorktrees`, and `pausedCount` to paused flows matching `repoScope.repoFilter` via `repoKeyForItem({ repo: f.repo_snapshot?.repo, worktree: worktrees?.[f.worktree_ref]?.worktree }, repos ?? [])`.
7. Scope `handleCopyJson` and `handleDownloadCsv` to `scopedWorktrees`.
8. Scope bulk actions:
   - `handleSyncAll`, `handleReviewAll`, `handleFixAll`: when `selCount === 0` and `repoScope.repoFilter !== ""`, target `Object.keys(scopedWorktrees).sort()` per-key with repo-scoped labels (`Sync ${repoScope.repoFilter} (${n})`) and confirm dialog scope details.
   - `handleCloseReleased`: key off `scopeKeys.length === 0` (NOT `selCount === 0`, so `deletedSel` selections in `DeletedTable` are respected). When `scopeKeys.length === 0` and `repoScope.repoFilter !== ""`, target `[...Object.keys(scopedWorktrees), ...Object.keys(scopedInactive), ...Object.keys(scopedDeleted)].sort()` per-key.
   - `handleCleanupMerged`: when `repoScope.repoFilter !== ""`, compute eligible merged/closed keys client-side (`Object.entries(scopedWorktrees).filter(([, e]) => (prStatusOf(e) === "merged" || prStatusOf(e) === "closed") && !e.harness && e.wt_valid !== false).map(([k]) => k).sort()`). If 0 eligible, disable the action / show an informational toast; otherwise confirm and run `cleanup <key>` per eligible key (never running `cleanup <key>` on open-PR or live-harness worktrees).
9. Render `<RepoScopeBar scope={repoScope} />` directly below `<PageHeader />`.
10. Pass `scopedWorktrees` (omitting `repoTabs`) to `WorktreeBoard` and `StatusTable` (passing `repos={repos}` to `StatusTable` so `overlayHiddenByRow` keeps working); pass `scopedInactive` to `DeactivatedTable`, `scopedDeleted` to `DeletedTable`, `repoFilter={repoScope.repoFilter}` + `repos={repos}` to `CandidatesCard`, and `repoFilter={repoScope.repoFilter}` to `ReleaseCard`.
11. When `repoScope.repoFilter !== ""` and `Object.keys(scopedWorktrees).length === 0`, render a compact in-section `EmptyState` (`No active worktrees in ${repoScope.repoFilter}` + `Show all repos` button calling `repoScope.setRepo("")`).

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && npx vitest run src/pages/Dashboard.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/pages/Dashboard.tsx web/src/pages/Dashboard.test.tsx
git commit -m "[284] Integrate page-wide RepoScopeBar and repo-scoped actions in Dashboard"
```

---

### Task 7: Final verification & QA gate

**Files:**
- None (verification only)

- [ ] **Step 1: Run full frontend test suite, typecheck, lint, and build**

Run: `cd web && npm test && npm run typecheck && npm run lint && npm run build`
Expected: All PASS, 0 errors, 0 warnings.

- [ ] **Step 2: Run full backend test suite**

Run: `uv run pytest -q`
Expected: All PASS.

- [ ] **Step 3: Review `web/DESIGN.md` QA checklist**

Verify:
- Dark and light themes both render with clear contrast and semantic tokens.
- Focus rings and keyboard navigation work on all pills, `More` popover, and `Clear` button.
- No layout shift on data refresh; no duplicate repo filter bars.
