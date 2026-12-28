import { useEffect, useMemo, useRef, useState } from "react"
import { Link, useNavigate, useParams } from "react-router-dom"
import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import {
  ArrowLeft,
  Ban,
  ChevronDown,
  ChevronRight,
  Copy,
  ExternalLink,
  SquareTerminal,
} from "@/components/ui/icon"
import { OrchestratorLinkButton } from "@/components/OrchestratorLinkButton"
import { PageHeader } from "@/components/PageHeader"
import { RunStateBadge } from "@/components/StateBadge"
import { ErrorState, errorText } from "@/components/StatusFeedback"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { mergeLines, useRunEvents } from "@/hooks/useRunEvents"
import {
  api,
  type CreateRunInput,
  type FlowStep,
  type FlowTemplateRow,
  type RunDetail as RunDetailData,
  type RunLine,
} from "@/lib/api"
import { formatTurnDuration, parseAcpBlocks } from "@/lib/harness"
import { useConfirm } from "@/lib/confirm"
import { usePtyDrawer } from "@/lib/ptyDrawer"
import { queryKeys, useCancelRun, useCreateRun, usePtySessions, useRun } from "@/lib/queries"
import {
  copyToClipboard,
  formatCostUsd,
  formatDurationMs,
  formatTokens,
  relativeTime,
  shellJoin,
  shortId,
} from "@/lib/format"
import {
  annotateValidationLines,
  buildRerunArgs,
  commandAction,
  commandLabel,
  logLineClassName,
  needsConfirm,
  runKind,
  type ParsedFlowRunArgs,
} from "@/lib/runs"
import { getVerbose } from "@/lib/settings"
import { FlowWizard } from "@/components/FlowWizard"
import { RunResumeActions } from "@/components/RunActions"
import { RunRerunMenu } from "@/components/RunRerunMenu"
import { AcpTranscript } from "@/components/AcpTranscript"
import { ActionStreamFeed } from "@/components/ActionStreamFeed"
import { hasActionEvents } from "@/lib/actionStream"
import { SpawnedWorkersCard } from "@/components/SpawnedWorkersCard"
import { LinkedPipelinesCard } from "@/components/LinkedPipelinesCard"
import { GmdSummaryCard } from "@/components/GmdSummaryCard"
import { QuestionCard } from "@/components/QuestionCard"

