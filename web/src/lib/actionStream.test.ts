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
})
