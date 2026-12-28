import { useMemo, useState } from "react"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import {
  Check,
  DangerCircle,
  Database,
  Info,
  Lamp,
  Sparkles,
  Spinner,
  Wrench,
} from "@mynaui/icons-react"
import { Badge } from "@/components/ui/badge"
import { Pressable } from "@/components/ui/pressable"
import { SpawnedWorkersCard } from "@/components/SpawnedWorkersCard"
import {
  formatFeedDuration,
  parseActionFeed,
  runningHeaderLabel,
  type ActionEvent,
  type ActionEventType,
} from "@/lib/actionStream"
import type { RunLine, SpawnedRunSummary } from "@/lib/api"

export interface ActionFeedRunMeta {
  created?: number
  finished?: number | null
  duration_ms?: number | null
  state?: string | null
}

const ROLLING_WINDOW_SIZE = 4

function ActionTypeIcon({ type }: { type: ActionEventType }) {
  switch (type) {
    case "thinking":
      return <Lamp className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
    case "tool_call":
      return <Wrench className="size-3.5 shrink-0 text-sky-600 dark:text-sky-400" aria-hidden />
    case "skill":
      return <Sparkles className="size-3.5 shrink-0 text-violet-600 dark:text-violet-400" aria-hidden />
    case "memory":
      return <Database className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden />
    default:
      return <Info className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
  }
}

function ActionStatusGlyph({ status }: { status: ActionEvent["status"] }) {
  if (status === "running") {
    return (
      <Spinner
        className="size-3 shrink-0 animate-spin text-sky-600 dark:text-sky-400"
        aria-label="running"
      />
    )
  }
  if (status === "error") {
    return (
      <DangerCircle
        className="size-3.5 shrink-0 text-destructive"
        aria-label="error"
      />
    )
  }
  return (
    <Check
      className="size-3 shrink-0 text-emerald-600/80 dark:text-emerald-400/80"
      aria-label="done"
    />
  )
}

function ActionItemBlock({ action }: { action: ActionEvent }) {
  const hasDetail = action.detail.trim().length > 0
  return (
    <details
      data-testid="action-item"
      data-action-type={action.type}
      data-action-status={action.status}
      className="group rounded-md border border-border/70 bg-background/70 px-2.5 py-1.5 text-xs transition-colors hover:border-border dark:border-white/10 dark:bg-white/[0.02]"
    >
      <summary className="flex cursor-pointer list-none select-none items-center gap-2 [&::-webkit-details-marker]:hidden">
        <ActionTypeIcon type={action.type} />
        <span className="truncate font-medium text-foreground">
          {action.title}
        </span>
        {action.subtitle && action.subtitle !== action.title ? (
          <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted-foreground">
            {action.subtitle}
          </span>
        ) : (
          <span className="flex-1" />
        )}
        {action.status === "error" ? (
          <Badge variant="destructive" className="px-1.5 py-0 text-[10px]">
            failed
          </Badge>
        ) : null}
        <ActionStatusGlyph status={action.status} />
      </summary>
      {hasDetail ? (
        <div className="mt-2 border-t border-border/60 pt-2 dark:border-white/10">
          {action.type === "thinking" ? (
            <div className="max-h-64 overflow-auto whitespace-pre-wrap break-words text-xs italic leading-relaxed text-muted-foreground">
              {action.detail}
            </div>
          ) : (
            <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded bg-muted/70 p-2 font-mono text-[11px] leading-relaxed text-foreground/90 dark:bg-black/30 dark:text-white/80">
              {action.detail}
            </pre>
          )}
        </div>
      ) : (
        <div className="mt-1.5 border-t border-border/60 pt-1.5 text-[11px] text-muted-foreground dark:border-white/10">
          No additional details.
        </div>
      )}
    </details>
  )
}

function computeDurationLabel(
  runMeta: ActionFeedRunMeta | undefined,
  firstTsMs: number | null,
  lastTsMs: number | null,
): string {
  if (typeof runMeta?.duration_ms === "number" && runMeta.duration_ms >= 0) {
    return formatFeedDuration(runMeta.duration_ms / 1000)
  }
  if (
    typeof runMeta?.created === "number" &&
    typeof runMeta?.finished === "number" &&
    runMeta.finished >= runMeta.created
  ) {
    return formatFeedDuration(runMeta.finished - runMeta.created)
  }
  if (firstTsMs !== null && lastTsMs !== null && lastTsMs >= firstTsMs) {
    return formatFeedDuration((lastTsMs - firstTsMs) / 1000)
  }
  return ""
}

/**
 * Minimalistic Gemini-Web-style collapsible Action Feed (issue #415).
 *
 * - While running: animated status header + rolling window of the latest 4 actions.
 * - When finished: auto-collapsed to a compact 1-line summary header with action count,
 *   duration, and any failed tool-call badge.
 * - Clicking the header toggles the full chronological list; each action lives in its
 *   own expandable HTML `<details>` block.
 * - Renders the final assistant response cleanly below the feed.
 */
