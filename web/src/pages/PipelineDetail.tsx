import { useEffect, useMemo, useState } from "react"
import { Link, useNavigate, useParams } from "react-router-dom"
import { toast } from "sonner"
import { ArtifactReaderDialog } from "@/components/ArtifactReaderDialog"
import { PipelineDagOverview } from "@/components/PipelineDagOverview"
import { PipelineLogDrawer } from "@/components/PipelineLogDrawer"
import { PipelineRetryDialog } from "@/components/PipelineRetryDialog"
import { PipelineWaveAccordion } from "@/components/PipelineWaveAccordion"
import {
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
} from "@/components/StatusFeedback"
import { StatusGlyph, StatusLabel } from "@/components/StatusGlyph"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  ArrowLeft,
  Ban,
  Check,
  CircleAlert,
  Copy,
  FileText,
  Network,
  Pause,
  Play,
  RotateCcw,
  ScrollText,
  SquareTerminal,
  Trash2,
} from "@/components/ui/icon"
import { Tooltip } from "@/components/ui/tooltip"
import type { PipelineItem } from "@/lib/api"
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
  useArtifactDetail,
  useCancelPipeline,
  useDeletePipeline,
  usePausePipeline,
  usePipeline,
  useResumePipeline,
  useRetryPipeline,
  useSkipPipelineItem,
} from "@/lib/queries"

