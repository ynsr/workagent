import { useEffect, useMemo, useState } from "react"
import { Link, useSearchParams } from "react-router-dom"
import { toast } from "sonner"
import { PageHeader } from "@/components/PageHeader"
import {
  EmptyState,
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
} from "@/components/StatusFeedback"
import { StatusLabel } from "@/components/StatusGlyph"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Check,
  Layers,
  Pause,
  Play,
  Plus,
  Trash2,
} from "@/components/ui/icon"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Tooltip } from "@/components/ui/tooltip"
import { useActiveRepo } from "@/lib/activeRepo"
import type { PipelineSummary } from "@/lib/api"
import { useConfirm } from "@/lib/confirm"
import { exactDateTime } from "@/lib/format"
import {
  formatPipelineElapsed,
  isPipelineActive,
  isPipelineTerminal,
  pipelineStatusMeta,
} from "@/lib/pipelines"
import {
  useApprovePipelineGate,
  useDeletePipeline,
  usePausePipeline,
  usePipelines,
  useResumePipeline,
} from "@/lib/queries"

type FilterTab = "all" | "active" | "paused" | "waiting_approval" | "done" | "failed" | "cancelled"

const FILTER_TABS: { id: FilterTab; label: string }[] = [
  { id: "all", label: "All" },
  { id: "active", label: "Active" },
  { id: "paused", label: "Paused" },
  { id: "waiting_approval", label: "Waiting gate" },
  { id: "done", label: "Done" },
  { id: "failed", label: "Failed" },
  { id: "cancelled", label: "Cancelled" },
]

function normalizeTab(raw: string | null): FilterTab {
  const valid = FILTER_TABS.some((t) => t.id === raw)
  return valid ? (raw as FilterTab) : "all"
}

function itemSummaryText(p: PipelineSummary): string {
  const parts: string[] = []
  if ((p.done_items ?? 0) > 0) parts.push(`${p.done_items} done`)
  if ((p.running_items ?? 0) > 0) parts.push(`${p.running_items} running`)
  if ((p.failed_items ?? 0) > 0) parts.push(`${p.failed_items} failed`)
  if (parts.length === 0 && (p.item_count ?? 0) > 0) {
    parts.push(`${p.item_count} items`)
  }
  return parts.join(" · ")
}

