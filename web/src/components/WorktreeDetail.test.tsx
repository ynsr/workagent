import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { WorktreeDetail } from "@/components/WorktreeDetail"
import type { WorktreeEntry } from "@/lib/api"

const { mockConfig } = vi.hoisted(() => ({
  mockConfig: {
    default_harness: "agy",
    supported_harnesses: ["agy", "omp"],
    harnesses: [
      { name: "agy", label: "Antigravity (agy-guard)", binary: "agy-guard", available: true },
      { name: "omp", label: "OMP (omp)", binary: "omp", available: true },
    ],
  },
}))

vi.mock("@/lib/queries", () => ({
  queryKeys: { runs: ["runs"], harnessOptions: (name: string) => ["harnesses", "options", name] },
  useActions: () => ({ data: { actions: [] } }),
  useWorktreeWatcher: () => ({ data: null }),
  useConfig: () => ({ data: mockConfig }),
  useCreateRun: () => ({ mutateAsync: vi.fn(), mutate: vi.fn(), isPending: false }),
  useWorktreeTimeline: () => ({
    data: { ref: "jira:IPG-1", checks: [], threads: [], events: [], summary: { failing_checks: [], unresolved_threads: 0 } },
    isLoading: false,
    isError: false,
  }),
}))

const ENTRY: WorktreeEntry = {
  branch: "feat/test",
  worktree: "/tmp/wt",
  repo: "proj",
}

function renderDetail(opts?: { networkExposed?: boolean }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <WorktreeDetail
          entry={ENTRY}
          worktreeKey="jira:IPG-1"
          mode="view"
          onSave={vi.fn()}
          onClose={vi.fn()}
          networkExposed={opts?.networkExposed}
        />
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.restoreAllMocks()
})

afterEach(cleanup)

describe("WorktreeDetail terminal harness", () => {
  it("renders compact HarnessPicker and forwards selected harness to /terminal", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ id: 1, session_file: "", worktree: "/tmp/wt", mode: "harness" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )
    const user = userEvent.setup()
    renderDetail()

    await user.click(screen.getByRole("button", { name: "Terminal" }))
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "omp" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Harness" }))

    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/worktrees/jira%3AIPG-1/terminal",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ mode: "harness", harness: "omp" }),
      }),
    )
  })

  it("omits harness from /terminal body when default is selected", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ id: 1, session_file: "", worktree: "/tmp/wt", mode: "harness" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )
    const user = userEvent.setup()
    renderDetail()

    await user.click(screen.getByRole("button", { name: "Terminal" }))
    await user.click(screen.getByRole("button", { name: "Harness" }))

    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/worktrees/jira%3AIPG-1/terminal",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ mode: "harness" }),
      }),
    )
  })

  it("disables Harness and ProdTest with explanation when networkExposed is true", async () => {
    const user = userEvent.setup()
    renderDetail({ networkExposed: true })

    await user.click(screen.getByRole("button", { name: "Terminal" }))

    expect(screen.getByRole("button", { name: "Harness" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "ProdTest" })).toBeDisabled()
    expect(screen.getByText("Disabled while server is network-exposed.")).toBeInTheDocument()
  })
})

describe("WorktreeDetail title", () => {
  it("shows PR/MR title instead of branch name when pr_detail.title is present", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <WorktreeDetail
            entry={{
              ...ENTRY,
              pr_detail: {
                number: 42,
                state: "open",
                title: "Fix status refresh button",
                author: "alice",
                url: "https://example.com/pr/42",
                tool: "gh",
              },
            }}
            worktreeKey="jira:IPG-1"
            mode="view"
            onSave={vi.fn()}
            onClose={vi.fn()}
          />
        </QueryClientProvider>
      </MemoryRouter>,
    )

    expect(screen.getByText("Fix status refresh button")).toBeInTheDocument()
    // Branch name remains visible in the detail list
    expect(screen.getByText("feat/test")).toBeInTheDocument()
  })

  it("falls back to branch name when no PR/MR title exists", () => {
    renderDetail()
    expect(screen.getAllByText("feat/test").length).toBeGreaterThanOrEqual(2)
  })

  it("forwards onCleanup to WorktreeFeedbackTimeline for merged PRs", async () => {
    const onCleanup = vi.fn()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <WorktreeDetail
            entry={{
              ...ENTRY,
              pr_detail: {
                number: 42,
                state: "merged",
                title: "Merged PR",
                author: "alice",
                url: "https://example.com/pr/42",
                tool: "gh",
              },
            }}
            worktreeKey="jira:IPG-1"
            mode="view"
            onSave={vi.fn()}
            onClose={vi.fn()}
            onCleanup={onCleanup}
          />
        </QueryClientProvider>
      </MemoryRouter>,
    )

    await user.click(screen.getByRole("button", { name: /^Cleanup$/i }))
    expect(onCleanup).toHaveBeenCalledTimes(1)
    expect(onCleanup).toHaveBeenCalledWith("jira:IPG-1")
  })

  it("omits stale Runs, Flows, and Close buttons while keeping Open Workspace and Path copy", () => {
    renderDetail()
    expect(screen.queryByRole("button", { name: /^Runs$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /^Flows$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /^Close$/i })).not.toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Open Workspace" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /Copy worktree path/i })).toBeInTheDocument()
  })
})
