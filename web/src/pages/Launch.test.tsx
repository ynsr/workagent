import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ConfirmProvider } from "@/lib/confirm"
import { Launch } from "@/pages/Launch"

const {
  mutateAsync,
  startOrchestratorAsync,
  resumeOrchestratorPtyAsync,
  openPtyMock,
  toastSuccessMock,
  toastErrorMock,
  mockConfig,
} = vi.hoisted(() => ({
  mutateAsync: vi.fn(() => Promise.resolve({ run_id: "run-1" })),
  startOrchestratorAsync: vi.fn(),
  resumeOrchestratorPtyAsync: vi.fn(),
  openPtyMock: vi.fn(),
  toastSuccessMock: vi.fn(),
  toastErrorMock: vi.fn(),
  mockConfig: {
    default_harness: "agy",
    auto_orchestrator_harness: "",
    supported_harnesses: ["agy", "gmd", "omp"],
    harnesses: [
      { name: "agy", label: "Antigravity (agy-guard)", binary: "agy-guard", available: true },
      { name: "gmd", label: "Gemini Web", binary: "gmd", available: true },
      { name: "omp", label: "OMP (omp)", binary: "omp", available: true },
    ],
  },
}))

vi.mock("sonner", () => ({
  toast: {
    success: toastSuccessMock,
    error: toastErrorMock,
    info: vi.fn(),
    warning: vi.fn(),
  },
}))

vi.mock("@/lib/ptyDrawer", () => ({
  usePtyDrawer: () => ({ activePtyId: null, openPty: openPtyMock, closePty: vi.fn() }),
}))

vi.mock("@/lib/queries", () => ({
  queryKeys: { issues: () => ["issues"], harnessOptions: (name: string) => ["harnesses", "options", name] },
  useConfig: () => ({ data: mockConfig }),
  useCreateRun: () => ({ mutateAsync }),
  useStartOrchestrator: () => ({ mutateAsync: startOrchestratorAsync, isPending: false }),
  useResumeOrchestratorPty: () => ({ mutateAsync: resumeOrchestratorPtyAsync, isPending: false }),
  useFlowTemplates: () => ({ data: { templates: [] } }),
  useLinks: () => ({ data: { trackers: {}, worktrees: { "jira:IPG-1": { repo: "proj" } } } }),
  useRepos: () => ({ data: [{ name: "proj", path: "/repos/proj" }, { name: "workagent", path: "/repos/workagent" }] }),
}))

function renderLaunch(initialEntry = "/launch") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <QueryClientProvider client={client}>
        <ConfirmProvider>
          <Launch />
        </ConfirmProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  localStorage.clear()
  mutateAsync.mockClear()
  startOrchestratorAsync.mockReset()
  resumeOrchestratorPtyAsync.mockReset()
  openPtyMock.mockClear()
  toastSuccessMock.mockClear()
  toastErrorMock.mockClear()
  mockConfig.auto_orchestrator_harness = ""
})

afterEach(() => {
  cleanup()
})

