import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import type { PipelineDetail as PipelineDetailType } from "@/lib/api"
import { PipelineDetail } from "./PipelineDetail"

const mockUsePipeline = vi.fn()
const mockUseArtifactDetail = vi.fn()
const mockApproveMut = vi.fn()
const mockRetryMut = vi.fn()
const mockSkipMut = vi.fn()
const mockCancelMut = vi.fn()
const mockDeleteMut = vi.fn()
const mockPauseMut = vi.fn()
const mockResumeMut = vi.fn()
const mockAutoFixBugMut = vi.fn()
const mockResumeOrchestratorPty = vi.fn()
const mockAttachOrchestrator = vi.fn()
const mockOpenPty = vi.fn()
const mockConfirm = vi.fn()

vi.mock("@/lib/ptyDrawer", () => ({
  usePtyDrawer: () => ({ activePtyId: null, openPty: mockOpenPty, closePty: vi.fn() }),
}))

vi.mock("@/lib/queries", () => ({
  usePipeline: (...args: unknown[]): unknown => mockUsePipeline(...args),
  usePipelineLog: () => ({ isPending: false, isFetching: false, data: { lines: [], exists: false, truncated: false }, refetch: vi.fn() }),
  useArtifactDetail: (...args: unknown[]): unknown => mockUseArtifactDetail(...args),
  usePausePipeline: () => ({ mutateAsync: mockPauseMut, isPending: false }),
  useResumePipeline: () => ({ mutateAsync: mockResumeMut, isPending: false }),
  useRetryPipeline: () => ({ mutateAsync: mockRetryMut, isPending: false }),
  useSkipPipelineItem: () => ({ mutateAsync: mockSkipMut, isPending: false }),
  useCancelPipeline: () => ({ mutateAsync: mockCancelMut, isPending: false }),
  useApprovePipelineGate: () => ({ mutateAsync: mockApproveMut, isPending: false }),
  useDeletePipeline: () => ({ mutateAsync: mockDeleteMut, isPending: false }),
  useTriggerToolBugAutoFix: () => ({ mutateAsync: mockAutoFixBugMut, isPending: false, variables: undefined }),
  useResumeOrchestratorPty: () => ({ mutateAsync: mockResumeOrchestratorPty, isPending: false }),
  useAttachOrchestrator: () => ({ mutateAsync: mockAttachOrchestrator, isPending: false }),
  useConfig: () => ({ data: { auto_orchestrator_harness: "gmd" } }),
}))

vi.mock("@/lib/confirm", () => ({
  useConfirm: () => mockConfirm,
}))

vi.mock("@/components/ArtifactReaderDialog", () => ({
  ArtifactReaderDialog: ({ open, artifact }: { open: boolean; artifact: { filename: string } | null }) =>
    open && artifact ? <div data-testid="artifact-reader">{artifact.filename}</div> : null,
}))

