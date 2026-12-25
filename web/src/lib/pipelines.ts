import type { StatusTone } from "@/components/StatusGlyph"

export const PIPELINE_ACTIVE_STATUSES = new Set([
  "pending",
  "running",
  "pausing",
  "paused",
  "waiting_approval",
])

export const PIPELINE_TERMINAL_STATUSES = new Set([
  "done",
  "failed",
  "cancelled",
])

export function isPipelineActive(status: string | null | undefined): boolean {
  return Boolean(status && PIPELINE_ACTIVE_STATUSES.has(status))
}

export function isPipelineTerminal(status: string | null | undefined): boolean {
  return Boolean(status && PIPELINE_TERMINAL_STATUSES.has(status))
}

export function pipelineStatusMeta(status: string | null | undefined): {
  tone: StatusTone
  label: string
} {
  switch (status) {
    case "pending":
      return { tone: "idle", label: "Pending" }
    case "running":
      return { tone: "working", label: "Running" }
    case "pausing":
      return { tone: "working", label: "Pausing" }
    case "paused":
      return { tone: "idle", label: "Paused" }
    case "waiting_approval":
      return { tone: "needs-you", label: "Waiting gate" }
    case "done":
      return { tone: "done", label: "Done" }
    case "failed":
      return { tone: "failed", label: "Failed" }
    case "skipped":
      return { tone: "cancelled", label: "Skipped" }
    case "cancelled":
      return { tone: "cancelled", label: "Cancelled" }
    default:
      return { tone: "unknown", label: status ?? "Unknown" }
  }
}

export function parseParentRunDbId(runId: string): number | null {
  const trimmed = runId.trim()
  const match = /^(?:db-)?(\d+)$/.exec(trimmed)
  if (!match) return null
  const n = Number(match[1])
  return Number.isSafeInteger(n) && n > 0 ? n : null
}

export function formatPipelineElapsed(
  startedAt: string | null | undefined,
  finishedAt: string | null | undefined,
  nowMs: number = Date.now(),
): string {
  if (!startedAt) return "—"
  const startMs = Date.parse(startedAt)
  if (Number.isNaN(startMs)) return "—"
  const endMs = finishedAt ? Date.parse(finishedAt) : nowMs
  if (Number.isNaN(endMs)) return "—"
  const totalSec = Math.max(0, Math.floor((endMs - startMs) / 1000))
  const hours = Math.floor(totalSec / 3600)
  const mins = Math.floor((totalSec % 3600) / 60)
  const secs = totalSec % 60
  if (hours > 0) return `${hours}h ${mins}m`
  if (mins > 0) return `${mins}m ${secs}s`
  return `${secs}s`
}
