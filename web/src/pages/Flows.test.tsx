import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import type { FlowRow } from "@/lib/api"
import { Flows } from "@/pages/Flows"

const { mockCreateRun, mockFlowsData, mockPtySessions, mockResumeOrchestratorPty, mockOpenPty } = vi.hoisted(() => ({
  mockCreateRun: vi.fn(),
  mockFlowsData: { current: [] as FlowRow[] },
  mockPtySessions: { current: [] as { pty_id: string; state: string; flow_id: number | null; orchestrator_uri?: string }[] },
  mockResumeOrchestratorPty: vi.fn(),
  mockOpenPty: vi.fn(),
}))

vi.mock("@/lib/ptyDrawer", () => ({
  usePtyDrawer: () => ({ activePtyId: null, openPty: mockOpenPty, closePty: vi.fn() }),
}))

vi.mock("@/lib/queries", async () => {
  const actual = await vi.importActual<typeof import("@/lib/queries")>("@/lib/queries")
  return {
    ...actual,
    useFlows: () => ({
      data: { flows: mockFlowsData.current },
      isPending: false,
      isFetching: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }),
    useStatusDeleted: () => ({ data: {} }),
    useRepos: () => ({ data: [] }),
    usePtySessions: () => ({ data: { sessions: mockPtySessions.current } }),
    useCreateRun: () => ({ mutateAsync: mockCreateRun, isPending: false }),
    useResumeOrchestratorPty: () => ({ mutateAsync: mockResumeOrchestratorPty, isPending: false }),
  }
})

