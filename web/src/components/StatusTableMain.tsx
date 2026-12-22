import { Fragment, useEffect, useMemo, useRef, useState } from "react"
import { useNavigate, useSearchParams } from "react-router-dom"
import { Search, XCircle } from "@/components/ui/icon"
import type { FlowRow, Repo, WorktreeMap } from "@/lib/api"
import { FlowStepper } from "@/components/FlowStepper"
import { repoKeyForItem } from "@/lib/useRepoTabs"
import { prLabel, prUrl } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { WorktreeDetail } from "@/components/WorktreeDetail"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { CiBadge, IssueStatusBadge, PrBadge } from "@/components/StateBadge"
import { StatusGlyph, StatusLabel, deliveryStatusTone } from "@/components/StatusGlyph"
import { EmptyState } from "@/components/StatusFeedback"
import { cn } from "@/lib/utils"
import type { StatusTableActions, StatusTableEmbed, StatusTableSelection } from "@/components/StatusTable"
import { RowActions } from "@/components/StatusActions"
import { CopyCell } from "@/components/CopyCell"
import { hiddenOverlayIds } from "@/lib/overlayButtons"
import { CommitsCell, ProdtestCell, ReviewsCell } from "@/components/StatusCells"
import { exactDateTime, relativeDate, shortWorktreePath } from "@/lib/format"
import {
  EMPTY_WORKTREE_FILTERS,
  isIssueNotDone,
  issueStatusOf,
  issueStatusOptions,
  prStatusOf,
  worktreeMatchesFilter,
  type IssueFilter,
  type PrStatusFilter,
  type WorktreeFilterState,
} from "@/lib/worktreeFilter"

export type { PrStatusFilter, IssueFilter }
export { prStatusOf, issueStatusOf, issueStatusOptions, isIssueNotDone }
export type { WorktreeFilterState }
import { latestFlowForWorktree } from "@/lib/flows"
function RepoTab({ active, label, onClick }: { active: boolean; label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={
        active
          ? "min-h-11 rounded-full bg-primary px-3.5 text-sm font-medium text-primary-foreground"
          : "min-h-11 rounded-full border px-3.5 text-sm text-muted-foreground hover:text-foreground"
      }
    >
      {label}
    </button>
  )
}

/**
 * Fast open/close reveal for row details (~160ms). Grid-rows animation
 * (no max-height guessing, no unmount jump); hidden stays mounted to
 * animate the close. `motion-reduce` skips animation entirely.
 */
function DetailReveal({
  open,
  children,
}: {
  open: boolean
  children: React.ReactNode
}) {
  return (
    <div
      className={cn(
        "grid transition-[grid-template-rows,opacity] duration-150 ease-out motion-reduce:transition-none",
        open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0",
      )}
    >
      <div className="overflow-hidden">
        <div
          className={cn(
            "transition-transform duration-150 ease-out motion-reduce:transition-none",
            open ? "translate-y-0" : "-translate-y-1",
          )}
        >
          {children}
        </div>
      </div>
    </div>
  )
}
/**
 * Worktrees table (GET /api/status or /api/links worktrees).
 * Table at ≥640px, cards below. Search is `?q=`-backed (Runs pattern);
 * default sort is added_at desc, entries without a stamp last.
 */
