import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import { ConfirmProvider } from "@/lib/confirm"
import { MessageRowActions } from "./MessageRowActions"
import { MessageDetail } from "./MessageDetail"
import { api, type ActivityResponse, type MessageRow, type Run, type RunDetail } from "@/lib/api"
import type * as QueriesModule from "@/lib/queries"

const mockCreateRun = vi.fn().mockResolvedValue({ run_id: "db-99" })
const mockResumeRun = vi.fn().mockResolvedValue({ id: "db-42", session_file: "/tmp/s.jsonl", worktree: "/tmp/r1" })
const mockFollowUpRun = vi.fn().mockResolvedValue({ run_id: "db-99", continued_from_run_id: 42, worktree_ref: "" })
let mockActivityData: ActivityResponse = { items: [], active_count: 0, total: 0 }
let mockRunDetail: RunDetail | undefined = undefined

vi.mock("@/lib/queries", async () => {
  const actual = await vi.importActual<typeof QueriesModule>("@/lib/queries")
  const settled = <T,>(data: T) => () => ({
    data,
    isPending: false,
    isFetching: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  })
  return {
    ...actual,
    useActions: settled({ actions: [] }),
    useFlowTemplates: settled({ templates: [] }),
    usePtySessions: settled({ sessions: [] }),
    useConfig: settled({ default_harness: "omp", supported_harnesses: ["omp", "agy", "gmd"], harnesses: [] }),
    useHarnessOptions: settled({ models: [], efforts: [], supports_acp: false }),
    useCreateRun: () => ({ mutateAsync: mockCreateRun, mutate: vi.fn(), isPending: false }),
    useCancelRun: () => ({ mutate: vi.fn(), isPending: false }),
    useCancelFlow: () => ({ mutate: vi.fn(), isPending: false }),
    useResumeRun: () => ({ mutateAsync: mockResumeRun, isPending: false }),
    useActivity: () => ({ data: mockActivityData, isPending: false, isError: false, error: null, refetch: vi.fn() }),
    useRun: () => ({ data: mockRunDetail, isPending: false, isError: false, error: null }),
    useFlowEvents: () => ({ data: { flow_id: 0, events: [] }, isPending: false }),
  }
})

afterEach(() => {
  cleanup()
  mockCreateRun.mockClear()
  mockResumeRun.mockClear()
  mockFollowUpRun.mockClear()
  mockActivityData = { items: [], active_count: 0, total: 0 }
  mockRunDetail = undefined
})

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <ConfirmProvider>{ui}</ConfirmProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

const BASE_ROW: MessageRow = {
  id: 1,
  message_id: "p1",
  thread_id: "t1",
  app_name: "mattermost",
  sender_username: "alice",
  content: "deploy broke",
  ts: "2026-12-26T10:00:00Z",
  repos: ["r1"],
  added_at: "2026-12-26T10:00:00Z",
  run_count: 0,
  latest_run: null,
}