export function Pipelines() {
  const [searchParams, setSearchParams] = useSearchParams()
  const activeTab = normalizeTab(searchParams.get("status"))
  const { activeRepo, setActiveRepo } = useActiveRepo()
  const confirm = useConfirm()

  const apiStatus =
    activeTab === "all" || activeTab === "active" ? undefined : activeTab
  const pipelinesQ = usePipelines(apiStatus ? { status: apiStatus } : undefined)

  const pauseMut = usePausePipeline()
  const resumeMut = useResumePipeline()
  const approveMut = useApprovePipelineGate()
  const deleteMut = useDeletePipeline()

  const [nowMs, setNowMs] = useState(() => Date.now())
  const allRows = useMemo(() => pipelinesQ.data?.pipelines ?? [], [pipelinesQ.data?.pipelines])
  const hasActive = useMemo(() => allRows.some((p) => isPipelineActive(p.status)), [allRows])

  useEffect(() => {
    if (!hasActive) return
    const id = setInterval(() => setNowMs(Date.now()), 1000)
    return () => clearInterval(id)
  }, [hasActive])

  const filtered = useMemo(() => {
    let list = allRows
    if (activeTab === "active") {
      list = list.filter((p) => isPipelineActive(p.status))
    }
    if (activeRepo) {
      list = list.filter((p) => (p.repos ?? []).includes(activeRepo))
    }
    return list
  }, [allRows, activeTab, activeRepo])

  const counts = useMemo(() => {
    let active = 0
    let waiting = 0
    let failed = 0
    for (const p of filtered) {
      if (p.status === "waiting_approval") waiting += 1
      if (isPipelineActive(p.status)) active += 1
      if (p.status === "failed") failed += 1
    }
    return { active, waiting, failed, total: filtered.length }
  }, [filtered])

  const handleTabChange = (next: string) => {
    const tab = normalizeTab(next)
    const params = new URLSearchParams(searchParams)
    if (tab === "all") params.delete("status")
    else params.set("status", tab)
    setSearchParams(params, { replace: true })
  }

  const handlePause = async (p: PipelineSummary) => {
    try {
      await pauseMut.mutateAsync(p.id)
      toast.success(`Pausing ${p.name}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to pause pipeline")
    }
  }

  const handleResume = async (p: PipelineSummary) => {
    try {
      await resumeMut.mutateAsync(p.id)
      toast.success(`Resuming ${p.name}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to resume pipeline")
    }
  }

  const handleApproveGate = async (p: PipelineSummary) => {
    try {
      await approveMut.mutateAsync(p.id)
      toast.success(`Approved gate for ${p.name}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to approve gate")
    }
  }

  const handleDelete = async (p: PipelineSummary) => {
    const ok = await confirm({
      title: `Delete pipeline ${p.name}?`,
      description: `This permanently removes pipeline ${p.id} and its history row.`,
      confirmLabel: "Delete pipeline",
      destructive: true,
      force: true,
    })
    if (!ok) return
    try {
      await deleteMut.mutateAsync(p.id)
      toast.success(`Deleted ${p.name}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to delete pipeline")
    }
  }

  const summaryDesc = useMemo(() => {
    if (counts.total === 0) return "Multi-wave orchestration pipelines."
    const bits = [`${counts.total} total`]
    if (counts.active > 0) bits.push(`${counts.active} active`)
    if (counts.waiting > 0) bits.push(`${counts.waiting} waiting gate`)
    if (counts.failed > 0) bits.push(`${counts.failed} failed`)
    return bits.join(" · ")
  }, [counts])

  return (
    <div className="space-y-4">
      <PageHeader
        title="Pipelines"
        description={summaryDesc}
        actions={
          <Button asChild size="sm">
            <Link to="/pipelines/new">
              <Plus className="size-3.5" />
              New pipeline
            </Link>
          </Button>
        }
      />

      <div className="flex flex-wrap items-center justify-between gap-2">
        <Tabs value={activeTab} onValueChange={handleTabChange}>
          <TabsList variant="segmented">
            {FILTER_TABS.map((t) => (
              <TabsTrigger key={t.id} value={t.id}>
                {t.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        {activeRepo ? (
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <span>Scoped to {activeRepo}</span>
            <Button
              size="xs"
              variant="quiet"
              onClick={() => setActiveRepo("")}
            >
              Clear repo filter
            </Button>
          </div>
        ) : null}
      </div>

      {pipelinesQ.isPending ? (
        <TableSkeleton rows={5} />
      ) : pipelinesQ.error ? (
        <ErrorState
          error={pipelinesQ.error}
          onRetry={() => void pipelinesQ.refetch()}
        />
      ) : (
        <div className="relative">
          {pipelinesQ.isFetching ? <RefreshOverlay /> : null}
          {filtered.length === 0 ? (
            <EmptyState
              icon={<Layers className="size-5" />}
              title={activeTab === "all" && !activeRepo ? "No pipelines yet" : "No matching pipelines"}
              description={
                activeRepo
                  ? `No pipelines touch ${activeRepo} in this view.`
                  : "Create a multi-wave pipeline to coordinate flows and actions across worktrees."
              }
            >
              <Button asChild size="sm">
                <Link to="/pipelines/new">
                  <Plus className="size-3.5" />
                  New pipeline
                </Link>
              </Button>
            </EmptyState>
          ) : (
            <div className="divide-y divide-border/70 rounded-md border border-border/70 bg-card">
              {filtered.map((p) => {
                const isPausing =
                  p.status === "pausing" ||
                  (p.status === "running" && p.control_state === "pausing")
                const meta = pipelineStatusMeta(isPausing ? "pausing" : p.status)
                const repos = p.repos ?? []
                const extraRepos = Math.max(0, repos.length - 2)
                const elapsed = formatPipelineElapsed(p.started_at, p.finished_at, nowMs)
                const waveCount = p.wave_count ?? 0
                const completedWaves = p.completed_waves ?? 0
                const itemsText = itemSummaryText(p)

                return (
                  <div
                    key={p.id}
                    className="group flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 text-sm transition-colors hover:bg-muted/30"
                  >
                    <div className="flex min-w-0 flex-1 items-center gap-3">
                      <div className="w-28 shrink-0">
                        <StatusLabel tone={meta.tone}>{meta.label}</StatusLabel>
                      </div>

                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <Link
                            to={`/pipelines/${encodeURIComponent(p.id)}`}
                            className="truncate font-medium text-foreground hover:underline"
                          >
                            {p.name}
                          </Link>
                          <span className="font-mono text-xs text-muted-foreground">
                            {p.id}
                          </span>
                          {p.template_label ? (
                            <Badge variant="outline" className="text-[11px] font-normal">
                              {p.template_label}
                            </Badge>
                          ) : null}
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                          <span className="tabular-nums">
                            {completedWaves} / {waveCount} waves
                          </span>
                          {itemsText ? (
                            <span className="tabular-nums">{itemsText}</span>
                          ) : null}
                          <Tooltip label={p.started_at ? `Started ${exactDateTime(p.started_at)}` : "Not started"}>
                            <span className="tabular-nums">{elapsed}</span>
                          </Tooltip>
                        </div>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      {repos.slice(0, 2).map((r) => (
                        <Badge key={r} variant="secondary" className="max-w-[140px] truncate text-[11px] font-normal">
                          {r}
                        </Badge>
                      ))}
                      {extraRepos > 0 ? (
                        <span className="text-xs tabular-nums text-muted-foreground">
                          +{extraRepos}
                        </span>
                      ) : null}

                      <div className="flex items-center gap-1 opacity-80 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                        {p.status === "waiting_approval" ? (
                          <Button
                            size="xs"
                            variant="default"
                            disabled={approveMut.isPending}
                            onClick={() => void handleApproveGate(p)}
                          >
                            <Check className="size-3" />
                            Approve gate
                          </Button>
                        ) : null}

                        {p.status === "running" && !isPausing ? (
                          <Tooltip label="Pause pipeline">
                            <Button
                              size="icon-sm"
                              variant="quiet"
                              aria-label={`Pause ${p.name}`}
                              disabled={pauseMut.isPending}
                              onClick={() => void handlePause(p)}
                            >
                              <Pause className="size-3.5" />
                            </Button>
                          </Tooltip>
                        ) : null}

                        {p.status === "paused" ? (
                          <Tooltip label="Resume pipeline">
                            <Button
                              size="icon-sm"
                              variant="quiet"
                              aria-label={`Resume ${p.name}`}
                              disabled={resumeMut.isPending}
                              onClick={() => void handleResume(p)}
                            >
                              <Play className="size-3.5" />
                            </Button>
                          </Tooltip>
                        ) : null}

                        <Button asChild size="xs" variant="quiet">
                          <Link to={`/pipelines/${encodeURIComponent(p.id)}`}>Open</Link>
                        </Button>

                        {isPipelineTerminal(p.status) ? (
                          <Tooltip label="Delete pipeline">
                            <Button
                              size="icon-sm"
                              variant="destructive-ghost"
                              aria-label={`Delete ${p.name}`}
                              disabled={deleteMut.isPending}
                              onClick={() => void handleDelete(p)}
                            >
                              <Trash2 className="size-3.5" />
                            </Button>
                          </Tooltip>
                        ) : null}
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
