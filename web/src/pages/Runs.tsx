import { useMemo } from "react"
import { Link, useNavigate, useSearchParams } from "react-router-dom"
import { useListHotkeys } from "@/hooks/useHotkeys"
import { toast } from "sonner"
import { Copy, SquareTerminal, XCircle } from "@/components/ui/icon"
import { PageHeader } from "@/components/PageHeader"
import { RunsTable, type RunsTableRow } from "@/components/RunsTable"
import { RunResumeActions, useCopyFeedback } from "@/components/RunActions"
import { SearchableSelect } from "@/components/SearchableSelect"
import {
  EmptyState,
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
  errorText,
} from "@/components/StatusFeedback"
import { Button } from "@/components/ui/button"
import { type Run } from "@/lib/api"
import { useCancelRun, useFlows, useRepos, useRuns, useStatusDeleted } from "@/lib/queries"
import { useActiveRepo } from "@/lib/activeRepo"
import { repoKeyForItem, repoKeyForPath } from "@/lib/useRepoTabs"
import { formatCostUsd, formatDurationMs, formatTokens, shortId } from "@/lib/format"
import { runKind } from "@/lib/runs"

const FILTERS = [
  { value: "all", label: "All" },
  { value: "running", label: "Running" },
  { value: "succeeded", label: "Succeeded" },
  { value: "failed", label: "Failed" },
  { value: "needs_input", label: "Needs input" },
  { value: "cancelled", label: "Cancelled" },
  { value: "unknown", label: "Unknown" },
] as const

type Filter = (typeof FILTERS)[number]["value"]

interface FlowKey {
  template_label: string
  worktree_ref: string
  repo_snapshot?: { launch_ref?: string }
}

import { useWorktreeFilterOptions, stripDeletedSuffix } from "@/hooks/useWorktreeFilterOptions"

/** Web run targets embed the raw launch ref (`flow:<tpl>:<raw-ref>`), while
 * older rows resolved the worktree ref — match the row's worktree_ref AND
 * launch_ref. */
function filterRuns(
  runs: Run[] | undefined,
  filter: Filter,
  flow: FlowKey | undefined,
  flowMissing: boolean,
  worktree: string,
  target: string,
  repoOf: (r: Run) => string,
  repo: string,
): Run[] {
  if (!runs) return []
  let out = runs
  if (filter !== "all") out = out.filter((r) => r.state === filter)
  if (repo) out = out.filter((r) => repoOf(r) === repo)
  if (flowMissing) return []
  if (flow) {
    const refs = [flow.worktree_ref, flow.repo_snapshot?.launch_ref ?? ""].filter(Boolean)
    const keys = refs.map((r) => `flow:${flow.template_label}:${r}`.toLowerCase())
    out = out.filter((r) => keys.includes(r.target.toLowerCase()))
    return out.sort((a, b) => b.created - a.created)
  }
  if (worktree) {
    out = out.filter((r) => r.worktree_ref === worktree)
  }
  if (target) {
    const t = target.toLowerCase()
    out = out.filter(
      (r) =>
        r.target.toLowerCase().includes(t) ||
        r.args.some((a) => a.toLowerCase().includes(t)),
    )
  }
  return out.sort((a, b) => b.created - a.created)
}
function CancelButton({ run }: { run: Run }) {
  const cancel = useCancelRun()
  return (
    <Button
      variant="ghost"
      size="icon"
      aria-label={`Cancel run ${run.id}`}
      title={`Cancel run ${run.id}`}
      disabled={cancel.isPending}
      onClick={(e) => {
        e.preventDefault()
        cancel
          .mutateAsync(run.id)
          .then((res) =>
            res.state === "failed"
              ? toast.info(`Closed ${shortId(run.id)}: it was no longer running`)
              : toast.success(`Cancelled ${shortId(run.id)}`),
          )
          .catch((err: unknown) => toast.error(errorText(err)))
      }}
      className="size-9 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
    >
      <XCircle aria-hidden />
    </Button>
  )
}

