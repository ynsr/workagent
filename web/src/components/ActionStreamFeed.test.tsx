import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { ActionStreamFeed } from "./ActionStreamFeed"
import type { RunLine } from "@/lib/api"

afterEach(() => cleanup())

function makeAction(seq: number, payload: Record<string, unknown>): RunLine {
  return {
    seq,
    kind: "action",
    stream: "action",
    text: JSON.stringify({
      ts: `2026-12-27T10:00:${String(seq).padStart(2, "0")}.000Z`,
      subtitle: "",
      detail: "",
      status: "done",
      ...payload,
    }),
  }
}

describe("ActionStreamFeed", () => {
  it("shows rolling window of latest 4 actions while running and allows expanding all", () => {
    const lines: RunLine[] = [
      makeAction(1, { id: "a1", type: "thinking", title: "Step 1", detail: "detail 1" }),
      makeAction(2, { id: "a2", type: "tool_call", title: "Step 2", detail: "detail 2" }),
      makeAction(3, { id: "a3", type: "tool_call", title: "Step 3", detail: "detail 3" }),
      makeAction(4, { id: "a4", type: "skill", title: "Step 4", detail: "detail 4" }),
      makeAction(5, { id: "a5", type: "tool_call", title: "Step 5", detail: "detail 5" }),
      makeAction(6, { id: "a6", type: "thinking", title: "Step 6", status: "running", detail: "detail 6" }),
    ]

    render(<ActionStreamFeed lines={lines} isRunning={true} />)

    expect(screen.getByTestId("action-feed-header").textContent).toContain("Thinking it through…")
    expect(screen.getByTestId("action-feed-hidden-count").textContent).toContain("+2 earlier actions hidden")
    const items = screen.getAllByTestId("action-item")
    expect(items).toHaveLength(4)
    expect(items[0]?.textContent).toContain("Step 3")
    expect(items[3]?.textContent).toContain("Step 6")

    // Clicking header expands full chronological list
    fireEvent.click(screen.getByTestId("action-feed-header"))
    const allItems = screen.getAllByTestId("action-item")
    expect(allItems).toHaveLength(6)
    expect(allItems[0]?.textContent).toContain("Step 1")
  })

  it("auto-collapses to compact summary when finished, shows failed badge, and renders final response below", () => {
    const lines: RunLine[] = [
      makeAction(1, { id: "a1", type: "thinking", title: "Plan", detail: "My reasoning" }),
      makeAction(2, { id: "a2", type: "tool_call", title: "pytest", subtitle: "-q", status: "error", detail: "1 failed" }),
      makeAction(3, { id: "r1", type: "response", title: "Response ready", status: "done", detail: "All **done** now." }),
    ]

    render(
      <ActionStreamFeed
        lines={lines}
        isRunning={false}
        runMeta={{ duration_ms: 42_000, state: "finished" }}
      />,
    )

    // Collapsed by default when finished
    const header = screen.getByTestId("action-feed-header")
    expect(header.textContent).toContain("▸ 2 actions · 42s")
    expect(screen.getByTestId("action-feed-failed-badge").textContent).toContain("1 failed")
    expect(screen.queryByTestId("action-feed-list")).toBeNull()

    // Final assistant response is prominent below the collapsed feed
    expect(screen.getByTestId("action-feed-response").textContent).toContain("All done now.")

    // Expanding header reveals per-action <details> blocks
    fireEvent.click(header)
    const items = screen.getAllByTestId("action-item")
    expect(items).toHaveLength(2)
    expect(items[0]?.tagName).toBe("DETAILS")
    expect(items[1]?.textContent).toContain("1 failed")
  })

  it("renders gmd action steps live and post-run with progress, commands, and summary", () => {
    const gmdLines: RunLine[] = [
      makeAction(1, {
        id: "gmd-start",
        type: "status",
        title: "Gemini Web session started",
        subtitle: "bs-90 · Neon",
        status: "done",
      }),
      makeAction(2, {
        id: "gmd-session",
        type: "status",
        title: "Connected to Gemini Web chat",
        subtitle: "https://gemini.google.com/app/441abc",
        status: "done",
      }),
      makeAction(3, {
        id: "gmd-progress-1",
        type: "status",
        title: "Implementing gmd action parser",
        subtitle: "50% · ETA 60s",
        status: "running",
        detail: "Implementing gmd action parser",
      }),
    ]

    const { rerender } = render(<ActionStreamFeed lines={gmdLines} isRunning={true} />)
    expect(screen.getByTestId("action-feed-header").textContent).toContain(
      "Implementing gmd action parser…",
    )
    expect(screen.getAllByTestId("action-item")).toHaveLength(3)

    // Transition to finished with commands_run + changed_files + final response
    const finishedLines: RunLine[] = [
      ...gmdLines,
      makeAction(4, {
        id: "gmd-progress-1",
        type: "status",
        title: "Implementing gmd action parser",
        subtitle: "50% · ETA 60s",
        status: "done",
      }),
      makeAction(5, {
        id: "gmd-cmd-0",
        type: "tool_call",
        title: "shell",
        subtitle: "uv run pytest -q",
        status: "done",
        detail: "uv run pytest -q",
      }),
      makeAction(6, {
        id: "gmd-changed-files",
        type: "tool_call",
        title: "Modified 1 file",
        subtitle: "src/workagent/action_stream.py",
        status: "done",
        detail: "src/workagent/action_stream.py",
      }),
      makeAction(7, {
        id: "gmd-response",
        type: "response",
        title: "Response ready",
        status: "done",
        detail: "Completed **issue #441**.",
      }),
    ]

    rerender(
      <ActionStreamFeed
        lines={finishedLines}
        isRunning={false}
        runMeta={{ duration_ms: 65_000, state: "finished" }}
      />,
    )
    const header = screen.getByTestId("action-feed-header")
    expect(header.textContent).toContain("▸ 5 actions · 1m 5s")
    expect(screen.getByTestId("action-feed-response").textContent).toContain("Completed issue #441.")

    fireEvent.click(header)
    const items = screen.getAllByTestId("action-item")
    expect(items).toHaveLength(5)
    expect(items[3]?.textContent).toContain("uv run pytest -q")
    expect(items[4]?.textContent).toContain("Modified 1 file")
  })
})