export function StatusTable({
  worktrees,
  actions,
  showWorktree = false,
  networkExposed = false,
  className,
  repoTabs,
  repos: reposProp,
  selection,
  embed,
  focusedKey,
  flows,
}: {
  worktrees: WorktreeMap
  actions: StatusTableActions
  showWorktree?: boolean
  networkExposed?: boolean
  className?: string
  repoTabs?: { repoFilter: string; setRepo: (v: string) => void; tabs: { names: string[]; counts: Map<string, number>; other: number }; repos: Repo[] }
  repos?: Repo[]
  selection?: StatusTableSelection
  embed?: StatusTableEmbed
  focusedKey?: string
  flows?: FlowRow[]
}) {
  const navigate = useNavigate()
  const selParam = embed?.selParam === undefined ? "sel" : embed.selParam
  const [params, setParams] = useSearchParams()
  const filterParam = embed?.filterParam === undefined ? "q" : embed.filterParam
  const prParam = filterParam === null ? null : `${filterParam}_pr`
  const issueParam = filterParam === null ? null : `${filterParam}_issue`
  const authorParam = filterParam === null ? null : `${filterParam}_author`
  const externalFilter = embed?.externalFilter ?? null
  // Shared-filter mode (Dashboard, issue #102): the parent owns one
  // WorktreeFilterState applied to every table; the table skips its own
  // URL filter. Otherwise the classic self-owned `?q=` toolbar applies.
  const urlFilter: WorktreeFilterState = {
    q: filterParam === null ? "" : (params.get(filterParam) ?? ""),
    pr: (prParam === null ? "" : (params.get(prParam) ?? "").trim().toLowerCase()) as PrStatusFilter,
    issue: (issueParam === null ? "" : (params.get(issueParam) ?? "").trim()) as IssueFilter,
    author: authorParam === null ? "" : (params.get(authorParam) ?? ""),
  }
  const filter: WorktreeFilterState = externalFilter ?? urlFilter
  const usesExternalFilter = externalFilter !== null && externalFilter !== undefined
  const q = usesExternalFilter ? filter.q : filter.q.trim()
  const prFilter = filter.pr
  const issueFilter = filter.issue
  const authorFilter = usesExternalFilter ? filter.author : filter.author.trim()
  const [expanded, setExpanded] = useState<string | null>(null)
  const repoFilter = repoTabs?.repoFilter ?? ""
  // `?sel=` carries the keys across refresh/share; unknown keys dropped
  // (null selParam = internal-only, safe for embedded second tables).
  const [internalSel, setInternalSel] = useState<Set<string>>(new Set<string>())
  const sel = selection?.selected ?? internalSel
  function writeSel(next: Set<string>) {
    if (selection?.onSelectionChange) selection.onSelectionChange(next)
    else setInternalSel(next)
    if (selParam === null) return
    const p = new URLSearchParams(params)
    if (next.size > 0) p.set(selParam, [...next].sort().join(","))
    else p.delete(selParam)
    setParams(p, { replace: true })
  }

  const authorOptions = useMemo(() => {
    const names = new Set<string>()
    for (const entry of Object.values(worktrees)) {
      const a = (entry?.pr_detail?.author ?? "").trim()
      if (a) names.add(a)
    }
    return [...names].sort((a, b) => a.localeCompare(b))
  }, [worktrees])
  const statusOptions = useMemo(() => issueStatusOptions(worktrees), [worktrees])
  /** Row-key → per-repo hidden overlay ids. repos carry `overlay_buttons`
   * ({button_id: false} hides); rows resolve via the same repo matcher as
   * the repo tabs. Missing repo/map → empty set (all visible). */
  const overlayHiddenByRow = useMemo(() => {
    const repos = reposProp ?? repoTabs?.repos ?? []
    const byRepo = new Map<string, Set<string>>()
    for (const r of repos) byRepo.set(r.name, hiddenOverlayIds(r.overlay_buttons))
    const out = new Map<string, Set<string>>()
    for (const key of Object.keys(worktrees)) {
      const entry = worktrees[key]
      if (!entry) continue
      const repoKey = repoKeyForItem(entry, repos)
      out.set(key, byRepo.get(repoKey) ?? new Set<string>())
    }
    return out
  }, [worktrees, reposProp, repoTabs])
  const keys = useMemo(() => {
    const f: WorktreeFilterState = { q, pr: prFilter, issue: issueFilter, author: authorFilter }
    const repoOf = repoTabs ? (entry: WorktreeMap[string]) => repoKeyForItem(entry, repoTabs.repos) : undefined
    const visible = Object.keys(worktrees).filter((key) => {
      const entry = worktrees[key]
      if (!entry) return false
      return worktreeMatchesFilter(key, entry, f, repoFilter, repoOf)
    })
    const byAdded = (a: string, b: string) =>
      (worktrees[b]?.added_at ?? "").localeCompare(worktrees[a]?.added_at ?? "")
    // Multi-repo fan-out: child rows (parent_key_ref set to a distinct visible
    // top-level parent) render directly under their parent; self-references,
    // cycles, and orphaned children stay top-level so rows are never hidden.
    const parents = visible
      .filter((k) => {
        const p = worktrees[k]?.parent_key_ref
        return !p || p === k
      })
      .sort(byAdded)
    const parentSet = new Set(parents)
    const childrenOf = new Map<string, string[]>()
    const orphans: string[] = []
    for (const k of visible
      .filter((k) => {
        const p = worktrees[k]?.parent_key_ref
        return Boolean(p && p !== k)
      })
      .sort(byAdded)) {
      const p = worktrees[k]?.parent_key_ref ?? ""
      if (p && parentSet.has(p)) {
        const list = childrenOf.get(p) ?? []
        list.push(k)
        childrenOf.set(p, list)
      } else {
        orphans.push(k)
      }
    }
    return [...parents.flatMap((p) => [p, ...(childrenOf.get(p) ?? [])]), ...orphans.sort(byAdded)]
  }, [worktrees, q, repoFilter, repoTabs, prFilter, issueFilter, authorFilter])
  const hydratedFor = useRef<string>("")
  useEffect(() => {
    if (selParam === null) return
    const known = Object.keys(worktrees).sort().join(",")
    if (hydratedFor.current === known) return
    hydratedFor.current = known
    const raw = (params.get(selParam) ?? "").split(",").map((s) => s.trim()).filter(Boolean)
    const valid = raw.filter((k) => k in worktrees)
    if (valid.length === 0) return
    const next = new Set(valid)
    if (selection?.onSelectionChange) selection.onSelectionChange(next)
    else setInternalSel(next)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [worktrees])

  // Report filtered visible keys (select-all scope); join-guard avoids loops.
  const visibleJoined = keys.join("\0")
  const lastVisible = useRef<string>("")
  useEffect(() => {
    if (lastVisible.current === visibleJoined) return
    lastVisible.current = visibleJoined
    selection?.onVisibleKeys?.(keys)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visibleJoined])

  function setParam(param: string | null, next: string) {
    if (usesExternalFilter && embed?.onExternalFilterChange) {
      const trimmed = next.trim()
      if (param === filterParam) embed.onExternalFilterChange({ ...filter, q: next })
      else if (param === prParam) embed.onExternalFilterChange({ ...filter, pr: (trimmed.toLowerCase() || "") as PrStatusFilter })
      else if (param === issueParam) embed.onExternalFilterChange({ ...filter, issue: trimmed })
      else if (param === authorParam) embed.onExternalFilterChange({ ...filter, author: next })
      return
    }
    if (param === null) return
    const p = new URLSearchParams(params)
    if (next.trim()) p.set(param, next.trim())
    else p.delete(param)
    setParams(p, { replace: true })
  }

  function clearFilters() {
    if (usesExternalFilter && embed?.onExternalFilterChange) {
      embed.onExternalFilterChange({ ...EMPTY_WORKTREE_FILTERS })
      return
    }
    if (filterParam === null) return
    const p = new URLSearchParams(params)
    p.delete(filterParam)
    if (prParam) p.delete(prParam)
    if (issueParam) p.delete(issueParam)
    if (authorParam) p.delete(authorParam)
    setParams(p, { replace: true })
  }

  const hasActiveFilters = Boolean(q || prFilter || issueFilter || authorFilter)
  // hideFilter (Dashboard shared form, issue #102/105): skip the inner
  // filter row — one shared form owns text/PR/issue/author. The selection
  // pill above still renders so embedded tables keep clear-selection.
  // Repo tabs are NOT part of the shared form (q/PR/issue/author only) and
  // `?repo=` still filters rows, so they keep rendering: Dashboard passes
  // them only to this main table, where they own the repo filter.
  const showFilterRow = !embed?.hideFilter
  const showRepoTabs = !!repoTabs && (repoTabs.tabs.names.length > 0 || repoTabs.tabs.other > 0)
  return (
    <div className={cn("min-w-0", className)}>
      {sel.size > 0 ? (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full border bg-muted px-3 py-1 text-sm">
            <span>{sel.size} selected</span>
            <button
              aria-label={`Clear selection (${sel.size} worktrees)`}
              onClick={() => writeSel(new Set())}
              className="text-muted-foreground hover:text-foreground"
            >
              <XCircle aria-hidden className="size-4" />
            </button>
          </span>
        </div>
      ) : null}
      {showFilterRow ? (
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative min-w-52 flex-1 sm:max-w-xs">
          <Search aria-hidden className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={usesExternalFilter ? q : (filterParam === null ? "" : (params.get(filterParam) ?? ""))}
            onChange={(e) => setParam(filterParam, e.target.value)}
            placeholder="Filter by key, branch, PR, path…"
            aria-label="Filter worktrees"
            className="pl-8"
          />
        </div>
        <Select value={prFilter || "all"} onValueChange={(v) => setParam(prParam, v === "all" ? "" : v)}>
          <SelectTrigger size="sm" aria-label="Filter by PR status" className="w-36">
            <SelectValue placeholder="PR status" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">PR: all</SelectItem>
            <SelectItem value="open">PR: open</SelectItem>
            <SelectItem value="merged">PR: merged</SelectItem>
            <SelectItem value="closed">PR: closed</SelectItem>
            <SelectItem value="none">PR: none</SelectItem>
          </SelectContent>
        </Select>
        <Select value={issueFilter || "all"} onValueChange={(v) => setParam(issueParam, v === "all" ? "" : v)}>
          <SelectTrigger size="sm" aria-label="Filter by issue status" className="w-44">
            <SelectValue placeholder="Issue status" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Issue: all</SelectItem>
            <SelectItem value="not-done">Issue: not done</SelectItem>
            {statusOptions.map((s) => (
              <SelectItem key={s} value={s}>
                {`Issue: ${s}`}
              </SelectItem>
            ))}
            <SelectItem value="none">Issue: none</SelectItem>
          </SelectContent>
        </Select>
        <Select value={authorFilter || "all"} onValueChange={(v) => setParam(authorParam, v === "all" ? "" : v)}>
          <SelectTrigger size="sm" aria-label="Filter by PR author" className="w-40">
            <SelectValue placeholder="Author" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Author: all</SelectItem>
            {authorOptions.map((a) => (
              <SelectItem key={a} value={a}>
                {a}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {hasActiveFilters ? (
          <button
            type="button"
            onClick={clearFilters}
            className="inline-flex items-center gap-1.5 rounded-full border bg-muted px-3 py-1 text-sm text-muted-foreground hover:text-foreground"
          >
            Clear filters
            <XCircle aria-hidden className="size-4" />
          </button>
        ) : null}
      </div>
      ) : null}

      {showRepoTabs ? (
        <div role="group" aria-label="Filter by repo" className="mb-3 flex flex-wrap gap-1.5">
          <RepoTab active={!repoFilter} label={`All repos (${repoTabs!.tabs.names.reduce((n, name) => n + (repoTabs!.tabs.counts.get(name) ?? 0), 0) + repoTabs!.tabs.other})`} onClick={() => repoTabs!.setRepo("")} />
          {repoTabs!.tabs.names.map((n) => (
            <RepoTab
              key={n}
              active={repoFilter === n}
              label={`${n} (${repoTabs!.tabs.counts.get(n) ?? 0})`}
              onClick={() => repoTabs!.setRepo(n)}
            />
          ))}
          {repoTabs!.tabs.other > 0 ? (
            <RepoTab
              active={repoFilter === "(other)"}
              label={`(other) (${repoTabs!.tabs.other})`}
              onClick={() => repoTabs!.setRepo("(other)")}
            />
          ) : null}
        </div>
      ) : null}

      {keys.length === 0 && hasActiveFilters ? (
        <EmptyState
          title="No worktrees match this filter"
          description="Nothing matches the current filters."
        >
          <Button variant="outline" size="sm" onClick={clearFilters}>
            Clear filters
          </Button>
        </EmptyState>
      ) : (
        <>
          {/* Desktop table */}
          <div className="hidden min-w-0 sm:block">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10">
                    <Checkbox
                      checked={keys.length > 0 && keys.every((k) => sel.has(k)) ? true : keys.some((k) => sel.has(k)) ? "indeterminate" : false}
                      onCheckedChange={(v) => {
                        const next = new Set(sel)
                        if (v === true) keys.forEach((k) => next.add(k))
                        else keys.forEach((k) => next.delete(k))
                        writeSel(next)
                      }}
                      aria-label="Select all visible worktrees"
                    />
                  </TableHead>
                  <TableHead className="w-9 text-center">
                    <span className="sr-only">Status</span>
                  </TableHead>
                  <TableHead>Worktree</TableHead>
                  <TableHead className="w-28 text-center">Issue</TableHead>
                  <TableHead>{showWorktree ? "Path" : "Branch"}</TableHead>
                  <TableHead className="w-20">Behind|Ahead</TableHead>
                  <TableHead>PR / MR</TableHead>
                  <TableHead className="w-14 text-center">CI</TableHead>
                  <TableHead className="w-20 text-center">Reviews</TableHead>
                  <TableHead className="w-20 text-center">Prodtest</TableHead>
                  <TableHead>Added</TableHead>
                  <TableHead className="w-24 text-right">
                    <span className="sr-only">Actions</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {keys.map((key) => {
                  const entry = worktrees[key]
                  if (!entry) return null
                  const detailOpen = expanded === key
                  const invalid = entry.wt_valid === false
                  const statusTone = deliveryStatusTone(entry)
                  const statusLabel =
                    entry.display_status ||
                    (entry.kanban_column ? entry.kanban_column.replace(/_/g, " ") : "Unknown status")
                  return (
                    <Fragment key={key}>
                      <TableRow tabIndex={0} aria-selected={sel.has(key)} data-state={sel.has(key) ? "selected" : undefined} data-focused={focusedKey === key ? "true" : undefined} onKeyDown={(e) => { if (e.key === "Enter" && e.target === e.currentTarget) { e.preventDefault(); navigate(`/worktrees/${encodeURIComponent(key)}`) } }} onClick={(e) => { const t = e.target as HTMLElement; if (t.closest("a,button,[role=checkbox],input")) return; setExpanded((cur) => (cur === key ? null : key)) }} className={cn("group relative cursor-pointer", sel.has(key) ? "data-[state=selected]:bg-muted/50" : undefined, invalid ? "bg-destructive/5" : undefined, focusedKey === key ? "bg-accent/50 ring-1 ring-inset ring-primary/40" : undefined)}>
                        <TableCell className="w-10" onClick={(e) => e.stopPropagation()}>
                          <Checkbox
                            checked={sel.has(key)}
                            onCheckedChange={() => {
                              const next = new Set(sel)
                              if (next.has(key)) next.delete(key)
                              else next.add(key)
                              writeSel(next)
                            }}
                            aria-label={`Select ${key}`}
                          />
                        </TableCell>
                        <TableCell className="w-9 text-center">
                          <span
                            className="inline-flex items-center justify-center"
                            title={statusLabel}
                            data-status-tone={statusTone}
                          >
                            <span className="sr-only">{statusLabel}</span>
                            <StatusGlyph tone={statusTone} />
                          </span>
                        </TableCell>
                        <TableCell className="max-w-48 font-medium">
                          <span className="flex min-w-0 items-center gap-1.5">
                            {entry.parent_key_ref && entry.parent_key_ref !== key ? (
                              <span aria-hidden className="shrink-0 select-none text-muted-foreground">└</span>
                            ) : null}
                            <span className="min-w-0 flex-1">
                              {entry.issue_url ? (
                                <a
                                  href={entry.issue_url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="block truncate font-mono text-[13px] font-semibold underline-offset-2 hover:underline"
                                  onClick={(e) => e.stopPropagation()}
                                  title={key}
                                >
                                  {key}
                                </a>
                              ) : (
                                <CopyCell text={key} className="font-mono text-[13px] font-semibold" />
                              )}
                            </span>
                            {entry.parent_key_ref && entry.parent_key_ref !== key ? (
                              <Badge variant="outline" title={`Child worktree of ${entry.parent_key_ref}`}>
                                child
                              </Badge>
                            ) : null}
                            {entry.harness ? (
                              <span
                                aria-label={`Live harness: ${entry.harness}`}
                                title={`Live harness: ${entry.harness}`}
                                className={entry.harness.startsWith("terminal ")
                                  ? "size-2 shrink-0 animate-pulse rounded-full bg-sky-500"
                                  : "size-2 shrink-0 animate-pulse rounded-full bg-emerald-500"}
                              />
                            ) : null}
                          </span>
                          {invalid ? (
                            <Badge variant="destructive" title="Recorded path is missing or not a live git worktree">
                              invalid
                            </Badge>
                          ) : null}
                        </TableCell>
                        <TableCell className="text-center">
                          <IssueStatusBadge status={entry.issue_status} />
                        </TableCell>
                        {showWorktree ? (
                          <TableCell className="max-w-48 font-mono text-[13px]">
                            <CopyCell text={shortWorktreePath(entry.worktree)} copyText={entry.worktree} />
                          </TableCell>
                        ) : (
                          <TableCell className="max-w-48 font-mono text-[13px]">
                            <CopyCell text={entry.branch} />
                          </TableCell>
                        )}
                        <TableCell>
                          <CommitsCell entry={entry} />
                        </TableCell>
                        <TableCell className="max-w-64">
                          <div className="flex min-w-0 items-center gap-2">
                            <PrBadge pr={entry.pr_detail ?? null} />
                            {prUrl(entry) ? (
                              <a
                                href={prUrl(entry)}
                                target="_blank"
                                rel="noreferrer"
                                className="min-w-0 flex-1 truncate text-muted-foreground underline-offset-2 hover:underline"
                                title={`${entry.pr_detail?.title ? entry.pr_detail.title + "\n" : ""}${prUrl(entry)}`}
                              >
                                {entry.pr_detail?.title || prLabel(prUrl(entry)) || entry.pr || "—"}
                              </a>
                            ) : (
                              <span className="min-w-0 flex-1 truncate text-muted-foreground" title={entry.pr}>
                                {entry.pr_detail?.title || entry.pr || "—"}
                              </span>
                            )}
                          </div>
                        </TableCell>
                        <TableCell className="text-center">
                          <CiBadge ci={entry.ci} ciUrl={entry.ci_url} prUrl={prUrl(entry)} />
                        </TableCell>
                        <TableCell className="text-center">
                          <ReviewsCell entry={entry} />
                        </TableCell>
                        <TableCell className="text-center">
                          <ProdtestCell entry={entry} />
                        </TableCell>
                        <TableCell
                          className="whitespace-nowrap text-[13px] tabular-nums text-muted-foreground"
                          title={exactDateTime(entry.added_at) || "first-seen stamp missing"}
                        >
                          {relativeDate(entry.added_at)}
                        </TableCell>
                        <TableCell className="w-24 text-right" onClick={(e) => e.stopPropagation()}>
                          <span className="inline-flex items-center justify-end gap-0.5 opacity-0 transition-opacity focus-within:opacity-100 group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100">
                            <RowActions
                              worktreeKey={key}
                              entry={entry}
                              actions={actions}
                              overlay
                              showRuns={false}
                              hidden={overlayHiddenByRow.get(key)}
                            />
                          </span>
                        </TableCell>
                      </TableRow>
                      <TableRow className="hover:bg-transparent">
                        <TableCell
                          colSpan={12}
                          className={detailOpen ? "py-1" : "border-0 !p-0"}
                        >
                          <DetailReveal open={detailOpen}>
                            <div className="mx-auto w-full max-w-2xl py-1">
                              {(() => {
                                const latestFlow = latestFlowForWorktree(flows, key)
                                return latestFlow ? (
                                  <div className="mb-2 rounded-md border bg-muted/30 px-3 py-1.5">
                                    <FlowStepper flow={latestFlow} compact />
                                  </div>
                                ) : null
                              })()}
                              <WorktreeDetail
                                entry={entry}
                                worktreeKey={key}
                                mode="view"
                                onSave={() => undefined}
                                onClose={() => setExpanded(null)}
                                onOpenWorktree={actions.onOpenWorktree}
                                onOpenRun={actions.onOpenRun}
                                onOpenFlows={actions.onOpenFlows}
                                onAdhoc={actions.onAdhoc}
                                onCleanup={actions.onCleanup}
                                rowActions={
                                  <RowActions
                                    worktreeKey={key}
                                    entry={entry}
                                    actions={actions}
                                  />
                                }
                                networkExposed={networkExposed}
                              />
                            </div>
                          </DetailReveal>
                        </TableCell>
                      </TableRow>
                    </Fragment>
                  )
                })}
              </TableBody>
            </Table>
          </div>

          {/* Mobile cards */}
          <div className="space-y-3 sm:hidden">
            {keys.map((key) => {
              const entry = worktrees[key]
              if (!entry) return null
              const detailOpen = expanded === key
              const invalid = entry.wt_valid === false
              return (
                <div
                  key={key}
                  data-focused={focusedKey === key ? "true" : undefined}
                  className={cn(
                    "rounded-xl border bg-card p-4",
                    invalid && "border-destructive/40 bg-destructive/5",
                    focusedKey === key && "bg-accent/50 ring-1 ring-inset ring-primary/40",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="flex min-w-0 flex-wrap items-center gap-2">
                      <Checkbox
                        checked={sel.has(key)}
                        onCheckedChange={() => {
                          const next = new Set(sel)
                          if (next.has(key)) next.delete(key)
                          else next.add(key)
                          writeSel(next)
                        }}
                        aria-label={`Select ${key}`}
                      />
                      <WorktreeKeyLink worktreeKey={key} entry={entry} />
                      {invalid ? <Badge variant="destructive">invalid</Badge> : null}
                    </span>
                    <PrBadge pr={entry.pr_detail ?? null} />
                  </div>
                  <dl className="mt-3 space-y-1.5 text-sm">
                    <div className="flex items-baseline gap-2">
                      <dt className="w-16 shrink-0 text-xs text-muted-foreground">{showWorktree ? "Path" : "Branch"}</dt>
                      <dd className="min-w-0 truncate font-mono text-[13px]" title={showWorktree ? entry.worktree : entry.branch}>
                        {showWorktree ? shortWorktreePath(entry.worktree) || "—" : entry.branch ?? "—"}
                      </dd>
                    </div>
                    {entry.display_status ? (
                      <div className="flex items-baseline gap-2">
                        <dt className="w-16 shrink-0 text-xs text-muted-foreground">Status</dt>
                        <dd>
                          <StatusLabel tone={deliveryStatusTone(entry)}>{entry.display_status}</StatusLabel>
                        </dd>
                      </div>
                    ) : null}
                    {entry.issue_status ? (
                      <div className="flex items-baseline gap-2">
                        <dt className="w-16 shrink-0 text-xs text-muted-foreground">Issue</dt>
                        <dd>
                          <IssueStatusBadge status={entry.issue_status} />
                        </dd>
                      </div>
                    ) : null}
                    <div className="flex items-baseline gap-2">
                      <dt className="w-16 shrink-0 text-xs text-muted-foreground">Commits</dt>
                      <dd>
                        <CommitsCell entry={entry} />
                      </dd>
                    </div>
                    {prUrl(entry) ? (
                      <div className="flex items-baseline gap-2">
                        <dt className="w-16 shrink-0 text-xs text-muted-foreground">PR</dt>
                        <dd className="min-w-0 truncate" title={prUrl(entry)}>
                          <a href={prUrl(entry)} target="_blank" rel="noreferrer" className="underline-offset-2 hover:underline">
                            {prLabel(prUrl(entry))}
                          </a>
                        </dd>
                      </div>
                    ) : null}
                    <div className="flex items-baseline gap-2">
                      <dt className="w-16 shrink-0 text-xs text-muted-foreground">CI</dt>
                      <dd>
                        <CiBadge ci={entry.ci} ciUrl={entry.ci_url} prUrl={prUrl(entry)} />
                      </dd>
                    </div>
                    <div className="flex items-baseline gap-2">
                      <dt className="w-16 shrink-0 text-xs text-muted-foreground">Reviews</dt>
                      <dd>
                        <ReviewsCell entry={entry} />
                      </dd>
                    </div>
                    <div className="flex items-baseline gap-2">
                      <dt className="w-16 shrink-0 text-xs text-muted-foreground">Prodtest</dt>
                      <dd>
                        <ProdtestCell entry={entry} />
                      </dd>
                    </div>
                    <div className="flex items-baseline gap-2">
                      <dt className="w-16 shrink-0 text-xs text-muted-foreground">Added</dt>
                      <dd
                        className="text-[13px] text-muted-foreground"
                        title={exactDateTime(entry.added_at) || "first-seen stamp missing"}
                      >
                        {relativeDate(entry.added_at)}
                      </dd>
                    </div>
                  </dl>
                  <div className="mt-3 border-t pt-1">
                    <RowActions
                      worktreeKey={key}
                      entry={entry}
                      actions={actions}
                      showRuns={false}
                      hidden={overlayHiddenByRow.get(key)}
                    />
                  </div>
                  <div className="mt-1">
                    <DetailReveal open={detailOpen}>
                      <div className="pt-2">
                        {(() => {
                          const latestFlow = latestFlowForWorktree(flows, key)
                          return latestFlow ? (
                            <div className="mb-2 rounded-md border bg-muted/30 px-3 py-1.5">
                              <FlowStepper flow={latestFlow} compact />
                            </div>
                          ) : null
                        })()}
                        <WorktreeDetail
                          entry={entry}
                          worktreeKey={key}
                          mode="view"
                          onSave={() => undefined}
                          onClose={() => setExpanded(null)}
                          onOpenWorktree={actions.onOpenWorktree}
                          onOpenRun={actions.onOpenRun}
                          onOpenFlows={actions.onOpenFlows}
                          onAdhoc={actions.onAdhoc}
                          onCleanup={actions.onCleanup}
                          rowActions={
                            <RowActions
                              worktreeKey={key}
                              entry={entry}
                              actions={actions}
                            />
                          }
                          networkExposed={networkExposed}
                        />
                      </div>
                    </DetailReveal>
                  </div>
                </div>
              )
            })}
          </div>
        </>
      )}
    </div>
  )
}

function WorktreeKeyLink({
  worktreeKey,
  entry,
}: {
  worktreeKey: string
  entry: WorktreeMap[string]
}) {
  const inner = (
    <span className="font-mono text-[13px] font-semibold">{worktreeKey}</span>
  )
  if (!entry.issue_url) return inner
  return (
    <a
      href={entry.issue_url}
      target="_blank"
      rel="noreferrer"
      className="underline-offset-2 hover:underline"
      onClick={(e) => e.stopPropagation()}
    >
      {inner}
    </a>
  )
}
