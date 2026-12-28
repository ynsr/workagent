import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import { HarnessPicker } from "@/components/HarnessPicker"
import { RunModeSelect, useStartForm } from "@/components/StartForm"
import { act, renderHook } from "@testing-library/react"
import { loadLaunchPrefs, loadStartPrefsByRepo, lookupStartPrefsByRepo, saveLaunchPrefs, saveStartPrefsForRepo } from "@/lib/launchPrefs"
import { buildImmediateMessageActionArgs } from "@/lib/messageRunConfig"

const mockConfig = vi.hoisted(() => ({
  data: {
    default_harness: "agy",
    supported_harnesses: ["agy", "omp"],
    harnesses: [
      { name: "agy", label: "Antigravity (agy-guard)", binary: "agy-guard", available: true },
      { name: "omp", label: "OMP (omp)", binary: "omp", available: true },
    ],
  },
}))

const optionsData = vi.hoisted(() => ({
  data: {
    supported: true,
    models: [{ id: "m1", name: "Model One" }],
    efforts: [{ id: "high", name: "High" }],
    current_model: "m1",
    current_effort: "high",
    warning: "",
  },
}))

vi.mock("@/lib/queries", () => ({
  useConfig: () => ({ data: mockConfig.data }),
}))

vi.mock("@/hooks/useHarnessOptions", () => ({
  useHarnessOptions: () => ({ data: optionsData.data, isPending: false, isError: false }),
}))

function renderWithClient(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  )
}

afterEach(cleanup)

describe("RunModeSelect (issue #412)", () => {
  it("offers only Headless and In terminal (hides Preview and ACP)", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    renderWithClient(<RunModeSelect idPrefix="t" value="headless" onChange={onChange} />)
    expect(screen.getByRole("radio", { name: "Headless" })).toBeInTheDocument()
    expect(screen.getByRole("radio", { name: "In terminal" })).toBeInTheDocument()
    expect(screen.queryByRole("radio", { name: "Preview" })).not.toBeInTheDocument()
    expect(screen.queryByRole("radio", { name: "ACP" })).not.toBeInTheDocument()
    await user.click(screen.getByRole("radio", { name: "In terminal" }))
    expect(onChange).toHaveBeenCalledWith("terminal")
  })

  it("disables In terminal and coerces to headless for Web AI harnesses (supports_bare_terminal=false)", () => {
    const origHarnesses = mockConfig.data.harnesses
    mockConfig.data.harnesses = [
      ...origHarnesses,
      { name: "gmd", label: "Gemini Web", binary: "gmd", available: true, supports_bare_terminal: false } as never,
    ]
    try {
      const onChange = vi.fn()
      renderWithClient(<RunModeSelect idPrefix="t" value="terminal" harness="gmd" onChange={onChange} />)
      expect(screen.getByRole("radio", { name: "In terminal" })).toBeDisabled()
      expect(onChange).toHaveBeenCalledWith("headless")
    } finally {
      mockConfig.data.harnesses = origHarnesses
    }
  })
})

describe("HarnessPicker (issue #112 / #181)", () => {
  it("lists only omp and agy plus default inside popover", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    renderWithClient(<HarnessPicker idPrefix="t" harness="" onHarnessChange={onChange} />)
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    expect(screen.getByRole("radio", { name: "Default (agy)" })).toBeInTheDocument()
    expect(screen.getByRole("radio", { name: "omp" })).toBeInTheDocument()
    expect(screen.getByRole("radio", { name: "agy" })).toBeInTheDocument()
    expect(screen.queryByRole("radio", { name: /claude/i })).not.toBeInTheDocument()
    await user.click(screen.getByRole("radio", { name: "omp" }))
    expect(onChange).toHaveBeenCalledWith("omp")
  })

  it("keeps popover open until both model and effort are chosen, or Escape is pressed", async () => {
    const user = userEvent.setup()
    const onModel = vi.fn()
    const onEffort = vi.fn()
    renderWithClient(
      <HarnessPicker
        idPrefix="t"
        harness="agy"
        model=""
        effort=""
        onHarnessChange={() => {}}
        onModelChange={onModel}
        onEffortChange={onEffort}
      />,
    )
    const trigger = screen.getByRole("button", { name: /^Harness, model, and effort/ })
    await user.click(trigger)
    expect(screen.getByRole("option", { name: "Model One" })).toBeInTheDocument()
    await user.click(screen.getByRole("option", { name: "Model One" }))
    expect(onModel).toHaveBeenCalledWith("m1")
    // Still open after picking only Model.
    expect(trigger).toHaveAttribute("aria-expanded", "true")

    await user.click(screen.getByRole("button", { name: /Effort/ }))
    await user.click(screen.getByRole("option", { name: "High" }))
    expect(onEffort).toHaveBeenCalledWith("high")
    // Closes once both Model and Effort have been chosen.
    expect(trigger).toHaveAttribute("aria-expanded", "false")

    // Reverse order: Effort first stays open, then Model closes.
    await user.click(trigger)
    await user.click(screen.getByRole("button", { name: /Effort/ }))
    await user.click(screen.getByRole("option", { name: "High" }))
    expect(trigger).toHaveAttribute("aria-expanded", "true")
    await user.click(screen.getByRole("option", { name: "Model One" }))
    expect(trigger).toHaveAttribute("aria-expanded", "false")

    // Escape closes without requiring both.
    await user.click(trigger)
    expect(trigger).toHaveAttribute("aria-expanded", "true")
    await user.keyboard("{Escape}")
    expect(trigger).toHaveAttribute("aria-expanded", "false")
  })
})

