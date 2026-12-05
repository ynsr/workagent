import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"
import { HarnessPicker } from "@/components/HarnessPicker"

const mockConfig = vi.hoisted(() => ({
  data: {
    default_harness: "agy",
    supported_harnesses: ["agy", "omp"],
    harnesses: [
      { name: "agy", label: "Antigravity (agy-guard)", binary: "agy-guard", available: true },
      { name: "omp", label: "OMP (omp)", binary: "omp", available: false },
    ],
  },
}))

const mockOptions = vi.hoisted(() => ({
  data: {
    supported: true,
    models: [
      { id: "claude-sonnet-5.5", name: "Claude Sonnet 5.5" },
      { id: "gemini-4-hydrogen", name: "Gemini 4 Hydrogen" },
    ],
    efforts: [
      { id: "low", name: "Low" },
      { id: "medium", name: "Medium" },
      { id: "high", name: "High" },
    ],
    current_model: "claude-sonnet-5.5",
    current_effort: "medium",
    warning: "",
  },
  isPending: false,
  isError: false,
}))

vi.mock("@/lib/queries", () => ({
  useConfig: () => ({ data: mockConfig.data }),
}))

vi.mock("@/hooks/useHarnessOptions", () => ({
  useHarnessOptions: () => mockOptions,
}))

