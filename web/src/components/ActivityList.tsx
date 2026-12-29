import { useMemo, useState } from "react"
import { Link } from "react-router-dom"
import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronsRight,
  ExternalLink,
  Loader2,
  Pause,
  Play,
  RotateCcw,
  Send,
  Square,
  Terminal,
  XCircle,
} from "@/components/ui/icon"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { ActionStreamFeed } from "@/components/ActionStreamFeed"
import { OrchestratorLinkButton } from "@/components/OrchestratorLinkButton"
import { RunResumeActions } from "@/components/RunActions"
import { errorText } from "@/components/StatusFeedback"
import {
  api,
  type ActivityFlowItem,
  type ActivityItem,
  type ActivityQueryOpts,
  type FlowRow,
  type FlowStep,
  type FlowStepAttempt,
  type RunLine,
} from "@/lib/api"
import { relativeDate } from "@/lib/format"
import {
  queryKeys,
  useActivity,
  useCancelFlow,
  useCancelRun,
  useCreateRun,
  useFlowEvents,
  useFlowTemplates,
  usePtySessions,
  useRun,
} from "@/lib/queries"
import { cn } from "@/lib/utils"

export interface ActivityListProps {
  worktree?: string
  message?: string
  repo?: string
  scope?: ActivityQueryOpts["scope"]
  includeDeleted?: boolean
  limit?: number
  /** Compact spacing for narrow containers (sidebar drawer, expandable repo rows). */
  compact?: boolean
  /** Enable inline follow-up prompt form on finished standalone runs (e.g. MessageDetail). */
  allowFollowUp?: boolean
  /** Optional empty-state message override. */
  emptyText?: string
  /** Optional callback when a follow-up or resume run is created. */
  onRunCreated?: (runId: string) => void
  /** Optional initial expanded item id (e.g. "flow-42" or "db-12"). */
  defaultExpandedId?: string
  /** Optional extra CSS class on the outer container. */
  className?: string
}

function statusBadgeVariant(status: string): "default" | "secondary" | "destructive" | "outline" {
  switch (status) {
    case "done":
    case "finished":
    case "succeeded":
    case "ok":
      return "secondary"
    case "failed":
    case "error":
      return "destructive"
    case "running":
      return "default"
    default:
      return "outline"
  }
}

function stepPillClass(status: string, selected: boolean): string {
  const base =
    "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium transition-colors"
  if (selected) {
    return cn(base, "border-foreground/50 bg-foreground text-background")
  }
  switch (status) {
    case "ok":
    case "done":
    case "finished":
      return cn(base, "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300")
    case "failed":
      return cn(base, "border-destructive/40 bg-destructive/10 text-destructive")
    case "running":
      return cn(base, "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300")
    case "paused":
      return cn(base, "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300")
    case "skipped":
      return cn(base, "border-border/60 bg-muted/40 text-muted-foreground line-through")
    default:
      return cn(base, "border-border/70 bg-muted/30 text-muted-foreground")
  }
}

function stepDisplayLabel(step: FlowStep | undefined, fallbackIdx: number): string {
  if (!step) return `step ${fallbackIdx}`
  return step.kind === "action" && step.action_label ? step.action_label : step.kind
}

function resolveFlowSteps(flow: FlowRow, templateSteps?: FlowStep[]): FlowStep[] {
  if (Array.isArray(flow.effective_steps) && flow.effective_steps.length > 0) {
    return flow.effective_steps
  }
  if (Array.isArray(templateSteps) && templateSteps.length > 0) {
    return templateSteps
  }
  return (flow.step_results ?? [])
    .filter((r) => r.kind !== "pre_execution" && r.kind !== "post_execution")
    .map((r) => ({ kind: r.kind }))
}

