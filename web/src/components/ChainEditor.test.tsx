import { cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"
import { ChainEditor, defaultStepKindForInsert, nextStartConfigForRepo, startRepoState, validateChain } from "@/components/ChainEditor"
import type { FlowStep, HarnessOptions } from "@/lib/api"
import { summarizeExecution } from "@/lib/flowExecution"

vi.mock("@/lib/queries", () => ({
  useRepos: () => ({ data: [] }),
  useConfig: () => ({
    data: {
      default_harness: "agy",
      supported_harnesses: ["agy", "omp"],
      harnesses: [
        { name: "agy", label: "Antigravity (agy-guard)", binary: "agy-guard", available: true },
        { name: "omp", label: "OMP (omp)", binary: "omp", available: true },
      ],
    },
  }),
}))

// Type-anchored to HarnessOptions: if the hook's data shape changes, the
// satisfies check fails at typecheck time instead of drifting silently.
const harnessOptionsData = {
  supported: true,
  models: [],
  efforts: [],
  current_model: "",
  current_effort: "",
} satisfies Pick<HarnessOptions, "supported" | "models" | "efforts" | "current_model" | "current_effort">

vi.mock("@/hooks/useHarnessOptions", () => ({
  useHarnessOptions: () => ({
    data: { harness: "agy", ...harnessOptionsData },
    isPending: false,
    isError: false,
  }),
}))

const ACTIONS = [
  { label: "lint", name: "Lint" },
  { label: "typecheck", name: "Typecheck" },
]

describe("validateChain start steps", () => {
  it("allows a start step after the first step", () => {
    const steps: FlowStep[] = [{ kind: "sync", config: {} }, { kind: "start", config: {} }]
    expect(validateChain(steps)).toEqual([])
  })

  it("allows two start steps", () => {
    const steps: FlowStep[] = [
      { kind: "start", config: {} },
      { kind: "start", config: { plan: true } },
    ]
    expect(validateChain(steps)).toEqual([])
  })

  it("rejects a start step after cleanup", () => {
    const steps: FlowStep[] = [
      { kind: "start", config: {} },
      { kind: "cleanup", config: {} },
      { kind: "start", config: {} },
    ]
    expect(validateChain(steps)).toEqual([
      "Step 3: 'start' steps must come before 'cleanup'.",
    ])
  })
})

describe("startRepoState", () => {
  it("follows a late start step instead of step 1", () => {
    expect(startRepoState([
      { kind: "sync", config: {} },
      { kind: "start", config: {} },
    ])).toBe("missing")
    expect(startRepoState([
      { kind: "sync", config: {} },
      { kind: "start", config: { repo: "proj" } },
    ])).toBe("ok")
    expect(startRepoState([{ kind: "sync", config: {} }])).toBe("ok")
  })
})

describe("ChainEditor action dropdown", () => {
  it("lists known actions instead of an empty select", () => {
    const steps: FlowStep[] = [{ kind: "action", config: {} }]
    render(<ChainEditor mode="edit" steps={steps} onChange={() => undefined} knownActions={ACTIONS} />)
    const select = screen.getByLabelText("Action")
    expect(select).toBeInTheDocument()
    expect(screen.getByRole("option", { name: "Lint (lint)" })).toBeInTheDocument()
    expect(screen.getByRole("option", { name: "Typecheck (typecheck)" })).toBeInTheDocument()
  })

  it("shows each known action exactly once", () => {
    const steps: FlowStep[] = [{ kind: "action", config: {} }]
    render(<ChainEditor mode="edit" steps={steps} onChange={() => undefined} knownActions={ACTIONS} />)
    const select = screen.getByLabelText("Action")
    const options = Array.from(select.querySelectorAll("option")).map((o) => o.textContent)
    expect(options).toEqual(["Select an action…", "Lint (lint)", "Typecheck (typecheck)"])
  })
})

describe("ChainEditor fix-comments checkbox", () => {
  it("toggles through onChange in wizard (edit) mode", async () => {
    const user = userEvent.setup()
    let next: FlowStep[] = []
    const steps: FlowStep[] = [{ kind: "fix_comments", config: {} }]
    render(
      <ChainEditor
        mode="edit"
        steps={steps}
        onChange={(s) => { next = s }}
        knownActions={[]}
      />,
    )
    const box = screen.getByLabelText(/Use review session/)
    expect(box).not.toBeChecked()
    await user.click(box)
    expect(next[0]?.config?.use_review_session).toBe(true)
  })
})

describe("ChainEditor plan checkbox", () => {
  it("toggles plan through onChange for start steps", async () => {
    const user = userEvent.setup()
    let next: FlowStep[] = []
    const steps: FlowStep[] = [{ kind: "start", config: {} }]
    render(
      <ChainEditor
        mode="edit"
        steps={steps}
        onChange={(s) => { next = s }}
        knownActions={[]}
      />,
    )
    const box = screen.getByLabelText(/Plan mode/)
    expect(box).not.toBeChecked()
    await user.click(box)
    expect(next[0]?.config?.plan).toBe(true)
  })
})

describe("ChainEditor start repo switch (issue #114)", () => {
  it("applies repo + related prune in one object (no stale overwrite)", () => {
    // Regression: the old two-onChange sequence built the second object off
    // the pre-pick snapshot, dropping the repo change when pruning fired.
    const next = nextStartConfigForRepo({ repo: "old", related_repo: ["new-repo", "keep"] }, "new-repo", ["new-repo", "keep"], [])
    expect(next.repo).toBe("new-repo")
    expect(next.related_repo).toEqual(["keep"])
  })
  it("drops related_repo when the prune empties it", () => {
    const next = nextStartConfigForRepo({ repo: "old", related_repo: ["new-repo"] }, "new-repo", ["new-repo"], [])
    expect(next.repo).toBe("new-repo")
    expect(next).not.toHaveProperty("related_repo")
  })
})


describe("ChainEditor release selects", () => {
  it("shows Checks and Diff selects only for release steps", () => {
    const release: FlowStep[] = [{ kind: "release", config: {} }]
    const { unmount } = render(
      <ChainEditor mode="edit" steps={release} onChange={() => undefined} knownActions={[]} />,
    )
    expect(screen.getByLabelText("Checks")).toBeInTheDocument()
    expect(screen.getByLabelText("Diff")).toBeInTheDocument()
    unmount()
    const cleanup: FlowStep[] = [{ kind: "cleanup", config: {} }]
    render(
      <ChainEditor mode="edit" steps={cleanup} onChange={() => undefined} knownActions={[]} />,
    )
    expect(screen.queryByLabelText("Checks")).not.toBeInTheDocument()
    expect(screen.queryByLabelText("Diff")).not.toBeInTheDocument()
  })
})

function renderChain(steps: FlowStep[], extra?: { onChange?: (s: FlowStep[]) => void; showExecutionMode?: boolean }) {
  let next: FlowStep[] = []
  const { container, unmount } = render(
    <ChainEditor
      mode="edit"
      steps={steps}
      onChange={(s) => { next = s; extra?.onChange?.(s) }}
      knownActions={[]}
      {...(extra?.showExecutionMode !== undefined ? { showExecutionMode: extra.showExecutionMode } : {})}
    />,
  )
  return { container, unmount, next: () => next }
}

describe("ChainEditor execution mode", () => {
  it("toggles parallel on a review step", async () => {
    const user = userEvent.setup()
    const steps: FlowStep[] = [{ kind: "review", config: {} }]
    const { container, unmount, next } = renderChain(steps)
    await user.click(within(container).getByRole("radio", { name: "Step 1 parallel" }))
    expect(next()[0]?.execution_mode).toBe("parallel")
    unmount()
  })

  it("disables parallel on cleanup steps", () => {
    const steps: FlowStep[] = [{ kind: "cleanup", config: {} }]
    const { container, unmount } = renderChain(steps)
    expect(within(container).getByRole("radio", { name: "Step 1 parallel" })).toBeDisabled()
    unmount()
  })

  it("hides the toggle in single-worktree mode", () => {
    const steps: FlowStep[] = [{ kind: "review", config: {} }]
    const { container, unmount } = renderChain(steps, { showExecutionMode: false })
    expect(within(container).queryByRole("radiogroup", { name: "Step 1 execution mode" })).not.toBeInTheDocument()
    unmount()
  })
})
describe("ChainEditor execution bulk bar", () => {
  it("disables both bulk actions for forced-only steps", () => {
    const { unmount } = renderChain([{ kind: "cleanup", config: {} }, { kind: "release", config: {} }])
    expect(screen.getByRole("button", { name: "All parallel" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "All sequential" })).toBeDisabled()
    unmount()
  })

  it("sets every parallelizable step parallel, skipping forced kinds", async () => {
    const user = userEvent.setup()
    const steps: FlowStep[] = [
      { kind: "start", config: {}, execution_mode: "sequential" },
      { kind: "review", config: {} },
      { kind: "cleanup", config: {} },
    ]
    const { unmount, next } = renderChain(steps)
    await user.click(screen.getByRole("button", { name: "All parallel" }))
    expect(next()[0]?.execution_mode).toBeUndefined()
    expect(next()[1]?.execution_mode).toBe("parallel")
    expect(next()[2]?.execution_mode).toBeUndefined()
    expect(summarizeExecution(next()).runsParallel).toBe(true)
    unmount()
  })

  it("clears parallel back to the sequential default", async () => {
    const user = userEvent.setup()
    const steps: FlowStep[] = [
      { kind: "review", config: {}, execution_mode: "parallel" },
      { kind: "sync", config: {}, execution_mode: "parallel" },
    ]
    const seen: FlowStep[][] = []
    render(
      <ChainEditor
        mode="edit"
        steps={steps}
        onChange={(s) => { seen.push(s) }}
        knownActions={[]}
      />,
    )
    await user.click(screen.getByRole("button", { name: "All sequential" }))
    expect(seen.at(-1)?.every((s) => s.execution_mode === undefined)).toBe(true)
  })
})

describe("ChainEditor execution summary", () => {
  it("reports one-worktree-at-a-time when any step is sequential", () => {
    const steps: FlowStep[] = [
      { kind: "review", config: {}, execution_mode: "parallel" },
      { kind: "fix_comments", config: {} },
    ]
    const { container, unmount } = renderChain(steps)
    expect(within(container).getByRole("status")).toHaveTextContent("one worktree at a time")
    expect(within(container).getByRole("status")).toHaveTextContent("1 parallel · 1 sequential")
    unmount()
  })
})

describe("ChainEditor launch mode", () => {
  it("distinguishes chosen sequential mode from forced sequential mode", () => {
    const { container, unmount } = render(
      <ChainEditor mode="launch" steps={[{ kind: "review", config: {} }, { kind: "cleanup", config: {} }]} knownActions={[]} />,
    )
    expect(within(container).getByTitle("Runs one worktree at a time")).toHaveTextContent("sequential")
    expect(within(container).getByTitle("cleanup steps always run sequentially across worktrees")).toHaveTextContent("sequential")
    unmount()
  })

  it("shows a read-only execution badge per step", () => {
    const steps: FlowStep[] = [{ kind: "review", config: {}, execution_mode: "parallel" }]
    const { container, unmount } = render(
      <ChainEditor mode="launch" steps={steps} knownActions={[]} />,
    )
    expect(within(container).getByText("∥ parallel")).toBeInTheDocument()
    expect(within(container).queryByRole("radiogroup")).not.toBeInTheDocument()
    unmount()
  })
})

describe("ChainEditor step harness", () => {
  it("renders Harness select on start/sync/prodtest_plan/fix_ci and omits it on cleanup/release", async () => {
    const user = userEvent.setup()
    for (const kind of ["start", "review", "fix_comments", "sync", "action", "prodtest_plan", "fix_ci"]) {
      let next: FlowStep[] = []
      const { container, unmount } = render(
        <ChainEditor
          mode="edit"
          steps={[{ kind, config: {} }]}
          onChange={(s) => { next = s }}
          knownActions={ACTIONS}
        />,
      )
      const trigger = within(container).getByRole("button", { name: /^Harness, model, and effort/ })
      await user.click(trigger)
      await user.click(screen.getByRole("radio", { name: "omp" }))
      expect(next[0]?.config?.harness).toBe("omp")
      unmount()
    }
    for (const kind of ["cleanup", "release"]) {
      const { container, unmount } = render(
        <ChainEditor
          mode="edit"
          steps={[{ kind, config: {} }]}
          onChange={() => undefined}
          knownActions={[]}
        />,
      )
      expect(within(container).queryByRole("button", { name: /^Harness, model, and effort/ })).not.toBeInTheDocument()
      unmount()
    }
  })

  it("omits config.harness when reset to default", async () => {
    const user = userEvent.setup()
    let next: FlowStep[] = []
    const { container } = render(
      <ChainEditor
        mode="edit"
        steps={[{ kind: "sync", config: { harness: "omp" } }]}
        onChange={(s) => { next = s }}
        knownActions={[]}
      />,
    )
    const trigger = within(container).getByRole("button", { name: /^Harness, model, and effort/ })
    expect(trigger).toHaveTextContent("omp")
    await user.click(trigger)
    await user.click(screen.getByRole("radio", { name: /^Default/ }))
    expect(next[0]?.config).toEqual({ use_flow_default: false })
  })

  it("defaults sync step strategy to Rebase and toggles Merge locally", async () => {
    cleanup()
    const user = userEvent.setup()
    let next: FlowStep[] = []
    const { container } = render(
      <ChainEditor
        mode="edit"
        steps={[{ kind: "sync", config: {} }]}
        onChange={(s) => { next = s }}
        knownActions={[]}
      />,
    )
    const select = within(container).getByLabelText("Sync method") as HTMLSelectElement
    expect(select.value).toBe("rebase")

    await user.selectOptions(select, "merge")
    expect(next[0]?.config?.merge).toBe(true)

    await user.selectOptions(select, "rebase")
    expect(next[0]?.config?.merge).toBeUndefined()
  })

  it("defaults newly added steps to Flow Default and allows reverting explicit steps to Flow Default", async () => {
    cleanup()
    const user = userEvent.setup()
    let steps: FlowStep[] = [{ kind: "review", config: { harness: "omp", model: "claude-sonnet-5.5", effort: "high" } }]
    const { container, rerender } = render(
      <ChainEditor
        mode="edit"
        steps={steps}
        onChange={(s) => { steps = s }}
        knownActions={[]}
        flowDefaults={{ harness: "agy", model: "gemini-4-hydrogen", effort: "medium" }}
      />,
    )

    // Add a new step -> defaults to use_flow_default: true
    await user.click(within(container).getByRole("button", { name: "Add step" }))
    expect(steps).toHaveLength(2)
    expect(steps[1]?.config).toEqual({ use_flow_default: true })

    rerender(
      <ChainEditor
        mode="edit"
        steps={steps}
        onChange={(s) => { steps = s }}
        knownActions={[]}
        flowDefaults={{ harness: "agy", model: "gemini-4-hydrogen", effort: "medium" }}
      />,
    )

    const triggers = within(container).getAllByRole("button", { name: /^Harness, model, and effort/ })
    expect(triggers[0]).toHaveTextContent("omp")
    expect(triggers[1]).toHaveTextContent("Flow Default")

    // Revert step 0 to Flow Default -> clears harness/model/effort and sets use_flow_default: true
    await user.click(triggers[0]!)
    const fdOpt = screen.getByRole("option", { name: /Flow Default/ })
    expect(fdOpt).toHaveTextContent("agy · gemini-4-hydrogen · medium")
    await user.click(fdOpt)
    expect(steps[0]?.config).toEqual({ use_flow_default: true })
  })
})

describe("ChainEditor then_fix_comments and insert-between", () => {
  it("picks default step kind following start -> sync -> review -> fix_comments -> cleanup -> release -> prodtest_run", () => {
    expect(defaultStepKindForInsert(undefined, "review")).toBe("sync")
    expect(defaultStepKindForInsert("review", undefined)).toBe("fix_comments")
    expect(defaultStepKindForInsert("start", "review")).toBe("sync")
    expect(defaultStepKindForInsert("review", "cleanup")).toBe("fix_comments")
    expect(defaultStepKindForInsert("fix_comments", "release")).toBe("cleanup")
    expect(defaultStepKindForInsert("cleanup", undefined)).toBe("release")
    expect(defaultStepKindForInsert("release", undefined)).toBe("prodtest_run")
    expect(defaultStepKindForInsert("prodtest_run", undefined)).toBe("cleanup")
    expect(defaultStepKindForInsert(undefined, "start")).toBe("cleanup")
    expect(defaultStepKindForInsert("review", "fix_comments")).toBe("cleanup")
    expect(defaultStepKindForInsert("action", undefined)).toBe("cleanup")
  })

  it("enables Then fix comments by default on review steps and validates review...cleanup", async () => {
    cleanup()
    const user = userEvent.setup()
    let steps: FlowStep[] = [{ kind: "review", config: {} }, { kind: "cleanup", config: {} }]
    expect(validateChain(steps)).toEqual([])
    expect(validateChain([{ kind: "review", config: { then_fix_comments: false } }, { kind: "cleanup", config: {} }])).toHaveLength(1)

    const onChange = (next: FlowStep[]) => { steps = next }
    const { container } = render(
      <ChainEditor mode="edit" steps={steps} onChange={onChange} knownActions={[]} />,
    )
    const cb = within(container).getByRole("checkbox", { name: /Then fix comments/ })
    expect(cb).toBeChecked()
    await user.click(cb)
    expect(steps[0]?.config?.then_fix_comments).toBe(false)
  })

  it("inserts a step above and between steps with smart defaults", async () => {
    cleanup()
    const user = userEvent.setup()
    let steps: FlowStep[] = [{ kind: "review", config: {} }, { kind: "cleanup", config: {} }]
    const onChange = (next: FlowStep[]) => { steps = next }
    const { container } = render(
      <ChainEditor mode="edit" steps={steps} onChange={onChange} knownActions={[]} />,
    )
    await user.click(within(container).getByRole("button", { name: "Add step before step 1" }))
    expect(steps.map((s) => s.kind)).toEqual(["sync", "review", "cleanup"])

    steps = [{ kind: "review", config: {} }, { kind: "cleanup", config: {} }]
    await user.click(within(container).getByRole("button", { name: "Add step between 1 and 2" }))
    expect(steps.map((s) => s.kind)).toEqual(["review", "fix_comments", "cleanup"])
  })
})

describe("ChainEditor sortable reordering", () => {
  it("renders focusable drag handles in edit mode without HTML5 draggable", () => {
    const steps: FlowStep[] = [
      { kind: "start", config: {} },
      { kind: "review", config: {} },
    ]
    const { container } = render(
      <ChainEditor mode="edit" steps={steps} onChange={() => {}} knownActions={ACTIONS} />,
    )

    expect(container.querySelectorAll("[draggable='true']")).toHaveLength(0)
    const handle1 = within(container).getByRole("button", { name: "Reorder step 1" })
    const handle2 = within(container).getByRole("button", { name: "Reorder step 2" })
    expect(handle1.tabIndex).toBe(0)
    expect(handle2.tabIndex).toBe(0)
  })

  it("reorders steps via keyboard Space -> ArrowDown -> Space and keeps select interactive", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const steps: FlowStep[] = [
      { kind: "start", config: {} },
      { kind: "review", config: {} },
    ]
    const { container } = render(
      <ChainEditor mode="edit" steps={steps} onChange={onChange} knownActions={ACTIONS} />,
    )

    // Select inside step still works without triggering drag
    const select1 = within(container).getByLabelText("Step 1 kind")
    await user.selectOptions(select1, "sync")
    expect(onChange).toHaveBeenCalledWith([
      { kind: "sync", config: {} },
      { kind: "review", config: {} },
    ])

    onChange.mockClear()
    const items = container.querySelectorAll("ol > li")
    items.forEach((el, idx) => {
      vi.spyOn(el, "getBoundingClientRect").mockReturnValue({
        top: idx * 100,
        bottom: idx * 100 + 80,
        left: 0,
        right: 400,
        width: 400,
        height: 80,
        x: 0,
        y: idx * 100,
        toJSON: () => ({}),
      })
    })
    const handle1 = within(container).getByRole("button", { name: "Reorder step 1" })
    handle1.focus()
    await user.keyboard(" ")
    await user.keyboard("{ArrowDown}")
    await user.keyboard(" ")

    expect(onChange).toHaveBeenCalledWith([
      { kind: "review", config: {} },
      { kind: "start", config: {} },
    ])
  })

  it("renders no drag handles in launch mode", () => {
    const steps: FlowStep[] = [
      { kind: "start", config: {} },
      { kind: "review", config: {} },
    ]
    const { container } = render(
      <ChainEditor mode="launch" steps={steps} knownActions={ACTIONS} />,
    )
    expect(within(container).queryByRole("button", { name: /Reorder step/ })).toBeNull()
  })
})