function UsageSummaryBar({ runs }: { runs: Run[] }) {
  const summary = useMemo(() => {
    let totalDurationMs = 0
    let hasDuration = false
    let totalTokens = 0
    let hasTokens = false
    let totalCost = 0
    let hasCost = false
    const byGroup = new Map<string, { count: number; tokens: number; cost: number; hasCost: boolean }>()

    for (const r of runs) {
      if (r.duration_ms != null && r.duration_ms >= 0) {
        totalDurationMs += r.duration_ms
        hasDuration = true
      }
      const tok =
        r.input_tokens != null || r.output_tokens != null
          ? (r.input_tokens ?? 0) + (r.output_tokens ?? 0)
          : null
      if (tok != null) {
        totalTokens += tok
        hasTokens = true
      }
      if (r.cost_usd != null && r.cost_usd >= 0) {
        totalCost += r.cost_usd
        hasCost = true
      }
      const key = r.model_id
        ? `${r.harness_name || "harness"}/${r.model_id}`
        : r.harness_name || "other"
      const cur = byGroup.get(key) ?? { count: 0, tokens: 0, cost: 0, hasCost: false }
      cur.count += 1
      if (tok != null) cur.tokens += tok
      if (r.cost_usd != null) {
        cur.cost += r.cost_usd
        cur.hasCost = true
      }
      byGroup.set(key, cur)
    }

    const groups = [...byGroup.entries()]
      .sort((a, b) => b[1].cost - a[1].cost || b[1].tokens - a[1].tokens || b[1].count - a[1].count)
      .slice(0, 4)

    return {
      count: runs.length,
      totalDurationMs: hasDuration ? totalDurationMs : null,
      totalTokens: hasTokens ? totalTokens : null,
      totalCost: hasCost ? totalCost : null,
      groups,
    }
  }, [runs])

  if (summary.count === 0) return null

  return (
    <div
      data-testid="usage-summary-bar"
      className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-muted/30 px-3.5 py-2 text-xs"
    >
      <div className="flex flex-wrap items-center gap-3">
        <span className="font-medium text-foreground">
          {summary.count} {summary.count === 1 ? "run" : "runs"}
        </span>
        {summary.totalDurationMs != null ? (
          <span className="text-muted-foreground">
            Duration:{" "}
            <span className="font-mono text-foreground">
              {formatDurationMs(summary.totalDurationMs)}
            </span>
          </span>
        ) : null}
        {summary.totalTokens != null ? (
          <span className="text-muted-foreground">
            Tokens:{" "}
            <span className="font-mono text-foreground">
              {formatTokens(summary.totalTokens)}
            </span>
          </span>
        ) : null}
        {summary.totalCost != null ? (
          <span className="text-muted-foreground">
            Cost:{" "}
            <span className="font-mono text-foreground">
              {formatCostUsd(summary.totalCost)}
            </span>
          </span>
        ) : null}
      </div>
      {summary.groups.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          {summary.groups.map(([label, stats]) => (
            <span
              key={label}
              className="rounded-md border bg-background px-2 py-0.5 font-mono text-[11px] text-muted-foreground"
            >
              {label} · {stats.count}
              {stats.tokens > 0 ? ` · ${formatTokens(stats.tokens)} tok` : ""}
              {stats.hasCost ? ` · ${formatCostUsd(stats.cost)}` : ""}
            </span>
          ))}
        </div>
      ) : null}
    </div>
  )
}

