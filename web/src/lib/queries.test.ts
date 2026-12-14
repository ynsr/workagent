import { describe, expect, it } from "vitest"
import type { WorktreeEntry, WorktreeMap } from "./api"
import {
  hasRunningCi,
  releaseRefetchInterval,
  statusRefetchInterval,
} from "./queries"

function entry(overrides: Partial<WorktreeEntry>): WorktreeEntry {
  return { branch: "main", ...overrides }
}

describe("CI-aware refetch intervals (issue #279)", () => {
  it("detects running CI only on active non-deleted worktrees", () => {
    expect(hasRunningCi(undefined)).toBe(false)
    expect(hasRunningCi({})).toBe(false)
    const terminal: WorktreeMap = {
      a: entry({ branch: "a", ci: "success", active: 1 }),
      b: entry({ branch: "b", ci: "failure", active: 1 }),
      c: entry({ branch: "c", ci: "running", active: 0 }),
      d: entry({ branch: "d", ci: "running", active: 1, deleted_at: "2026-12-14T00:00:00Z" }),
    }
    expect(hasRunningCi(terminal)).toBe(false)
    const running: WorktreeMap = {
      ...terminal,
      e: entry({ branch: "e", ci: "running", active: 1 }),
    }
    expect(hasRunningCi(running)).toBe(true)
  })

  it("polls status every 15s when SSE is disconnected or any active CI is running, else 60s", () => {
    const idle: WorktreeMap = {
      a: entry({ branch: "a", ci: "success", active: 1 }),
    }
    const running: WorktreeMap = {
      a: entry({ branch: "a", ci: "running", active: 1 }),
    }
    expect(statusRefetchInterval(true, idle)).toBe(60_000)
    expect(statusRefetchInterval(true, undefined)).toBe(60_000)
    expect(statusRefetchInterval(true, running)).toBe(15_000)
    expect(statusRefetchInterval(false, idle)).toBe(15_000)
  })

  it("polls release status every 30s when SSE is disconnected or release CI is running, else 60s", () => {
    expect(releaseRefetchInterval(true, { ci: "success" })).toBe(60_000)
    expect(releaseRefetchInterval(true, undefined)).toBe(60_000)
    expect(releaseRefetchInterval(true, { ci: "running" })).toBe(30_000)
    expect(releaseRefetchInterval(false, { ci: "success" })).toBe(30_000)
  })
})
