import { describe, expect, it } from "vitest"
import { latestFlowForWorktree } from "./flows"
import type { FlowRow } from "@/lib/api"

function makeFlow(overrides: Partial<FlowRow> = {}): FlowRow {
  return {
    id: 1,
    template_label: "review_fix",
    worktree_ref: "github:ynsr/workagent#314",
    repo_snapshot: {},
    status: "done",
    current_step: 0,
    effective_steps: [{ kind: "review" }],
    step_results: [],
    created_at: "2026-12-20T10:00:00Z",
    modified_at: "2026-12-20T10:00:00Z",
    ...overrides,
  }
}

describe("latestFlowForWorktree", () => {
  it("prioritizes a running flow over a newer non-running flow (#328)", () => {
    const running = makeFlow({
      id: 10,
      status: "running",
      modified_at: "2026-12-20T10:00:00Z",
    })
    const completed = makeFlow({
      id: 11,
      status: "done",
      modified_at: "2026-12-20T12:00:00Z",
    })
    expect(latestFlowForWorktree([completed, running], running.worktree_ref)?.id).toBe(10)
  })

  it("uses latest_run_at when comparing non-running flows", () => {
    const olderModNewerRun = makeFlow({
      id: 20,
      status: "failed",
      modified_at: "2026-12-20T09:00:00Z",
      latest_run_at: "2026-12-20T15:00:00Z",
    })
    const newerMod = makeFlow({
      id: 21,
      status: "done",
      modified_at: "2026-12-20T12:00:00Z",
    })
    expect(latestFlowForWorktree([newerMod, olderModNewerRun], olderModNewerRun.worktree_ref)?.id).toBe(20)
  })

  it("breaks timestamp ties by highest flow id", () => {
    const a = makeFlow({ id: 30, status: "done", modified_at: "2026-12-20T12:00:00Z" })
    const b = makeFlow({ id: 31, status: "done", modified_at: "2026-12-20T12:00:00Z" })
    expect(latestFlowForWorktree([a, b], a.worktree_ref)?.id).toBe(31)
  })
})