function renderPicker(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

afterEach(cleanup)

describe("HarnessPicker", () => {
  it("formats compact trigger with active harness, model, and effort", () => {
    renderPicker(
      <HarnessPicker
        idPrefix="p"
        harness="agy"
        model="claude-sonnet-5.5"
        effort="medium"
        onHarnessChange={vi.fn()}
      />,
    )
    expect(
      screen.getByRole("button", { name: "Harness, model, and effort: agy · Claude Sonnet 5.5 · Medium" }),
    ).toHaveTextContent("agy · Claude Sonnet 5.5 · Medium")
  })

  it("shows missing harness tooltip and calls onHarnessChange on harness switch", async () => {
    const user = userEvent.setup()
    const onHarness = vi.fn()
    renderPicker(
      <HarnessPicker
        idPrefix="p"
        harness=""
        model="claude-sonnet-5.5"
        effort="medium"
        onHarnessChange={onHarness}
      />,
    )
    const trigger = screen.getByRole("button", { name: /^Harness, model, and effort/ })
    expect(trigger).toHaveTextContent("Default (agy) · Claude Sonnet 5.5 · Medium")

    await user.click(trigger)
    const ompRadio = screen.getByRole("radio", { name: "omp (missing)" })
    expect(ompRadio).not.toHaveAttribute("title")
    ompRadio.focus()
    const tooltip = await screen.findByRole("tooltip")
    expect(tooltip).toHaveTextContent("omp not found on PATH")
    expect(ompRadio).toHaveAttribute("aria-describedby", tooltip.id)
    await user.click(ompRadio)
    expect(onHarness).toHaveBeenCalledWith("omp")
  })

  it("filters models with search input and supports keyboard navigation", async () => {
    const user = userEvent.setup()
    const onModel = vi.fn()
    renderPicker(
      <HarnessPicker
        idPrefix="p"
        harness="agy"
        onHarnessChange={vi.fn()}
        onModelChange={onModel}
      />,
    )
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    const search = screen.getByLabelText("Search models")
    await user.type(search, "gemini")

    expect(screen.queryByRole("option", { name: /Claude Sonnet/ })).not.toBeInTheDocument()
    expect(screen.getByRole("option", { name: "Gemini 4 Hydrogen" })).toBeInTheDocument()

    await user.keyboard("{Enter}")
    expect(onModel).toHaveBeenCalledWith("gemini-4-hydrogen")
  })

  it("shows empty search message and supports progressive disclosure for effort", async () => {
    const user = userEvent.setup()
    const onEffort = vi.fn()
    renderPicker(
      <HarnessPicker
        idPrefix="p"
        harness="agy"
        onHarnessChange={vi.fn()}
        onEffortChange={onEffort}
      />,
    )
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.type(screen.getByLabelText("Search models"), "nonexistent")
    expect(screen.getByText("No matching models")).toBeInTheDocument()

    expect(screen.queryByRole("listbox", { name: "Effort options" })).not.toBeInTheDocument()
    const effortRow = screen.getByRole("button", { name: "Effort" })
    await user.click(effortRow)
    expect(screen.getByRole("listbox", { name: "Effort options" })).toBeInTheDocument()
    await user.click(screen.getByRole("option", { name: "High" }))
    expect(onEffort).toHaveBeenCalledWith("high")
  })

  it("supports harnessOnly mode without model/effort sections", async () => {
    const user = userEvent.setup()
    const onHarness = vi.fn()
    renderPicker(
      <HarnessPicker
        idPrefix="s"
        harness="agy"
        allowDefault={false}
        harnessOnly
        onHarnessChange={onHarness}
      />,
    )
    const trigger = screen.getByRole("button", { name: "Harness: agy" })
    expect(trigger).toHaveTextContent("agy")
    await user.click(trigger)
    expect(screen.queryByLabelText("Search models")).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Effort" })).not.toBeInTheDocument()
    await user.click(screen.getByRole("radio", { name: "omp (missing)" }))
    expect(onHarness).toHaveBeenCalledWith("omp")
  })

  it("wires aria-activedescendant, scrolls active option into view, and clamps activeIdx when models shrink", async () => {
    const user = userEvent.setup()
    const onModel = vi.fn()
    const scrollSpy = vi.fn()
    Element.prototype.scrollIntoView = scrollSpy

    const { rerender } = renderPicker(
      <HarnessPicker
        idPrefix="k"
        harness="agy"
        onHarnessChange={vi.fn()}
        onModelChange={onModel}
      />,
    )
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    const search = screen.getByLabelText("Search models")
    await user.click(search)
    await user.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}")
    const activeId = search.getAttribute("aria-activedescendant")
    expect(activeId).toBeTruthy()
    expect(document.getElementById(activeId!)).toHaveTextContent("Gemini 4 Hydrogen")
    expect(scrollSpy).toHaveBeenCalledWith({ block: "nearest" })

    // Shrink the models list asynchronously without changing search
    const prevModels = mockOptions.data.models
    mockOptions.data = { ...mockOptions.data, models: [{ id: "claude-sonnet-5.5", name: "Claude Sonnet 5.5" }] }
    try {
      rerender(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <HarnessPicker
            idPrefix="k"
            harness="agy"
            onHarnessChange={vi.fn()}
            onModelChange={onModel}
          />
        </QueryClientProvider>,
      )
      await user.keyboard("{Enter}")
      expect(onModel).toHaveBeenCalledWith("claude-sonnet-5.5")
    } finally {
      mockOptions.data = { ...mockOptions.data, models: prevModels }
    }
  })

  it("disables Effort and clears selected effort when model does not support effort levels", async () => {
    const user = userEvent.setup()
    const onModel = vi.fn()
    const onEffort = vi.fn()
    const prevData = mockOptions.data
    mockOptions.data = {
      ...prevData,
      models: [
        ...prevData.models,
        { id: "gemini-pro-orchestrator-neon", name: "Orchestrator (Neon)" },
      ],
      model_efforts: {
        "gemini-pro-orchestrator-neon": [],
      },
    } as typeof prevData & { model_efforts: Record<string, Array<{ id: string; name: string }>> }
    try {
      const { rerender } = renderPicker(
        <HarnessPicker
          idPrefix="e"
          harness="agy"
          model="claude-sonnet-5.5"
          effort="medium"
          onHarnessChange={vi.fn()}
          onModelChange={onModel}
          onEffortChange={onEffort}
        />,
      )
      await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
      await user.click(screen.getByRole("option", { name: "Orchestrator (Neon)" }))
      expect(onModel).toHaveBeenCalledWith("gemini-pro-orchestrator-neon")
      expect(onEffort).toHaveBeenCalledWith("")

      rerender(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <HarnessPicker
            idPrefix="e"
            harness="agy"
            model="gemini-pro-orchestrator-neon"
            effort=""
            onHarnessChange={vi.fn()}
            onModelChange={onModel}
            onEffortChange={onEffort}
          />
        </QueryClientProvider>,
      )
      await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
      const effortRow = screen.getByLabelText("Effort")
      expect(effortRow).toHaveAttribute("aria-disabled", "true")
      expect(effortRow).toHaveTextContent("Not supported")
    } finally {
      mockOptions.data = prevData
    }
  })

  it("auto-closes popover on model pick when efforts are empty", async () => {
    const user = userEvent.setup()
    const onModel = vi.fn()
    const prevEfforts = mockOptions.data.efforts
    mockOptions.data = { ...mockOptions.data, efforts: [] }
    try {
      renderPicker(
        <HarnessPicker
          idPrefix="noeff"
          harness="agy"
          onHarnessChange={vi.fn()}
          onModelChange={onModel}
        />,
      )
      const trigger = screen.getByRole("button", { name: /^Harness, model, and effort/ })
      await user.click(trigger)
      expect(trigger).toHaveAttribute("aria-expanded", "true")
      await user.click(screen.getByRole("option", { name: /Claude Sonnet 5.5/ }))
      expect(onModel).toHaveBeenCalledWith("claude-sonnet-5.5")
      expect(trigger).toHaveAttribute("aria-expanded", "false")
    } finally {
      mockOptions.data = { ...mockOptions.data, efforts: prevEfforts }
    }
  })

  it("supports Flow Default option when allowFlowDefault is enabled", async () => {
    const user = userEvent.setup()
    const onFlowDefault = vi.fn()
    const onHarness = vi.fn()
    const onModel = vi.fn()

    const { rerender } = renderPicker(
      <HarnessPicker
        idPrefix="fd"
        harness=""
        allowFlowDefault
        useFlowDefault
        flowDefaultHint="omp · claude-sonnet · high"
        onFlowDefaultChange={onFlowDefault}
        onHarnessChange={onHarness}
        onModelChange={onModel}
      />,
    )

    const trigger = screen.getByRole("button", { name: "Harness, model, and effort: Flow Default" })
    expect(trigger).toHaveTextContent("Flow Default")

    await user.click(trigger)
    const flowDefaultOption = screen.getByRole("option", { name: /Flow Default/ })
    expect(flowDefaultOption).toHaveAttribute("aria-selected", "true")
    expect(flowDefaultOption).toHaveTextContent("omp · claude-sonnet · high")

    // Clicking a model while in Flow Default forwards model selection
    await user.click(screen.getByRole("option", { name: "Gemini 4 Hydrogen" }))
    expect(onModel).toHaveBeenCalledWith("gemini-4-hydrogen")

    // Re-render with explicit model (not Flow Default), then click Flow Default to revert
    rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <HarnessPicker
          idPrefix="fd"
          harness="agy"
          model="gemini-4-hydrogen"
          allowFlowDefault
          useFlowDefault={false}
          onFlowDefaultChange={onFlowDefault}
          onHarnessChange={onHarness}
          onModelChange={onModel}
        />
      </QueryClientProvider>,
    )
    const trigger2 = screen.getByRole("button", { name: /^Harness, model, and effort/ })
    expect(trigger2).toHaveTextContent("agy · Gemini 4 Hydrogen · Default")
    // Popover remained open after model pick (efforts available); Flow Default is now unselected
    const fdOpt2 = screen.getByRole("option", { name: /Flow Default/ })
    expect(fdOpt2).toHaveAttribute("aria-selected", "false")
    await user.click(fdOpt2)
    expect(onFlowDefault).toHaveBeenCalledWith(true)
    expect(trigger2).toHaveAttribute("aria-expanded", "false")
  })

  it("omits Flow Default option when allowFlowDefault is not enabled", async () => {
    const user = userEvent.setup()
    renderPicker(
      <HarnessPicker
        idPrefix="nofd"
        harness="agy"
        onHarnessChange={vi.fn()}
      />,
    )
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    expect(screen.queryByRole("option", { name: /Flow Default/ })).not.toBeInTheDocument()
  })

  it("supports selecting No model and No effort options", async () => {
    const user = userEvent.setup()
    const onModel = vi.fn()
    const onEffort = vi.fn()
    renderPicker(
      <HarnessPicker
        idPrefix="none-opt"
        harness="agy"
        model="no-model"
        effort="no-effort"
        onHarnessChange={vi.fn()}
        onModelChange={onModel}
        onEffortChange={onEffort}
      />,
    )
    const trigger = screen.getByRole("button", { name: /^Harness, model, and effort/ })
    expect(trigger).toHaveTextContent("agy · No model · No effort")

    await user.click(trigger)
    await user.click(screen.getByRole("option", { name: "No model" }))
    expect(onModel).toHaveBeenCalledWith("no-model")

    await user.click(screen.getByRole("button", { name: "Effort" }))
    await user.click(screen.getByRole("option", { name: "No effort" }))
    expect(onEffort).toHaveBeenCalledWith("no-effort")
  })
})