function LogViewer({
  lines,
  connected,
  terminal,
}: {
  lines: RunLine[]
  connected: boolean
  terminal: boolean
}) {
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const programmaticRef = useRef(false)
  const [follow, setFollow] = useState(true)

  useEffect(() => {
    if (!follow) return
    const el = scrollRef.current
    if (!el) return
    programmaticRef.current = true
    el.scrollTop = el.scrollHeight
    window.requestAnimationFrame(() => {
      programmaticRef.current = false
    })
  }, [lines, follow])

  function handleScroll() {
    if (programmaticRef.current) return
    const el = scrollRef.current
    if (!el) return
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    if (distance > 48) setFollow(false)
  }

  return (
    <div className="log-shell overflow-hidden rounded-lg border">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 px-3 py-2 text-xs">
        <span className="flex items-center gap-1.5 text-white/70">
          <span
            aria-hidden
            className={
              connected
                ? "inline-block size-2 rounded-full bg-emerald-400 animate-pulse"
                : terminal
                  ? "inline-block size-2 rounded-full bg-white/30"
                  : "inline-block size-2 rounded-full bg-amber-400"
            }
          />
          {connected ? "Live" : terminal ? "Finished" : "Connecting…"}
        </span>
        <span className="flex items-center gap-4">
          <span className="text-white/50">{lines.length} lines</span>
          <label className="flex items-center gap-2 text-white/80">
            <Checkbox
              checked={follow}
              onCheckedChange={(v) => setFollow(v === true)}
              aria-label="Follow output"
            />
            Follow output
          </label>
        </span>
      </div>
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="log-scroll h-[60vh] overflow-auto px-3 py-2.5 font-mono text-[12.5px] leading-relaxed"
      >
        {lines.length === 0 ? (
          <p className="text-white/40">Waiting for output…</p>
        ) : (
          annotateValidationLines(lines).map(({ line, inValidation }) => (
            <div key={line.seq} className={logLineClassName(line, { inValidation })}>
              {line.text || "\u00a0"}
            </div>
          ))
        )}
      </div>
    </div>
  )
}
export function RunDetail() {
  const { runId = "" } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const confirm = useConfirm()
  const cancel = useCancelRun()
  const createRun = useCreateRun()
  const runQ = useRun(runId)
  const { data: ptyData } = usePtySessions()
  const { openPty } = usePtyDrawer()
  const numericRunId = runId.startsWith("db-") ? Number(runId.slice(3)) : Number(runId)
  const activePty = useMemo(() => {
    if (!Number.isFinite(numericRunId) || numericRunId <= 0) return null
    return (ptyData?.sessions ?? []).find(
      (s) => s.state === "running" && s.run_id === numericRunId,
    ) ?? null
  }, [ptyData, numericRunId])

  const sse = useRunEvents(runId || null, {
    initialLines: runQ.data?.lines,
  })

  // SSE state wins (fresher); the polled detail seeds lines and flags.
  const state = sse.state ?? runQ.data?.state ?? null
  const exitCode = sse.exitCode ?? runQ.data?.exit_code ?? null
  const lines = useMemo(
    () => mergeLines(sse.lines, runQ.data?.lines),
    [sse.lines, runQ.data?.lines],
  )
  const acpBlocks = useMemo(() => parseAcpBlocks(lines), [lines])
  const hasAcp = useMemo(() => acpBlocks.some((b) => b.kind !== "raw"), [acpBlocks])
  const hasActions = useMemo(() => hasActionEvents(lines), [lines])
  const hasTurnEnd = useMemo(() => acpBlocks.some((b) => b.kind === "turn_end"), [acpBlocks])
  const [viewMode, setViewMode] = useState<"structured" | "raw">("structured")
  const [showRawLog, setShowRawLog] = useState(false)
  const [finishedAt, setFinishedAt] = useState<number | null>(null)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [detailsOpen, setDetailsOpen] = useState(false)
  const [wizardSeed, setWizardSeed] = useState<{
    template: FlowTemplateRow
    refs: string[]
    steps?: FlowStep[]
    harness?: string
    model?: string
    effort?: string
  } | null>(null)
  const isRunningForTimer = state === "running"
  useEffect(() => {
    if (!isRunningForTimer) return
    setNowMs(Date.now())
    const id = window.setInterval(() => setNowMs(Date.now()), 1000)
    const stop = () => window.clearInterval(id)
    return stop
  }, [isRunningForTimer])
  const wasRunningRef = useRef(false)
  useEffect(() => {
    setFinishedAt(null)
    setDetailsOpen(false)
    setShowRawLog(false)
    wasRunningRef.current = false
  }, [runId])
  // A terminal SSE event updates the cached run so lists stay in sync.
  useEffect(() => {
    if (!sse.state || !runId) return
    if (sse.state === "running") {
      wasRunningRef.current = true
    } else if (wasRunningRef.current) {
      setFinishedAt((prev) => prev ?? Math.floor(Date.now() / 1000))
    }
    qc.setQueryData<RunDetailData>(queryKeys.run(runId), (prev) =>
      prev
        ? {
            ...prev,
            state: sse.state!,
            exit_code: sse.exitCode,
          }
        : prev,
    )
    void qc.invalidateQueries({ queryKey: queryKeys.runs })
    if (sse.state !== "running") {
      void qc.invalidateQueries({ queryKey: queryKeys.run(runId) })
    }
  }, [sse.state, sse.exitCode, runId, qc])

  async function handleCancel() {
    try {
      const res = await cancel.mutateAsync(runId)
      if (res.state === "failed") {
        // Nothing was running: the server closed the stuck row instead.
        toast.info("Run was no longer running — closed it")
      } else {
        toast.success("Cancellation signalled (SIGTERM to the process group)")
      }
    } catch (err) {
      const msg = errorText(err)
      if (msg.includes("409")) toast.info("Run already finished")
      else toast.error(msg)
    }
  }

  async function handleRerun() {
    const run = runQ.data
    if (!run) return
    const args = buildRerunArgs(run.command, run.args, lines)
    const destructive = needsConfirm(run.command, args)
    if (destructive) {
      const ok = await confirm({
        action: commandAction(run.command, args),
        title: `Re-run ${commandLabel(run.command)}${run.target ? ` (${run.target})` : ""}`,
        description: "Same command and arguments as the original run.",
        destructive: true,
        confirmLabel: "Re-run",
        details: [
          { label: "Command", value: run.command, mono: true },
          { label: "Args", value: shellJoin(args), mono: true },
        ],
      })
      if (!ok) return
    }
    try {
      const { run_id } = await createRun.mutateAsync({
        command: run.command as CreateRunInput["command"],
        args,
        confirm: destructive ? true : undefined,
      })
      toast.success("Re-run started")
      navigate(`/runs/${run_id}`)
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleOpenFlowWizard(parsed: ParsedFlowRunArgs) {
    try {
      const template = await api.flowTemplateDetail(parsed.templateLabel)
      setWizardSeed({
        template,
        refs: [parsed.targetRef],
        steps: parsed.steps,
        harness: parsed.harness,
        model: parsed.model,
        effort: parsed.effort,
      })
    } catch (err) {
      toast.error(
        `Could not load flow template "${parsed.templateLabel}": ${errorText(err)}`,
      )
    }
  }

  if (runQ.isPending) {
    return (
      <div>
        <PageHeader title="Run" description="Loading run…" />
        <Card>
          <CardContent className="py-10 text-center text-sm text-muted-foreground">
            Loading run {shortId(runId)}…
          </CardContent>
        </Card>
      </div>
    )
  }

  if (runQ.isError || !runQ.data) {
    return (
      <div>
        <PageHeader title="Run" description="The run could not be loaded." />
        <ErrorState error={runQ.error} onRetry={() => void runQ.refetch()} />
      </div>
    )
  }

  const run = runQ.data
  const isRunning = state === "running"
  const isNeedsInput = state === "needs_input"
  const terminal = state !== null && state !== "running"
  const safeChatUrl =
    run.chat_url && /^https?:\/\//i.test(run.chat_url) ? run.chat_url : null
  const kindLabel = runKind(run.command, run.args, run.session_type)
  const durationLabel = formatDurationMs(run.duration_ms)
  const resolvedFinished = run.finished ?? finishedAt
  const acpShowsDuration =
    hasAcp &&
    viewMode === "structured" &&
    (terminal || hasTurnEnd) &&
    typeof run.created === "number" &&
    typeof resolvedFinished === "number" &&
    resolvedFinished >= run.created
  const elapsedSeconds =
    isRunning && typeof run.created === "number"
      ? Math.max(0, Math.floor((nowMs - run.created * 1000) / 1000))
      : 0
  const liveElapsedLabel =
    isRunning && elapsedSeconds >= 10
      ? `Elapsed ${formatTurnDuration(elapsedSeconds)}`
      : null
  const headerDurationLabel =
    !isRunning && !acpShowsDuration && durationLabel ? `Ran for ${durationLabel}` : null
  const subtitleParts = [
    run.target || null,
    `started ${relativeTime(run.created)}`,
    headerDurationLabel,
  ].filter(Boolean)
  const fullCommand = `workagent ${shellJoin([run.command, ...run.args])}`
  const hasTokensOrCost =
    run.input_tokens != null || run.output_tokens != null || run.cost_usd != null
  const tokenCostSummary = [
    run.input_tokens != null || run.output_tokens != null
      ? `${formatTokens((run.input_tokens ?? 0) + (run.output_tokens ?? 0))} tok`
      : "",
    formatCostUsd(run.cost_usd),
  ]
    .filter(Boolean)
    .join(" · ")
  const tokenBreakdownTitle = [
    run.input_tokens != null ? `in: ${run.input_tokens.toLocaleString()}` : "",
    run.output_tokens != null ? `out: ${run.output_tokens.toLocaleString()}` : "",
    run.cached_tokens != null ? `cached: ${run.cached_tokens.toLocaleString()}` : "",
  ]
    .filter(Boolean)
    .join(" · ")
  const modelEffortLabel = run.model_id
    ? `${run.model_id}${run.effort ? ` (${run.effort})` : ""}`
    : (run.effort ?? "")

  return (
    <div>
      {run.parent_run_id || run.worktree_ref || run.retry_of_run_id || run.retried_by_run_id || (run.attempt_number ?? 1) > 1 ? (
        <nav
          aria-label="Run context"
          className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground"
        >
          {run.parent_run_id ? (
            <Link
              to={`/runs/${run.parent_run_id}`}
              className="inline-flex items-center gap-1 transition-colors hover:text-foreground"
            >
              <ArrowLeft className="size-3.5" aria-hidden />
              <span>
                Parent run <span className="font-mono">{shortId(run.parent_run_id)}</span>
              </span>
            </Link>
          ) : null}
          {run.parent_run_id && run.worktree_ref ? (
            <span aria-hidden className="text-border">
              ·
            </span>
          ) : null}
          {run.worktree_ref ? (
            <Link
              to={`/worktrees/${encodeURIComponent(run.worktree_ref)}`}
              className="inline-flex items-center gap-1 transition-colors hover:text-foreground"
            >
              <span>Workspace:</span>
              <span className="font-mono text-foreground/80">{run.worktree_ref}</span>
            </Link>
          ) : null}
          {(run.attempt_number ?? 1) > 1 || run.retry_of_run_id ? (
            <>
              <span aria-hidden className="text-border">·</span>
              <span>
                Attempt #{run.attempt_number ?? 1}
                {run.retry_of_run_id ? (
                  <>
                    {" · "}
                    <Link
                      to={`/runs/${run.retry_of_run_id}`}
                      className="font-mono text-primary underline-offset-2 hover:underline"
                    >
                      retry of {run.retry_of_run_id}
                    </Link>
                  </>
                ) : null}
              </span>
            </>
          ) : null}
          {run.retried_by_run_id ? (
            <>
              <span aria-hidden className="text-border">·</span>
              <Link
                to={`/runs/${run.retried_by_run_id}`}
                className="font-mono text-primary underline-offset-2 hover:underline"
              >
                Retried by {run.retried_by_run_id}
              </Link>
            </>
          ) : null}
        </nav>
      ) : null}

      <div className="mb-3 flex min-w-0 flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            {state ? <RunStateBadge state={state} /> : null}
            {run.failure_phase ? (
              <span className="rounded border px-2 py-0.5 font-mono text-[11px] text-muted-foreground">
                {run.failure_phase}
              </span>
            ) : null}
            <h1 className="text-[22px] font-semibold tracking-tight">
              {kindLabel} · <span className="font-mono font-medium">{shortId(runId)}</span>
            </h1>
          </div>
          <p
            className="mt-1 truncate text-sm text-muted-foreground"
            title={[...subtitleParts, liveElapsedLabel].filter(Boolean).join(" · ")}
          >
            {subtitleParts.join(" · ")}
            {liveElapsedLabel ? (
              <>
                {" · "}
                <span data-testid="live-elapsed-timer" className="tabular-nums">
                  {liveElapsedLabel}
                </span>
              </>
            ) : null}
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <OrchestratorLinkButton
            uri={run.notify_orchestrator_uri}
            orchestrator={run.orchestrator}
            ownerType="run"
            ownerId={run.id}
            status={state}
            flowId={run.flow_id ?? undefined}
            worktreeRef={run.worktree_ref ?? undefined}
            cwd={run.workdir ?? (run.worktree || undefined)}
          />
          {activePty ? (
            <Button size="sm" onClick={() => openPty(activePty.pty_id)}>
              <SquareTerminal aria-hidden /> Open interactive terminal
            </Button>
          ) : null}
          {safeChatUrl ? (
            <Button variant="outline" size="sm" asChild>
              <a href={safeChatUrl} target="_blank" rel="noopener noreferrer">
                <ExternalLink aria-hidden /> Open in Gemini Web
              </a>
            </Button>
          ) : null}
          {run.session_file ? (
            <RunResumeActions
              runId={run.id}
              worktree={run.worktree}
              sessionFile={run.session_file}
              transcriptReady={run.transcript_ready}
              harnessName={run.harness_name}
              resumeCommand={run.resume_command}
              variant="outline"
            />
          ) : null}
          {isRunning ? (
            <Button
              variant="destructive"
              size="sm"
              onClick={() => void handleCancel()}
              disabled={cancel.isPending}
            >
              <Ban aria-hidden /> Cancel
            </Button>
          ) : null}
          <RunRerunMenu
            run={run}
            lines={lines}
            isRunning={isRunning}
            onRerun={handleRerun}
            onOpenFlowWizard={(parsed) => void handleOpenFlowWizard(parsed)}
            rerunDisabled={createRun.isPending}
          />
        </div>
      </div>

      <div className="mb-4 space-y-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          <span>
            exit code:{" "}
            <span
              className={
                exitCode != null && exitCode !== 0
                  ? "font-mono font-medium text-destructive"
                  : "font-mono text-foreground/80"
              }
            >
              {exitCode ?? "—"}
            </span>
          </span>
          {modelEffortLabel ? (
            <>
              <span aria-hidden className="text-border">·</span>
              <span className="font-mono text-foreground/80">{modelEffortLabel}</span>
            </>
          ) : null}
          {hasTokensOrCost && tokenCostSummary ? (
            <>
              <span aria-hidden className="text-border">·</span>
              <span className="font-mono text-foreground/80" title={tokenBreakdownTitle}>
                {tokenCostSummary}
              </span>
            </>
          ) : null}
          {run.truncated ? (
            <>
              <span aria-hidden className="text-border">·</span>
              <span className="rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-amber-700 dark:text-amber-300">
                earliest output truncated (showing latest lines)
              </span>
            </>
          ) : null}
          <span aria-hidden className="text-border">·</span>
          <Button variant="ghost"
            type="button"
            aria-expanded={detailsOpen}
            onClick={() => setDetailsOpen((prev) => !prev)}
            className="inline-flex items-center gap-1 text-muted-foreground transition-colors hover:text-foreground"
          >
            {detailsOpen ? (
              <ChevronDown className="size-3.5" aria-hidden />
            ) : (
              <ChevronRight className="size-3.5" aria-hidden />
            )}
            <span>Command &amp; details</span>
          </Button>
        </div>

        {detailsOpen ? (
          <div className="space-y-1.5 rounded-lg border bg-muted/30 px-3 py-2.5 text-xs">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <span className="mr-2 text-muted-foreground">Command:</span>
                <code className="break-all font-mono text-foreground">{fullCommand}</code>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-7 shrink-0 text-muted-foreground hover:text-foreground"
                aria-label="Copy command"
                title="Copy command"
                onClick={() =>
                  void copyToClipboard(fullCommand)
                    .then(() => toast.success("Command copied"))
                    .catch((err: unknown) => toast.error(errorText(err)))
                }
              >
                <Copy className="size-3.5" aria-hidden />
              </Button>
            </div>
            {run.session_file ? (
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <span className="mr-2 text-muted-foreground">Transcript:</span>
                  <code className="break-all font-mono text-foreground">{run.session_file}</code>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="size-7 shrink-0 text-muted-foreground hover:text-foreground"
                  aria-label="Copy transcript path"
                  title="Copy transcript path"
                  onClick={() =>
                    void copyToClipboard(run.session_file)
                      .then(() => toast.success("Transcript path copied"))
                      .catch((err: unknown) => toast.error(errorText(err)))
                  }
                >
                  <Copy className="size-3.5" aria-hidden />
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>

      {isNeedsInput ? (
        <Card className="mb-4 border-amber-500/40">
          <CardHeader>
            <CardTitle className="text-base">Needs input</CardTitle>
            <CardDescription>
              The command exited with code 2 — usually an unparseable ref, no
              linked state, a missing flag, or a --force-required conflict.
              Check the captured output below, then re-run with the same
              arguments.
            </CardDescription>
          </CardHeader>
        </Card>
      ) : null}

      {run.pending_question ? (
        <QuestionCard runId={run.id} question={run.pending_question} />
      ) : null}

      {run.gmd_result ? <GmdSummaryCard result={run.gmd_result} /> : null}

      {hasAcp ? (
        <div className="mb-2 flex items-center gap-1" role="tablist" aria-label="Log view mode">
          <Button
            size="sm"
            variant={viewMode === "structured" ? "default" : "outline"}
            role="tab"
            aria-selected={viewMode === "structured"}
            onClick={() => setViewMode("structured")}
          >
            Structured
          </Button>
          <Button
            size="sm"
            variant={viewMode === "raw" ? "default" : "outline"}
            role="tab"
            aria-selected={viewMode === "raw"}
            onClick={() => setViewMode("raw")}
          >
            Raw
          </Button>
        </div>
      ) : hasActions ? (
        <div className="mb-2 flex items-center justify-end gap-2">
          <Button
            size="sm"
            variant={showRawLog ? "default" : "outline"}
            aria-pressed={showRawLog}
            data-testid="toggle-raw-log"
            onClick={() => setShowRawLog((v) => !v)}
          >
            Raw log
          </Button>
        </div>
      ) : null}

      <LinkedPipelinesCard runId={run.id} />

      {hasAcp && viewMode === "structured" ? (
        <AcpTranscript
          lines={lines}
          spawnedRuns={run.spawned_runs}
          runMeta={{
            created: run.created,
            finished: resolvedFinished,
            state,
            args: run.args,
          }}
        />
      ) : hasActions && !showRawLog ? (
        <ActionStreamFeed
          key={run.id}
          lines={lines}
          isRunning={isRunning}
          spawnedRuns={run.spawned_runs}
          fallbackResponse={run.gmd_result?.summary}
          runMeta={{
            created: run.created,
            finished: resolvedFinished,
            duration_ms: run.duration_ms,
            state,
          }}
        />
      ) : (
        <div className="space-y-3">
          {run.spawned_runs && run.spawned_runs.length > 0 ? (
            <SpawnedWorkersCard workers={run.spawned_runs} />
          ) : null}
          <LogViewer lines={lines} connected={sse.connected} terminal={terminal} />
        </div>
      )}

      {getVerbose() ? (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground">
          <SquareTerminal className="size-3.5" aria-hidden />
          Log via SSE (/api/runs/{runId}/events) — reconnects resume with
          Last-Event-ID; ANSI is stripped server-side.
        </p>
      ) : null}

      {wizardSeed ? (
        <FlowWizard
          template={wizardSeed.template}
          refs={wizardSeed.refs}
          initialSteps={wizardSeed.steps}
          initialHarness={wizardSeed.harness}
          initialModel={wizardSeed.model}
          initialEffort={wizardSeed.effort}
          onClose={() => setWizardSeed(null)}
        />
      ) : null}
    </div>
  )
}
