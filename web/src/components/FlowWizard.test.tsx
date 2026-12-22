import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import userEvent from "@testing-library/user-event"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { describe, expect, it, vi } from "vitest"
import { FlowWizard } from "@/components/FlowWizard"
import * as flowExecution from "@/lib/flowExecution"
import { api, type FlowTemplateRow } from "@/lib/api"

const { mutateAsync } = vi.hoisted(() => ({ mutateAsync: vi.fn(() => Promise.resolve({ run_id: "run-1" })) }))
vi.mock("@/lib/queries", () => ({
  queryKeys: { harnessOptions: (name: string) => ["harnesses", "options", name] },
  useActions: () => ({
    data: { actions: [{ label: "lint", name: "Lint" }, { label: "typecheck", name: "Typecheck" }] },
  }),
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
  useCreateRun: () => ({ mutateAsync }),
  useRepos: () => ({
    data: [
      { name: "proj", path: "/repos/proj" },
      { name: "gemdelegate", path: "/repos/gemdelegate" },
    ],
  }),
}))

const TEMPLATE = {
  name: "ship",
  label: "ship",
  steps: [
    { kind: "start", config: { repo: "proj" } },
    { kind: "action", config: {}, action_label: "lint" },
  ],
} as unknown as FlowTemplateRow

function renderWizard(template: FlowTemplateRow = TEMPLATE, refs: string[] = ["jira:IPG-1"], onClose: () => void = vi.fn()) {
  const client = new QueryClient()
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <FlowWizard template={template} refs={refs} onClose={onClose} />
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe("FlowWizard", () => {
  it("populates the custom-action dropdown from useActions", () => {
    renderWizard()
    expect(screen.getByRole("option", { name: "Lint (lint)" })).toBeInTheDocument()
    expect(screen.getByRole("option", { name: "Typecheck (typecheck)" })).toBeInTheDocument()
  })
})

describe("FlowWizard footer groups", () => {
  it("renders Save, Save as, Reset buttons alongside Run flow", () => {
    renderWizard()
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Save as" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Reset" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Run flow" })).toBeInTheDocument()
  })
})

describe("FlowWizard run", () => {
  it("closes the modal before the sequential queue settles", async () => {
    // Block the queue in `awaitRunSettled` so the test can observe close
    // order: with the old await-then-close code this times out instead.
    const spy = vi.spyOn(flowExecution, "awaitRunSettled").mockImplementation(() => {
      let resolve!: (value: boolean) => void
      const promise = new Promise<boolean>((r) => { resolve = r })
      const t = globalThis.setTimeout(() => resolve(true), 5000)
      return promise.finally(() => globalThis.clearTimeout(t))
    })
    try {
      const onClose = vi.fn()
      renderWizard(TEMPLATE, ["jira:IPG-1"], onClose)
      fireEvent.click(screen.getByRole("button", { name: "Run flow" }))
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
    } finally {
      spy.mockRestore()
    }
  })
})
describe("FlowWizard copy & clipboard import", () => {
  it("does not render a Fresh checkbox", () => {
    const { unmount } = renderWizard()
    expect(screen.queryByText("Fresh", { selector: "label" })).not.toBeInTheDocument()
    unmount()
  })

  it("copies the equivalent workagent flow run command", async () => {
    cleanup()
    const writeText = vi.fn(() => Promise.resolve(undefined))
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText, readText: vi.fn(() => Promise.resolve("")) },
      configurable: true,
    })
    const { unmount } = renderWizard()
    await userEvent.click(screen.getByRole("button", { name: "Copy command" }))
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1))
    expect(writeText).toHaveBeenCalledWith("workagent flow run ship jira:IPG-1")
    unmount()
  })

  it("imports a pasted workagent flow run command from clipboard", async () => {
    mutateAsync.mockClear()
    cleanup()
    const readText = vi.fn(() =>
      Promise.resolve(
        `workagent flow run ship jira:IMPORTED-9 --harness omp --model m-imp --effort high --steps '[{"kind":"start","config":{"repo":"gemdelegate"}}]'`,
      ),
    )
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn(() => Promise.resolve(undefined)), readText },
      configurable: true,
    })
    const { unmount } = renderWizard()
    await userEvent.click(screen.getByRole("button", { name: "Paste command" }))
    await waitFor(() => expect(screen.getByText("jira:IMPORTED-9")).toBeInTheDocument())
    await userEvent.click(screen.getByRole("button", { name: "Run flow" }))
    await waitFor(() => expect(mutateAsync).toHaveBeenCalled())
    const flowCall = mutateAsync.mock.calls.find(
      (c) => (c as unknown as [{ args: string[] }])[0].args[0] === "run",
    ) as unknown as [{ args: string[] }] | undefined
    expect(flowCall).toBeTruthy()
    expect(flowCall![0].args).toEqual([
      "run",
      "ship",
      "jira:IMPORTED-9",
      "--harness",
      "omp",
      "--model",
      "m-imp",
      "--effort",
      "high",
      "--steps",
      JSON.stringify([{ kind: "start", config: { repo: "gemdelegate" } }]),
    ])
    unmount()
  })

  it("resets locally edited steps when pasting a same-template command without --steps", async () => {
    mutateAsync.mockClear()
    cleanup()
    const readText = vi.fn(() => Promise.resolve("workagent flow run ship jira:RESET-1"))
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn(() => Promise.resolve(undefined)), readText },
      configurable: true,
    })
    const { unmount } = renderWizard()
    // Locally edit the start step (toggle Plan mode) so working steps diverge from template defaults
    await userEvent.click(screen.getByLabelText(/Plan mode/))
    expect(screen.getByRole("button", { name: "Reset" })).toBeEnabled()
    // Paste a same-template command without --steps: should reset working steps to template defaults
    await userEvent.click(screen.getByRole("button", { name: "Paste command" }))
    await waitFor(() => expect(screen.getByText("jira:RESET-1")).toBeInTheDocument())
    await userEvent.click(screen.getByRole("button", { name: "Run flow" }))
    await waitFor(() => expect(mutateAsync).toHaveBeenCalled())
    const flowCall = mutateAsync.mock.calls.find(
      (c) => (c as unknown as [{ args: string[] }])[0].args[0] === "run",
    ) as unknown as [{ args: string[] }] | undefined
    expect(flowCall).toBeTruthy()
    expect(flowCall![0].args).toEqual(["run", "ship", "jira:RESET-1"])
    unmount()
  })
})
describe("FlowWizard fan-out summary", () => {
  it("announces concurrent fan-out for all-parallel multi-worktree chains", () => {
    const template = {
      ...TEMPLATE,
      steps: [
        { kind: "start", config: { repo: "proj" } },
        { kind: "review", config: {}, execution_mode: "parallel" },
      ],
    } as unknown as FlowTemplateRow
    const { unmount } = renderWizard(template, ["a", "b"])
    expect(screen.getByText(/Runs on 2 worktrees fan out at once/)).toBeInTheDocument()
    unmount()
  })

  it("hides the fan-out summary for a single worktree", () => {
    const { unmount } = renderWizard()
    expect(screen.queryByText(/Runs on \d+ worktrees/)).not.toBeInTheDocument()
    unmount()
  })
})

