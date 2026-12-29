import { Fragment } from "react"
import { Link, useInRouterContext } from "react-router-dom"
import { Button } from "@/components/ui/button"
import type { FlowRow } from "@/lib/api"
import { cn } from "@/lib/utils"

export interface FlowStepperProps {
  flow: FlowRow
  compact?: boolean
  onResume?: (flow: FlowRow, fromStep?: number) => void
  onMarkStepDone?: (flow: FlowRow) => void
  onOpenTerminal?: (ptyId: string) => void
  activePtyId?: string | null
  resuming?: boolean
  className?: string
}

type StepStatus = "ok" | "running" | "paused" | "failed" | "skipped" | "pending"

interface StepItem {
  label: string
  status: StepStatus
  runId?: string
  attemptCount?: number
}

const KIND_LABELS: Record<string, string> = {
  start: "Start",
  review: "Review",
  fix_comments: "Fix",
  sync: "Sync",
  cleanup: "Cleanup",
  release: "Release",
  install: "Install",
  rollback: "Rollback",
  prodtest_plan: "Prodtest",
  prodtest_run: "Prodtest run",
  fix_ci: "Fix CI",
  action: "Action",
}

function stepLabel(kind: string, actionLabel?: string): string {
  if (kind === "action" && actionLabel) return actionLabel
  return KIND_LABELS[kind] ?? kind
}

const HOOK_KINDS = new Set(["pre_execution", "post_execution"])

function maxAttemptCount(flow: FlowRow, idx: number): number {
  const list = flow.step_attempts?.[String(idx)]
  if (!list || list.length === 0) return 1
  return Math.max(...list.map((a) => a.attempt_number || 1), 1)
}
const COMPLETED_STATUSES = new Set(["ok", "done", "skipped"])

