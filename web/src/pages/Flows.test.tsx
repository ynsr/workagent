import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import type { FlowRow } from "@/lib/api"
import { Flows } from "@/pages/Flows"

const { mockCreateRun, mockFlowsData } = vi.hoisted(() => ({
  mockCreateRun: vi.fn(),
  mockFlowsData: { current: [] as FlowRow[] },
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
    useCreateRun: () => ({ mutateAsync: mockCreateRun, isPending: false }),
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
})