describe("ChainEditor fix_ci and cleanup run_tests", () => {
  it("validates fix_ci before cleanup and rejects fix_ci after cleanup", () => {
    expect(validateChain([{ kind: "start", config: {} }, { kind: "fix_ci", config: {} }, { kind: "cleanup", config: {} }])).toEqual([])
    const errs = validateChain([{ kind: "start", config: {} }, { kind: "cleanup", config: {} }, { kind: "fix_ci", config: {} }])
    expect(errs.some((e) => e.includes("'fix_ci'"))).toBe(true)
  })

  it("edits ci_timeout on fix_ci step and toggles run_tests on cleanup step", async () => {
    const user = userEvent.setup()
    let nextFix: FlowStep[] = []
    const { container, unmount } = render(
      <ChainEditor
        mode="edit"
        steps={[{ kind: "fix_ci", config: {} }]}
        onChange={(s) => { nextFix = s }}
        knownActions={[]}
      />,
    )
    const input = within(container).getByLabelText("CI timeout")
    fireEvent.change(input, { target: { value: "20m" } })
    expect(nextFix[0]?.config?.ci_timeout).toBe("20m")
    unmount()

    let nextCleanup: FlowStep[] = []
    const { container: c2, unmount: u2 } = render(
      <ChainEditor
        mode="edit"
        steps={[{ kind: "cleanup", config: {} }]}
        onChange={(s) => { nextCleanup = s }}
        knownActions={[]}
      />,
    )
    const runTestsCb = within(c2).getByRole<HTMLInputElement>("checkbox", { name: /Run whole repo tests/i })
    const autoFixCb = within(c2).getByRole<HTMLInputElement>("checkbox", { name: /Auto-fix test failures/i })
    const autoSyncCb = within(c2).getByRole<HTMLInputElement>("checkbox", { name: /Auto-sync & retry/i })
    expect(runTestsCb.checked).toBe(true)
    expect(autoFixCb.checked).toBe(true)
    expect(autoSyncCb.checked).toBe(true)
    await user.click(runTestsCb)
    expect(nextCleanup[0]?.config?.run_tests).toBe(false)
    expect(nextCleanup[0]?.config?.auto_fix_tests).toBe(false)
    u2()

    let nextCleanupTimeout: FlowStep[] = []
    const { container: c3, unmount: u3 } = render(
      <ChainEditor
        mode="edit"
        steps={[{ kind: "cleanup", config: { run_tests: true } }]}
        onChange={(s) => { nextCleanupTimeout = s }}
        knownActions={[]}
      />,
    )
    const timeoutInput = within(c3).getByLabelText("Test timeout")
    fireEvent.change(timeoutInput, { target: { value: "5m" } })
    expect(nextCleanupTimeout[0]?.config?.test_timeout).toBe("5m")
    u3()

    const { container: c4, unmount: u4 } = render(
      <ChainEditor
        mode="edit"
        steps={[{ kind: "release", config: {} }]}
        onChange={vi.fn()}
        knownActions={[]}
      />,
    )
    const checksSelect = within(c4).getByLabelText<HTMLSelectElement>("Checks")
    expect(checksSelect.value).toBe("local")
    u4()
  })
})