function stepStatusAt(flow: FlowRow, idx: number, steps: FlowStep[]): string {
  const nonHook = (flow.step_results ?? []).filter(
    (r) => r.kind !== "pre_execution" && r.kind !== "post_execution",
  )
  const sr = nonHook[idx]
  if (sr?.status) return sr.status
  const attempts = flow.step_attempts?.[String(idx)]
  if (attempts && attempts.length > 0) {
    const last = attempts[attempts.length - 1]
    if (last?.state === "running") return "running"
    if (last?.state === "failed") return "failed"
    if (last?.state === "finished") return "ok"
  }
  if (flow.status === "running" && idx === flow.current_step) return "running"
  if (flow.status === "paused" && idx === flow.current_step) return "paused"
  if (flow.status === "failed" && idx === flow.current_step) return "failed"
  if (idx < flow.current_step && idx < steps.length) return "ok"
  return "pending"
}

function pickDefaultStepKey(flow: FlowRow, steps: FlowStep[]): string {
  const cur = String(flow.current_step ?? 0)
  const attempts = flow.step_attempts ?? {}
  const runIds = flow.step_run_ids ?? {}

  // Prefer the currently running/failed/paused step when it has a run
  if (runIds[cur] || (attempts[cur] && attempts[cur].length > 0)) {
    return cur
  }
  // Otherwise pick the last step that has a run
  for (let i = steps.length - 1; i >= 0; i -= 1) {
    const k = String(i)
    if (runIds[k] || (attempts[k] && attempts[k].length > 0)) return k
  }
  // Fallback to pre/post hook if present
  if (attempts.post_execution?.length) return "post_execution"
  if (attempts.pre_execution?.length) return "pre_execution"
  return "__flow__"
}

function StatusIcon({ status }: { status: string }) {
  if (status === "running") {
    return <Loader2 aria-hidden className="size-3.5 shrink-0 animate-spin text-sky-500" />
  }
  if (status === "done" || status === "finished" || status === "ok") {
    return <CheckCircle2 aria-hidden className="size-3.5 shrink-0 text-emerald-500" />
  }
  if (status === "failed") {
    return <XCircle aria-hidden className="size-3.5 shrink-0 text-destructive" />
  }
  if (status === "paused") {
    return <Pause aria-hidden className="size-3.5 shrink-0 text-amber-500" />
  }
  return <span aria-hidden className="inline-block size-2 shrink-0 rounded-full bg-muted-foreground/50" />
}

