import { useState } from "react"
import { Link } from "react-router-dom"
import { FlowStepper } from "@/components/FlowStepper"
import { OrchestratorLinkButton } from "@/components/OrchestratorLinkButton"
import { StatusLabel } from "@/components/StatusGlyph"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Ban,
  ExternalLink,
  FolderOpen,
  RotateCcw,
  SquareTerminal,
} from "@/components/ui/icon"
import { Input } from "@/components/ui/input"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Tooltip } from "@/components/ui/tooltip"
import type { OrchestratorMetadata, PipelineItem, PipelineStatus } from "@/lib/api"
import { formatPipelineElapsed, pipelineStatusMeta } from "@/lib/pipelines"
import { cn } from "@/lib/utils"

const SKIPPABLE_ITEM_STATUSES = new Set(["pending", "failed", "paused"])
const BLOCKED_RETRY_PIPELINE_STATUSES = new Set(["running", "pausing", "done", "waiting_approval"])
const RETRYABLE_ITEM_STATUSES = new Set(["failed", "paused"])
const ORCHESTRATOR_ITEM_STATUSES = new Set(["failed", "stopped", "cancelled"])

export interface PipelineItemRowProps {
  item: PipelineItem
  pipelineId?: string
  pipelineStatus: PipelineStatus
  pipelineOrchestratorUri?: string
  pipelineOrchestrator?: OrchestratorMetadata | null
  upstreamIds: string[]
  onRetry: (item: PipelineItem) => void
  onSkip: (item: PipelineItem, reason: string) => Promise<boolean>
  onTriggerAutoFix?: (bugId: string) => void
  autoFixingBugId?: string | null
  skipping?: boolean
  highlighted?: boolean
  nowMs?: number
}

const AUTO_FIX_BLOCKED_STATUSES = new Set([
  "blocked_recursion",
  "skipped_not_allowed",
  "skipped_duplicate",
])

