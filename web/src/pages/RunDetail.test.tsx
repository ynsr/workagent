import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ConfirmProvider } from "@/lib/confirm"
import type { RunDetail as RunDetailData } from "@/lib/api"
import { RunDetail } from "@/pages/RunDetail"

const {
  mockCancelRun,
  mockCreateRun,
  mockRunData,
  mockToastSuccess,
  mockToastInfo,
  mockToastError,
} = vi.hoisted(() => ({
  mockCancelRun: vi.fn(),
  mockCreateRun: vi.fn(),
  mockRunData: { current: null as RunDetailData | null },
  mockToastSuccess: vi.fn(),
  mockToastInfo: vi.fn(),
  mockToastError: vi.fn(),
}))

vi.mock("sonner", () => ({
  toast: {
    success: mockToastSuccess,
    info: mockToastInfo,
    error: mockToastError,
  },
}))

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
  return {
    ...actual,
    api: {
      ...actual.api,
      createRun: mockCreateRun,
    },
  }
})

vi.mock("@/lib/queries", async () => {
  const actual = await vi.importActual<typeof import("@/lib/queries")>("@/lib/queries")
  return {
    ...actual,
    useRun: () => ({
      data: mockRunData.current,
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }),
    useCancelRun: () => ({ isPending: false, mutateAsync: mockCancelRun }),
  }
})

vi.mock("@/hooks/useRunEvents", () => ({
  mergeLines: (sseLines: unknown[], initialLines: unknown[] = []) =>
    sseLines.length > 0 ? sseLines : initialLines,
  useRunEvents: () => ({
    lines: [],
    state: null,
    exitCode: null,
    connected: false,
  }),
}))

function renderRunDetail(runId = "run-183") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter initialEntries={[`/runs/${runId}`]}>
      <QueryClientProvider client={client}>
        <ConfirmProvider>
          <Routes>
            <Route path="/runs/:runId" element={<RunDetail />} />
            <Route path="/runs/:runId/*" element={<RunDetail />} />
          </Routes>
        </ConfirmProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe("RunDetail Re-run (issue #183)", () => {
  afterEach(() => {
    cleanup()
  })

  beforeEach(() => {
    vi.clearAllMocks()
    mockCreateRun.mockResolvedValue({ run_id: "run-next" })
  })

  it("does not add --fresh when re-running a flow run (fresh is default)", async () => {
    mockRunData.current = {
      id: "run-183",
      command: "flow",
      args: ["run", "review_fix", "ao/wave2-iban/root", "--steps", "[]"],
      state: "needs_input",
      exit_code: 2,
      truncated: false,
      created: 1_760_000_000,
      target: "flow:review_fix:ao/wave2-iban/root",
      session_file: "",
      transcript_ready: false,
      session_type: "flow",
      worktree: "/tmp/wt",
      last_seq: 1,
      lines: [
        {
          seq: 1,
          text: "error: no linked worktree",
        },
      ],
    }

    renderRunDetail()

    expect(
      screen.queryByText(/--fresh will be added automatically/i),
    ).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: /Re-run/i }))

    const confirmBtn = await screen.findByRole("button", { name: /^Re-run$/i })
    fireEvent.click(confirmBtn)

    await waitFor(() => {
      expect(mockCreateRun).toHaveBeenCalledWith({
        command: "flow",
        args: ["run", "review_fix", "ao/wave2-iban/root", "--steps", "[]"],
        confirm: true,
      })
    })
  })

  it("does not add --fresh for other needs_input errors", async () => {
    mockRunData.current = {
      id: "run-184",
      command: "flow",
      args: ["run", "review_fix", "ao/wave2-iban/root", "--yes"],
      state: "needs_input",
      exit_code: 2,
      truncated: false,
      created: 1_760_000_000,
      target: "flow:review_fix:ao/wave2-iban/root",
      session_file: "",
      transcript_ready: false,
      session_type: "flow",
      worktree: "/tmp/wt",
      last_seq: 1,
      lines: [{ seq: 1, text: "error: no linked state" }],
    }

    renderRunDetail()

    expect(
      screen.queryByText(/--fresh will be added automatically/i),
    ).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: /Re-run/i }))

    const confirmBtn = await screen.findByRole("button", { name: /^Re-run$/i })
    fireEvent.click(confirmBtn)

    await waitFor(() => {
      expect(mockCreateRun).toHaveBeenCalledWith({
        command: "flow",
        args: ["run", "review_fix", "ao/wave2-iban/root"],
        confirm: true,
      })
    })
  })

  it("renders head-truncation badge when truncated is true", () => {
    mockRunData.current = {
      id: "run-185",
      command: "start",
      args: ["241"],
      state: "failed",
      exit_code: 1,
      truncated: true,
      created: 1_760_000_000,
      target: "241",
      session_file: "",
      transcript_ready: false,
      session_type: "",
      worktree: "/tmp/wt",
      last_seq: 1,
      lines: [{ seq: 1, text: "fatal: error at end" }],
    }

    renderRunDetail()

    expect(
      screen.getByText(/earliest output truncated \(showing latest lines\)/i),
    ).toBeInTheDocument()
  })
})