/** Inline run detail body: Gemini-style collapsible ActionStreamFeed + opt-in Raw log toggle. */
function InlineRunBody({
  runId,
  isRunningHint,
  compact,
  extraActions,
  allowFollowUp,
  onRunCreated,
}: {
  runId: string
  isRunningHint: boolean
  compact?: boolean
  extraActions?: React.ReactNode
  allowFollowUp?: boolean
  onRunCreated?: (runId: string) => void
}) {
  const { data: runDetail, isLoading, error } = useRun(runId)
  const [showRaw, setShowRaw] = useState(false)
  const [showFollowUp, setShowFollowUp] = useState(false)
  const [followUpPrompt, setFollowUpPrompt] = useState("")
  const [submittingFollowUp, setSubmittingFollowUp] = useState(false)
  const cancelRun = useCancelRun()
  const qc = useQueryClient()

  const isRunning = runDetail ? runDetail.state === "running" : isRunningHint
  const lines: RunLine[] = runDetail?.lines ?? []

  async function handleFollowUp(e: React.FormEvent) {
    e.preventDefault()
    const trimmed = followUpPrompt.trim()
    if (!trimmed || submittingFollowUp) return
    setSubmittingFollowUp(true)
    try {
      const res = await api.followUpRun(runId, {
        prompt: trimmed,
        ...(runDetail?.harness_name ? { harness: runDetail.harness_name } : {}),
        run_mode: "headless",
      })
      setFollowUpPrompt("")
      setShowFollowUp(false)
      void qc.invalidateQueries({ queryKey: ["activity"] })
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
      toast.success("Follow-up started")
      onRunCreated?.(res.run_id)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setSubmittingFollowUp(false)
    }
  }

  if (isLoading && !runDetail) {
    return (
      <div className="flex items-center gap-2 py-3 text-xs text-muted-foreground">
        <Loader2 aria-hidden className="size-3.5 animate-spin" />
        Loading run details…
      </div>
    )
  }

  if (error) {
    return (
      <div className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
        {errorText(error)}
      </div>
    )
  }

  const rawTextLines = lines.filter((l) => l.kind !== "action")

  return (
    <div className="space-y-2.5">
      <ActionStreamFeed
        lines={lines}
        isRunning={isRunning}
        fallbackResponse={runDetail?.gmd_result?.summary}
        runMeta={
          runDetail
            ? {
                created: runDetail.created,
                finished: runDetail.finished,
                duration_ms: runDetail.duration_ms,
                state: runDetail.state,
              }
            : undefined
        }
        spawnedRuns={runDetail?.spawned_runs}
      />

      {/* Contextual action bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-border/50">
        <div className="flex flex-wrap items-center gap-1.5">
          {isRunning && (
            <Button
              size="xs"
              variant="destructive-ghost"
              disabled={cancelRun.isPending}
              onClick={() => {
                cancelRun.mutate(runId, {
                  onSuccess: () => toast.success("Run cancelled"),
                  onError: (err) => toast.error(errorText(err)),
                })
              }}
            >
              <Square aria-hidden className="size-3" />
              Cancel
            </Button>
          )}

          {runDetail && (
            <OrchestratorLinkButton
              size="xs"
              uri={runDetail.notify_orchestrator_uri}
              orchestrator={runDetail.orchestrator}
              ownerType="run"
              ownerId={runDetail.id}
              status={runDetail.state}
              flowId={runDetail.flow_id ?? undefined}
              worktreeRef={runDetail.worktree_ref ?? undefined}
              cwd={runDetail.workdir ?? (runDetail.worktree || undefined)}
            />
          )}

          {runDetail && (
            <RunResumeActions
              runId={runDetail.id}
              worktree={runDetail.worktree ?? runDetail.workdir ?? ""}
              sessionFile={runDetail.session_file ?? ""}
              transcriptReady={Boolean(runDetail.transcript_ready)}
              harnessName={runDetail.harness_name}
              resumeCommand={runDetail.resume_command}
              variant="outline"
            />
          )}

          {allowFollowUp && !isRunning && runDetail?.transcript_ready && (
            <Button
              size="xs"
              variant="outline"
              onClick={() => setShowFollowUp((v) => !v)}
            >
              <Send aria-hidden className="size-3" />
              Follow-up
            </Button>
          )}

          {extraActions}
        </div>

        <div className="flex items-center gap-1.5">
          <Button
            size="xs"
            variant="ghost"
            onClick={() => setShowRaw((v) => !v)}
            aria-expanded={showRaw}
          >
            <Terminal aria-hidden className="size-3" />
            {showRaw ? "Hide raw log" : "Raw log"}
          </Button>
          <Button size="xs" variant="ghost" asChild>
            <Link to={`/runs/${encodeURIComponent(runId)}`}>
              <ExternalLink aria-hidden className="size-3" />
              {compact ? "Open" : "Run page"}
            </Link>
          </Button>
        </div>
      </div>

      {/* Inline follow-up form (MessageDetail / standalone sessions) */}
      {showFollowUp && (
        <form onSubmit={(e) => void handleFollowUp(e)} className="flex items-center gap-2 pt-1">
          <input
            type="text"
            value={followUpPrompt}
            onChange={(e) => setFollowUpPrompt(e.target.value)}
            placeholder="Send a follow-up instruction…"
            className="flex-1 rounded-md border border-border bg-background px-2.5 py-1 text-xs focus:outline-none focus:ring-1 focus:ring-ring"
            disabled={submittingFollowUp}
          />
          <Button type="submit" size="xs" disabled={!followUpPrompt.trim() || submittingFollowUp}>
            {submittingFollowUp ? <Loader2 aria-hidden className="size-3 animate-spin" /> : <Send aria-hidden className="size-3" />}
            Send
          </Button>
        </form>
      )}

      {/* Opt-in Raw log view */}
      {showRaw && (
        <pre className="max-h-64 overflow-auto rounded-md border border-border/70 bg-muted/40 p-2.5 font-mono text-[11px] leading-relaxed text-foreground/90 whitespace-pre-wrap break-words">
          {rawTextLines.length > 0
            ? rawTextLines.map((l) => l.text).join("\n")
            : "(no raw log output)"}
        </pre>
      )}
    </div>
  )
}