function deriveSteps(flow: FlowRow): StepItem[] {
  const effective = flow.effective_steps ?? []
  const rawResults = flow.step_results ?? []
  if (effective.length === 0 && rawResults.length === 0) {
    return [{
      label: `Step ${flow.current_step}`,
      status: flow.status === "done"
        ? "ok"
        : flow.status === "failed"
          ? "failed"
          : flow.status === "paused"
            ? "paused"
            : flow.status === "running"
              ? "running"
              : "pending",
    }]
  }
  if (effective.length === 0) {
    return rawResults.map((res, i) => {
      const kind = res.kind ?? `step-${i}`
      const label = stepLabel(kind)
      let status: StepStatus = "pending"
      if (res.status === "ok" || res.status === "done") status = "ok"
      else if (res.status === "failed") status = "failed"
      else if (res.status === "paused") status = "paused"
      else if (res.status === "skipped") status = "skipped"
      else if (res.status === "running") status = "running"
      const runId = flow.step_run_ids?.[String(i)] ?? res.run_id ?? undefined
      return { label, status, runId, attemptCount: maxAttemptCount(flow, i) }
    })
  }

  // Align completed step_results (ok/done/skipped) strictly to steps before
  // current_step and derive current_step from flow.status so retried steps
  // with stale failed/paused entries never shift or duplicate steps (#328).
  const stepResults = rawResults.filter((r) => !HOOK_KINDS.has(r.kind))
  const hasTrailingRollbackAfterFail =
    flow.status === "failed"
    && stepResults.length >= 2
    && stepResults[stepResults.length - 1]?.kind === "rollback"
    && stepResults[stepResults.length - 2]?.status === "failed"
  if (hasTrailingRollbackAfterFail) {
    const lastRes = stepResults[stepResults.length - 1]
    const priorResults = stepResults.slice(0, -1)
    const priorCompleted = priorResults.filter((r) => COMPLETED_STATUSES.has(r.status))
    const lastFailed = [...priorResults].reverse().find((r) => r.status === "failed")
    const rbIdx = effective.length - 1
    const failedIdx = Math.max(0, Math.min(flow.current_step - 1, rbIdx - 1))
    return effective.map((eff, i) => {
      const kind = eff?.kind ?? `step-${i}`
      const label = stepLabel(kind, eff?.action_label)
      let status: StepStatus = "pending"
      let fallbackRunId: string | undefined
      if (i === rbIdx) {
        if (lastRes?.status === "ok" || lastRes?.status === "done") status = "ok"
        else if (lastRes?.status === "failed") status = "failed"
        else if (lastRes?.status === "skipped") status = "skipped"
        else if (lastRes?.status === "paused") status = "paused"
        else if (lastRes?.status === "running") status = "running"
        fallbackRunId = lastRes?.run_id ?? undefined
      } else if (i === failedIdx) {
        status = "failed"
        fallbackRunId = lastFailed?.run_id ?? undefined
      } else if (i < failedIdx) {
        const res = priorCompleted[i]
        status = res?.status === "skipped" ? "skipped" : "ok"
        fallbackRunId = res?.run_id ?? undefined
      }
      const runId = flow.step_run_ids?.[String(i)] ?? fallbackRunId
      return { label, status, runId, attemptCount: maxAttemptCount(flow, i) }
    })
  }
  const completedResults = stepResults.filter((r) => COMPLETED_STATUSES.has(r.status))
  const curStep = Math.max(0, flow.current_step)

  const items: StepItem[] = []
  for (let i = 0; i < effective.length; i++) {
    const eff = effective[i]
    const kind = eff?.kind ?? `step-${i}`
    const label = stepLabel(kind, eff?.action_label)
    let status: StepStatus = "pending"
    let fallbackRunId: string | undefined

    if (i < curStep) {
      const res = completedResults[i]
      status = res?.status === "skipped" ? "skipped" : "ok"
      fallbackRunId = res?.run_id ?? undefined
    } else if (i === curStep) {
      if (flow.status === "running") {
        status = "running"
      } else if (flow.status === "paused") {
        status = "paused"
        const lastPaused = [...stepResults].reverse().find((r) => r.status === "paused" && r.kind === kind)
        fallbackRunId = lastPaused?.run_id ?? undefined
      } else if (flow.status === "failed") {
        status = "failed"
        const lastFailed = [...stepResults].reverse().find((r) => r.status === "failed" && r.kind === kind)
        fallbackRunId = lastFailed?.run_id ?? undefined
      } else if (flow.status === "done") {
        const res = completedResults[i]
        status = res?.status === "skipped" ? "skipped" : "ok"
        fallbackRunId = res?.run_id ?? undefined
      }
    }

    const runId = flow.step_run_ids?.[String(i)] ?? fallbackRunId
    items.push({ label, status, runId, attemptCount: maxAttemptCount(flow, i) })
  }
  return items
}

function statusGlyph(status: StepStatus): { char: string; cls: string; sr: string } {
  switch (status) {
    case "ok":
      return { char: "✓", cls: "text-emerald-600 dark:text-emerald-400", sr: "completed" }
    case "running":
      return { char: "●", cls: "text-primary motion-safe:animate-pulse", sr: "running" }
    case "paused":
      return { char: "●", cls: "text-amber-600 dark:text-amber-400", sr: "paused" }
    case "failed":
      return { char: "✗", cls: "text-destructive", sr: "failed" }
    case "skipped":
      return { char: "–", cls: "text-muted-foreground", sr: "skipped" }
    default:
      return { char: "○", cls: "text-muted-foreground", sr: "pending" }
  }
}

