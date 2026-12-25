import { describe, expect, it } from "vitest"
import {
  formatPipelineElapsed,
  isPipelineActive,
  isPipelineTerminal,
  pipelineStatusMeta,
} from "./pipelines"

describe("pipelines helpers", () => {
  it("maps statuses to DESIGN.md tones and sentence-case labels", () => {
    expect(pipelineStatusMeta("pending")).toEqual({ tone: "idle", label: "Pending" })
    expect(pipelineStatusMeta("waiting_approval")).toEqual({ tone: "needs-you", label: "Waiting gate" })
    expect(pipelineStatusMeta("running")).toEqual({ tone: "working", label: "Running" })
    expect(pipelineStatusMeta("pausing")).toEqual({ tone: "working", label: "Pausing" })
    expect(pipelineStatusMeta("paused")).toEqual({ tone: "idle", label: "Paused" })
    expect(pipelineStatusMeta("done")).toEqual({ tone: "done", label: "Done" })
    expect(pipelineStatusMeta("failed")).toEqual({ tone: "failed", label: "Failed" })
    expect(pipelineStatusMeta("skipped")).toEqual({ tone: "cancelled", label: "Skipped" })
    expect(pipelineStatusMeta("cancelled")).toEqual({ tone: "cancelled", label: "Cancelled" })
  })

  it("computes elapsed duration cleanly", () => {
    expect(formatPipelineElapsed("2026-12-25T00:00:00Z", "2026-12-25T00:02:05Z")).toBe("2m 5s")
    expect(formatPipelineElapsed("2026-12-25T00:00:00Z", "2026-12-25T01:15:00Z")).toBe("1h 15m")
    expect(formatPipelineElapsed("2026-12-25T00:00:00Z", "2026-12-25T00:00:42Z")).toBe("42s")
    expect(formatPipelineElapsed(null, null)).toBe("—")
  })

  it("classifies active vs terminal statuses", () => {
    expect(isPipelineActive("waiting_approval")).toBe(true)
    expect(isPipelineActive("running")).toBe(true)
    expect(isPipelineActive("done")).toBe(false)
    expect(isPipelineTerminal("done")).toBe(true)
    expect(isPipelineTerminal("failed")).toBe(true)
    expect(isPipelineTerminal("cancelled")).toBe(true)
    expect(isPipelineTerminal("running")).toBe(false)
  })
})