describe("Launch harness integration", () => {
  it("renders dynamic headless warning banner for agy vs omp", async () => {
    const user = userEvent.setup()
    renderLaunch("/launch?mode=start")

    await user.click(screen.getByRole("radio", { name: "Headless" }))
    expect(screen.getByText("agy-guard --dangerously-skip-permissions -p=…")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "omp" }))
    expect(screen.getByText("omp -p --auto-approve")).toBeInTheDocument()

    await user.click(screen.getByRole("radio", { name: "Default (agy)" }))
    expect(screen.getByText("agy-guard --dangerously-skip-permissions -p=…")).toBeInTheDocument()
  })

  it("emits --harness on sync launch", async () => {
    const user = userEvent.setup()
    renderLaunch("/launch?mode=sync&ref=jira%3AIPG-1")

    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "omp" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Launch Sync" }))
    await user.click(screen.getByRole("button", { name: "Launch" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "sync",
      args: ["jira:IPG-1", "--harness", "omp"],
      confirm: true,
    })
  })

  it("emits --harness on adhoc launch", async () => {
    const user = userEvent.setup()
    renderLaunch("/launch?mode=adhoc")

    await user.type(screen.getByLabelText("Worktree refs (one per line)"), "jira:IPG-1")
    await user.type(screen.getByLabelText(/^Prompt/, { selector: "textarea" }), "summarize")
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "agy" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Launch Adhoc Prompt" }))
    await user.click(screen.getByRole("button", { name: "Launch" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "adhoc",
      args: ["jira:IPG-1", "--prompt=summarize", "--harness", "agy", "--launch"],
      confirm: true,
    })
  })

  it("does not clobber sync prefs when mode is flow", async () => {
    const user = userEvent.setup()
    localStorage.setItem(
      "launch.prefs.v1",
      JSON.stringify({
        start: { runMode: "preview", startAction: "implement", base: "", harness: "agy" },
        review: { runMode: "preview", thenFix: false, fixAction: "review", useReviewSession: false, harness: "" },
        prodtest: { runMode: "preview", prodtestAction: "run", harness: "" },
        sync: { merge: true, harness: "omp" },
        adhoc: { runMode: "headless", harness: "" },
      }),
    )

    renderLaunch("/launch?mode=start")
    await user.click(screen.getByRole("tab", { name: "Flow" }))

    const storedAfterFlow = JSON.parse(localStorage.getItem("launch.prefs.v1") ?? "{}") as {
      sync?: { merge?: boolean; harness?: string; model?: string; effort?: string }
    }
    expect(storedAfterFlow.sync).toEqual({ merge: true, harness: "omp", model: "", effort: "" })

    await user.click(screen.getByRole("tab", { name: "Sync" }))
    const trigger = screen.getByRole("button", { name: /^Harness, model, and effort/ })
    expect(trigger).toHaveTextContent("omp")
    await user.click(trigger)
    expect(screen.getByRole("radio", { name: "omp" })).toHaveAttribute("aria-checked", "true")
    expect(screen.getByRole("radio", { name: "Merge" })).toHaveAttribute("aria-checked", "true")
    expect(screen.getByRole("radio", { name: "Rebase" })).toHaveAttribute("aria-checked", "false")
  })

  it("defaults Sync method to Rebase and emits --merge only when Merge is selected", async () => {
    const user = userEvent.setup()
    renderLaunch("/launch?mode=sync&ref=jira%3AIPG-1")

    expect(screen.getByRole("radio", { name: "Rebase" })).toHaveAttribute("aria-checked", "true")
    expect(screen.getByRole("radio", { name: "Merge" })).toHaveAttribute("aria-checked", "false")

    await user.click(screen.getByRole("radio", { name: "Merge" }))
    await user.click(screen.getByRole("button", { name: "Launch Sync" }))
    await user.click(screen.getByRole("button", { name: "Launch" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "sync",
      args: ["jira:IPG-1", "--merge"],
      confirm: true,
    })
  })

  it("does not clobber sync prefs when mounted directly on ?mode=flow", () => {
    localStorage.setItem(
      "launch.prefs.v1",
      JSON.stringify({
        start: { runMode: "preview", startAction: "implement", base: "", harness: "agy" },
        review: { runMode: "preview", thenFix: false, fixAction: "review", useReviewSession: false, harness: "" },
        prodtest: { runMode: "preview", prodtestAction: "run", harness: "" },
        sync: { merge: true, harness: "omp" },
        adhoc: { runMode: "headless", harness: "" },
      }),
    )

    renderLaunch("/launch?mode=flow")

    const stored = JSON.parse(localStorage.getItem("launch.prefs.v1") ?? "{}") as {
      sync?: { merge?: boolean; harness?: string }
    }
    // ?mode=flow mount writes nothing back — the legacy seed stays untouched.
    expect(stored.sync).toEqual({ merge: true, harness: "omp" })
  })

  it("renders Register tab without AI harness controls and submits --register-only", async () => {
    const user = userEvent.setup()
    renderLaunch("/launch?mode=register&ref=IPG-42")

    expect(screen.getByRole("tab", { name: "Register" })).toHaveAttribute("aria-selected", "true")
    expect(screen.queryByRole("radiogroup", { name: "Run mode" })).not.toBeInTheDocument()
    expect(screen.queryByRole("radiogroup", { name: "Start action" })).not.toBeInTheDocument()

    await user.click(screen.getByText("Select a repo…"))
    await user.click(screen.getAllByText("proj").at(-1)!)
    await user.click(screen.getByRole("button", { name: "Register" }))
    await user.click(screen.getByRole("button", { name: "Register" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "start",
      args: ["IPG-42", "--register-only", "--repo", "proj", "--depth", "7"],
      confirm: true,
    })
  })

  it("folds secondary StartForm fields into More options accordion with quiet override summary", async () => {
    const user = userEvent.setup()
    renderLaunch("/launch?mode=start&ref=IPG-42")

    const moreTrigger = screen.getByRole("button", { name: /More options/i })
    expect(moreTrigger).toHaveAttribute("aria-expanded", "false")
    expect(moreTrigger).toHaveTextContent("Defaults")
    expect(screen.queryByLabelText(/Base branch/i)).not.toBeInTheDocument()

    await user.click(moreTrigger)
    expect(moreTrigger).toHaveAttribute("aria-expanded", "true")
    const baseInput = screen.getByPlaceholderText("repo default")
    await user.type(baseInput, "release")
    expect(moreTrigger).toHaveTextContent("base: release")
  })
})

describe("Launch Orchestrate mode", () => {
  it("defaults harness to gmd, shows loading state while minting, opens web URL and toast action", async () => {
    const user = userEvent.setup()
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null)
    let resolveStart!: (value: unknown) => void
    startOrchestratorAsync.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveStart = resolve
        }),
    )

    renderLaunch("/launch?mode=orchestrate")

    expect(screen.getByRole("tab", { name: "Orchestrate" })).toHaveAttribute("aria-selected", "true")
    const harnessBtn = screen.getByRole("button", { name: /^Harness, model, and effort/ })
    expect(harnessBtn).toHaveTextContent("Default (gmd)")

    await user.type(screen.getByLabelText("Goal / Prompt (optional)"), "Ship #426")
    await user.click(screen.getByRole("checkbox", { name: "workagent" }))

    const submitBtn = screen.getByRole("button", { name: "Start Orchestrator" })
    await user.click(submitBtn)

    expect(screen.getByRole("button", { name: "Starting orchestrator…" })).toBeDisabled()
    expect(startOrchestratorAsync).toHaveBeenCalledWith({
      goal: "Ship #426",
      repos: ["workagent"],
      harness: "gmd",
    })

    resolveStart({
      uri: "gmd://chat/https://gemini.google.com/app/orch-426",
      orchestrator: {
        uri: "gmd://chat/https://gemini.google.com/app/orch-426",
        harness: "gmd",
        kind: "chat",
        mode: "web",
        url: "https://gemini.google.com/app/orch-426",
        resume_command: "",
      },
      run_id: "db-42",
    })

    await waitFor(() => {
      expect(openSpy).toHaveBeenCalledWith(
        "https://gemini.google.com/app/orch-426",
        "_blank",
        "noopener,noreferrer",
      )
    })

    expect(toastSuccessMock).toHaveBeenCalledTimes(1)
    expect(toastSuccessMock.mock.calls[0]?.[0]).toBe("Orchestrator session started")
    const toastOpts = toastSuccessMock.mock.calls[0]?.[1] as {
      action: { label: string; onClick: () => void }
    }
    expect(toastOpts.action.label).toBe("Open Orchestrator")
    expect(typeof toastOpts.action.onClick).toBe("function")
    toastOpts.action.onClick()
    expect(openSpy).toHaveBeenCalledTimes(2)
    openSpy.mockRestore()
  })

  it("opens Web PTY drawer automatically for agy/omp orchestrator sessions", async () => {
    const user = userEvent.setup()
    startOrchestratorAsync.mockResolvedValue({
      uri: "agy://conversation/conv-99",
      orchestrator: {
        uri: "agy://conversation/conv-99",
        harness: "agy",
        kind: "conversation",
        mode: "pty",
        url: "",
        resume_command: "agy-guard --dangerously-skip-permissions --conversation conv-99",
      },
      run_id: "db-99",
      pty_id: "pty-99",
    })

    renderLaunch("/launch?mode=orchestrate")

    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "agy" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Start Orchestrator" }))

    await waitFor(() => {
      expect(openPtyMock).toHaveBeenCalledWith("pty-99")
    })
    expect(startOrchestratorAsync).toHaveBeenCalledWith({
      harness: "agy",
    })
    expect(resumeOrchestratorPtyAsync).not.toHaveBeenCalled()
  })

  it("falls back to resumeOrchestratorPty when backend omits pty_id for TUI orchestrator", async () => {
    const user = userEvent.setup()
    mockConfig.auto_orchestrator_harness = "omp"
    startOrchestratorAsync.mockResolvedValue({
      uri: "omp://file//tmp/orch.jsonl",
      orchestrator: {
        uri: "omp://file//tmp/orch.jsonl",
        harness: "omp",
        kind: "file",
        mode: "pty",
        url: "",
        resume_command: "omp --approval-mode=yolo --resume /tmp/orch.jsonl",
      },
      run_id: "db-100",
    })
    resumeOrchestratorPtyAsync.mockResolvedValue({ pty_id: "pty-resumed-100" })

    renderLaunch("/launch?mode=orchestrate")

    expect(screen.getByRole("button", { name: /^Harness, model, and effort/ })).toHaveTextContent("Default (omp)")
    await user.click(screen.getByRole("button", { name: "Start Orchestrator" }))

    await waitFor(() => {
      expect(resumeOrchestratorPtyAsync).toHaveBeenCalledWith({ uri: "omp://file//tmp/orch.jsonl" })
      expect(openPtyMock).toHaveBeenCalledWith("pty-resumed-100")
    })
  })
})