function sampleDetail(overrides: Partial<PipelineDetailType> = {}): PipelineDetailType {
  return {
    id: "pipe_abcd",
    name: "Deploy Wave",
    template_label: "deploy",
    spec: {},
    status: "failed",
    control_state: "running",
    on_failure: "continue-independent",
    max_concurrency: 4,
    max_per_repo: 2,
    coordinator_pid: null,
    heartbeat_at: "",
    parent_run_id: 77,
    parent_run: {
      id: 77,
      command: "orchestrate",
      state: "running",
      worktree_ref: "",
      harness_name: "omp",
      created_at: "2026-12-25T00:00:00Z",
      finished_at: "",
    },
    waiting_gate_wave: null,
    summary_artifact_id: "art_sum_1",
    error: "",
    created_at: "2026-12-25T00:00:00Z",
    started_at: "2026-12-25T00:00:00Z",
    finished_at: "2026-12-25T00:05:00Z",
    updated_at: "2026-12-25T00:05:00Z",
    waves: [
      {
        id: 1,
        pipeline_id: "pipe_abcd",
        wave_index: 0,
        name: "Foundation",
        status: "done",
        on_failure: "",
        approval_gate: null,
        approval_gate_json: "",
        approved_at: "",
        pre_wave: [],
        post_wave: [],
        hook_status: "",
        hook_phase: "",
        hook_error: "",
        started_at: "",
        finished_at: "",
        updated_at: "",
      },
      {
        id: 2,
        pipeline_id: "pipe_abcd",
        wave_index: 1,
        name: "Rollout",
        status: "failed",
        on_failure: "",
        approval_gate: null,
        approval_gate_json: "",
        approved_at: "",
        pre_wave: [],
        post_wave: [],
        hook_status: "",
        hook_phase: "",
        hook_error: "",
        started_at: "",
        finished_at: "",
        updated_at: "",
      },
    ],
    items: [
      {
        id: 10,
        pipeline_id: "pipe_abcd",
        item_id: "w0_i0",
        wave_index: 0,
        kind: "action",
        ref: "ynsr/workagent#1",
        canonical_target: "github:ynsr/workagent#1",
        repo_key: "ynsr/workagent",
        spec: { action: "sync" },
        spec_json: "{}",
        status: "done",
        attempt_number: 1,
        child_pid: null,
        flow_id: null,
        run_id: 101,
        retry_fresh: false,
        retry_prompt: "",
        outputs: { pr_url: "https://github.com/ynsr/workagent/pull/1" },
        outputs_json: "{}",
        error: "",
        skip_reason: "",
        started_at: "",
        finished_at: "",
        updated_at: "",
        flow: null,
        run: null,
      },
      {
        id: 11,
        pipeline_id: "pipe_abcd",
        item_id: "w1_i0",
        wave_index: 1,
        kind: "flow",
        ref: "ynsr/workagent#2",
        canonical_target: "github:ynsr/workagent#2",
        repo_key: "ynsr/workagent",
        spec: { template: "impl" },
        spec_json: "{}",
        status: "failed",
        attempt_number: 2,
        child_pid: null,
        flow_id: 55,
        run_id: 102,
        retry_fresh: false,
        retry_prompt: "",
        outputs: {},
        outputs_json: "{}",
        error: "step 0 failed",
        skip_reason: "",
        started_at: "",
        finished_at: "",
        updated_at: "",
        flow: {
          id: 55,
          template_label: "impl",
          worktree_ref: "github:ynsr/workagent#2",
          repo_snapshot: {},
          status: "failed",
          current_step: 0,
          step_results: [{ kind: "start", status: "failed", run_id: "db-102" }],
          effective_steps: [{ kind: "start" }],
          step_run_ids: { "0": "db-102" },
          step_attempts: {
            "0": [
              { run_id: "db-101", attempt_number: 1, state: "failed", exit_code: 1, failure_phase: "harness", retry_of_run_id: null, continued_from_run_id: null, resumable: true, created_at: "", finished_at: "" },
              { run_id: "db-102", attempt_number: 2, state: "failed", exit_code: 1, failure_phase: "harness", retry_of_run_id: "db-101", continued_from_run_id: null, resumable: true, created_at: "", finished_at: "" },
            ],
          },
          created_at: "",
          modified_at: "",
        },
        run: null,
      },
    ],
    edges: [{ from: "w0_i0", to: "w1_i0" }],
    outputs: {},
    ...overrides,
  }
}