export function FlowStepper({
  flow,
  compact = false,
  onResume,
  onMarkStepDone,
  onOpenTerminal,
  activePtyId,
  resuming = false,
  className,
}: FlowStepperProps) {
  const inRouter = useInRouterContext()
  const steps = deriveSteps(flow)
  const isPaused = flow.status === "paused"
  const hasActiveStepRun = Object.values(flow.step_attempts ?? {}).some((list) =>
    list.some((a) => a.state === "running"),
  )
  const actionDisabled = resuming || Boolean(activePtyId) || hasActiveStepRun

  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-1.5",
        compact ? "text-xs" : "text-[13px]",
        className,
      )}
      aria-label={`Flow ${flow.template_label} progress`}
    >
      <ol className="flex flex-wrap items-center gap-1">
        {steps.map((step, idx) => {
          const g = statusGlyph(step.status)
          const stepContent = (
            <>
              <span>{step.label}</span>
              {(step.attemptCount ?? 1) > 1 ? (
                <span
                  className="rounded bg-muted px-1 text-[10px] font-medium text-muted-foreground"
                  title={`${step.attemptCount} attempts`}
                >
                  ×{step.attemptCount}
                </span>
              ) : null}
              <span aria-hidden className={g.cls}>
                {g.char}
              </span>
            </>
          )
          return (
            <Fragment key={`${step.label}-${idx}`}>
              <li
                className={cn(
                  "inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono",
                  step.status === "running" && "bg-primary/10 font-medium text-foreground",
                  step.status === "paused" && "bg-amber-500/15 font-medium text-amber-800 dark:text-amber-300",
                  step.status === "failed" && "bg-destructive/10 text-destructive",
                  step.status === "ok" && "text-foreground",
                  (step.status === "pending" || step.status === "skipped") && "text-muted-foreground",
                )}
              >
                <span>
                  {step.runId ? (
                    inRouter ? (
                      <Link
                        to={`/runs/${encodeURIComponent(step.runId)}`}
                        onClick={(e) => e.stopPropagation()}
                        className="inline-flex items-center gap-1 underline-offset-2 hover:underline"
                        title={`View run ${step.runId}`}
                      >
                        {stepContent}
                      </Link>
                    ) : (
                      <a
                        href={`/runs/${encodeURIComponent(step.runId)}`}
                        onClick={(e) => e.stopPropagation()}
                        className="inline-flex items-center gap-1 underline-offset-2 hover:underline"
                        title={`View run ${step.runId}`}
                      >
                        {stepContent}
                      </a>
                    )
                  ) : (
                    <span className="inline-flex items-center gap-1">
                      {stepContent}
                    </span>
                  )}
                </span>
                <span className="sr-only">({g.sr})</span>
              </li>
              {idx < steps.length - 1 ? (
                <li aria-hidden className="text-muted-foreground/60 select-none">
                  →
                </li>
              ) : null}
            </Fragment>
          )
        })}
      </ol>
      {activePtyId && onOpenTerminal && !compact ? (
        <Button
          size="sm"
          variant="outline"
          className="ml-1 h-6 px-2 text-xs"
          onClick={(e) => {
            e.stopPropagation()
            onOpenTerminal(activePtyId)
          }}
        >
          Open terminal
        </Button>
      ) : null}
      {isPaused && !compact && onResume ? (
        <span className="ml-1 inline-flex items-center gap-1">
          <Button
            size="sm"
            variant="secondary"
            className="h-6 px-2 text-xs"
            disabled={actionDisabled}
            onClick={(e) => {
              e.stopPropagation()
              onResume(flow)
            }}
          >
            {resuming ? "Resuming…" : "Resume"}
          </Button>
          {onMarkStepDone ? (
            <Button
              size="sm"
              variant="outline"
              className="h-6 px-2 text-xs"
              disabled={actionDisabled}
              onClick={(e) => {
                e.stopPropagation()
                onMarkStepDone(flow)
              }}
            >
              Mark done
            </Button>
          ) : flow.current_step + 1 < steps.length ? (
            <Button
              size="sm"
              variant="outline"
              className="h-6 px-2 text-xs"
              disabled={actionDisabled}
              onClick={(e) => {
                e.stopPropagation()
                onResume(flow, flow.current_step + 1)
              }}
            >
              From step {flow.current_step + 1}
            </Button>
          ) : null}
        </span>
      ) : null}
      {flow.status === "failed" && !compact && onResume && flow.current_step + 1 < steps.length ? (
        <span className="ml-1 inline-flex items-center gap-1">
          <Button
            size="sm"
            variant="outline"
            className="h-6 px-2 text-xs"
            disabled={actionDisabled}
            title={`Skip ${steps[flow.current_step]?.label ?? `step ${flow.current_step}`} & resume from ${steps[flow.current_step + 1]?.label ?? `step ${flow.current_step + 1}`}`}
            onClick={(e) => {
              e.stopPropagation()
              onResume(flow, flow.current_step + 1)
            }}
          >
            Skip step
          </Button>
        </span>
      ) : null}
    </div>
  )
}
