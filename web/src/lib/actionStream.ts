import type { RunLine } from "@/lib/api"

export type ActionEventType =
  | "thinking"
  | "tool_call"
  | "skill"
  | "memory"
  | "response"
  | "status"

export type ActionEventStatus = "running" | "done" | "error"

export interface ActionEvent {
  id: string
  type: ActionEventType
  title: string
  subtitle: string
  status: ActionEventStatus
  detail: string
  ts: string
  seq: number
}

export interface ParsedActionFeed {
  /** Chronological deduplicated action items (excluding final response text blocks). */
  actions: ActionEvent[]
  /** Latest non-empty assistant response text from a `response` action event. */
  finalResponse: string
  /** Number of actions whose final status is `error`. */
  failedCount: number
  /** Most recent action currently in `running` status (including response generation). */
  latestRunning: ActionEvent | null
  /** Earliest parsed action timestamp in milliseconds, if available. */
  firstTsMs: number | null
  /** Latest parsed action timestamp in milliseconds, if available. */
  lastTsMs: number | null
}

const VALID_TYPES = new Set<string>([
  "thinking",
  "tool_call",
  "skill",
  "memory",
  "response",
  "status",
])

const VALID_STATUSES = new Set<string>(["running", "done", "error"])

export function hasActionEvents(lines: RunLine[]): boolean {
  return lines.some((ln) => ln.kind === "action")
}

function parseIsoMs(ts: string): number | null {
  if (!ts) return null
  const ms = Date.parse(ts)
  return Number.isFinite(ms) ? ms : null
}

export function parseActionLine(line: RunLine): ActionEvent | null {
  if (line.kind !== "action") return null
  const raw = line.text.trim()
  if (!raw) return null
  try {
    const obj = JSON.parse(raw) as Record<string, unknown>
    if (!obj || typeof obj !== "object") return null
    const rawType = typeof obj.type === "string" ? obj.type.trim().toLowerCase() : "status"
    const type = (VALID_TYPES.has(rawType) ? rawType : "status") as ActionEventType
    const rawStatus = typeof obj.status === "string" ? obj.status.trim().toLowerCase() : "done"
    const status = (VALID_STATUSES.has(rawStatus) ? rawStatus : "done") as ActionEventStatus
    const id =
      typeof obj.id === "string" && obj.id.trim()
        ? obj.id.trim()
        : `action-${line.seq}`
    const title = typeof obj.title === "string" ? obj.title : ""
    const subtitle = typeof obj.subtitle === "string" ? obj.subtitle : ""
    const detail = typeof obj.detail === "string" ? obj.detail : ""
    const ts = typeof obj.ts === "string" ? obj.ts : ""
    if (!title && !detail) return null
    return { id, type, title: title || type, subtitle, status, detail, ts, seq: line.seq }
  } catch {
    return null
  }
}

export function parseActionFeed(lines: RunLine[]): ParsedActionFeed {
  const byId = new Map<string, ActionEvent>()
  const order: string[] = []
  let finalResponse = ""
  let latestRunningResponse: ActionEvent | null = null
  let firstTsMs: number | null = null
  let lastTsMs: number | null = null

  for (const line of lines) {
    const ev = parseActionLine(line)
    if (!ev) continue
    const ms = parseIsoMs(ev.ts)
    if (ms !== null) {
      if (firstTsMs === null || ms < firstTsMs) firstTsMs = ms
      if (lastTsMs === null || ms > lastTsMs) lastTsMs = ms
    }
    if (ev.type === "response") {
      if (ev.detail.trim()) {
        finalResponse = ev.detail
      }
      if (ev.status === "running") {
        latestRunningResponse = ev
      } else {
        latestRunningResponse = null
      }
      // Keep progress-only response markers (e.g. gmd DOM char counts with empty detail)
      // out of the final action count if we already have other actions, or track them
      // only when running.
      continue
    }
    if (!byId.has(ev.id)) {
      order.push(ev.id)
    }
    byId.set(ev.id, ev)
  }

  const actions = order.map((id) => byId.get(id)!).filter(Boolean)
  let failedCount = 0
  let latestRunning: ActionEvent | null = null
  for (const a of actions) {
    if (a.status === "error") failedCount += 1
    if (a.status === "running") latestRunning = a
  }
  if (!latestRunning && latestRunningResponse) {
    latestRunning = latestRunningResponse
  }

  return {
    actions,
    finalResponse,
    failedCount,
    latestRunning,
    firstTsMs,
    lastTsMs,
  }
}

export function formatFeedDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return ""
  const s = Math.round(seconds)
  if (s < 60) return `${s}s`
  const mins = Math.floor(s / 60)
  const remS = s % 60
  if (mins < 60) return remS > 0 ? `${mins}m ${remS}s` : `${mins}m`
  const hrs = Math.floor(mins / 60)
  const remM = mins % 60
  return remM > 0 ? `${hrs}h ${remM}m` : `${hrs}h`
}

export function runningHeaderLabel(feed: ParsedActionFeed): string {
  const cur = feed.latestRunning
  if (!cur) return "Working…"
  switch (cur.type) {
    case "thinking":
      return "Thinking it through…"
    case "tool_call":
      return cur.title ? `Running ${cur.title}…` : "Running tool…"
    case "skill":
      return cur.title ? `Using skill ${cur.title}…` : "Using skill…"
    case "memory":
      return cur.title ? `Updating memory…` : "Checking memory…"
    case "response":
      return "Writing response…"
    case "status":
      return cur.title.endsWith("…") || cur.title.endsWith("...")
        ? cur.title
        : `${cur.title}…`
    default:
      return "Working…"
  }
}