/** Inline expanded body for a Flow row: step selector pills + attempt switcher + step body / flow log. */
function ExpandedFlowBody({
  item,
  steps,
  compact,
  hasActivePty,
  onRunCreated,
}: {
  item: ActivityFlowItem
  steps: FlowStep[]
  compact?: boolean
  hasActivePty?: boolean
  onRunCreated?: (runId: string) => void
}) {
  const flow = item.flow
  const defaultStepKey = useMemo(() => pickDefaultStepKey(flow, steps), [flow, steps])
  const [selectedStepKey, setSelectedStepKey] = useState<string>(defaultStepKey)
  const [selectedAttemptByStep, setSelectedAttemptByStep] = useState<Record<string, string>>({})
  const [stepPickerOpen, setStepPickerOpen] = useState(false)

  const createRun = useCreateRun()
  const cancelFlow = useCancelFlow()
  const isFlowRunning = flow.status === "running"
  const canRecover = flow.status === "failed" || flow.status === "paused"
  const currentStepIdx = flow.current_step ?? 0
  const nextStepIdx = currentStepIdx + 1
  const hasNextStep = nextStepIdx < steps.length
  const currentStepLabel = stepDisplayLabel(steps[currentStepIdx], currentStepIdx)
  const nextStepLabel = hasNextStep ? stepDisplayLabel(steps[nextStepIdx], nextStepIdx) : ""
  const hasActiveStepRun = Object.values(flow.step_attempts ?? {}).some((list) =>
    list.some((a) => a.state === "running"),
  )
  const resumeDisabled =
    createRun.isPending || isFlowRunning || hasActiveStepRun || Boolean(hasActivePty)

  const { data: flowEventsData } = useFlowEvents(flow.id, {
    flowOnly: true,
    enabled: true,
    isRunning: isFlowRunning,
  })
  const flowEvents = flowEventsData?.events ?? []

  const attemptsForSelected: FlowStepAttempt[] = useMemo(
    () => (selectedStepKey !== "__flow__" ? (flow.step_attempts?.[selectedStepKey] ?? []) : []),
    [selectedStepKey, flow.step_attempts],
  )

  const selectedRunId: string | null = useMemo(() => {
    if (selectedStepKey === "__flow__") return null
    const explicit = selectedAttemptByStep[selectedStepKey]
    if (explicit) return explicit
    const lastAttempt = attemptsForSelected[attemptsForSelected.length - 1]
    if (lastAttempt) {
      return lastAttempt.run_id
    }
    return flow.step_run_ids?.[selectedStepKey] ?? null
  }, [selectedStepKey, selectedAttemptByStep, attemptsForSelected, flow.step_run_ids])

  function launchFlowResume(extraArgs: string[] = [], successMessage?: string) {
    createRun.mutate(
      {
        command: "flow",
        args: ["run", "--resume", String(flow.id), ...extraArgs],
        confirm: true,
      },
      {
        onSuccess: (res) => {
          toast.success(successMessage ?? `Resumed flow #${flow.id}`)
          if (res?.run_id) onRunCreated?.(res.run_id)
        },
        onError: (err) => toast.error(errorText(err)),
      },
    )
  }

  const flowControls = (
    <>
      {isFlowRunning && (
        <Button
          size="xs"
          variant="destructive-ghost"
          disabled={cancelFlow.isPending}
          onClick={() => {
            cancelFlow.mutate(flow.id, {
              onSuccess: () => toast.success(`Cancelled flow #${flow.id}`),
              onError: (err) => toast.error(errorText(err)),
            })
          }}
        >
          <Square aria-hidden className="size-3" />
          Cancel flow
        </Button>
      )}
      {canRecover && (
        <>
          <Button
            size="xs"
            variant="outline"
            disabled={resumeDisabled}
            onClick={() => launchFlowResume()}
          >
            <Play aria-hidden className="size-3" />
            {flow.recovery?.mode === "resume_session" ? "Resume session" : "Resume"}
          </Button>
          {flow.recovery?.can_fresh_retry && (
            <Button
              size="xs"
              variant="ghost"
              disabled={resumeDisabled}
              onClick={() => launchFlowResume(["--fresh-retry"])}
            >
              <RotateCcw aria-hidden className="size-3" />
              Fresh retry
            </Button>
          )}
          {flow.status === "paused" && (
            <Button
              size="xs"
              variant="ghost"
              disabled={resumeDisabled}
              onClick={() => launchFlowResume(["--mark-step-done"])}
            >
              <CheckCircle2 aria-hidden className="size-3" />
              Mark step done
            </Button>
          )}
          {hasNextStep && (
            <Button
              size="xs"
              variant="ghost"
              disabled={resumeDisabled}
              title={`Skip ${currentStepLabel} & resume from ${nextStepLabel}`}
              onClick={() =>
                launchFlowResume(
                  ["--from-step", String(nextStepIdx)],
                  `Skipped ${currentStepLabel}; resuming flow #${flow.id} from ${nextStepLabel}`,
                )
              }
            >
              <ChevronsRight aria-hidden className="size-3" />
              Skip step &amp; continue
            </Button>
          )}
          {steps.length > 0 && (
            <Popover open={stepPickerOpen} onOpenChange={setStepPickerOpen}>
              <PopoverTrigger asChild>
                <Button
                  size="xs"
                  variant="ghost"
                  disabled={resumeDisabled}
                  title="Resume flow from a specific step"
                >
                  Resume from…
                  <ChevronDown aria-hidden className="size-3" />
                </Button>
              </PopoverTrigger>
              <PopoverContent align="start" className="w-56 p-1">
                <div className="px-2 py-1 text-[11px] font-medium text-muted-foreground">
                  Resume from step
                </div>
                <div className="flex flex-col gap-0.5">
                  {steps.map((step, idx) => {
                    const label = stepDisplayLabel(step, idx)
                    const st = stepStatusAt(flow, idx, steps)
                    return (
                      <Button
                        key={`${idx}-${label}`}
                        type="button"
                        variant="ghost"
                        size="xs"
                        disabled={resumeDisabled}
                        className="w-full justify-between font-normal"
                        onClick={() => {
                          setStepPickerOpen(false)
                          launchFlowResume(
                            ["--from-step", String(idx)],
                            `Resuming flow #${flow.id} from step ${idx + 1} (${label})`,
                          )
                        }}
                      >
                        <span className="truncate font-mono text-[11px]">
                          {idx + 1}. {label}
                        </span>
                        <span className="ml-2 shrink-0 text-[10px] text-muted-foreground">{st}</span>
                      </Button>
                    )
                  })}
                </div>
              </PopoverContent>
            </Popover>
          )}
        </>
      )}
    </>
  )

  return (
    <div className="space-y-2.5">
      {/* Step selector pills */}
      <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Flow steps">
        {flow.step_attempts?.pre_execution?.length ? (
          <Button
            variant="ghost"
            type="button"
            role="tab"
            aria-selected={selectedStepKey === "pre_execution"}
            onClick={() => setSelectedStepKey("pre_execution")}
            className={cn(
              "h-auto",
              stepPillClass(
                flow.step_attempts.pre_execution[flow.step_attempts.pre_execution.length - 1]?.state ?? "pending",
                selectedStepKey === "pre_execution",
              ),
            )}
          >
            pre
          </Button>
        ) : null}

        {steps.map((step, idx) => {
          const key = String(idx)
          const st = stepStatusAt(flow, idx, steps)
          const label = step.kind === "action" && step.action_label ? step.action_label : step.kind
          const attCount = flow.step_attempts?.[key]?.length ?? 0
          return (
            <Button
              key={key}
              variant="ghost"
              type="button"
              role="tab"
              aria-selected={selectedStepKey === key}
              onClick={() => setSelectedStepKey(key)}
              className={cn("h-auto", stepPillClass(st, selectedStepKey === key))}
            >
              <span>{idx + 1}.</span>
              <span>{label}</span>
              {attCount > 1 && <span className="opacity-70">×{attCount}</span>}
            </Button>
          )
        })}

        {flow.step_attempts?.post_execution?.length ? (
          <Button
            variant="ghost"
            type="button"
            role="tab"
            aria-selected={selectedStepKey === "post_execution"}
            onClick={() => setSelectedStepKey("post_execution")}
            className={cn(
              "h-auto",
              stepPillClass(
                flow.step_attempts.post_execution[flow.step_attempts.post_execution.length - 1]?.state ?? "pending",
                selectedStepKey === "post_execution",
              ),
            )}
          >
            post
          </Button>
        ) : null}

        {(flowEvents.length > 0 || selectedStepKey === "__flow__") && (
          <Button
            variant="ghost"
            type="button"
            role="tab"
            aria-selected={selectedStepKey === "__flow__"}
            onClick={() => setSelectedStepKey("__flow__")}
            className={cn("h-auto", stepPillClass("neutral", selectedStepKey === "__flow__"))}
          >
            Flow log
          </Button>
        )}
      </div>

      {/* Attempt switcher when a step was retried */}
      {attemptsForSelected.length > 1 && (
        <div className="flex flex-wrap items-center gap-1 text-[11px] text-muted-foreground">
          <span>Attempts:</span>
          {attemptsForSelected.map((att) => {
            const active = selectedRunId === att.run_id
            return (
              <Button
                key={att.run_id}
                variant="ghost"
                type="button"
                onClick={() =>
                  setSelectedAttemptByStep((prev) => ({
                    ...prev,
                    [selectedStepKey]: att.run_id,
                  }))
                }
                className={cn(
                  "h-auto rounded border px-1.5 py-0.5 text-[11px] font-mono transition-colors",
                  active
                    ? "border-foreground/50 bg-foreground/10 text-foreground"
                    : "border-border/60 hover:bg-muted/50",
                )}
              >
                #{att.attempt_number} ({att.state})
              </Button>
            )
          })}
        </div>
      )}

      {/* Selected step body OR flow orchestration log */}
      {selectedRunId ? (
        <InlineRunBody
          key={selectedRunId}
          runId={selectedRunId}
          isRunningHint={
            isFlowRunning &&
            (selectedStepKey === String(flow.current_step) ||
              attemptsForSelected.some((a) => a.run_id === selectedRunId && a.state === "running"))
          }
          compact={compact}
          extraActions={flowControls}
          onRunCreated={onRunCreated}
        />
      ) : (
        <div className="space-y-2">
          <pre className="max-h-56 overflow-auto rounded-md border border-border/70 bg-muted/40 p-2.5 font-mono text-[11px] leading-relaxed text-foreground/90 whitespace-pre-wrap break-words">
            {flowEvents.length > 0
              ? flowEvents.map((e) => e.payload).join("\n")
              : "No logs recorded for this step yet."}
          </pre>
          <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-border/50">
            <OrchestratorLinkButton
              size="xs"
              uri={
                flow.notify_orchestrator_uri?.trim()
                  ? flow.notify_orchestrator_uri
                  : flow.repo_snapshot?.notify_orchestrator_uri
              }
              orchestrator={flow.orchestrator}
              ownerType="flow"
              ownerId={flow.id}
              status={flow.status}
              flowId={flow.id}
              worktreeRef={flow.worktree_ref || undefined}
            />
            {flowControls}
          </div>
        </div>
      )}
    </div>
  )
}

