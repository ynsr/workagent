import { useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import {
  AlertCircle,
  BanIcon,
  CheckCircle2,
  Clock,
  ExternalLink,
  MessageSquare,
  Play,
  Sparkles,
  Trash2,
  Wrench,
} from "@/components/ui/icon"
import { toast } from "sonner"
import { prUrl, type PrCheckRow, type PrReviewThreadRow, type WorktreeEntry, type WorktreeEventRow } from "@/lib/api"
import { isFailingCheck, resolveFixCiPrompt } from "@/lib/fixCiPrompt"
import { useCreateRun, useWorktreeTimeline } from "@/lib/queries"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { errorText } from "@/components/StatusFeedback"

function eventIcon(eventType: string) {
  switch (eventType) {
    case "ci_failed":
      return <AlertCircle className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />
    case "ci_passed":
      return <CheckCircle2 className="size-3.5 shrink-0 text-emerald-500" aria-hidden="true" />
    case "ci_running":
      return <Clock className="size-3.5 shrink-0 text-amber-500" aria-hidden="true" />
    case "ci_cancelled":
      return <BanIcon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
    case "review_comments_arrived":
      return <MessageSquare className="size-3.5 shrink-0 text-amber-500" aria-hidden="true" />
    case "review_comments_resolved":
      return <CheckCircle2 className="size-3.5 shrink-0 text-emerald-500" aria-hidden="true" />
    case "run_started":
    case "run_finished":
      return <Play className="size-3.5 shrink-0 text-sky-500" aria-hidden="true" />
    default:
      return <Sparkles className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
  }
}

function formatEventTime(iso: string): string {
  if (!iso) return ""
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
}

export interface WorktreeFeedbackTimelineProps {
  worktreeKey: string
  entry?: WorktreeEntry
  onFixCi?: (failingChecks: string[]) => void
  onFixComments?: () => void
  onCleanup?: () => void
}

const STATE_TRANSITION_EVENTS = new Set([
  "ci_passed",
  "ci_failed",
  "ci_running",
  "ci_cancelled",
  "review_comments_arrived",
  "review_comments_resolved",
])

/**
 * Collapse consecutive duplicate state-transition events (same event_type and
 * summary) so pre-existing redundant rows in worktree_events render cleanly.
 */
function dedupeConsecutiveEvents(events: WorktreeEventRow[]): WorktreeEventRow[] {
  const out: WorktreeEventRow[] = []
  for (const ev of events) {
    const prev = out[out.length - 1]
    if (
      prev &&
      STATE_TRANSITION_EVENTS.has(ev.event_type) &&
      prev.event_type === ev.event_type &&
      (prev.summary || prev.event_type) === (ev.summary || ev.event_type)
    ) {
      continue
    }
    out.push(ev)
  }
  return out
}

/**
 * Closed-loop feedback timeline for a single worktree:
 * - Failing normalized PR checks with inline "Fix CI" action
 * - Unresolved review threads with inline "Fix comments" action
 * - Ready-to-merge / merged banner with inline "Cleanup" action
 * - Chronological worktree_events ledger
 */
export function WorktreeFeedbackTimeline({
  worktreeKey,
  entry,
  onFixCi,
  onFixComments,
  onCleanup,
}: WorktreeFeedbackTimelineProps) {
  const qc = useQueryClient()
  const { data, isLoading, isError } = useWorktreeTimeline(worktreeKey)
  const createRun = useCreateRun()
  const [expandedLogId, setExpandedLogId] = useState<number | null>(null)
  const [isFetchingCiLogs, setIsFetchingCiLogs] = useState(false)
  const [cleanupConfirmOpen, setCleanupConfirmOpen] = useState(false)

  const checks: PrCheckRow[] = data?.checks ?? []
  const threads: PrReviewThreadRow[] = data?.threads ?? []
  const events: WorktreeEventRow[] = dedupeConsecutiveEvents(data?.events ?? [])

  const failingChecks = checks.filter(isFailingCheck)
  const unresolvedThreads = threads.filter((t) => !t.resolved)
  const prState = (entry?.pr_detail?.state ?? "").toLowerCase()
  const isMerged = prState === "merged"
  const isReadyToMerge = entry?.kanban_column === "ready_to_merge"

  const handleFixCi = async () => {
    const names = failingChecks.map((c) => c.name)
    if (onFixCi) {
      onFixCi(names)
      return
    }
    setIsFetchingCiLogs(true)
    let prompt: string
    try {
      prompt = await resolveFixCiPrompt(worktreeKey, checks, {
        fallbackCiUrl: entry?.ci_url,
        queryClient: qc,
      })
    } finally {
      setIsFetchingCiLogs(false)
    }
    createRun.mutate(
      { command: "adhoc", args: [worktreeKey, "--prompt", prompt], confirm: true },
      {
        onSuccess: () => toast.success("Started Fix CI run"),
        onError: (err) => toast.error(errorText(err)),
      },
    )
  }

  const handleFixComments = () => {
    if (onFixComments) {
      onFixComments()
      return
    }
    const target = entry ? prUrl(entry) || worktreeKey : worktreeKey
    createRun.mutate(
      { command: "review", args: [target, "--fix-comments"], confirm: true },
      {
        onSuccess: () => toast.success("Started Fix comments run"),
        onError: (err) => toast.error(errorText(err)),
      },
    )
  }

  const handleCleanup = () => {
    if (onCleanup) {
      onCleanup()
      return
    }
    setCleanupConfirmOpen(true)
  }

  const handleConfirmCleanup = () => {
    setCleanupConfirmOpen(false)
    createRun.mutate(
      { command: "cleanup", args: [worktreeKey], confirm: true },
      {
        onSuccess: () => toast.success(`Cleanup ${worktreeKey} started`),
        onError: (err) => toast.error(errorText(err)),
      },
    )
  }

  if (isLoading) {
    return (
      <div className="rounded-md border border-border/60 p-3 text-xs text-muted-foreground">
        Loading feedback timeline…
      </div>
    )
  }

  if (isError) {
    return (
      <div className="rounded-md border border-border/60 p-3 text-xs text-muted-foreground">
        Unable to load feedback timeline.
      </div>
    )
  }

  const hasContent =
    failingChecks.length > 0 ||
    unresolvedThreads.length > 0 ||
    events.length > 0 ||
    isReadyToMerge ||
    isMerged

  if (!hasContent) {
    return (
      <div className="rounded-md border border-border/60 p-3 text-xs text-muted-foreground">
        No CI checks, review threads, or timeline events recorded yet.
      </div>
    )
  }

  return (
    <section
      aria-label="Worktree feedback timeline"
      className="space-y-3 rounded-md border border-border/60 p-3"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-medium text-muted-foreground">
          Feedback timeline
        </h3>
        <div className="flex flex-wrap items-center gap-1.5">
          {failingChecks.length > 0 ? (
            <Button
              type="button"
              size="sm"
              variant="destructive"
              className="h-6 px-2 text-xs"
              disabled={createRun.isPending || isFetchingCiLogs}
              onClick={() => void handleFixCi()}
            >
              <Wrench className="mr-1 size-3" aria-hidden="true" />
              {isFetchingCiLogs ? "Fetching logs…" : "Fix CI"}
            </Button>
          ) : null}
          {unresolvedThreads.length > 0 ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-6 px-2 text-xs"
              disabled={createRun.isPending}
              onClick={handleFixComments}
            >
              <MessageSquare className="mr-1 size-3" aria-hidden="true" />
              Fix comments
            </Button>
          ) : null}
          {isMerged ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-6 px-2 text-xs"
              disabled={createRun.isPending}
              onClick={handleCleanup}
            >
              <Trash2 className="mr-1 size-3" aria-hidden="true" />
              Cleanup
            </Button>
          ) : null}
        </div>
      </div>

      {isReadyToMerge ? (
        <div className="flex items-center gap-2 rounded bg-emerald-500/10 px-2.5 py-1.5 text-xs text-emerald-700 dark:text-emerald-400">
          <CheckCircle2 className="size-3.5 shrink-0" aria-hidden="true" />
          <span>{entry?.display_status || "Ready to merge"}</span>
        </div>
      ) : null}

      {failingChecks.length > 0 ? (
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-destructive">
            Failing checks ({failingChecks.length})
          </div>
          <ul className="space-y-1">
            {failingChecks.map((chk) => (
              <li
                key={chk.id}
                className="rounded border border-destructive/30 bg-destructive/5 px-2 py-1.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-mono font-medium">{chk.name}</span>
                  <div className="flex items-center gap-1.5">
                    <Badge variant="destructive" className="h-4 px-1.5 text-[10px]">
                      {chk.conclusion || chk.status || "failed"}
                    </Badge>
                    {chk.url ? (
                      <a
                        href={chk.url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-muted-foreground hover:text-foreground"
                        title={`Open ${chk.name}`}
                      >
                        <ExternalLink className="size-3" aria-hidden="true" />
                      </a>
                    ) : null}
                    {chk.log_tail ? (
                      <Button variant="ghost"
                        type="button"
                        className="text-[11px] underline text-muted-foreground hover:text-foreground"
                        onClick={() =>
                          setExpandedLogId((cur) => (cur === chk.id ? null : chk.id))
                        }
                      >
                        {expandedLogId === chk.id ? "Hide log" : "Log"}
                      </Button>
                    ) : null}
                  </div>
                </div>
                {chk.log_tail && expandedLogId === chk.id ? (
                  <pre className="mt-1.5 max-h-32 overflow-auto rounded bg-muted p-1.5 font-mono text-[11px] whitespace-pre-wrap">
                    {chk.log_tail}
                  </pre>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {unresolvedThreads.length > 0 ? (
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-amber-600 dark:text-amber-400">
            Unresolved review threads ({unresolvedThreads.length})
          </div>
          <ul className="space-y-1">
            {unresolvedThreads.map((th) => (
              <li
                key={th.id}
                className="rounded border border-border/60 bg-muted/30 px-2 py-1.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">
                    {th.author || "reviewer"}
                    {th.file ? (
                      <span className="ml-1.5 font-mono text-[11px] text-muted-foreground">
                        {th.file}
                        {th.line != null ? `:${th.line}` : ""}
                      </span>
                    ) : null}
                  </span>
                  {th.is_bot ? (
                    <Badge variant="secondary" className="h-4 px-1.5 text-[10px]">
                      bot
                    </Badge>
                  ) : null}
                </div>
                {th.body ? (
                  <p className="mt-1 line-clamp-2 text-muted-foreground">{th.body}</p>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {events.length > 0 ? (
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-muted-foreground">History</div>
          <ol className="space-y-1">
            {events.map((ev) => (
              <li key={ev.id} className="flex items-start gap-2 text-xs">
                <span className="mt-0.5">{eventIcon(ev.event_type)}</span>
                <span className="min-w-0 flex-1">{ev.summary || ev.event_type}</span>
                <span className="shrink-0 font-mono text-[11px] text-muted-foreground">
                  {formatEventTime(ev.created_at)}
                </span>
              </li>
            ))}
          </ol>
        </div>
      ) : null}

      <AlertDialog open={cleanupConfirmOpen} onOpenChange={setCleanupConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <span aria-hidden className="inline-block h-2.5 w-2.5 rounded-full bg-destructive" />
              Cleanup {worktreeKey}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              Removes the local worktree directory for {worktreeKey}, deletes its local branch, and closes the linked tracker issue.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel autoFocus>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleConfirmCleanup}
              className="bg-destructive text-white hover:bg-destructive/90"
            >
              Cleanup
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  )
}
