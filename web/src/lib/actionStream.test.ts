import { describe, expect, it } from "vitest"
import {
  formatFeedDuration,
  hasActionEvents,
  parseActionFeed,
  runningHeaderLabel,
} from "./actionStream"
import type { RunLine } from "./api"

function actionLine(seq: number, payload: Record<string, unknown>): RunLine {
  return {
    seq,
    kind: "action",
    stream: "action",
    text: JSON.stringify(payload),
  }
}

describe("actionStream parser", () => {
  it("detects action events and ignores non-action lines", () => {
    expect(hasActionEvents([{ seq: 1, kind: "log", text: "hi" }])).toBe(false)
    expect(
      hasActionEvents([
        { seq: 1, kind: "log", text: "hi" },
        actionLine(2, { id: "a1", type: "thinking", title: "Planning", status: "done" }),
      ]),
    ).toBe(true)
  })

  it("merges updates by id, counts errors, and extracts final response", () => {
    const lines: RunLine[] = [
      actionLine(1, {
        id: "t1",
        type: "tool_call",
        title: "read_file",
        subtitle: "cli.py",
        status: "running",
        detail: '{"path":"cli.py"}',
        ts: "2026-12-27T10:00:00.000Z",
      }),
      actionLine(2, {
        id: "t1",
        type: "tool_call",
        title: "read_file",
        subtitle: "cli.py",
        status: "done",
        detail: "contents",
        ts: "2026-12-27T10:00:02.000Z",
      }),
      actionLine(3, {
        id: "t2",
        type: "tool_call",
        title: "bash",
        subtitle: "pytest",
        status: "error",
        detail: "AssertionError",
        ts: "2026-12-27T10:00:05.000Z",
      }),
      actionLine(4, {
        id: "r1",
        type: "response",
        title: "Response ready",
        status: "done",
        detail: "Here is the final answer.",
        ts: "2026-12-27T10:00:10.000Z",
      }),
      { seq: 5, kind: "action", text: "not-json" },
    ]

    const feed = parseActionFeed(lines)
    expect(feed.actions).toHaveLength(2)
    expect(feed.actions[0]?.status).toBe("done")
    expect(feed.actions[0]?.detail).toBe("contents")
    expect(feed.failedCount).toBe(1)
    expect(feed.finalResponse).toBe("Here is the final answer.")
    expect(feed.firstTsMs).not.toBeNull()
    expect(feed.lastTsMs).not.toBeNull()
  })

  it("formats durations and running header labels", () => {
    expect(formatFeedDuration(42)).toBe("42s")
    expect(formatFeedDuration(125)).toBe("2m 5s")
    const feed = parseActionFeed([
      actionLine(1, { id: "th1", type: "thinking", title: "Analyzing", status: "running" }),
    ])
    expect(runningHeaderLabel(feed)).toBe("Thinking it through…")
  })

  it("parses gmd stream-derived action events and deduplicates status transitions", () => {
    const lines: RunLine[] = [
      { seq: 1, kind: "log", text: "[gmd] profile=bs-90 model=Neon" },
      actionLine(2, {
        id: "gmd-start",
        type: "status",
        title: "Gemini Web session started",
        subtitle: "bs-90 · Neon",
        status: "running",
        detail: "profile: bs-90",
        ts: "2026-12-29T20:00:00.000Z",
      }),
      actionLine(3, {
        id: "gmd-start",
        type: "status",
        title: "Gemini Web session started",
        subtitle: "bs-90 · Neon",
        status: "done",
        detail: "profile: bs-90",
        ts: "2026-12-29T20:00:04.000Z",
      }),
      actionLine(4, {
        id: "gmd-session",
        type: "status",
        title: "Connected to Gemini Web chat",
        subtitle: "https://gemini.google.com/app/441abc",
        status: "done",
        detail: "https://gemini.google.com/app/441abc",
        ts: "2026-12-29T20:00:04.000Z",
      }),
      actionLine(5, {
        id: "gmd-progress-1",
        type: "status",
        title: "Running test suite",
        subtitle: "75% · ETA 30s",
        status: "running",
        detail: "Running test suite",
        ts: "2026-12-29T20:00:20.000Z",
      }),
      actionLine(6, {
        id: "gmd-progress-1",
        type: "status",
        title: "Running test suite",
        subtitle: "75% · ETA 30s",
        status: "done",
        detail: "Running test suite",
        ts: "2026-12-29T20:00:35.000Z",
      }),
      actionLine(7, {
        id: "gmd-cmd-0",
        type: "tool_call",
        title: "shell",
        subtitle: "uv run pytest -q",
        status: "done",
        detail: "uv run pytest -q",
        ts: "2026-12-29T20:00:35.000Z",
      }),
      actionLine(8, {
        id: "gmd-response",
        type: "response",
        title: "Response ready",
        subtitle: "21 chars",
        status: "done",
        detail: "Fixed gmd actions UI.",
        ts: "2026-12-29T20:00:35.000Z",
      }),
    ]

    expect(hasActionEvents(lines)).toBe(true)
    const feed = parseActionFeed(lines)
    expect(feed.actions.map((a) => a.id)).toEqual([
      "gmd-start",
      "gmd-session",
      "gmd-progress-1",
      "gmd-cmd-0",
    ])
    expect(feed.actions.every((a) => a.status === "done")).toBe(true)
    expect(feed.failedCount).toBe(0)
    expect(feed.latestRunning).toBeNull()
    expect(feed.finalResponse).toBe("Fixed gmd actions UI.")
  })
})