describe("validateChain rollback rules", () => {
  it("allows release->rollback, release->prodtest_run->rollback, and standalone always rollback", () => {
    expect(validateChain([
      { kind: "cleanup", config: {} },
      { kind: "release", config: {} },
      { kind: "rollback", config: { trigger: "on_failure" } },
    ])).toEqual([])
    expect(validateChain([
      { kind: "cleanup", config: {} },
      { kind: "release", config: {} },
      { kind: "prodtest_run", config: {} },
      { kind: "rollback", config: { trigger: "on_failure" } },
    ])).toEqual([])
    expect(validateChain([
      { kind: "rollback", config: { trigger: "always", ref: "v1.0.0" } },
    ])).toEqual([])
  })

  it("rejects duplicate, non-trailing, or misplaced on_failure rollback steps", () => {
    expect(validateChain([
      { kind: "rollback", config: { trigger: "always" } },
      { kind: "rollback", config: { trigger: "always" } },
    ]).some((e) => e.includes("At most one 'rollback'"))).toBe(true)
    expect(validateChain([
      { kind: "sync", config: {} },
      { kind: "rollback", config: { trigger: "on_failure" } },
    ]).some((e) => e.includes("immediately follow"))).toBe(true)
    expect(validateChain([
      { kind: "cleanup", config: {} },
      { kind: "release", config: {} },
      { kind: "rollback", config: { trigger: "on_failure" } },
      { kind: "sync", config: {} },
    ]).some((e) => e.includes("last step"))).toBe(true)
  })

  it("matches backend trigger: 'always' placement rules", () => {
    expect(validateChain([
      { kind: "rollback", config: { trigger: "always", ref: "v1.0.0" } },
      { kind: "sync", config: {} },
    ])).toEqual([])
    expect(validateChain([
      { kind: "cleanup", config: {} },
      { kind: "release", config: {} },
      { kind: "rollback", config: { trigger: "always" } },
    ]).length).toBeGreaterThan(0)
  })
})