function renderFlows() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <Flows />
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe("Flows recovery dialog (#364)", () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    mockCreateRun.mockResolvedValue({ run_id: "db-99" })
  })

  it("shows Resume session + prompt + Fresh retry and sends matching CLI flags", async () => {
    mockFlowsData.current = [
      {
        id: 42,
        template_label: "ship",
        worktree_ref: "k1",
        repo_snapshot: { repo: "r" },
        status: "failed",
        current_step: 0,
        effective_steps: [{ kind: "review" }],
        step_results: [
          { kind: "pre_execution", status: "ok", detail: "" },
          { kind: "review", status: "failed", detail: "boom", run_id: "db-10" },
        ],
        step_run_ids: { "0": "db-10" },
        step_attempts: {
          "0": [
            {
              run_id: "db-10",
              state: "failed",
              exit_code: 1,
              attempt_number: 1,
              retry_of_run_id: null,
              continued_from_run_id: null,
              failure_phase: "harness",
              created_at: "2026-01-01T00:00:00Z",
              finished_at: "2026-01-01T00:01:00Z",
              resumable: true,
            },
          ],
          pre_execution: [
            {
              run_id: "db-9",
              state: "finished",
              exit_code: 0,
              attempt_number: 1,
              retry_of_run_id: null,
              continued_from_run_id: null,
              failure_phase: "",
              created_at: "2026-01-01T00:00:00Z",
              finished_at: "2026-01-01T00:00:05Z",
              resumable: false,
            },
          ],
        },
        recovery: {
          mode: "resume_session",
          step_index: 0,
          phase: "harness",
          failed_run_id: "db-10",
          can_fresh_retry: true,
        },
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]

    renderFlows()
    fireEvent.click(screen.getByRole("button", { name: "#42" }))

    expect(screen.getByText("Hooks")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Run db-10" })).toHaveAttribute("href", "/runs/db-10")

    fireEvent.change(screen.getByLabelText("Follow-up prompt"), {
      target: { value: "please fix lint" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Resume session" }))
    await waitFor(() => {
      expect(mockCreateRun).toHaveBeenCalledWith({
        command: "flow",
        args: ["run", "--resume", "42", "--prompt", "please fix lint"],
        confirm: true,
      })
    })
  })

  it("shows Mark step done & continue on a paused flow and sends --mark-step-done (#372)", async () => {
    mockFlowsData.current = [
      {
        id: 77,
        template_label: "plan_ship",
        worktree_ref: "k1",
        repo_snapshot: { repo: "r" },
        status: "paused",
        current_step: 0,
        effective_steps: [{ kind: "start" }, { kind: "review" }],
        step_results: [
          { kind: "start", status: "paused", detail: "workagent start k1 --terminal" },
        ],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]

    renderFlows()
    fireEvent.click(screen.getByRole("button", { name: "#77" }))
    fireEvent.click(screen.getByRole("button", { name: "Mark step done & continue" }))
    await waitFor(() => {
      expect(mockCreateRun).toHaveBeenCalledWith({
        command: "flow",
        args: ["run", "--resume", "77", "--mark-step-done"],
        confirm: true,
      })
    })
  })

  it("renders Open Orchestrator link in Flow detail for gmd://chat/https://... (#414)", () => {
    mockFlowsData.current = [
      {
        id: 81,
        template_label: "ship",
        worktree_ref: "k1",
        repo_snapshot: {
          repo: "r",
          notify_orchestrator_uri: "gmd://chat/https://gemini.google.com/app/flow81",
        },
        status: "running",
        current_step: 0,
        step_results: [],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]

    renderFlows()
    fireEvent.click(screen.getByRole("button", { name: "#81" }))
    const link = screen.getByRole("link", { name: /Open Orchestrator/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/flow81")
    expect(link).toHaveAttribute("target", "_blank")
  })

  it("renders Resume Orchestrator button in Flow detail for agy:// URI and opens PTY drawer (#414)", async () => {
    mockResumeOrchestratorPty.mockResolvedValue({ pty_id: "pty-flow-82", state: "running" })
    mockFlowsData.current = [
      {
        id: 82,
        template_label: "ship",
        worktree_ref: "k2",
        repo_snapshot: {
          repo: "r",
          notify_orchestrator_uri: "agy://conversation/conv-flow-82",
        },
        status: "running",
        current_step: 0,
        step_results: [],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]

    renderFlows()
    fireEvent.click(screen.getByRole("button", { name: "#82" }))
    fireEvent.click(screen.getByRole("button", { name: /Resume Orchestrator/i }))
    await waitFor(() => {
      expect(mockResumeOrchestratorPty).toHaveBeenCalledWith({
        uri: "agy://conversation/conv-flow-82",
        flow_id: 82,
        worktree_ref: "k2",
      })
      expect(mockOpenPty).toHaveBeenCalledWith("pty-flow-82")
    })
    expect(screen.getByRole("button", { name: /Copy orchestrator resume command/i })).toBeInTheDocument()
  })

  it("omits orchestrator button in Flow detail when URI is missing or non-https (#414)", () => {
    mockPtySessions.current = [
      { pty_id: "pty-orch-83", state: "running", flow_id: 83, orchestrator_uri: "agy://conversation/c83" },
    ]
    mockFlowsData.current = [
      {
        id: 83,
        template_label: "ship",
        worktree_ref: "k3",
        repo_snapshot: {
          repo: "r",
          notify_orchestrator_uri: "gmd://chat/javascript:alert(1)",
        },
        status: "done",
        current_step: 0,
        step_results: [],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]

    renderFlows()
    fireEvent.click(screen.getByRole("button", { name: "#83" }))
    expect(screen.queryByRole("link", { name: /Open Orchestrator/i })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /Resume Orchestrator/i })).not.toBeInTheDocument()
    // Orchestrator PTY with flow_id must not trigger the flow-step "Open terminal" button
    expect(screen.queryByRole("button", { name: /Open terminal/i })).not.toBeInTheDocument()
    mockPtySessions.current = []
  })

  it("shows Skip step & continue and per-step Resume here on a failed flow with remaining steps (#432)", async () => {
    mockFlowsData.current = [
      {
        id: 91,
        template_label: "ship-prodtest",
        worktree_ref: "k1",
        repo_snapshot: { repo: "r" },
        status: "failed",
        current_step: 0,
        effective_steps: [{ kind: "start" }, { kind: "prodtest_plan" }, { kind: "review" }],
        step_results: [{ kind: "start", status: "failed", detail: "headless fail" }],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]

    renderFlows()
    fireEvent.click(screen.getByRole("button", { name: "#91" }))

    expect(screen.queryByRole("button", { name: /Mark step done/i })).not.toBeInTheDocument()
    const skipBtn = screen.getByRole("button", { name: "Skip step & continue" })
    expect(skipBtn).toHaveAttribute("title", "Skip start & resume from prodtest_plan")
    fireEvent.click(skipBtn)
    await waitFor(() => {
      expect(mockCreateRun).toHaveBeenCalledWith({
        command: "flow",
        args: ["run", "--resume", "91", "--from-step", "1"],
        confirm: true,
      })
    })

    // Reopen dialog and resume from arbitrary step (step index 2: review)
    mockCreateRun.mockClear()
    fireEvent.click(screen.getByRole("button", { name: "#91" }))
    const resumeHereButtons = screen.getAllByRole("button", { name: "Resume here" })
    expect(resumeHereButtons).toHaveLength(3)
    fireEvent.click(resumeHereButtons[2]!)
    await waitFor(() => {
      expect(mockCreateRun).toHaveBeenCalledWith({
        command: "flow",
        args: ["run", "--resume", "91", "--from-step", "2"],
        confirm: true,
      })
    })
  })

  it("hides Skip step & continue on the final step and disables resume buttons when a live PTY is active (#432)", () => {
    mockFlowsData.current = [
      {
        id: 92,
        template_label: "final-fail",
        worktree_ref: "k1",
        repo_snapshot: { repo: "r" },
        status: "failed",
        current_step: 1,
        effective_steps: [{ kind: "start" }, { kind: "review" }],
        step_results: [
          { kind: "start", status: "ok", detail: "" },
          { kind: "review", status: "failed", detail: "err" },
        ],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
      {
        id: 93,
        template_label: "busy-fail",
        worktree_ref: "k2",
        repo_snapshot: { repo: "r" },
        status: "failed",
        current_step: 0,
        effective_steps: [{ kind: "start" }, { kind: "review" }],
        step_results: [{ kind: "start", status: "failed", detail: "err" }],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]
    mockPtySessions.current = [{ pty_id: "pty-93", state: "running", flow_id: 93 }]

    renderFlows()
    fireEvent.click(screen.getByRole("button", { name: "#92" }))
    expect(screen.queryByRole("button", { name: "Skip step & continue" })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    fireEvent.click(screen.getByRole("button", { name: "#93" }))
    expect(screen.getByRole("button", { name: "Skip step & continue" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "Retry step" })).toBeDisabled()
    for (const btn of screen.getAllByRole("button", { name: "Resume here" })) {
      expect(btn).toBeDisabled()
    }
    mockPtySessions.current = []
  })

  it("does not bleed retried failed step_results onto pending subsequent steps in the detail dialog (#432)", () => {
    mockFlowsData.current = [
      {
        id: 94,
        template_label: "ship-prodtest",
        worktree_ref: "k1",
        repo_snapshot: { repo: "r" },
        status: "failed",
        current_step: 0,
        effective_steps: [{ kind: "start" }, { kind: "prodtest_plan" }, { kind: "review" }],
        step_results: [
          { kind: "start", status: "failed", detail: "attempt 1 fail", run_id: "db-1" },
          { kind: "start", status: "failed", detail: "attempt 2 fail", run_id: "db-2" },
        ],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]

    renderFlows()
    fireEvent.click(screen.getByRole("button", { name: "#94" }))

    expect(screen.getByText(/1\.\s*start\s*—\s*failed/)).toBeInTheDocument()
    expect(screen.getByText(/2\.\s*prodtest_plan\s*—\s*pending/)).toBeInTheDocument()
    expect(screen.getByText(/3\.\s*review\s*—\s*pending/)).toBeInTheDocument()
    expect(screen.getAllByText("attempt 2 fail")).toHaveLength(1)
  })
})
