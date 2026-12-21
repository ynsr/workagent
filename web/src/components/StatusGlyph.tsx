import {
  Ban,
  Check,
  Circle,
  CircleAlert,
  CircleCheck,
  CircleHelp,
  GitMerge,
  GitPullRequest,
  LoaderCircle,
  X,
} from "@/components/ui/icon"
import type { ReactNode } from "react"
import type { WorktreeEntry } from "@/lib/api"

import { cn } from "@/lib/utils"

export type StatusTone =
  | "working"
  | "needs-you"
  | "in-review"
  | "ready"
  | "merged"
  | "failed"
  | "done"
  | "cancelled"
  | "unknown"
  | "idle"

const GLYPHS: Record<StatusTone, { icon: typeof Circle; className: string }> = {
  working: { icon: LoaderCircle, className: "text-status-working animate-spin motion-reduce:animate-none" },
  "needs-you": { icon: CircleAlert, className: "text-status-needs-you" },
  failed: { icon: X, className: "text-destructive" },
  "in-review": { icon: GitPullRequest, className: "text-status-in-review" },
  ready: { icon: CircleCheck, className: "text-status-ready" },
  merged: { icon: GitMerge, className: "text-status-merged opacity-70" },
  done: { icon: Check, className: "text-status-ready" },
  // Issue #283: distinct shape from "idle" so a cancelled run never reads as
  // "no status at all".
  cancelled: { icon: Ban, className: "text-muted-foreground" },
  unknown: { icon: CircleHelp, className: "text-muted-foreground" },
  idle: { icon: Circle, className: "text-muted-foreground" },
}

/** Map a worktree's derived delivery status to its fixed StatusGlyph tone. */
export function deliveryStatusTone(
  entry: Pick<WorktreeEntry, "kanban_column" | "attention_reason" | "pr_detail" | "display_status">,
): StatusTone {
  const col = entry.kanban_column
  if (col === "needs_you") {
    const reason = entry.attention_reason
    if (reason === "run_failed" || reason === "ci_failed" || reason === "prodtest_failed") {
      return "failed"
    }
    return "needs-you"
  }
  if (col === "working") return "working"
  if (col === "ready_to_merge") {
    return entry.pr_detail?.state === "merged" ? "merged" : "ready"
  }
  if (col === "in_review") {
    if (entry.display_status === "Run state unknown") return "unknown"
    if (entry.pr_detail?.state === "open") return "in-review"
    return "idle"
  }
  return entry.display_status?.toLowerCase().includes("unknown") ? "unknown" : "idle"
}

/** One glyph in a fixed 14px slot; the shape differs per tone so color is never the only signal. */
export function StatusGlyph({ tone, className }: { tone: StatusTone; className?: string }) {
  const { icon: Icon, className: tint } = GLYPHS[tone]
  return <Icon aria-hidden className={cn("size-3.5 shrink-0", tint, className)} />
}

/** Glyph + plain sentence-case label. No border, no fill; color lives on the glyph only. */
export function StatusLabel({
  tone,
  children,
  title,
  className,
}: {
  tone: StatusTone
  children: ReactNode
  title?: string
  className?: string
}) {
  return (
    <span title={title} className={cn("inline-flex items-center gap-1.5 whitespace-nowrap text-xs text-muted-foreground", className)}>
      <StatusGlyph tone={tone} />
      <span>{children}</span>
    </span>
  )
}