function ActivityRow({
  item,
  expanded,
  onToggle,
  templateSteps,
  hasActivePty,
  compact,
  allowFollowUp,
  showScopeTarget,
  onRunCreated,
}: {
  item: ActivityItem
  expanded: boolean
  onToggle: () => void
  templateSteps?: FlowStep[]
  hasActivePty?: boolean
  compact?: boolean
  allowFollowUp?: boolean
  showScopeTarget: boolean
  onRunCreated?: (runId: string) => void
}) {
  const isFlow = item.kind === "flow"
  const steps = useMemo(
    () => (isFlow ? resolveFlowSteps(item.flow, templateSteps) : []),
    [isFlow, item, templateSteps],
  )
  const deepLinkRunId = isFlow
    ? item.flow.latest_run_id ?? Object.values(item.flow.step_run_ids ?? {}).at(-1) ?? null
    : item.run_id

  return (
    <div
      className={cn(
        "rounded-lg border border-border/70 bg-card/60 transition-colors",
        expanded && "border-border bg-card shadow-xs",
      )}
      data-testid={`activity-row-${item.id}`}
    >
      {/* Collapsed row header (Flow row design: chevron, status, title, step/command pills, relative time) */}
      <div
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault()
            onToggle()
          }
        }}
        className={cn(
          "flex w-full cursor-pointer items-center justify-between gap-2 text-left hover:bg-muted/40 rounded-lg transition-colors",
          compact ? "px-2.5 py-2" : "px-3 py-2.5",
        )}
      >
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
          {expanded ? (
            <ChevronDown aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
          ) : (
            <ChevronRight aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
          )}
          <StatusIcon status={item.status} />
          <span className="truncate text-xs font-semibold text-foreground">
            {isFlow ? item.flow.template_label : item.run.command}
          </span>
          {isFlow && (
            <span className="font-mono text-[11px] text-muted-foreground">#{item.flow.id}</span>
          )}
          {!isFlow && item.run.harness_name && (
            <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
              {item.run.harness_name}
            </span>
          )}
          {showScopeTarget && (item.worktree_ref || item.repo) && (
            <span className="truncate max-w-[140px] rounded border border-border/60 bg-muted/40 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
              {item.worktree_ref || item.repo}
            </span>
          )}

          {/* Step pills for flows, single status/command pill for standalone runs */}
          {isFlow ? (
            <div className="flex flex-wrap items-center gap-1">
              {steps.map((s, idx) => {
                const st = stepStatusAt(item.flow, idx, steps)
                const label = s.kind === "action" && s.action_label ? s.action_label : s.kind
                return (
                  <span key={`${idx}-${label}`} className={stepPillClass(st, false)}>
                    {label}
                  </span>
                )
              })}
            </div>
          ) : (
            <span className={stepPillClass(item.status, false)}>
              {item.run.session_type ?? item.run.command}
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {isFlow ? (
            <OrchestratorLinkButton
              size="xs"
              uri={
                item.flow.notify_orchestrator_uri?.trim()
                  ? item.flow.notify_orchestrator_uri
                  : item.flow.repo_snapshot?.notify_orchestrator_uri
              }
              orchestrator={item.flow.orchestrator}
              ownerType="flow"
              ownerId={item.flow.id}
              status={item.status}
              flowId={item.flow.id}
              worktreeRef={item.flow.worktree_ref || undefined}
            />
          ) : (
            <OrchestratorLinkButton
              size="xs"
              uri={item.run.notify_orchestrator_uri}
              orchestrator={item.run.orchestrator}
              ownerType="run"
              ownerId={item.run_id}
              status={item.status}
              flowId={item.run.flow_id ?? undefined}
              worktreeRef={item.run.worktree_ref ?? undefined}
              cwd={item.run.workdir ?? (item.run.worktree || undefined)}
            />
          )}
          <Badge variant={statusBadgeVariant(item.status)} className="text-[10px]">
            {item.status}
          </Badge>
          <span className="text-[11px] tabular-nums text-muted-foreground">
            {relativeDate(item.sort_at)}
          </span>
          {deepLinkRunId && (
            <Link
              to={`/runs/${encodeURIComponent(deepLinkRunId)}`}
              onClick={(e) => e.stopPropagation()}
              aria-label={`Open run ${deepLinkRunId}`}
              className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <ExternalLink aria-hidden className="size-3" />
            </Link>
          )}
        </div>
      </div>

      {/* Inline expansion panel */}
      {expanded && (
        <div
          className={cn(
            "border-t border-border/60 bg-background/50 rounded-b-lg",
            compact ? "px-2.5 py-2.5" : "px-3.5 py-3",
          )}
        >
          {isFlow ? (
            <ExpandedFlowBody
              item={item}
              steps={steps}
              compact={compact}
              hasActivePty={hasActivePty}
              onRunCreated={onRunCreated}
            />
          ) : (
            <InlineRunBody
              runId={item.run_id}
              isRunningHint={item.status === "running"}
              compact={compact}
              allowFollowUp={allowFollowUp}
              onRunCreated={onRunCreated}
            />
          )}
        </div>
      )}
    </div>
  )
}