export function Runs() {
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const worktreeFilter = (params.get("worktree") ?? "").trim()
  const messageFilter = (params.get("message") ?? "").trim()
  const target = params.get("target") ?? ""
  const { data: runs, isPending, isFetching, isError, error, refetch } = useRuns({
    worktree: worktreeFilter || undefined,
    message: messageFilter || undefined,
    includeDeleted: Boolean(worktreeFilter || messageFilter || target),
  })
  const { data: repos } = useRepos()
  const { data: flowsData } = useFlows()
  const { data: allWorktrees } = useStatusDeleted()

  const flowParam = (params.get("flow") ?? "").trim()
  // ?flow=<id> resolves through the flow row (worktree_ref + launch_ref);
  // an unresolved flowParam filters to empty — even while flows load —
  // never silently unfiltered (cached flows make the window one fetch).
  const flowRow = flowParam ? (flowsData?.flows ?? []).find((f) => String(f.id) === flowParam) : undefined
  const flowMissing = Boolean(flowParam && !flowRow)
  const filter = (params.get("state") as Filter | null) ?? "all"
  const { activeRepo, setActiveRepo } = useActiveRepo()
  const repoScopedRuns = useMemo(() => {
    if (!runs || !activeRepo) return runs
    const list = repos ?? []
    return runs.filter((r) => repoKeyForPath(r.worktree || r.target, list) === activeRepo)
  }, [runs, activeRepo, repos])
  const scopedWorktrees = useMemo(() => {
    if (!allWorktrees || !activeRepo) return allWorktrees
    const list = repos ?? []
    return Object.fromEntries(
      Object.entries(allWorktrees).filter(([, entry]) => repoKeyForItem(entry, list) === activeRepo),
    )
  }, [allWorktrees, activeRepo, repos])
  const filtered = useMemo(() => {
    const list = repos ?? []
    const repoOf = (r: Run) => repoKeyForPath(r.worktree || r.target, list)
    return filterRuns(
      runs,
      filter,
      flowRow,
      flowMissing,
      worktreeFilter,
      target,
      repoOf,
      activeRepo,
    )
  }, [runs, filter, flowRow, flowMissing, worktreeFilter, target, activeRepo, repos])
  const { worktreeOptions, selectedWorktreeLabel } = useWorktreeFilterOptions(
    scopedWorktrees,
    repoScopedRuns,
    worktreeFilter,
  )
  const flat = filter !== "all" || Boolean(target)
  const navigableRuns = useMemo(() => {
    if (flat) return filtered
    const ids = new Set(filtered.map((r) => r.id))
    return filtered.filter((r) => !(r.parent_run_id && r.parent_run_id !== r.id && ids.has(r.parent_run_id)))
  }, [filtered, flat])
  const { activeItem: activeRun } = useListHotkeys({
    items: navigableRuns,
    onOpen: (run) => navigate(`/runs/${run.id}`),
  })

  function setFilter(next: Filter) {
    const p = new URLSearchParams(params)
    if (next === "all") p.delete("state")
    else p.set("state", next)
    setParams(p, { replace: true })
  }

  function setWorktree(next: string) {
    const p = new URLSearchParams(params)
    const cleaned = stripDeletedSuffix(next.trim())
    if (!cleaned || cleaned === "(all worktrees)") p.delete("worktree")
    else p.set("worktree", cleaned)
    setParams(p, { replace: true })
  }

  function clearTarget() {
    const p = new URLSearchParams(params)
    p.delete("target")
    setParams(p, { replace: true })
  }

  function clearMessage() {
    const p = new URLSearchParams(params)
    p.delete("message")
    setParams(p, { replace: true })
  }

  function clearFlow() {
    const p = new URLSearchParams(params)
    p.delete("flow")
    setParams(p, { replace: true })
  }

  const { copied, copy } = useCopyFeedback()
  async function handleCopyJson() {
    if (!runs) return
    await copy(JSON.stringify(runs, null, 2), "Runs JSON copied")
  }

  return (
    <div>
      <PageHeader
        title="Runs"
        actions={
          <Button variant="outline" size="sm" onClick={handleCopyJson}>
            <Copy aria-hidden /> {copied ? "Copied" : "JSON"}
          </Button>
        }
      />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div role="tablist" aria-label="Filter by state" className="flex flex-wrap gap-1.5">
          {FILTERS.map((f) => (
            <Button variant="ghost"
              key={f.value}
              role="tab"
              aria-selected={filter === f.value}
              onClick={() => setFilter(f.value)}
              className={
                filter === f.value
                  ? "min-h-11 rounded-full bg-primary px-3.5 text-sm font-medium text-primary-foreground"
                  : "min-h-11 rounded-full border px-3.5 text-sm text-muted-foreground hover:text-foreground"
              }
            >
              {f.label}
            </Button>
          ))}
        </div>
        <div className="min-w-52 flex-1 sm:max-w-xs">
          <SearchableSelect
            value={selectedWorktreeLabel}
            options={worktreeOptions}
            onChange={setWorktree}
            placeholder="(all worktrees)"
          />
        </div>
        {worktreeFilter ? (
          <Button variant="outline" size="sm" onClick={() => setWorktree("")}>
            Clear worktree
          </Button>
        ) : null}
        {flowParam ? (
          <span className="inline-flex items-center gap-1.5 rounded-full border bg-muted px-3 text-sm">
            <span className="font-mono text-[13px]">flow #{flowParam}</span>
            <Button variant="ghost"
              aria-label={`Clear flow filter ${flowParam}`}
              onClick={clearFlow}
              className="text-muted-foreground hover:text-foreground"
            >
              <XCircle aria-hidden className="size-4" />
            </Button>
          </span>
        ) : null}
        {!flowParam && target ? (
          <span className="inline-flex items-center gap-1.5 rounded-full border bg-muted px-3 text-sm">
            <span className="font-mono text-[13px]">{target}</span>
            <Button variant="ghost"
              aria-label={`Clear target filter ${target}`}
              onClick={clearTarget}
              className="text-muted-foreground hover:text-foreground"
            >
              <XCircle aria-hidden className="size-4" />
            </Button>
          </span>
        ) : null}
        {messageFilter ? (
          <span className="inline-flex items-center gap-1.5 rounded-full border bg-muted px-3 text-sm">
            <span className="font-mono text-[13px]">message:{messageFilter}</span>
            <Button variant="ghost"
              aria-label={`Clear message filter ${messageFilter}`}
              onClick={clearMessage}
              className="text-muted-foreground hover:text-foreground"
            >
              <XCircle aria-hidden className="size-4" />
            </Button>
          </span>
        ) : null}
      </div>

      {(isPending && !runs) ? (
        <TableSkeleton rows={5} />
      ) : (isError && !runs) ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : (
        <div className="relative">
          {isFetching && !isPending ? <RefreshOverlay /> : null}
          {isError ? (
            <p role="alert" className="mb-3 text-sm text-destructive">
              {errorText(error)}{" "}
              <Button variant="ghost" type="button" onClick={() => void refetch()} className="h-auto p-0 underline underline-offset-2">
                Retry
              </Button>
            </p>
          ) : null}
          {filtered.length === 0 ? (
            <EmptyState
              icon={<SquareTerminal className="size-10" aria-hidden />}
              title={
                runs && runs.length > 0
                  ? activeRepo
                    ? `No runs match in ${activeRepo}`
                    : "No runs match this filter"
                  : "No runs yet"
              }
              description={
                runs && runs.length > 0
                  ? "Try another state filter or clear the target filter."
                  : "Launch a command from the Dashboard or Launch page — every run appears here with its live log."
              }
            >
              {activeRepo && runs && runs.length > 0 ? (
                <Button variant="outline" size="sm" onClick={() => setActiveRepo("")}>
                  Show all repos
                </Button>
              ) : null}
              <Button asChild size="sm">
                <Link to="/launch">Launch</Link>
              </Button>
            </EmptyState>
          ) : (
            <>
              <UsageSummaryBar runs={filtered} />
              <RunsTable
                activeKey={activeRun?.id ?? null}
                flat={flat}
                rows={filtered.map(
                  (run): RunsTableRow => ({
                    key: run.id,
                    href: `/runs/${run.id}`,
                    label: shortId(run.id),
                    command: run.command,
                    args: run.args,
                    kind: runKind(run.command, run.args, run.session_type),
                    target: run.target,
                    state: run.state,
                    exitCode: run.exit_code,
                    started: run.created,
                    parentRunId: run.parent_run_id,
                    stepIndex: run.step_index,
                    durationMs: run.duration_ms,
                    modelId: run.model_id,
                    effort: run.effort,
                    inputTokens: run.input_tokens,
                    outputTokens: run.output_tokens,
                    cachedTokens: run.cached_tokens,
                    costUsd: run.cost_usd,
                  actions: (
                    <>
                      {run.session_file ? (
                        <RunResumeActions
                          runId={run.id}
                          worktree={run.worktree}
                          sessionFile={run.session_file}
                          transcriptReady={run.transcript_ready}
                          harnessName={run.harness_name}
                          resumeCommand={run.resume_command}
                          variant="icon"
                        />
                      ) : null}
                      {run.state === "running" ? <CancelButton run={run} /> : null}
                    </>
                  ),
                }),
              )}
            />
            </>
          )}
        </div>
      )}
    </div>
  )
}