describe("UI drift fixes (#128)", () => {
  it("persists and loads model/effort in launch prefs", () => {
    const prefs = loadLaunchPrefs()
    saveLaunchPrefs({
      ...prefs,
      start: { ...prefs.start, model: "gemini-pro", effort: "high" },
    })
    const reloaded = loadLaunchPrefs()
    expect(reloaded.start.model).toBe("gemini-pro")
    expect(reloaded.start.effort).toBe("high")
  })

  it("sticks Start base/action/run-mode per repo and coerces legacy preview/acp (issue #114 / #412)", () => {
    saveStartPrefsForRepo("proj-a", { runMode: "terminal", startAction: "plan", base: "develop" })
    saveStartPrefsForRepo("proj-b", { runMode: "headless", startAction: "implement", base: "main" })
    const all = loadStartPrefsByRepo()
    expect(all["proj-a"]).toEqual({ runMode: "terminal", startAction: "plan", base: "develop" })
    expect(all["proj-b"]).toEqual({ runMode: "headless", startAction: "implement", base: "main" })
    // Corrupt entries are dropped, legacy preview/acp coerce to headless, valid ones survive.
    localStorage.setItem(
      "launch.startByRepo.v1",
      JSON.stringify({
        ok: all["proj-a"],
        legacyAcp: { runMode: "acp", startAction: "plan", base: "develop" },
        legacyPreview: { runMode: "preview", startAction: "implement", base: "main" },
        bad: { runMode: "nope" },
      }),
    )
    expect(loadStartPrefsByRepo()).toEqual({
      ok: { runMode: "terminal", startAction: "plan", base: "develop" },
      legacyAcp: { runMode: "headless", startAction: "plan", base: "develop" },
      legacyPreview: { runMode: "headless", startAction: "implement", base: "main" },
    })
  })
  it("looks up saved per-repo prefs case-insensitively (issue #114)", () => {
    localStorage.clear()
    saveStartPrefsForRepo("Proj-A", { runMode: "terminal", startAction: "plan", base: "develop" })
    expect(lookupStartPrefsByRepo("proj-a")[1]).toEqual({ runMode: "terminal", startAction: "plan", base: "develop" })
    // Saving under a different case reuses the stored key (no dup entries).
    saveStartPrefsForRepo("PROJ-a", { runMode: "headless", startAction: "implement", base: "main" })
    expect(Object.keys(loadStartPrefsByRepo())).toEqual(["Proj-A"])
    expect(lookupStartPrefsByRepo("proj-a")[1]?.base).toBe("main")
  })

  it("useStartForm reloads saved prefs on repo pick and prunes stale related (issue #114)", () => {
    localStorage.clear()
    saveStartPrefsForRepo("proj-a", { runMode: "terminal", startAction: "plan", base: "develop" })
    const { result } = renderHook(() => useStartForm({ ref: "IPG-1", relatedRepos: ["proj-a", "other"] }))
    act(() => {
      result.current.update("repo", "proj-a")
    })
    expect(result.current.form.repo).toBe("proj-a")
    expect(result.current.form.runMode).toBe("terminal")
    expect(result.current.form.startAction).toBe("plan")
    expect(result.current.form.base).toBe("develop")
    // Stale self-selection pruned in the same update.
    expect(result.current.form.relatedRepos).toEqual(["other"])
  })
  it("buildImmediateMessageActionArgs forwards runMode, harness, model, and effort", () => {
    const args = buildImmediateMessageActionArgs("triage", "m-1", {
      runMode: "headless",
      harness: "omp",
      model: "m1",
      effort: "high",
    })
    expect(args).toContain("--launch")
    expect(args).toContain("--harness")
    expect(args).toContain("omp")
    expect(args).toContain("--model")
    expect(args).toContain("m1")
    expect(args).toContain("--effort")
    expect(args).toContain("high")
  })
})