export function ActionStreamFeed({
  lines,
  isRunning,
  runMeta,
  spawnedRuns,
  fallbackResponse,
}: {
  lines: RunLine[]
  isRunning: boolean
  runMeta?: ActionFeedRunMeta
  spawnedRuns?: SpawnedRunSummary[]
  fallbackResponse?: string
}) {
  const feed = useMemo(() => parseActionFeed(lines), [lines])
  // null = automatic mode (rolling 4 while running, collapsed when finished)
  const [userExpanded, setUserExpanded] = useState<boolean | null>(null)

  const showAll = userExpanded === true
  const isCollapsed = !isRunning && !showAll
  const visibleActions = useMemo(() => {
    if (showAll) return feed.actions
    if (isRunning) return feed.actions.slice(-ROLLING_WINDOW_SIZE)
    return []
  }, [feed.actions, isRunning, showAll])

  const hiddenEarlierCount =
    isRunning && !showAll
      ? Math.max(0, feed.actions.length - ROLLING_WINDOW_SIZE)
      : 0

  const durationLabel = useMemo(
    () => computeDurationLabel(runMeta, feed.firstTsMs, feed.lastTsMs),
    [runMeta, feed.firstTsMs, feed.lastTsMs],
  )

  const countLabel = `${feed.actions.length} ${feed.actions.length === 1 ? "action" : "actions"}`
  const summaryParts = [countLabel, durationLabel].filter(Boolean).join(" · ")
  const statusHeader = runningHeaderLabel(feed)
  const responseText = (feed.finalResponse || (fallbackResponse ?? "")).trim()

  const handleToggleHeader = () => {
    setUserExpanded((prev) => {
      if (prev === true) return false
      return true
    })
  }

  return (
    <div className="space-y-3" data-testid="action-stream-feed">
      {spawnedRuns && spawnedRuns.length > 0 ? (
        <SpawnedWorkersCard workers={spawnedRuns} />
      ) : null}

      <div className="rounded-lg border border-border bg-card/60 dark:border-white/10">
        <Pressable
          data-testid="action-feed-header"
          aria-expanded={!isCollapsed}
          onClick={handleToggleHeader}
          className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs transition-colors hover:bg-muted/40"
        >
          <div className="flex min-w-0 items-center gap-2">
            {isRunning ? (
              <>
                <span
                  className="inline-block size-2 shrink-0 animate-pulse rounded-full bg-sky-500"
                  aria-hidden
                />
                <span className="truncate font-medium text-foreground">
                  {statusHeader}
                </span>
                {feed.actions.length > 0 ? (
                  <span className="shrink-0 text-muted-foreground">
                    · {countLabel}
                  </span>
                ) : null}
              </>
            ) : (
              <span className="truncate font-medium text-foreground/90">
                {showAll ? "▾" : "▸"} {summaryParts || "0 actions"}
              </span>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {feed.failedCount > 0 ? (
              <Badge
                variant="destructive"
                data-testid="action-feed-failed-badge"
                className="px-1.5 py-0 text-[10px]"
              >
                {feed.failedCount} failed
              </Badge>
            ) : null}
            {isRunning && feed.actions.length > ROLLING_WINDOW_SIZE ? (
              <span className="text-[11px] text-muted-foreground">
                {showAll ? "Show latest 4" : `Show all (${feed.actions.length})`}
              </span>
            ) : null}
          </div>
        </Pressable>

        {visibleActions.length > 0 ? (
          <div
            data-testid="action-feed-list"
            className="space-y-1.5 border-t border-border/70 px-3 py-2.5 dark:border-white/10"
          >
            {hiddenEarlierCount > 0 ? (
              <div
                data-testid="action-feed-hidden-count"
                className="text-[11px] text-muted-foreground"
              >
                +{hiddenEarlierCount} earlier{" "}
                {hiddenEarlierCount === 1 ? "action" : "actions"} hidden
              </div>
            ) : null}
            {visibleActions.map((action) => (
              <ActionItemBlock key={action.id} action={action} />
            ))}
          </div>
        ) : null}
      </div>

      {responseText ? (
        <div
          data-testid="action-feed-response"
          className="rounded-lg border border-border bg-card px-4 py-3 text-sm leading-relaxed text-foreground dark:border-white/10"
        >
          <div className="max-w-none break-words font-sans [&_a]:text-sky-700 [&_a]:underline dark:[&_a]:text-sky-300 [&_code]:rounded [&_code]:bg-muted [&_code]:px-1 [&_code]:font-mono [&_code]:text-[12.5px] dark:[&_code]:bg-black/30 [&_h1]:text-base [&_h1]:font-semibold [&_h2]:text-sm [&_h2]:font-semibold [&_h3]:text-sm [&_h3]:font-semibold [&_li]:ml-4 [&_li]:list-disc [&_p]:my-1.5 [&_pre]:overflow-x-auto [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-2.5 dark:[&_pre]:bg-black/30 [&_strong]:font-semibold">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {responseText}
            </ReactMarkdown>
          </div>
        </div>
      ) : null}
    </div>
  )
}