describe("FlowWizard start step constraints", () => {
  it("enables Run flow for two start steps and a start step after sync", () => {
    const template = {
      ...TEMPLATE,
      steps: [
        { kind: "sync", config: {} },
        { kind: "start", config: { repo: "proj" } },
        { kind: "start", config: { repo: "proj", plan: true } },
      ],
    } as unknown as FlowTemplateRow
    const { unmount } = renderWizard(template)
    expect(screen.getByRole("button", { name: "Run flow" })).toBeEnabled()
    expect(screen.queryByText(/At most one 'start'/)).not.toBeInTheDocument()
    expect(screen.queryByText(/'start' must be the first step/)).not.toBeInTheDocument()
    unmount()
  })

  it("forwards both start steps and their plan config to the run", async () => {
    mutateAsync.mockClear()
    cleanup()
    const template = {
      ...TEMPLATE,
      steps: [
        { kind: "sync", config: {} },
        { kind: "start", config: { repo: "proj" } },
        { kind: "start", config: { repo: "proj", plan: true } },
      ],
    } as unknown as FlowTemplateRow
    const { unmount } = renderWizard(template)
    const planBoxes = screen.getAllByLabelText(/Plan mode/)
    await userEvent.click(planBoxes[0]!)
    await userEvent.click(screen.getByRole("button", { name: "Run flow" }))
    await waitFor(() => expect(mutateAsync).toHaveBeenCalled())
    const [payload] = mutateAsync.mock.calls.at(-1) as unknown as [{ args: string[] }]
    const at = payload.args.indexOf("--steps")
    expect(at).toBeGreaterThan(-1)
    const steps = JSON.parse(payload.args[at + 1] ?? "[]") as { kind: string; config: Record<string, unknown> }[]
    expect(steps.map((s) => s.kind)).toEqual(["sync", "start", "start"])
    expect(steps[1]?.config).toEqual({ repo: "proj", plan: true })
    expect(steps[2]?.config).toEqual({ repo: "proj", plan: true })
    unmount()
  })

  it("forwards top-level harness selection to flow run args", async () => {
    mutateAsync.mockClear()
    cleanup()
    const user = userEvent.setup()
    const { unmount } = renderWizard()
    const moreTrigger = screen.getByRole("button", { name: /More options/i })
    expect(moreTrigger).toHaveAttribute("aria-expanded", "false")
    expect(moreTrigger).toHaveTextContent("Template default")
    await user.click(moreTrigger)
    await user.click(screen.getAllByRole("button", { name: /^Harness, model, and effort/ })[0]!)
    expect(screen.getByRole("radio", { name: "Use template / default" })).toBeInTheDocument()
    await user.click(screen.getByRole("radio", { name: "omp" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Run flow" }))
    await waitFor(() => expect(mutateAsync).toHaveBeenCalled())
    expect(mutateAsync).toHaveBeenCalledWith({
      command: "flow",
      args: ["run", "ship", "jira:IPG-1", "--harness", "omp"],
      confirm: true,
    })
    expect(mutateAsync).toHaveBeenCalledWith({
      command: "flow",
      args: ["template", "update", "ship", "--harness", "omp", "--model", "", "--effort", "", "--yes"],
      confirm: false,
    })
    unmount()
  })

  it("seeds harness, model, and effort from template defaults", async () => {
    cleanup()
    const user = userEvent.setup()
    const tpl = {
      ...TEMPLATE,
      default_harness: "omp",
      default_model: "m1",
      default_effort: "high",
    } as unknown as FlowTemplateRow
    const { unmount } = renderWizard(tpl)
    const moreTrigger = screen.getByRole("button", { name: /More options/i })
    expect(moreTrigger).toHaveTextContent("omp · m1 · high")
    await user.click(moreTrigger)
    const trigger = screen.getAllByRole("button", { name: /^Harness, model, and effort/ })[0]!
    expect(trigger).toHaveTextContent("omp · m1 · high")
    unmount()
  })

  it("shows Flow Default on steps and updates its hint when flow-level harness changes", async () => {
    cleanup()
    const user = userEvent.setup()
    const tpl = {
      ...TEMPLATE,
      default_harness: "omp",
      default_model: "m1",
      default_effort: "high",
      steps: [{ kind: "sync", config: { use_flow_default: true } }],
    } as unknown as FlowTemplateRow
    const { unmount } = renderWizard(tpl)
    const moreTrigger = screen.getByRole("button", { name: /More options/i })
    expect(moreTrigger).toHaveTextContent("omp · m1 · high")
    await user.click(moreTrigger)
    const triggers = screen.getAllByRole("button", { name: /^Harness, model, and effort/ })
    expect(triggers[0]).toHaveTextContent("omp · m1 · high")
    expect(triggers[1]).toHaveTextContent("Flow Default")

    await user.click(triggers[1]!)
    const fdOpt = screen.getByRole("option", { name: /Flow Default/ })
    expect(fdOpt).toHaveAttribute("aria-selected", "true")
    expect(fdOpt).toHaveTextContent("omp · m1 · high")
    unmount()
  })

  it("auto-detects and overrides a mismatched template repo from /api/default-repo", async () => {
    mutateAsync.mockClear()
    cleanup()
    const spy = vi.spyOn(api, "defaultRepo").mockResolvedValue({
      ref: "https://github.com/ynsr/gemdelegate/issues/11",
      repo: "/repos/gemdelegate",
      repos: ["/repos/gemdelegate"],
    })
    try {
      const { unmount } = renderWizard(TEMPLATE, ["https://github.com/ynsr/gemdelegate/issues/11"])
      await waitFor(() => expect(spy).toHaveBeenCalledWith("https://github.com/ynsr/gemdelegate/issues/11"))
      // Auto-detected repo should not mark the template dirty (Save/Reset stay disabled)
      expect(screen.getByRole("button", { name: "Save" })).toBeDisabled()
      expect(screen.getByRole("button", { name: "Reset" })).toBeDisabled()
      await userEvent.click(screen.getByRole("button", { name: "Run flow" }))
      await waitFor(() => expect(mutateAsync).toHaveBeenCalled())
      const [payload] = mutateAsync.mock.calls.at(-1) as unknown as [{ args: string[] }]
      const at = payload.args.indexOf("--steps")
      expect(at).toBeGreaterThan(-1)
      const steps = JSON.parse(payload.args[at + 1] ?? "[]") as { kind: string; config: Record<string, unknown> }[]
      expect(steps[0]?.config?.repo).toBe("gemdelegate")
      expect(spy).toHaveBeenCalledTimes(1)
      unmount()
    } finally {
      spy.mockRestore()
    }
  })

  it("enables Run flow when template start step omits repo and defaultRepo resolves one", async () => {
    cleanup()
    const spy = vi.spyOn(api, "defaultRepo").mockResolvedValue({
      ref: "https://github.com/ynsr/gemdelegate/issues/11",
      repo: "/repos/gemdelegate",
      repos: ["/repos/gemdelegate"],
    })
    try {
      const tpl = {
        ...TEMPLATE,
        steps: [{ kind: "start", config: {} }],
      } as unknown as FlowTemplateRow
      const { unmount } = renderWizard(tpl, ["https://github.com/ynsr/gemdelegate/issues/11"])
      await waitFor(() => expect(screen.getByRole("button", { name: "Run flow" })).toBeEnabled())
      unmount()
    } finally {
      spy.mockRestore()
    }
  })
})

describe("FlowWizard Save as ActionDialog (issue #308)", () => {
  it("opens Save as template dialog without calling window.prompt and submits template add", async () => {
    mutateAsync.mockClear()
    cleanup()
    const promptSpy = vi.spyOn(window, "prompt").mockImplementation(() => {
      throw new Error("window.prompt must not be called")
    })
    const user = userEvent.setup()
    try {
      const { unmount } = renderWizard()
      await user.click(screen.getByRole("button", { name: "Save as" }))
      expect(await screen.findByRole("heading", { name: "Save as template" })).toBeInTheDocument()
      expect(promptSpy).not.toHaveBeenCalled()

      const nameInput = screen.getByLabelText("Template name")
      const labelInput = screen.getByLabelText("Template label")
      expect(nameInput).toHaveValue("ship (copy)")
      expect(labelInput).toHaveValue("ship_copy")

      // Editing name auto-syncs label until label is edited manually
      await user.clear(nameInput)
      await user.type(nameInput, "Fast Ship")
      expect(labelInput).toHaveValue("fast_ship")

      await user.clear(labelInput)
      await user.type(labelInput, "custom_label")
      await user.type(nameInput, " V2")
      expect(labelInput).toHaveValue("custom_label")

      await user.click(screen.getByRole("button", { name: "Save template" }))
      await waitFor(() => {
        expect(mutateAsync).toHaveBeenCalledWith({
          command: "flow",
          args: [
            "template",
            "add",
            "--name",
            "Fast Ship V2",
            "--label",
            "custom_label",
            "--steps",
            JSON.stringify(TEMPLATE.steps),
            "--yes",
          ],
          confirm: false,
        })
      })
      await waitFor(() => {
        expect(screen.queryByRole("heading", { name: "Save as template" })).not.toBeInTheDocument()
      })
      unmount()
    } finally {
      promptSpy.mockRestore()
    }
  })

  it("closes only the Save as dialog on Cancel without submitting", async () => {
    mutateAsync.mockClear()
    cleanup()
    const user = userEvent.setup()
    const { unmount } = renderWizard()
    await user.click(screen.getByRole("button", { name: "Save as" }))
    expect(await screen.findByRole("heading", { name: "Save as template" })).toBeInTheDocument()

    const cancelButtons = screen.getAllByRole("button", { name: "Cancel" })
    await user.click(cancelButtons[cancelButtons.length - 1]!)
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: "Save as template" })).not.toBeInTheDocument()
    })
    expect(screen.getByRole("heading", { name: "Run flow ship" })).toBeInTheDocument()
    expect(mutateAsync).not.toHaveBeenCalled()
    unmount()
  })
})
