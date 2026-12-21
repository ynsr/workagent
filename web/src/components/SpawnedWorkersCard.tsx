import { Fragment } from "react"
import { Link } from "react-router-dom"
import { Layers } from "@/components/ui/icon"
import { Badge } from "@/components/ui/badge"
import type { RunState, SpawnedRunSummary } from "@/lib/api"
import { shortId } from "@/lib/format"
import { cn } from "@/lib/utils"

export interface SpawnedWorkersCardProps {
  workers: SpawnedRunSummary[]
}

function harnessBadgeLabel(harness?: string): string {
  return (harness ?? "").trim().toUpperCase()
}

function workerStatusGlyph(state: RunState): { char: string; cls: string; sr: string } {
  switch (state) {
    case "succeeded":
      return { char: "✓", cls: "text-emerald-600 dark:text-emerald-400", sr: "succeeded" }
    case "running":
      return { char: "●", cls: "text-primary motion-safe:animate-pulse", sr: "running" }
    case "needs_input":
      return { char: "●", cls: "text-amber-600 dark:text-amber-400", sr: "needs input" }
    case "failed":
      return { char: "✗", cls: "text-destructive", sr: "failed" }
    case "unknown":
      return { char: "?", cls: "text-muted-foreground", sr: "unknown" }
    default:
      return { char: "–", cls: "text-muted-foreground", sr: state || "cancelled" }
  }
}

export function SpawnedWorkersCard({ workers }: SpawnedWorkersCardProps) {
  if (!workers || workers.length === 0) return null

  const runningCount = workers.filter((w) => w.state === "running").length
  const succeededCount = workers.filter((w) => w.state === "succeeded").length
  const failedCount = workers.filter((w) => w.state === "failed").length

  const isStepFlow = workers.some((w) => w.step_index != null)
  const distinctRefs = Array.from(new Set(workers.map((w) => w.worktree_ref).filter(Boolean))) as string[]
  const sharedRef = distinctRefs.length === 1 ? distinctRefs[0] : null

  return (
    <div
      className="rounded-md border border-border bg-muted/30 px-3 py-2 text-xs"
      data-testid="spawned-workers-card"
    >
      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 font-medium text-foreground">
          <Layers className="h-3.5 w-3.5 text-muted-foreground" />
          <span>
            {workers.length} {isStepFlow ? (workers.length === 1 ? "step" : "steps") : (workers.length === 1 ? "worker" : "workers")}
          </span>
          {sharedRef ? (
            <Link
              to={`/worktrees/${encodeURIComponent(sharedRef)}`}
              className="font-normal text-sky-700 underline-offset-2 hover:underline dark:text-sky-300"
            >
              Open workspace
            </Link>
          ) : null}
        </div>
        <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
          {runningCount > 0 ? <span>{runningCount} running</span> : null}
          {succeededCount > 0 ? <span>{succeededCount} done</span> : null}
          {failedCount > 0 ? <span className="text-rose-700 dark:text-rose-300">{failedCount} failed</span> : null}
        </div>
      </div>

      <ol className="flex flex-wrap items-center gap-1 text-[13px]">
        {workers.map((w, idx) => {
          const branchSlug = w.branch || w.worktree_ref || w.target || shortId(w.id)
          const stepTitle = w.label || w.command || shortId(w.id)
          const primaryText = isStepFlow || sharedRef ? stepTitle : branchSlug
          const harness = harnessBadgeLabel(w.harness_name)
          const g = workerStatusGlyph(w.state)
          const runHref = `/runs/${encodeURIComponent(w.id)}`
          return (
            <Fragment key={w.id}>
              <li
                data-testid={`spawned-worker-${w.id}`}
                className={cn(
                  "inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono",
                  w.state === "running" && "bg-primary/10 font-medium text-foreground",
                  w.state === "needs_input" && "bg-amber-500/15 font-medium text-amber-800 dark:text-amber-300",
                  w.state === "failed" && "bg-destructive/10 text-destructive",
                  w.state === "succeeded" && "text-foreground",
                  w.state === "cancelled" && "text-muted-foreground",
                  w.state === "unknown" && "text-muted-foreground",
                )}
              >
                <Link
                  to={runHref}
                  className="inline-flex items-center gap-1.5 underline-offset-2 hover:underline"
                  title={`${primaryText} (${w.state}) — view run ${w.id}`}
                >
                  <span>{primaryText}</span>
                  {harness ? (
                    <Badge variant="outline" className="h-4 px-1 font-mono text-[10px]">
                      {harness}
                    </Badge>
                  ) : null}
                  <span
                    aria-hidden
                    className={g.cls}
                    data-testid={w.state === "running" ? "worker-spinner" : undefined}
                  >
                    {g.char}
                  </span>
                </Link>
                <span className="sr-only">({g.sr})</span>
                {!sharedRef && w.worktree_ref ? (
                  <Link
                    to={`/worktrees/${encodeURIComponent(w.worktree_ref)}`}
                    className="ml-0.5 text-[11px] font-sans text-sky-700 underline-offset-2 hover:underline dark:text-sky-300"
                    title={`Open workspace ${branchSlug}`}
                  >
                    workspace
                  </Link>
                ) : null}
              </li>
              {idx < workers.length - 1 ? (
                <li aria-hidden className="text-muted-foreground/60 select-none">
                  →
                </li>
              ) : null}
            </Fragment>
          )
        })}
      </ol>
    </div>
  )
}