describe("MessageRowActions sessions & resume", () => {
  it("shows disabled Resume with tooltip when no resumable session exists", () => {
    wrap(<MessageRowActions row={BASE_ROW} />)
    const resumeBtn = screen.getByRole("button", { name: /Resume/i })
    expect(resumeBtn).toBeDisabled()
    expect(resumeBtn).toHaveAttribute("title", expect.stringContaining("No resumable session"))
    expect(screen.getByRole("button", { name: /Open runs/i })).toBeInTheDocument()
  })

  it("renders RunResumeActions for terminal-resumable latest_run", async () => {
    const user = userEvent.setup()
    wrap(
      <MessageRowActions
        row={{
          ...BASE_ROW,
          run_count: 2,
          latest_run: {
            id: "db-42",
            harness_name: "omp",
            model_id: "claude",
            state: "succeeded",
            session_file: "/tmp/s.jsonl",
            transcript_ready: true,
            resume_command: "cd /tmp/r1 && omp --resume /tmp/s.jsonl",
            workdir: "/tmp/r1",
            created_at: "2026-12-26T10:05:00Z",
          },
        }}
      />,
    )
    const btn = screen.getByRole("button", { name: /Resume transcript of run db-42/i })
    expect(btn).not.toBeDisabled()
    await user.click(btn)
    expect(mockResumeRun).toHaveBeenCalledWith("db-42")
  })

  it("renders Open chat link for gmd latest_run with chat_url", () => {
    wrap(
      <MessageRowActions
        row={{
          ...BASE_ROW,
          run_count: 1,
          latest_run: {
            id: "db-55",
            harness_name: "gmd",
            model_id: "",
            state: "succeeded",
            session_file: "",
            transcript_ready: false,
            resume_command: "",
            chat_url: "https://gemini.google.com/app/abc",
            workdir: "/tmp/r1",
            created_at: "2026-12-26T10:05:00Z",
          },
        }}
      />,
    )
    const link = screen.getByRole("link", { name: /Open chat/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/abc")
  })

  it("does not render Open chat link for non-http chat_url schemes", () => {
    wrap(
      <MessageRowActions
        row={{
          ...BASE_ROW,
          run_count: 1,
          latest_run: {
            id: "db-56",
            harness_name: "gmd",
            model_id: "",
            state: "succeeded",
            session_file: "",
            transcript_ready: false,
            resume_command: "",
            chat_url: "javascript:alert(1)",
            workdir: "/tmp/r1",
            created_at: "2026-12-26T10:05:00Z",
          },
        }}
      />,
    )
    expect(screen.queryByRole("link", { name: /Open chat/i })).not.toBeInTheDocument()
  })
})

describe("MessageDetail Activity list", () => {
  it("lists linked runs in ActivityList and submits follow-up", async () => {
    const user = userEvent.setup()
    const runRow: Run = {
      id: "db-42",
      command: "message",
      args: ["custom-prompt", "p1"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1766743500,
      target: "message:p1",
      session_file: "/tmp/s.jsonl",
      transcript_ready: true,
      session_type: null,
      worktree: "/tmp/r1",
      workdir: "/tmp/r1",
      harness_name: "omp",
      model_id: "sonnet",
      resume_command: "cd /tmp/r1 && omp --resume /tmp/s.jsonl",
      last_seq: 1,
    }
    mockActivityData = {
      active_count: 0,
      total: 1,
      items: [
        {
          kind: "run",
          id: "db-42",
          run_id: "db-42",
          status: "succeeded",
          created_at: "2026-12-26T10:05:00Z",
          updated_at: "2026-12-26T10:05:00Z",
          sort_at: "2026-12-26T10:05:00Z",
          worktree_ref: "",
          repo: "",
          title: "message custom-prompt",
          run: runRow,
        },
      ],
    }
    mockRunDetail = { ...runRow, lines: [] }

    const spy = vi.spyOn(api, "followUpRun").mockImplementation(mockFollowUpRun)
    wrap(<MessageDetail row={{ ...BASE_ROW, run_count: 1 }} />)
    expect(screen.getByText("Activity")).toBeInTheDocument()
    const rowEl = screen.getByTestId("activity-row-db-42")
    expect(rowEl).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /Open run db-42/i })).toHaveAttribute("href", "/runs/db-42")

    // Expand the ActivityList row inline
    const toggle = rowEl.querySelector('[role="button"]')!
    await user.click(toggle)
    await user.click(screen.getByRole("button", { name: /Follow-up/i }))
    await user.type(screen.getByPlaceholderText(/Send a follow-up instruction/i), "check metrics too")
    await user.click(screen.getByRole("button", { name: /Send/i }))

    expect(spy).toHaveBeenCalledWith("db-42", {
      prompt: "check metrics too",
      harness: "omp",
      run_mode: "headless",
    })
    spy.mockRestore()
  })
})