export function PipelineItemRow({
  item,
  pipelineId,
  pipelineStatus,
  pipelineOrchestratorUri,
  pipelineOrchestrator,
  upstreamIds,
  onRetry,
  onSkip,
  onTriggerAutoFix,
  autoFixingBugId = null,
  skipping = false,
  highlighted = false,
  nowMs,
}: PipelineItemRowProps) {
  const [skipOpen, setSkipOpen] = useState(false)
  const [skipReason, setSkipReason] = useState("")

  const meta = pipelineStatusMeta(item.status)
  const canSkip = SKIPPABLE_ITEM_STATUSES.has(item.status)
  const canRetry =
    !BLOCKED_RETRY_PIPELINE_STATUSES.has(pipelineStatus) &&
    RETRYABLE_ITEM_STATUSES.has(item.status)

  const outWorktree =
    (typeof item.outputs?.worktree_ref === "string" && item.outputs.worktree_ref) ||
    (item.flow?.worktree_ref ?? item.canonical_target ?? "")
  const outPrUrl =
    typeof item.outputs?.pr_url === "string" && /^https?:\/\//i.test(item.outputs.pr_url)
      ? item.outputs.pr_url
      : ""
  const runId = item.run_id ?? item.run?.id ?? null
  const specLabel =
    item.kind === "flow"
      ? typeof item.spec?.template === "string" && item.spec.template
        ? item.spec.template
        : "inline flow"
      : typeof item.spec?.action === "string" && item.spec.action
        ? item.spec.action
        : "action"
  const elapsed = formatPipelineElapsed(item.started_at, item.finished_at, nowMs)

  const handleConfirmSkip = async () => {
    const ok = await onSkip(item, skipReason.trim())
    if (ok) {
      setSkipReason("")
      setSkipOpen(false)
    }
  }

  return (
    <div
      id={`pipeline-item-${item.item_id}`}
      className={cn(
        "space-y-2 px-3 py-2.5 text-sm transition-colors",
        highlighted && "bg-primary/5 ring-1 ring-inset ring-primary/30",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <div className="w-24 shrink-0">
            <StatusLabel tone={meta.tone}>{meta.label}</StatusLabel>
          </div>
          <span className="font-mono text-xs font-medium text-foreground">
            {item.item_id}
          </span>
          <Badge variant="outline" className="text-[11px] font-normal">
            {item.kind}: {specLabel}
          </Badge>
          <Tooltip label={item.ref}>
            <span className="truncate text-xs text-muted-foreground">
              {item.ref}
            </span>
          </Tooltip>
          {item.repo_key ? (
            <Badge variant="secondary" className="text-[11px] font-normal">
              {item.repo_key}
            </Badge>
          ) : null}
          {item.attempt_number > 1 ? (
            <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
              attempt {item.attempt_number}
            </span>
          ) : null}
          {elapsed !== "—" ? (
            <span className="text-xs tabular-nums text-muted-foreground">{elapsed}</span>
          ) : null}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {outWorktree ? (
            <Tooltip label="Open worktree workspace">
              <Button asChild size="icon-sm" variant="quiet" aria-label={`Workspace for ${item.item_id}`}>
                <Link to={`/worktrees/${encodeURIComponent(outWorktree)}`}>
                  <FolderOpen className="size-3.5" />
                </Link>
              </Button>
            </Tooltip>
          ) : null}

          {outPrUrl ? (
            <Tooltip label="Open PR/MR">
              <Button asChild size="icon-sm" variant="quiet" aria-label={`Open PR for ${item.item_id}`}>
                <a href={outPrUrl} target="_blank" rel="noreferrer">
                  <ExternalLink className="size-3.5" />
                </a>
              </Button>
            </Tooltip>
          ) : null}

          {runId !== null ? (
            <Tooltip label="Open run transcript">
              <Button asChild size="icon-sm" variant="quiet" aria-label={`Open run for ${item.item_id}`}>
                <Link to={`/runs/db-${runId}`}>
                  <SquareTerminal className="size-3.5" />
                </Link>
              </Button>
            </Tooltip>
          ) : null}

          {ORCHESTRATOR_ITEM_STATUSES.has(item.status) ? (
            <OrchestratorLinkButton
              size="xs"
              uri={pipelineOrchestratorUri}
              orchestrator={pipelineOrchestrator}
              ownerType={
                item.flow_id != null
                  ? "flow"
                  : runId !== null
                    ? "run"
                    : pipelineId
                      ? "pipeline"
                      : undefined
              }
              ownerId={
                item.flow_id ?? (runId !== null ? `db-${runId}` : (pipelineId ?? null))
              }
              status={item.status}
              flowId={item.flow_id ?? undefined}
              worktreeRef={outWorktree || undefined}
            />
          ) : null}

          {canRetry ? (
            <Button
              size="xs"
              variant="outline"
              onClick={() => onRetry(item)}
            >
              <RotateCcw className="size-3" />
              Retry
            </Button>
          ) : null}

          {canSkip ? (
            <Popover open={skipOpen} onOpenChange={setSkipOpen}>
              <PopoverTrigger asChild>
                <Button size="xs" variant="quiet" disabled={skipping}>
                  <Ban className="size-3" />
                  Skip
                </Button>
              </PopoverTrigger>
              <PopoverContent className="w-72 space-y-2.5 p-3" align="end">
                <p className="text-xs font-medium text-foreground">
                  Skip item {item.item_id}
                </p>
                <Input
                  value={skipReason}
                  onChange={(e) => setSkipReason(e.target.value)}
                  placeholder="Optional reason…"
                  className="h-8 text-xs"
                />
                <div className="flex justify-end gap-1.5">
                  <Button size="xs" variant="quiet" onClick={() => setSkipOpen(false)}>
                    Cancel
                  </Button>
                  <Button
                    size="xs"
                    disabled={skipping}
                    onClick={() => void handleConfirmSkip()}
                  >
                    Confirm skip
                  </Button>
                </div>
              </PopoverContent>
            </Popover>
          ) : null}
        </div>
      </div>

      {upstreamIds.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5 pl-0 sm:pl-26">
          {upstreamIds.map((dep) => (
            <span
              key={dep}
              className="rounded border border-border/70 bg-muted/40 px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground"
            >
              ← {dep}
            </span>
          ))}
        </div>
      ) : null}

      {item.flow ? (
        <div className="pl-0 sm:pl-26">
          <FlowStepper flow={item.flow} compact />
        </div>
      ) : null}

      {item.error ? (
        <p className="pl-0 text-xs text-destructive sm:pl-26">{item.error}</p>
      ) : null}

      {item.skip_reason ? (
        <p className="pl-0 text-xs text-muted-foreground sm:pl-26">
          Skipped: {item.skip_reason}
        </p>
      ) : null}

      {item.tool_bugs && item.tool_bugs.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5 pl-0 sm:pl-26">
          {item.tool_bugs.map((bug) => {
            const shortRef = bug.issue_ref.startsWith("github:")
              ? bug.issue_ref.slice("github:".length)
              : bug.issue_ref || `${bug.tool_name} (${bug.status})`
            const canAutoFix =
              !bug.auto_fix_flow_id &&
              !AUTO_FIX_BLOCKED_STATUSES.has(bug.auto_fix_status) &&
              (bug.status === "filed" || bug.status === "commented") &&
              Boolean(onTriggerAutoFix)
            return (
              <div
                key={bug.id}
                className="inline-flex items-center gap-1.5 rounded border border-border/70 bg-muted/40 px-2 py-0.5 text-[11px]"
              >
                {bug.issue_url ? (
                  <a
                    href={bug.issue_url}
                    target="_blank"
                    rel="noreferrer"
                    className="font-mono text-foreground hover:underline"
                  >
                    {shortRef}
                  </a>
                ) : (
                  <span className="font-mono text-muted-foreground">{shortRef}</span>
                )}
                <Badge variant="outline" className="text-[10px] font-normal">
                  {bug.status}
                </Badge>
                {bug.auto_fix_flow_id ? (
                  <Link
                    to={`/runs?tab=flows&flow=${bug.auto_fix_flow_id}`}
                    className="text-primary hover:underline"
                  >
                    auto-fix #{bug.auto_fix_flow_id}
                  </Link>
                ) : canAutoFix ? (
                  <Button
                    size="xs"
                    variant="quiet"
                    disabled={autoFixingBugId === bug.id}
                    onClick={() => onTriggerAutoFix?.(bug.id)}
                  >
                    Auto-fix
                  </Button>
                ) : bug.auto_fix_status ? (
                  <span className="text-muted-foreground">{bug.auto_fix_status}</span>
                ) : null}
              </div>
            )
          })}
        </div>
      ) : null}
    </div>
  )
}
