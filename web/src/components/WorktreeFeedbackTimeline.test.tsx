import { describe, it, expect, vi, beforeEach, afterEach } from "vitest"
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { WorktreeFeedbackTimeline } from "./WorktreeFeedbackTimeline"
import { api, type WorktreeEntry, type WorktreeTimeline } from "@/lib/api"

const mockTimeline = vi.fn()
const mockMutate = vi.fn()

vi.mock("@/lib/queries", async () => {
  const actual = await vi.importActual<typeof import("@/lib/queries")>("@/lib/queries")
  return {
    ...actual,
    useWorktreeTimeline: (...args: unknown[]) => mockTimeline(...args),
    useCreateRun: () => ({
      mutate: mockMutate,
      isPending: false,
    }),
  }
})

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
  return {
    ...actual,
    api: {
      ...actual.api,
      worktreeTimeline: vi.fn(),
    },
  }
})

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

describe("WorktreeFeedbackTimeline", () => {
  beforeEach(() => {
    mockTimeline.mockReset()
    mockMutate.mockReset()
    vi.mocked(api.worktreeTimeline).mockReset()
  })

  afterEach(() => {
    cleanup()
  })

  it("renders failing checks, unresolved threads, events, and inline actions", () => {
    const timeline: WorktreeTimeline = {
      ref: "jira:IPG-146",
      checks: [
        {
          id: 1,
          worktree_ref: "jira:IPG-146",
          name: "pytest",
          commit_sha: "abc",
          status: "completed",
          conclusion: "failure",
          url: "https://ci/1",
          log_tail: "AssertionError: expected 1 == 2",
          updated_at: "2026-11-22T01:00:00Z",
        },
        {
          id: 2,
          worktree_ref: "jira:IPG-146",
          name: "lint",
          commit_sha: "abc",
          status: "completed",
          conclusion: "success",
          url: "https://ci/2",
          log_tail: "",
          updated_at: "2026-11-22T01:00:00Z",
        },
      ],
      threads: [
        {
          id: 10,
          worktree_ref: "jira:IPG-146",
          thread_id: "t1",
          author: "alice",
          file: "src/app.py",
          line: 42,
          body: "Please handle None here",
          resolved: false,
          is_bot: false,
          updated_at: "2026-11-22T01:01:00Z",
        },
      ],
      events: [
        {
          id: 100,
          worktree_ref: "jira:IPG-146",
          event_type: "ci_failed",
          summary: "CI failed: pytest",
          details: {},
          created_at: "2026-11-22T01:00:00Z",
        },
      ],
      summary: { failing_checks: ["pytest"], unresolved_threads: 1 },
    }
    mockTimeline.mockReturnValue({ data: timeline, isLoading: false, isError: false })

    const onFixCi = vi.fn()
    const onFixComments = vi.fn()

    wrap(
      <WorktreeFeedbackTimeline
        worktreeKey="jira:IPG-146"
        onFixCi={onFixCi}
        onFixComments={onFixComments}
      />,
    )

    expect(screen.getByText("pytest")).toBeInTheDocument()
    expect(screen.queryByText("lint")).not.toBeInTheDocument()
    expect(screen.getByText("Please handle None here")).toBeInTheDocument()
    expect(screen.getByText("CI failed: pytest")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: /Fix CI/i }))
    expect(onFixCi).toHaveBeenCalledWith(["pytest"])

    fireEvent.click(screen.getByRole("button", { name: /Fix comments/i }))
    expect(onFixComments).toHaveBeenCalledTimes(1)
  })

  it("renders Cleanup action when PR is merged and ready_to_merge", () => {
    mockTimeline.mockReturnValue({
      data: {
        ref: "jira:IPG-146",
        checks: [],
        threads: [],
        events: [],
        summary: { failing_checks: [], unresolved_threads: 0 },
      },
      isLoading: false,
      isError: false,
    })

    const onCleanup = vi.fn()
    const entry: WorktreeEntry = {
      branch: "feat/146",
      worktree: "/tmp/wt",
      repo: "/tmp/repo",
      kanban_column: "ready_to_merge",
      display_status: "Merged · Ready for cleanup",
      pr_detail: {
        number: 146,
        state: "merged",
        url: "https://github.com/o/r/pull/146",
        title: "T09 timeline",
        author: "alice",
        tool: "gh",
      },
    }

    wrap(
      <WorktreeFeedbackTimeline
        worktreeKey="jira:IPG-146"
        entry={entry}
        onCleanup={onCleanup}
      />,
    )

    expect(screen.getByText("Merged · Ready for cleanup")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /Cleanup/i }))
    expect(onCleanup).toHaveBeenCalledTimes(1)
  })

  it("renders Cleanup action when PR is merged even if kanban_column is not ready_to_merge", () => {
    mockTimeline.mockReturnValue({
      data: {
        ref: "jira:IPG-146",
        checks: [],
        threads: [],
        events: [],
        summary: { failing_checks: [], unresolved_threads: 0 },
      },
      isLoading: false,
      isError: false,
    })

    const onCleanup = vi.fn()
    const entry: WorktreeEntry = {
      branch: "feat/146",
      worktree: "/tmp/wt",
      repo: "/tmp/repo",
      kanban_column: "in_review",
      pr_detail: {
        number: 146,
        state: "merged",
        url: "https://github.com/o/r/pull/146",
        title: "T09 timeline",
        author: "alice",
        tool: "gh",
      },
    }

    wrap(
      <WorktreeFeedbackTimeline
        worktreeKey="jira:IPG-146"
        entry={entry}
        onCleanup={onCleanup}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: /Cleanup/i }))
    expect(onCleanup).toHaveBeenCalledTimes(1)
  })

  it("renders empty state when no checks, threads, or events exist", () => {
    mockTimeline.mockReturnValue({
      data: {
        ref: "jira:IPG-146",
        checks: [],
        threads: [],
        events: [],
        summary: { failing_checks: [], unresolved_threads: 0 },
      },
      isLoading: false,
      isError: false,
    })

    wrap(<WorktreeFeedbackTimeline worktreeKey="jira:IPG-146" />)
    expect(
      screen.getByText(/No CI checks, review threads, or timeline events recorded yet/i),
    ).toBeInTheDocument()
  })

  it("Fix CI launches adhoc run with failing job URL and cached 50-line log tail", async () => {
    const logLines = Array.from({ length: 60 }, (_, i) => `log-${i + 1}`).join("\n")
    mockTimeline.mockReturnValue({
      data: {
        ref: "jira:IPG-146",
        checks: [
          {
            id: 1,
            worktree_ref: "jira:IPG-146",
            name: "test",
            commit_sha: "abc",
            status: "failed",
            conclusion: "failure",
            url: "https://git.jibit.cloud/server/projectx/-/jobs/203729",
            log_tail: logLines,
            updated_at: "2026-11-24T01:00:00Z",
          },
        ],
        threads: [],
        events: [],
        summary: { failing_checks: ["test"], unresolved_threads: 0 },
      },
      isLoading: false,
      isError: false,
    })

    wrap(<WorktreeFeedbackTimeline worktreeKey="jira:IPG-146" />)
    fireEvent.click(screen.getByRole("button", { name: /Fix CI/i }))

    await waitFor(() => {
      expect(mockMutate).toHaveBeenCalledTimes(1)
    })
    expect(api.worktreeTimeline).not.toHaveBeenCalled()
    const payload = mockMutate.mock.calls[0]?.[0] as { command: string; args: string[]; confirm: boolean }
    expect(payload.command).toBe("adhoc")
    expect(payload.confirm).toBe(true)
    expect(payload.args[0]).toBe("jira:IPG-146")
    expect(payload.args[1]).toBe("--prompt")
    const prompt = payload.args[2] ?? ""
    expect(prompt).toContain("https://git.jibit.cloud/server/projectx/-/jobs/203729")
    expect(prompt).not.toContain("log-10\n")
    expect(prompt).toContain("log-11")
    expect(prompt).toContain("log-60")
  })

  it("Fix CI fetches missing logs via fetchLogs=true before launching run", async () => {
    mockTimeline.mockReturnValue({
      data: {
        ref: "github:o/r#1",
        checks: [
          {
            id: 1,
            worktree_ref: "github:o/r#1",
            name: "pytest",
            commit_sha: "abc",
            status: "completed",
            conclusion: "failure",
            url: "https://github.com/o/r/actions/runs/50/job/60",
            log_tail: "",
            updated_at: "2026-11-24T01:00:00Z",
          },
        ],
        threads: [],
        events: [],
        summary: { failing_checks: ["pytest"], unresolved_threads: 0 },
      },
      isLoading: false,
      isError: false,
    })
    vi.mocked(api.worktreeTimeline).mockResolvedValue({
      ref: "github:o/r#1",
      checks: [
        {
          id: 1,
          worktree_ref: "github:o/r#1",
          name: "pytest",
          commit_sha: "abc",
          status: "completed",
          conclusion: "failure",
          url: "https://github.com/o/r/actions/runs/50/job/60",
          log_tail: "E AssertionError: 1 != 2",
          updated_at: "2026-11-24T01:00:00Z",
        },
      ],
      threads: [],
      events: [],
      summary: { failing_checks: ["pytest"], unresolved_threads: 0 },
    })

    wrap(<WorktreeFeedbackTimeline worktreeKey="github:o/r#1" />)
    fireEvent.click(screen.getByRole("button", { name: /Fix CI/i }))

    await waitFor(() => {
      expect(mockMutate).toHaveBeenCalledTimes(1)
    })
    expect(api.worktreeTimeline).toHaveBeenCalledWith("github:o/r#1", 100, { fetchLogs: true })
    const payload = mockMutate.mock.calls[0]?.[0] as { args: string[] }
    const prompt = payload.args[2] ?? ""
    expect(prompt).toContain("https://github.com/o/r/actions/runs/50/job/60")
    expect(prompt).toContain("E AssertionError: 1 != 2")
  })

  it("collapses consecutive duplicate state-transition events in History", () => {
    const timeline: WorktreeTimeline = {
      ref: "ao/replace-iban/ipg-1075",
      checks: [],
      threads: [],
      events: [
        { id: 1, worktree_ref: "ao/replace-iban/ipg-1075", event_type: "ci_passed", summary: "CI passed", details: {}, created_at: "2026-11-25T06:22:01Z" },
        { id: 2, worktree_ref: "ao/replace-iban/ipg-1075", event_type: "ci_passed", summary: "CI passed", details: {}, created_at: "2026-11-25T06:22:02Z" },
        { id: 3, worktree_ref: "ao/replace-iban/ipg-1075", event_type: "ci_passed", summary: "CI passed", details: {}, created_at: "2026-11-25T06:22:03Z" },
        { id: 4, worktree_ref: "ao/replace-iban/ipg-1075", event_type: "ci_running", summary: "CI running", details: {}, created_at: "2026-11-25T06:52:01Z" },
        { id: 5, worktree_ref: "ao/replace-iban/ipg-1075", event_type: "ci_running", summary: "CI running", details: {}, created_at: "2026-11-25T06:52:02Z" },
        { id: 6, worktree_ref: "ao/replace-iban/ipg-1075", event_type: "review_comments_arrived", summary: "5 unresolved review comments", details: {}, created_at: "2026-11-25T06:52:03Z" },
        { id: 7, worktree_ref: "ao/replace-iban/ipg-1075", event_type: "review_comments_arrived", summary: "5 unresolved review comments", details: {}, created_at: "2026-11-25T06:52:04Z" },
        { id: 8, worktree_ref: "ao/replace-iban/ipg-1075", event_type: "ci_passed", summary: "CI passed", details: {}, created_at: "2026-11-25T07:05:00Z" },
      ],
      summary: { failing_checks: [], unresolved_threads: 0 },
    }
    mockTimeline.mockReturnValue({ data: timeline, isLoading: false, isError: false })

    wrap(<WorktreeFeedbackTimeline worktreeKey="ao/replace-iban/ipg-1075" />)

    expect(screen.getAllByText("CI passed")).toHaveLength(2)
    expect(screen.getAllByText("CI running")).toHaveLength(1)
    expect(screen.getAllByText("5 unresolved review comments")).toHaveLength(1)
  })

  it("renders a ci_cancelled event and collapses consecutive duplicates", () => {
    const timeline: WorktreeTimeline = {
      ref: "ao/replace-iban/ipg-283",
      checks: [],
      threads: [],
      events: [
        { id: 1, worktree_ref: "ao/replace-iban/ipg-283", event_type: "ci_failed", summary: "CI failed", details: {}, created_at: "2026-11-25T06:22:01Z" },
        { id: 2, worktree_ref: "ao/replace-iban/ipg-283", event_type: "ci_cancelled", summary: "CI cancelled", details: {}, created_at: "2026-11-25T06:30:01Z" },
        { id: 3, worktree_ref: "ao/replace-iban/ipg-283", event_type: "ci_cancelled", summary: "CI cancelled", details: {}, created_at: "2026-11-25T06:31:01Z" },
      ],
      summary: { failing_checks: [], unresolved_threads: 0 },
    }
    mockTimeline.mockReturnValue({ data: timeline, isLoading: false, isError: false })

    wrap(<WorktreeFeedbackTimeline worktreeKey="ao/replace-iban/ipg-283" />)

    expect(screen.getAllByText("CI cancelled")).toHaveLength(1)
  })

  it("opens a confirmation dialog instead of calling cleanup directly when onCleanup is omitted", async () => {
    mockTimeline.mockReturnValue({
      data: {
        ref: "jira:IPG-146",
        checks: [],
        threads: [],
        events: [],
        summary: { failing_checks: [], unresolved_threads: 0 },
      },
      isLoading: false,
      isError: false,
    })

    const entry: WorktreeEntry = {
      branch: "feat/146",
      worktree: "/tmp/wt",
      repo: "/tmp/repo",
      kanban_column: "ready_to_merge",
      pr_detail: {
        number: 146,
        state: "merged",
        url: "https://github.com/o/r/pull/146",
        title: "Merged PR",
        author: "alice",
        tool: "gh",
      },
    }

    wrap(<WorktreeFeedbackTimeline worktreeKey="jira:IPG-146" entry={entry} />)

    fireEvent.click(screen.getByRole("button", { name: /^Cleanup$/i }))
    expect(mockMutate).not.toHaveBeenCalled()

    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("Cleanup jira:IPG-146?")
    expect(dialog).toHaveTextContent(/Removes the local worktree directory for jira:IPG-146/i)

    const cancelBtn = screen.getByRole("button", { name: /^Cancel$/i })
    await waitFor(() => {
      expect(cancelBtn).toHaveFocus()
    })

    fireEvent.click(cancelBtn)
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
    })
    expect(mockMutate).not.toHaveBeenCalled()

    // Re-open and confirm
    fireEvent.click(screen.getByRole("button", { name: /^Cleanup$/i }))
    const confirmBtn = await screen.findByRole("button", { name: /^Cleanup$/i })
    fireEvent.click(confirmBtn)

    await waitFor(() => {
      expect(mockMutate).toHaveBeenCalledTimes(1)
    })
    expect(mockMutate).toHaveBeenCalledTimes(1)
    const callArgs = mockMutate.mock.calls[0] as [
      { command: string; args: string[]; confirm: boolean },
      { onSuccess: () => void; onError: (err: unknown) => void },
    ]
    expect(callArgs[0]).toEqual({
      command: "cleanup",
      args: ["jira:IPG-146"],
      confirm: true,
    })
    expect(typeof callArgs[1].onSuccess).toBe("function")
    expect(typeof callArgs[1].onError).toBe("function")
  })
})