/**
 * Shared contextual Activity list (issue #413).
 *
 * Displays merged 2-level flows + standalone runs scoped by worktree, message,
 * repo, or global/active. Clicking any row expands it inline to inspect step
 * pills, Gemini-style Action Feed, final response, raw logs, and controls.
 */
export function ActivityList({
  worktree,
  message,
  repo,
  scope,
  includeDeleted,
  limit = 40,
  compact = false,
  allowFollowUp = false,
  emptyText = "No activity yet.",
  onRunCreated,
  defaultExpandedId,
  className,
}: ActivityListProps) {
  const { data, isLoading, error } = useActivity({
    worktree,
    message,
    repo,
    scope,
    includeDeleted,
    limit,
  })
  const { data: tplData } = useFlowTemplates()
  const { data: ptyData } = usePtySessions()
  const [expandedId, setExpandedId] = useState<string | null>(defaultExpandedId ?? null)

  const activePtyFlowIds = useMemo(() => {
    const ids = new Set<number>()
    for (const s of ptyData?.sessions ?? []) {
      if (s.state === "running" && s.flow_id != null && !s.orchestrator_uri) {
        ids.add(s.flow_id)
      }
    }
    return ids
  }, [ptyData])

  const templateStepsByLabel = useMemo(() => {
    const map = new Map<string, FlowStep[]>()
    for (const tpl of tplData?.templates ?? []) {
      map.set(tpl.label, tpl.steps ?? [])
    }
    return map
  }, [tplData])

  const items = data?.items ?? []
  const showScopeTarget = !worktree && !message && !repo

  if (isLoading && !data) {
    return (
      <div className={cn("flex items-center gap-2 py-4 text-xs text-muted-foreground", className)}>
        <Loader2 aria-hidden className="size-3.5 animate-spin" />
        Loading activity…
      </div>
    )
  }

  if (error) {
    return (
      <div className={cn("rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive", className)}>
        {errorText(error)}
      </div>
    )
  }

  if (items.length === 0) {
    return (
      <p className={cn("py-3 text-xs text-muted-foreground", className)}>
        {emptyText}
      </p>
    )
  }

  return (
    <div className={cn("space-y-2", className)} data-testid="activity-list">
      {items.map((item) => (
        <ActivityRow
          key={item.id}
          item={item}
          expanded={expandedId === item.id}
          onToggle={() => setExpandedId((cur) => (cur === item.id ? null : item.id))}
          templateSteps={
            item.kind === "flow" ? templateStepsByLabel.get(item.flow.template_label) : undefined
          }
          hasActivePty={item.kind === "flow" ? activePtyFlowIds.has(item.flow.id) : false}
          compact={compact}
          allowFollowUp={allowFollowUp}
          showScopeTarget={showScopeTarget}
          onRunCreated={onRunCreated}
        />
      ))}
    </div>
  )
}
