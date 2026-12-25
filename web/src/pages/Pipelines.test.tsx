import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"
import type { PipelineSummary } from "@/lib/api"
import { Pipelines } from "./Pipelines"

const mockUsePipelines = vi.fn()
const mockDeleteMut = vi.fn()
const mockApproveMut = vi.fn()
const mockPauseMut = vi.fn()
const mockResumeMut = vi.fn()
const mockConfirm = vi.fn()

vi.mock("@/lib/queries", () => ({
  usePipelines: (...args: unknown[]): unknown => mockUsePipelines(...args),
  usePausePipeline: () => ({ mutateAsync: mockPauseMut, isPending: false }),
  useResumePipeline: () => ({ mutateAsync: mockResumeMut, isPending: false }),
  useApprovePipelineGate: () => ({ mutateAsync: mockApproveMut, isPending: false }),
  useDeletePipeline: () => ({ mutateAsync: mockDeleteMut, isPending: false }),
}))

vi.mock("@/lib/confirm", () => ({
  useConfirm: () => mockConfirm,
}))

vi.mock("@/lib/activeRepo", () => ({
  useActiveRepo: () => ({ activeRepo: null, setActiveRepo: vi.fn() }),
}))

function samplePipeline(overrides: Partial<PipelineSummary> = {}): PipelineSummary {
  return {
    id: "pipe_1234",
    name: "Release Train",
    template_label: "rel",
    spec: {},
    status: "running",
    control_state: "running",
    on_failure: "continue-independent",
    max_concurrency: 4,
    max_per_repo: 2,
    coordinator_pid: 123,
    heartbeat_at: "2026-12-25T00:01:00Z",
    parent_run_id: null,
    waiting_gate_wave: null,
    summary_artifact_id: "",
    error: "",
    created_at: "2026-12-25T00:00:00Z",
    started_at: "2026-12-25T00:00:00Z",
    finished_at: "2026-12-25T00:02:05Z",
    updated_at: "2026-12-25T00:02:05Z",
    wave_count: 3,
    completed_waves: 1,
    item_count: 4,
    done_items: 2,
    failed_items: 0,
    running_items: 1,
    repos: ["ynsr/workagent", "ynsr/gitsmith"],
    ...overrides,
  }
}

function renderPage(initialUrl = "/pipelines") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialUrl]}>
        <Routes>
          <Route path="/pipelines" element={<Pipelines />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe("Pipelines page", () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it("renders pipelines with status glyphs, wave progress, elapsed time, and repo badges", () => {
    mockUsePipelines.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: {
        pipelines: [
          samplePipeline(),
          samplePipeline({
            id: "pipe_gate",
            name: "Gated Rollout",
            status: "waiting_approval",
            wave_count: 2,
            completed_waves: 1,
          }),
        ],
      },
    })

    renderPage()
    expect(screen.getByText("Release Train")).toBeInTheDocument()
    expect(screen.getByText("1 / 3 waves")).toBeInTheDocument()
    expect(screen.getAllByText("2m 5s").length).toBeGreaterThan(0)
    expect(screen.getAllByText("ynsr/workagent").length).toBeGreaterThan(0)
    expect(screen.getByRole("button", { name: /Approve gate/i })).toBeInTheDocument()
  })

  it("requires strict force confirmation when deleting a terminal pipeline", async () => {
    mockConfirm.mockResolvedValue(true)
    mockDeleteMut.mockResolvedValue({ deleted: "pipe_done" })
    mockUsePipelines.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: {
        pipelines: [
          samplePipeline({ id: "pipe_done", name: "Finished Pipe", status: "done" }),
        ],
      },
    })

    renderPage()
    fireEvent.click(screen.getByRole("button", { name: "Delete Finished Pipe" }))

    await waitFor(() => {
      expect(mockConfirm).toHaveBeenCalledWith(
        expect.objectContaining({
          force: true,
          destructive: true,
        }),
      )
      const confirmArg = mockConfirm.mock.calls[0]?.[0] as { title?: string; description?: string } | undefined
      expect(confirmArg?.title).toContain("Finished Pipe")
      expect(confirmArg?.description).toContain("pipe_done")
      expect(mockDeleteMut).toHaveBeenCalledWith("pipe_done")
    })
  })

  it("passes status filter query param and shows empty state CTA", () => {
    mockUsePipelines.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: { pipelines: [] },
    })

    renderPage("/pipelines?status=failed")
    expect(mockUsePipelines).toHaveBeenCalledWith({ status: "failed" })
    expect(screen.getByText("No matching pipelines")).toBeInTheDocument()
    const links = screen.getAllByRole("link", { name: /New pipeline/i })
    expect(links.length).toBeGreaterThan(0)
    expect(links[0]).toHaveAttribute("href", "/pipelines/new")
  })
})