export function PipelineDetail() {
  const { pipelineId } = useParams<{ pipelineId: string }>()
  const navigate = useNavigate()
  const confirm = useConfirm()

  const pipelineQ = usePipeline(pipelineId)
  const pipeline = pipelineQ.data?.pipeline

  const summaryArtifactQ = useArtifactDetail(pipeline?.summary_artifact_id || null)

  const pauseMut = usePausePipeline()
  const resumeMut = useResumePipeline()
  const retryMut = useRetryPipeline()
  const skipMut = useSkipPipelineItem()
  const cancelMut = useCancelPipeline()
  const approveMut = useApprovePipelineGate()
  const deleteMut = useDeletePipeline()

  const [openWaves, setOpenWaves] = useState<string[]>([])
  const [initializedWavesFor, setInitializedWavesFor] = useState<string>("")
  const [highlightedItemId, setHighlightedItemId] = useState<string | null>(null)
  const [showDag, setShowDag] = useState(false)
  const [logOpen, setLogOpen] = useState(false)
  const [summaryOpen, setSummaryOpen] = useState(false)
  const [retryTarget, setRetryTarget] = useState<{ open: boolean; itemId: string | null }>({
    open: false,
    itemId: null,
  })
  const [nowMs, setNowMs] = useState(() => Date.now())

  useEffect(() => {
    if (!pipeline || !isPipelineActive(pipeline.status)) return
    const id = setInterval(() => setNowMs(Date.now()), 1000)
    return () => clearInterval(id)
  }, [pipeline])

  useEffect(() => {
    if (!pipeline || initializedWavesFor === pipeline.id) return
    const interesting = pipeline.waves
      .filter((w) => w.status === "running" || w.status === "waiting_approval" || w.status === "failed")
      .map((w) => String(w.wave_index))
    setOpenWaves(
      interesting.length > 0
        ? interesting
        : pipeline.waves.length > 0
          ? [String(pipeline.waves[0]!.wave_index)]
          : [],
    )
    setInitializedWavesFor(pipeline.id)
  }, [pipeline, initializedWavesFor])

  const hasFailedItems = useMemo(
    () => (pipeline?.items ?? []).some((i) => i.status === "failed" || i.status === "paused"),
    [pipeline?.items],
  )

  if (pipelineQ.isPending) {
    return (
      <div className="space-y-4">
        <TableSkeleton rows={5} />
      </div>
    )
  }

  if (pipelineQ.error || !pipeline) {
    return (
      <ErrorState
        error={pipelineQ.error ?? new Error("Pipeline not found")}
        onRetry={() => void pipelineQ.refetch()}
      />
    )
  }

  const meta = pipelineStatusMeta(pipeline.status)
  const elapsed = formatPipelineElapsed(pipeline.started_at, pipeline.finished_at, nowMs)
  const waitingWaveObj =
    pipeline.waiting_gate_wave !== null
      ? pipeline.waves.find((w) => w.wave_index === pipeline.waiting_gate_wave)
      : pipeline.waves.find((w) => w.status === "waiting_approval")

  const handlePause = async () => {
    try {
      await pauseMut.mutateAsync(pipeline.id)
      toast.success("Pause requested")
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to pause pipeline")
    }
  }

  const handleResume = async () => {
    try {
      await resumeMut.mutateAsync(pipeline.id)
      toast.success("Pipeline resumed")
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to resume pipeline")
    }
  }

  const handleApproveGate = async () => {
    try {
      await approveMut.mutateAsync(pipeline.id)
      toast.success("Wave approval gate approved")
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to approve gate")
    }
  }

  const handleCancel = async () => {
    const ok = await confirm({
      title: `Cancel pipeline ${pipeline.name}?`,
      description: `Running child processes for ${pipeline.id} will be terminated.`,
      confirmLabel: "Cancel pipeline",
      destructive: true,
      force: true,
    })
    if (!ok) return
    try {
      await cancelMut.mutateAsync(pipeline.id)
      toast.success(`Cancelled ${pipeline.name}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to cancel pipeline")
    }
  }

  const handleDelete = async () => {
    const ok = await confirm({
      title: `Delete pipeline ${pipeline.name}?`,
      description: `This permanently removes pipeline ${pipeline.id} and its history row.`,
      confirmLabel: "Delete pipeline",
      destructive: true,
      force: true,
    })
    if (!ok) return
    try {
      await deleteMut.mutateAsync(pipeline.id)
      toast.success(`Deleted ${pipeline.name}`)
      navigate("/pipelines")
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to delete pipeline")
    }
  }

  const handleRetrySubmit = async (opts: {
    item_id?: string
    fresh_retry: boolean
    prompt?: string
  }) => {
    try {
      await retryMut.mutateAsync({ id: pipeline.id, ...opts })
      toast.success(opts.item_id ? `Retrying ${opts.item_id}` : "Retrying failed items")
      setRetryTarget({ open: false, itemId: null })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Retry failed")
    }
  }

  const handleSkipItem = async (item: PipelineItem, reason: string) => {
    try {
      await skipMut.mutateAsync({ id: pipeline.id, item_id: item.item_id, reason })
      toast.success(`Skipped ${item.item_id}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Skip failed")
    }
  }

  const handleSelectDagItem = (item: PipelineItem) => {
    const wk = String(item.wave_index)
    setOpenWaves((prev) => (prev.includes(wk) ? prev : [...prev, wk]))
    setHighlightedItemId(item.item_id)
    setTimeout(() => {
      document.getElementById(`pipeline-item-${item.item_id}`)?.scrollIntoView({
        behavior: "smooth",
        block: "center",
      })
    }, 50)
  }

  const summaryArtifact = summaryArtifactQ.data?.artifact ?? null
  const summaryMissing =
    Boolean(pipeline.summary_artifact_id) &&
    !summaryArtifactQ.isPending &&
    !summaryArtifact

  return (
    <div className="relative space-y-4">
      {pipelineQ.isFetching ? <RefreshOverlay /> : null}

      <div className="space-y-3">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Link to="/pipelines" className="inline-flex items-center gap-1 hover:text-foreground">
            <ArrowLeft className="size-3.5" />
            Pipelines
          </Link>
          <span>/</span>
          <span className="font-mono">{pipeline.id}</span>
        </div>

        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="truncate text-[22px] font-semibold tracking-tight">
                {pipeline.name}
              </h1>
              <StatusLabel tone={meta.tone}>{meta.label}</StatusLabel>
              {pipeline.template_label ? (
                <Badge variant="outline" className="text-xs font-normal">
                  {pipeline.template_label}
                </Badge>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
              <Tooltip label={pipeline.started_at ? `Started ${exactDateTime(pipeline.started_at)}` : "Not started"}>
                <span className="tabular-nums">Elapsed {elapsed}</span>
              </Tooltip>
              <span className="tabular-nums">
                Concurrency {pipeline.max_concurrency} / {pipeline.max_per_repo} per repo
              </span>
              <span>On failure: {pipeline.on_failure}</span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {pipeline.status === "waiting_approval" ? (
              <Button size="sm" disabled={approveMut.isPending} onClick={() => void handleApproveGate()}>
                <Check className="size-3.5" />
                Approve gate
              </Button>
            ) : null}

            {pipeline.status === "running" ? (
              <>
                <Button size="sm" variant="outline" disabled={pauseMut.isPending} onClick={() => void handlePause()}>
                  <Pause className="size-3.5" />
                  Pause
                </Button>
                <Button
                  size="sm"
                  variant="destructive-ghost"
                  disabled={cancelMut.isPending}
                  onClick={() => void handleCancel()}
                >
                  <Ban className="size-3.5" />
                  Cancel
                </Button>
              </>
            ) : null}

            {pipeline.status === "pausing" ? (
              <>
                <Button size="sm" variant="outline" disabled>
                  Pausing…
                </Button>
                <Button
                  size="sm"
                  variant="destructive-ghost"
                  disabled={cancelMut.isPending}
                  onClick={() => void handleCancel()}
                >
                  <Ban className="size-3.5" />
                  Cancel
                </Button>
              </>
            ) : null}

            {pipeline.status === "paused" ? (
              <>
                <Button size="sm" disabled={resumeMut.isPending} onClick={() => void handleResume()}>
                  <Play className="size-3.5" />
                  Resume
                </Button>
                {hasFailedItems ? (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setRetryTarget({ open: true, itemId: null })}
                  >
                    <RotateCcw className="size-3.5" />
                    Retry failed
                  </Button>
                ) : null}
                <Button
                  size="sm"
                  variant="destructive-ghost"
                  disabled={cancelMut.isPending}
                  onClick={() => void handleCancel()}
                >
                  <Ban className="size-3.5" />
                  Cancel
                </Button>
              </>
            ) : null}

            {pipeline.status === "failed" ? (
              <Button size="sm" onClick={() => setRetryTarget({ open: true, itemId: null })}>
                <RotateCcw className="size-3.5" />
                Retry failed
              </Button>
            ) : null}

            {pipeline.summary_artifact_id ? (
              <Tooltip
                label={
                  summaryMissing
                    ? "Summary artifact was deleted"
                    : "Open post-pipeline summary artifact"
                }
              >
                <span>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={summaryMissing || summaryArtifactQ.isPending}
                    onClick={() => setSummaryOpen(true)}
                  >
                    <FileText className="size-3.5" />
                    View summary
                  </Button>
                </span>
              </Tooltip>
            ) : null}

            {pipeline.edges.length > 0 ? (
              <Button
                size="sm"
                variant={showDag ? "secondary" : "quiet"}
                onClick={() => setShowDag((v) => !v)}
              >
                <Network className="size-3.5" />
                {showDag ? "Hide DAG" : "DAG overview"}
              </Button>
            ) : null}

            <Button size="sm" variant="quiet" onClick={() => setLogOpen(true)}>
              <ScrollText className="size-3.5" />
              Logs
            </Button>

            <Button asChild size="sm" variant="quiet">
              <Link to={`/pipelines/new?from=${encodeURIComponent(pipeline.id)}`}>
                <Copy className="size-3.5" />
                Clone to builder
              </Link>
            </Button>

            {isPipelineTerminal(pipeline.status) ? (
              <Button
                size="sm"
                variant="destructive-ghost"
                disabled={deleteMut.isPending}
                onClick={() => void handleDelete()}
              >
                <Trash2 className="size-3.5" />
                Delete
              </Button>
            ) : null}
          </div>
        </div>
      </div>

      {pipeline.status === "waiting_approval" ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-status-needs-you/40 bg-status-needs-you/5 px-3.5 py-2.5 text-sm">
          <div className="flex items-center gap-2">
            <CircleAlert className="size-4 shrink-0 text-status-needs-you" />
            <span>
              Waiting for approval gate on{" "}
              <span className="font-medium">
                {waitingWaveObj
                  ? `Wave ${waitingWaveObj.wave_index} (${waitingWaveObj.name})`
                  : `wave ${pipeline.waiting_gate_wave ?? 0}`}
              </span>
              .
            </span>
          </div>
          <Button size="xs" disabled={approveMut.isPending} onClick={() => void handleApproveGate()}>
            <Check className="size-3" />
            Approve gate
          </Button>
        </div>
      ) : null}

      {pipeline.parent_run_id !== null ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border/70 bg-muted/30 px-3.5 py-2 text-xs">
          <div className="flex items-center gap-2">
            <SquareTerminal className="size-3.5 text-muted-foreground" />
            <span className="text-muted-foreground">Supervising orchestrator</span>
            {pipeline.parent_run ? (
              <>
                <StatusGlyph
                  tone={
                    pipeline.parent_run.state === "running"
                      ? "working"
                      : pipeline.parent_run.state === "failed"
                        ? "failed"
                        : "done"
                  }
                />
                <span className="font-medium text-foreground">
                  {pipeline.parent_run.command}
                </span>
              </>
            ) : null}
            <span className="font-mono text-muted-foreground">
              db-{pipeline.parent_run_id}
            </span>
          </div>
          <Button asChild size="xs" variant="quiet">
            <Link to={`/runs/db-${pipeline.parent_run_id}`}>Open orchestrator run</Link>
          </Button>
        </div>
      ) : null}

      {pipeline.error ? (
        <div className="rounded-md border border-destructive/40 bg-destructive/5 px-3.5 py-2 text-xs text-destructive">
          {pipeline.error}
        </div>
      ) : null}

      {showDag && pipeline.edges.length > 0 ? (
        <PipelineDagOverview
          waves={pipeline.waves}
          items={pipeline.items}
          edges={pipeline.edges}
          onSelectItem={handleSelectDagItem}
        />
      ) : null}

      <PipelineWaveAccordion
        waves={pipeline.waves}
        items={pipeline.items}
        edges={pipeline.edges}
        pipelineStatus={pipeline.status}
        waitingGateWave={pipeline.waiting_gate_wave}
        openWaves={openWaves}
        onOpenWavesChange={setOpenWaves}
        highlightedItemId={highlightedItemId}
        onApproveGate={() => void handleApproveGate()}
        approvingGate={approveMut.isPending}
        onRetryItem={(it) => {
          setHighlightedItemId(it.item_id)
          setRetryTarget({ open: true, itemId: it.item_id })
        }}
        onSkipItem={handleSkipItem}
        skipping={skipMut.isPending}
        nowMs={nowMs}
      />

      <PipelineRetryDialog
        open={retryTarget.open}
        onOpenChange={(open) => setRetryTarget((prev) => ({ ...prev, open }))}
        pipelineName={pipeline.name}
        itemId={retryTarget.itemId}
        pending={retryMut.isPending}
        onSubmit={handleRetrySubmit}
      />

      <PipelineLogDrawer
        pipelineId={pipeline.id}
        pipelineName={pipeline.name}
        open={logOpen}
        onOpenChange={setLogOpen}
      />

      <ArtifactReaderDialog
        artifact={summaryArtifact}
        open={summaryOpen}
        onOpenChange={setSummaryOpen}
      />
    </div>
  )
}
