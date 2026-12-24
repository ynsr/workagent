import { describe, expect, it, vi } from "vitest"
import { api, type FlowStep } from "@/lib/api"
import { awaitRunSettled, chainRunsParallel, runChainOnWorktrees, summarizeExecution } from "@/lib/flowExecution"
import { validateChain } from "@/components/ChainEditor"

describe("chainRunsParallel", () => {
  it("ignores forced-sequential cleanup steps and defaults start to parallel", () => {
    const steps: FlowStep[] = [
      { kind: "start", config: {} },
      { kind: "review", config: {}, execution_mode: "parallel" },
      { kind: "fix_comments", config: {}, execution_mode: "parallel" },
      { kind: "cleanup", config: {} },
    ]
    expect(chainRunsParallel(steps)).toBe(true)
  })

  it("returns false when start is explicitly sequential or any parallelizable step is sequential", () => {
    const steps: FlowStep[] = [
      { kind: "start", config: {} },
      { kind: "review", config: {}, execution_mode: "parallel" },
      { kind: "fix_comments", config: {} },
      { kind: "cleanup", config: {} },
    ]
    expect(chainRunsParallel(steps)).toBe(false)
    expect(chainRunsParallel([
      { kind: "start", config: {}, execution_mode: "sequential" },
      { kind: "review", config: {}, execution_mode: "parallel" },
    ])).toBe(false)
  })

  it("returns false for empty or forced-sequential-only chains, and true for start-only", () => {
    expect(chainRunsParallel([])).toBe(false)
    expect(chainRunsParallel([{ kind: "cleanup", config: {} }])).toBe(false)
    expect(chainRunsParallel([{ kind: "start", config: {} }])).toBe(true)
  })
})

describe("validateChain prodtest_plan rule", () => {
  it("rejects prodtest_plan after cleanup", () => {
    const steps: FlowStep[] = [
      { kind: "cleanup", config: {} },
      { kind: "prodtest_plan", config: {} },
    ]
    expect(validateChain(steps).some((e) => e.includes("'prodtest_plan'"))).toBe(true)
  })
})

describe("validateChain prodtest_run rule", () => {
  it("accepts cleanup -> release -> prodtest_run", () => {
    const steps: FlowStep[] = [
      { kind: "cleanup", config: {} },
      { kind: "release", config: {} },
      { kind: "prodtest_run", config: { fix_mode: "report-only", deploy_timeout: "20m" } },
    ]
    expect(validateChain(steps)).toEqual([])
  })

  it("rejects prodtest_run without preceding release or followed by another step", () => {
    expect(
      validateChain([
        { kind: "cleanup", config: {} },
        { kind: "prodtest_run", config: {} },
      ]).some((e) => e.includes("'prodtest_run'")),
    ).toBe(true)
    expect(
      validateChain([
        { kind: "cleanup", config: {} },
        { kind: "release", config: {} },
        { kind: "prodtest_run", config: {} },
        { kind: "sync", config: {} },
      ]).some((e) => e.includes("last")),
    ).toBe(true)
  })
})

describe("runChainOnWorktrees", () => {
  it("fans out parallel chains and never rejects", async () => {
    const order: string[] = []
    const hooks: { started: string[]; errors: string[] } = { started: [], errors: [] }
    await runChainOnWorktrees({
      keys: ["b", "a"],
      parallel: true,
      createRun: async (key) => {
        order.push(key)
        if (key === "b") throw new Error("boom")
        return { run_id: `run-${key}` }
      },
      hooks: {
        onStarted: (key) => { hooks.started.push(key) },
        onError: (key) => { hooks.errors.push(key) },
      },
    })
    expect(order.sort()).toEqual(["a", "b"])
    expect(hooks.started).toEqual(["a"])
    expect(hooks.errors).toEqual(["b"])
  })

  it("runs sequential chains one worktree at a time", async () => {
    const started: string[] = []
    const settled: string[] = []
    let concurrent = 0
    let maxConcurrent = 0
    const gates = new Map<string, () => void>()
    const gate = (key: string) => new Promise<void>((resolve) => {
      gates.set(key, resolve)
    })
    const pending = runChainOnWorktrees({
      keys: ["a", "b"],
      parallel: false,
      createRun: (key) => {
        started.push(key)
        concurrent += 1
        maxConcurrent = Math.max(maxConcurrent, concurrent)
        return gate(key).then(() => {
          concurrent -= 1
          return { run_id: `run-${key}` }
        })
      },
      hooks: { onSettled: (key) => { settled.push(key) } },
    })
    // Sequential: b must not start until a's gate resolves and settles.
    await Promise.resolve()
    await Promise.resolve()
    expect(started).toEqual(["a"])
    gates.get("a")?.()
    for (let i = 0; i < 20 && !gates.has("b"); i += 1) await Promise.resolve()
    expect(started).toEqual(["a", "b"])
    gates.get("b")?.()
    await pending
    expect(settled).toEqual(["a", "b"])
    expect(maxConcurrent).toBe(1)
  })

  it("routes timed-out settles to onTimeout with hook fallback", async () => {
    const runSpy = vi.spyOn(api, "run").mockResolvedValue({ state: "running" } as never)
    try {
      vi.useFakeTimers()
      try {
        const pending = awaitRunSettled("run-a")
        await vi.advanceTimersByTimeAsync(61_000)
        expect(await pending).toBe(false)
      } finally {
        vi.useRealTimers()
      }
    } finally {
      runSpy.mockRestore()
    }
    const events: string[] = []
    const runSpy2 = vi.spyOn(api, "run").mockResolvedValue({ state: "running" } as never)
    try {
      vi.useFakeTimers()
      try {
        const pending = runChainOnWorktrees({
          keys: ["a"],
          parallel: false,
          createRun: async () => ({ run_id: "run-a" }),
          hooks: {
            onSettled: (key) => { events.push(`settled:${key}`) },
            onTimeout: (key) => { events.push(`timeout:${key}`) },
          },
        })
        await vi.advanceTimersByTimeAsync(61_000)
        await pending
        expect(events).toEqual(["timeout:a"])
      } finally {
        vi.useRealTimers()
      }
    } finally {
      runSpy2.mockRestore()
    }
  })
})

describe("summarizeExecution", () => {
  it("counts modes and flags all-parallel chains", () => {
    const steps: FlowStep[] = [
      { kind: "start", config: {} },
      { kind: "review", config: {}, execution_mode: "parallel" },
      { kind: "fix_comments", config: {} },
      { kind: "cleanup", config: {} },
    ]
    expect(summarizeExecution(steps)).toEqual({ parallel: 2, sequential: 1, forced: 1, runsParallel: false })
  })

  it("flags fan-out when every parallelizable step is parallel", () => {
    const steps: FlowStep[] = [
      { kind: "review", config: {}, execution_mode: "parallel" },
      { kind: "fix_comments", config: {}, execution_mode: "parallel" },
    ]
    expect(summarizeExecution(steps).runsParallel).toBe(true)
  })

  it("treats rollback as forced-sequential", () => {
    const steps: FlowStep[] = [
      { kind: "cleanup", config: {} },
      { kind: "release", config: {} },
      { kind: "rollback", config: { trigger: "on_failure" } },
    ]
    expect(summarizeExecution(steps)).toEqual({ parallel: 0, sequential: 0, forced: 3, runsParallel: false })
  })
})