describe("RunDetail Gemini Web UX polish (issue #269)", () => {
  afterEach(() => cleanup())

  it("renders Open in Gemini Web link and GmdSummaryCard for valid https chat_url", () => {
    mockRunData.current = {
      id: "run-269",
      command: "start",
      args: ["269"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1_760_000_000,
      target: "start:269",
      session_file: "/tmp/run.jsonl",
      transcript_ready: true,
      session_type: "start",
      worktree: "/tmp/wt",
      harness_name: "gmd",
      last_seq: 1,
      lines: [],
      chat_url: "https://gemini.google.com/app/abc",
      gmd_result: {
        outcome: "completed",
        status: "ok",
        summary: "All checks passed",
        changed_files: ["src/a.py"],
        commands_run: ["pytest -q"],
        task_id: "t-1",
      },
    }
    renderRunDetail()
    const link = screen.getByRole("link", { name: /Open in Gemini Web/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/abc")
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
    expect(screen.getByText("Gemini Web Result")).toBeInTheDocument()
    expect(screen.getByText("All checks passed")).toBeInTheDocument()
  })

  it("omits Open in Gemini Web link for non-http chat_url", () => {
    mockRunData.current = {
      id: "run-269-bad",
      command: "start",
      args: ["269"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1_760_000_000,
      target: "start:269",
      session_file: "",
      transcript_ready: false,
      session_type: "start",
      worktree: "/tmp/wt",
      harness_name: "gmd",
      last_seq: 0,
      lines: [],
      chat_url: "javascript:alert(1)",
      gmd_result: null,
    }
    renderRunDetail()
    expect(screen.queryByRole("link", { name: /Open in Gemini Web/i })).not.toBeInTheDocument()
  })
})

describe("RunDetail Cancel (issue #285)", () => {
  afterEach(() => cleanup())

  beforeEach(() => {
    vi.clearAllMocks()
    mockRunData.current = {
      id: "db-4023",
      command: "start",
      args: ["285"],
      state: "running",
      exit_code: null,
      truncated: false,
      created: 1_760_000_000,
      target: "285",
      session_file: "",
      transcript_ready: false,
      session_type: "start",
      worktree: "/tmp/wt",
      last_seq: 0,
      lines: [],
    }
  })

  it("reports a signalled cancel", async () => {
    mockCancelRun.mockResolvedValue({ id: "db-4023", state: "cancelled" })
    renderRunDetail("db-4023")

    fireEvent.click(screen.getByRole("button", { name: /^Cancel$/i }))

    await waitFor(() => {
      expect(mockCancelRun).toHaveBeenCalledWith("db-4023")
      expect(mockToastSuccess).toHaveBeenCalled()
    })
    expect(mockToastInfo).not.toHaveBeenCalled()
  })

  it("reports a stale row closed instead of a signal", async () => {
    mockCancelRun.mockResolvedValue({ id: "db-4023", state: "failed" })
    renderRunDetail("db-4023")

    fireEvent.click(screen.getByRole("button", { name: /^Cancel$/i }))

    await waitFor(() => {
      expect(mockToastInfo).toHaveBeenCalledWith(
        expect.stringContaining("no longer running"),
      )
    })
    expect(mockToastSuccess).not.toHaveBeenCalled()
  })
})

describe("RunDetail redesigned header, breadcrumbs, and details (issue #314)", () => {
  afterEach(() => cleanup())

  it("renders parent-run and workspace breadcrumbs and omits redundant nav links", () => {
    mockRunData.current = {
      id: "db-500",
      command: "review",
      args: ["jira:IPG-9"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1_760_000_000,
      target: "review:jira:IPG-9",
      session_file: "/tmp/transcript.jsonl",
      transcript_ready: true,
      session_type: "review",
      worktree: "/tmp/wt",
      worktree_ref: "jira:IPG-9",
      parent_run_id: "db-400",
      last_seq: 1,
      lines: [{ seq: 1, text: "done" }],
    }
    renderRunDetail("db-500")

    expect(screen.getByRole("link", { name: /Parent run/i })).toHaveAttribute("href", "/runs/db-400")
    expect(screen.getByRole("link", { name: /Workspace:/i })).toHaveAttribute(
      "href",
      "/worktrees/jira%3AIPG-9",
    )
    expect(screen.queryByText(/Same worktree runs/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/All runs/i)).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: /^Re-run$/i })).toBeInTheDocument()
    expect(screen.queryByText(/Log via SSE/i)).not.toBeInTheDocument()

    // Command & details collapsed by default, expands on click
    expect(screen.queryByText(/workagent review jira:IPG-9/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /Command & details/i }))
    expect(screen.getByText(/workagent review jira:IPG-9/)).toBeInTheDocument()
    expect(screen.getByText("/tmp/transcript.jsonl")).toBeInTheDocument()
  })
})

describe("RunDetail duration copy and live elapsed timer (issue #308)", () => {
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
  })

  it("does not duplicate duration in subtitle when structured AcpTranscript shows Ran for", () => {
    mockRunData.current = {
      id: "db-308-acp",
      command: "start",
      args: ["308"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1_760_000_000,
      finished: 1_760_000_075,
      duration_ms: 75_000,
      target: "start:308",
      session_file: "",
      transcript_ready: false,
      session_type: "start",
      worktree: "/tmp/wt",
      last_seq: 2,
      lines: [
        { seq: 1, text: 'ACP:{"t":"message","text":"done"}' },
        { seq: 2, text: 'ACP:{"t":"turn_end"}' },
      ],
    }
    renderRunDetail("db-308-acp")

    const summaryHeader = screen.getByTestId("turn-summary-header")
    expect(summaryHeader).toHaveTextContent("Ran for 1m 15s")
    expect(screen.getAllByText(/1m 15s/)).toHaveLength(1)
  })

  it("recognizes whitespace-formatted ACP turn_end without duplicating duration", () => {
    mockRunData.current = {
      id: "db-308-acp-ws",
      command: "start",
      args: ["308"],
      state: "running",
      exit_code: null,
      truncated: false,
      created: 1_760_000_000,
      finished: 1_760_000_075,
      duration_ms: 75_000,
      target: "start:308",
      session_file: "",
      transcript_ready: false,
      session_type: "start",
      worktree: "/tmp/wt",
      last_seq: 2,
      lines: [
        { seq: 1, text: 'ACP:{"t": "message", "text": "done"}' },
        { seq: 2, text: 'ACP:{"t": "turn_end"}' },
      ],
    }
    renderRunDetail("db-308-acp-ws")

    const summaryHeader = screen.getByTestId("turn-summary-header")
    expect(summaryHeader).toHaveTextContent("Ran for 1m 15s")
    expect(screen.getAllByText(/1m 15s/)).toHaveLength(1)
  })

  it("renders Ran for duration in subtitle for completed non-ACP runs", () => {
    mockRunData.current = {
      id: "db-308-plain",
      command: "review",
      args: ["308"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1_760_000_000,
      finished: 1_760_000_042,
      duration_ms: 42_000,
      target: "review:308",
      session_file: "",
      transcript_ready: false,
      session_type: "review",
      worktree: "/tmp/wt",
      last_seq: 1,
      lines: [{ seq: 1, text: "done" }],
    }
    renderRunDetail("db-308-plain")

    expect(screen.getByText(/Ran for 42s/)).toBeInTheDocument()
    expect(screen.queryByTestId("turn-summary-header")).not.toBeInTheDocument()
  })

  it("hides live elapsed timer under 10s and ticks live past 10s for active runs", () => {
    vi.useFakeTimers()
    const baseMs = 1_760_000_000_000
    vi.setSystemTime(baseMs)

    mockRunData.current = {
      id: "db-308-short",
      command: "start",
      args: ["308"],
      state: "running",
      exit_code: null,
      truncated: false,
      created: Math.floor(baseMs / 1000) - 5,
      target: "308",
      session_file: "",
      transcript_ready: false,
      session_type: "start",
      worktree: "/tmp/wt",
      last_seq: 0,
      lines: [],
    }
    const { unmount } = renderRunDetail("db-308-short")
    expect(screen.queryByTestId("live-elapsed-timer")).not.toBeInTheDocument()
    unmount()

    mockRunData.current = {
      ...mockRunData.current,
      id: "db-308-long",
      created: Math.floor(baseMs / 1000) - 15,
    }
    renderRunDetail("db-308-long")
    expect(screen.getByTestId("live-elapsed-timer")).toHaveTextContent("Elapsed 15s")

    act(() => {
      vi.advanceTimersByTime(2000)
    })
    expect(screen.getByTestId("live-elapsed-timer")).toHaveTextContent("Elapsed 17s")
  })

  it("renders retry lineage links and failure_phase badge (#364)", () => {
    mockRunData.current = {
      id: "db-200",
      command: "review",
      args: ["k1"],
      state: "failed",
      exit_code: 1,
      truncated: false,
      created: 1700000000,
      target: "k1",
      session_file: "",
      transcript_ready: false,
      session_type: "review",
      worktree: "/tmp/wt",
      last_seq: 0,
      attempt_number: 2,
      retry_of_run_id: "db-199",
      retried_by_run_id: "db-201",
      failure_phase: "harness",
      lines: [],
    }
    renderRunDetail("db-200")
    expect(screen.getByText(/Attempt #2/)).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "retry of db-199" })).toHaveAttribute("href", "/runs/db-199")
    expect(screen.getByRole("link", { name: "Retried by db-201" })).toHaveAttribute("href", "/runs/db-201")
    expect(screen.getByText("harness")).toBeInTheDocument()
  })
})

describe("RunDetail ActionStreamFeed and Raw log toggle (issue #415)", () => {
  afterEach(() => cleanup())

  it("renders ActionStreamFeed by default and switches to raw log on toggle", () => {
    mockRunData.current = {
      id: "db-415",
      command: "start",
      args: ["415"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1_760_000_000,
      finished: 1_760_000_042,
      duration_ms: 42_000,
      target: "start:415",
      session_file: "",
      transcript_ready: false,
      session_type: "start",
      worktree: "/tmp/wt",
      harness_name: "agy",
      last_seq: 3,
      lines: [
        {
          seq: 1,
          kind: "action",
          stream: "action",
          text: JSON.stringify({
            id: "a1",
            type: "tool_call",
            title: "read_file",
            subtitle: "src/app.py",
            status: "done",
            detail: "ok",
            ts: "2026-01-01T00:00:01Z",
          }),
        },
        {
          seq: 2,
          kind: "action",
          stream: "action",
          text: JSON.stringify({
            id: "a2",
            type: "response",
            title: "Response ready",
            subtitle: "",
            status: "done",
            detail: "Implemented action feed.",
            ts: "2026-01-01T00:00:05Z",
          }),
        },
        {
          seq: 3,
          kind: "log",
          stream: "stdout",
          text: "raw stdout line 415",
        },
      ],
    }

    renderRunDetail("db-415")

    expect(screen.getByTestId("action-stream-feed")).toBeInTheDocument()
    expect(screen.getByText("Implemented action feed.")).toBeInTheDocument()
    expect(screen.queryByText("raw stdout line 415")).not.toBeInTheDocument()

    const toggle = screen.getByTestId("toggle-raw-log")
    fireEvent.click(toggle)
    expect(screen.getByText("raw stdout line 415")).toBeInTheDocument()

    fireEvent.click(toggle)
    expect(screen.queryByText("raw stdout line 415")).not.toBeInTheDocument()
  })

  it("renders Start Orchestrator on failed run without URI and Open Orchestrator when inherited (#424)", () => {
    mockRunData.current = {
      id: "db-424-fail",
      command: "review",
      args: ["github:o/r#1"],
      state: "failed",
      exit_code: 1,
      truncated: false,
      created: 1_760_000_000,
      target: "github:o/r#1",
      session_file: "",
      transcript_ready: false,
      session_type: "review",
      worktree: "/tmp/wt",
      last_seq: 0,
      lines: [],
    }
    renderRunDetail("db-424-fail")
    expect(screen.getByRole("button", { name: /^Start Orchestrator$/i })).toBeInTheDocument()

    cleanup()
    mockRunData.current = {
      ...mockRunData.current,
      id: "db-424-attached",
      notify_orchestrator_uri: "gmd://chat/https://gemini.google.com/app/run-orch",
    }
    renderRunDetail("db-424-attached")
    const link = screen.getByRole("link", { name: /^Open Orchestrator$/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/run-orch")
  })
})