function renderDetail() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/pipelines/pipe_abcd"]}>
        <Routes>
          <Route path="/pipelines/:pipelineId" element={<PipelineDetail />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe("PipelineDetail page", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockUseArtifactDetail.mockReturnValue({
      isPending: false,
      data: {
        artifact: {
          id: "art_sum_1",
          filename: "pipeline-summary.md",
          worktree_ref: "",
          prodtest_ref: "",
          kind: "doc",
          mime_type: "text/markdown",
          size_bytes: 120,
          current_version: 1,
          sha256: "abc",
          created_at: "",
          updated_at: "",
        },
      },
    })
  })

  afterEach(() => {
    cleanup()
  })

  it("renders wave accordion, dependency chip, orchestrator link, and summary reader", () => {
    mockUsePipeline.mockReturnValue({ isPending: false, isFetching: false, error: null, data: { pipeline: sampleDetail() } })

    renderDetail()
    expect(screen.getByText("Deploy Wave")).toBeInTheDocument()
    expect(screen.getByText("← w0_i0")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /Open orchestrator run/i })).toHaveAttribute("href", "/runs/db-77")

    fireEvent.click(screen.getByRole("button", { name: /View summary/i }))
    expect(screen.getByTestId("artifact-reader")).toHaveTextContent("pipeline-summary.md")
  })

  it("renders tool-bug issue chips, auto-fix flow link, and manual trigger button", async () => {
    mockAutoFixBugMut.mockResolvedValueOnce({ flow_id: 99, status: "launched", tool_bug: {} })
    const detail = sampleDetail()
    detail.items[1]!.tool_bugs = [
      {
        id: "bug_launched",
        tool_name: "gitsmith",
        target_repo: "ynsr/gitsmith",
        title: "crash",
        status: "filed",
        issue_url: "https://github.com/ynsr/gitsmith/issues/12",
        issue_number: 12,
        issue_ref: "github:ynsr/gitsmith#12",
        pipeline_item_id: "w1_i0",
        auto_fix_status: "launched",
        auto_fix_flow_id: 88,
      },
      {
        id: "bug_manual",
        tool_name: "workagent",
        target_repo: "ynsr/workagent",
        title: "bad flag",
        status: "filed",
        issue_url: "https://github.com/ynsr/workagent/issues/367",
        issue_number: 367,
        issue_ref: "github:ynsr/workagent#367",
        pipeline_item_id: "w1_i0",
        auto_fix_status: "",
        auto_fix_flow_id: null,
      },
    ]
    mockUsePipeline.mockReturnValue({ isPending: false, isFetching: false, error: null, data: { pipeline: detail } })
    renderDetail()

    expect(screen.getByRole("link", { name: "ynsr/gitsmith#12" })).toHaveAttribute(
      "href",
      "https://github.com/ynsr/gitsmith/issues/12",
    )
    expect(screen.getByRole("link", { name: "auto-fix #88" })).toHaveAttribute(
      "href",
      "/runs?tab=flows&flow=88",
    )
    fireEvent.click(screen.getByRole("button", { name: "Auto-fix" }))
    await waitFor(() => {
      expect(mockAutoFixBugMut).toHaveBeenCalledWith({ bugId: "bug_manual" })
    })
  })

  it("enforces fresh_retry and prompt mutual exclusion in PipelineRetryDialog", async () => {
    mockRetryMut.mockResolvedValue({ pipeline: sampleDetail() })
    mockUsePipeline.mockReturnValue({ isPending: false, isFetching: false, error: null, data: { pipeline: sampleDetail() } })

    renderDetail()
    const retryBtns = screen.getAllByRole("button", { name: /Retry failed/i })
    fireEvent.click(retryBtns[0]!)

    const promptInput = screen.getByLabelText<HTMLTextAreaElement>(/Steer prompt/i)
    fireEvent.change(promptInput, { target: { value: "fix tests" } })
    expect(promptInput.value).toBe("fix tests")

    fireEvent.mouseDown(screen.getByRole("tab", { name: /Fresh linked retry/i }))
    fireEvent.click(screen.getByRole("tab", { name: /Fresh linked retry/i }))
    await waitFor(() => {
      expect(promptInput).toBeDisabled()
      expect(promptInput.value).toBe("")
    })

    fireEvent.click(screen.getByRole("button", { name: /Start fresh retry/i }))
    await waitFor(() => {
      expect(mockRetryMut).toHaveBeenCalledWith({
        id: "pipe_abcd",
        fresh_retry: true,
      })
    })
  })

  it("renders approval gate banner and calls approve-gate when waiting_approval", async () => {
    mockApproveMut.mockResolvedValue({ pipeline: sampleDetail({ status: "running" }) })
    mockUsePipeline.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: {
        pipeline: sampleDetail({
          status: "waiting_approval",
          waiting_gate_wave: 1,
        }),
      },
    })

    renderDetail()
    const approveBtns = screen.getAllByRole("button", { name: /Approve gate/i })
    fireEvent.click(approveBtns[0]!)
    await waitFor(() => {
      expect(mockApproveMut).toHaveBeenCalledWith("pipe_abcd")
    })
  })

  it("requires force confirmation on Cancel and Delete", async () => {
    mockConfirm.mockResolvedValue(true)
    mockCancelMut.mockResolvedValue({ pipeline: sampleDetail({ status: "cancelled" }) })
    mockUsePipeline.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: { pipeline: sampleDetail({ status: "running" }) },
    })

    renderDetail()
    fireEvent.click(screen.getByRole("button", { name: /^Cancel$/i }))
    await waitFor(() => {
      expect(mockConfirm).toHaveBeenCalledWith(
        expect.objectContaining({ force: true, destructive: true }),
      )
      expect(mockCancelMut).toHaveBeenCalledWith("pipe_abcd")
    })
  })

  it("reflects control_state='pausing' while status is still 'running'", () => {
    mockUsePipeline.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: {
        pipeline: sampleDetail({ status: "running", control_state: "pausing" }),
      },
    })

    renderDetail()
    expect(screen.getByRole("button", { name: /Pausing…/i })).toBeDisabled()
    expect(screen.queryByRole("button", { name: /^Pause$/i })).not.toBeInTheDocument()
  })

  it("exposes Cancel action for waiting_approval and pending pipelines", () => {
    mockUsePipeline.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: {
        pipeline: sampleDetail({ status: "waiting_approval", waiting_gate_wave: 1 }),
      },
    })

    renderDetail()
    expect(screen.getByRole("button", { name: /^Cancel$/i })).toBeInTheDocument()
  })

  it("renders Open Orchestrator link in header for gmd://chat/https://... (#414)", () => {
    mockUsePipeline.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: {
        pipeline: sampleDetail({
          notify_orchestrator_uri: "gmd://chat/https://gemini.google.com/app/pipe1",
        }),
      },
    })

    renderDetail()
    const links = screen.getAllByRole("link", { name: /^Open Orchestrator$/i })
    expect(links.length).toBeGreaterThanOrEqual(1)
    expect(links[0]).toHaveAttribute("href", "https://gemini.google.com/app/pipe1")
    expect(links[0]).toHaveAttribute("target", "_blank")
  })

  it("renders Resume Orchestrator button in header for omp:// URI and opens PTY drawer (#414)", async () => {
    mockResumeOrchestratorPty.mockResolvedValue({ pty_id: "pty-pipe-1", state: "running" })
    mockUsePipeline.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: {
        pipeline: sampleDetail({
          notify_orchestrator_uri: "omp://session/orch-pipe-1",
        }),
      },
    })

    renderDetail()
    const [resumeBtn] = screen.getAllByRole("button", { name: /Resume Orchestrator/i })
    expect(resumeBtn).toBeDefined()
    fireEvent.click(resumeBtn!)
    await waitFor(() => {
      expect(mockResumeOrchestratorPty).toHaveBeenCalledWith({
        uri: "omp://session/orch-pipe-1",
      })
      expect(mockOpenPty).toHaveBeenCalledWith("pty-pipe-1")
    })
    expect(
      screen.getAllByRole("button", { name: /Copy orchestrator resume command/i }).length,
    ).toBeGreaterThanOrEqual(1)
  })

  it("omits Open/Resume orchestrator button when notify_orchestrator_uri is missing or non-https and renders Start Orchestrator on failed pipeline (#414/#424)", () => {
    mockUsePipeline.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: {
        pipeline: sampleDetail({
          notify_orchestrator_uri: "gmd://chat/http://insecure.example/x",
        }),
      },
    })

    renderDetail()
    expect(screen.queryByRole("link", { name: /^Open Orchestrator$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /^Resume Orchestrator$/i })).not.toBeInTheDocument()
    // Failed pipeline header + failed item row both offer Start Orchestrator
    const startBtns = screen.getAllByRole("button", { name: /^Start Orchestrator$/i })
    expect(startBtns.length).toBeGreaterThanOrEqual(2)
  })
})
