import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, useLocation } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ConfirmProvider } from "@/lib/confirm"
import { Dashboard } from "@/pages/Dashboard"
import type * as QueriesModule from "@/lib/queries"

const {
  mutateAsync,
  mockConfig,
  mockStatusAll,
  mockStatusInactive,
  mockStatusDeleted,
  mockRepos,
  mockFlows,
  mockCandidatesPrs,
} = vi.hoisted(() => ({
  mutateAsync: vi.fn(() => Promise.resolve({ run_id: "run-1" })),
  mockConfig: {
    default_harness: "agy",
    supported_harnesses: ["agy", "omp"],
    harnesses: [
      { name: "agy", label: "Antigravity (agy-guard)", binary: "agy-guard", available: true },
      { name: "omp", label: "OMP (omp)", binary: "omp", available: true },
    ],
  },
  mockStatusAll: vi.fn(() => ({})),
  mockStatusInactive: vi.fn(() => ({})),
  mockStatusDeleted: vi.fn(() => ({})),
  mockRepos: vi.fn(() => [] as { name: string; path: string; release_branch?: string }[]),
  mockFlows: vi.fn(() => ({ flows: [] as unknown[] })),
  mockCandidatesPrs: vi.fn(() => ({ prs: [] as unknown[], warnings: [] as string[] })),
}))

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
    useConfig: () => ({ data: mockConfig }),
    useCreateRun: () => ({ mutateAsync }),
    useStatusAll: () => ({
      data: mockStatusAll(),
      isPending: false,
      isFetching: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }),
    useStatusInactive: () => settled(mockStatusInactive())(),
    useStatusDeleted: () => settled(mockStatusDeleted())(),
    useInfo: settled({ version: "1", host: "127.0.0.1", port: 8000, network_exposed: false }),
    useRepos: () => settled(mockRepos())(),
    useLinks: settled({ trackers: {}, worktrees: {} }),
    useFlows: () => settled(mockFlows())(),
    useActions: settled({ actions: [] }),
    useFlowTemplates: settled({ templates: [] }),
    useRuns: settled([]),
    useCandidatesPrs: () => settled(mockCandidatesPrs())(),
    useCandidatesIssues: settled({ issues: [], warnings: [] }),
    useCandidatesWorktrees: settled({ worktrees: [], warnings: [] }),
    useStopTerminal: () => ({ mutate: vi.fn() }),
  }
})

function LocationEcho() {
  const loc = useLocation()
  return <div data-testid="location-echo">{`${loc.pathname}${loc.search}`}</div>
}

function renderDashboard(initialEntry = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <QueryClientProvider client={client}>
        <ConfirmProvider>
          <Dashboard />
          <LocationEcho />
        </ConfirmProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  localStorage.clear()
  mutateAsync.mockClear()
  mockStatusAll.mockReturnValue({})
  mockStatusInactive.mockReturnValue({})
  mockStatusDeleted.mockReturnValue({})
  mockRepos.mockReturnValue([])
  mockFlows.mockReturnValue({ flows: [] })
  mockCandidatesPrs.mockReturnValue({ prs: [], warnings: [] })
})

afterEach(cleanup)

describe("Dashboard bulk confirm harness", () => {
  const ONE_WORKTREE = {
    "jira:IPG-1": {
      issue: "IPG-1",
      repo: "alpha",
      branch: "feat/IPG-1",
      worktree: "/tmp/wt-1",
      wt_valid: true,
    },
  }

  it("disables Sync, Review, and Fix PR comments when no rows are selected and no repo filter is set", async () => {
    const user = userEvent.setup()
    renderDashboard()

    await user.click(screen.getByRole("button", { name: "Bulk actions" }))
    expect(screen.getByRole("button", { name: "Sync" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "Review" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "Fix PR comments" })).toBeDisabled()
  })

  it("forwards --harness from Sync confirm dialog for selected rows", async () => {
    mockStatusAll.mockReturnValue(ONE_WORKTREE)
    const user = userEvent.setup()
    renderDashboard()

    await user.click(screen.getAllByRole("checkbox", { name: "Select jira:IPG-1" })[0]!)
    await user.click(screen.getByRole("button", { name: "Bulk actions" }))
    await user.click(screen.getByRole("button", { name: "Sync (1)" }))
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "omp" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Sync 1" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "sync",
      args: ["jira:IPG-1", "--harness", "omp"],
      confirm: true,
    })
  })

  it("forwards --harness from Review confirm dialog for selected rows", async () => {
    mockStatusAll.mockReturnValue(ONE_WORKTREE)
    const user = userEvent.setup()
    renderDashboard()

    await user.click(screen.getAllByRole("checkbox", { name: "Select jira:IPG-1" })[0]!)
    await user.click(screen.getByRole("button", { name: "Bulk actions" }))
    await user.click(screen.getByRole("button", { name: "Review (1)" }))
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "agy" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Review 1" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "review",
      args: ["jira:IPG-1", "--harness", "agy"],
      confirm: true,
    })
  })

  it("forwards --harness from Fix PR comments confirm dialog for selected rows", async () => {
    mockStatusAll.mockReturnValue(ONE_WORKTREE)
    const user = userEvent.setup()
    renderDashboard()

    await user.click(screen.getAllByRole("checkbox", { name: "Select jira:IPG-1" })[0]!)
    await user.click(screen.getByRole("button", { name: "Bulk actions" }))
    await user.click(screen.getByRole("button", { name: "Fix (1)" }))
    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "omp" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Fix 1" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "review",
      args: ["jira:IPG-1", "--fix-comments", "--harness", "omp"],
      confirm: true,
    })
  })

  it("opens and closes the New Task launch drawer", async () => {
    const user = userEvent.setup()
    renderDashboard()

    const trigger = screen.getByRole("button", { name: "New Task" })
    await user.click(trigger)
    expect(screen.getByRole("dialog", { name: "New Task" })).toBeInTheDocument()

    await user.keyboard("{Escape}")
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "New Task" })).not.toBeInTheDocument(),
    )
    expect(trigger).toHaveFocus()
  })

  it("does not execute Sync immediately — opens confirm dialog first", async () => {
    mockStatusAll.mockReturnValue(ONE_WORKTREE)
    const user = userEvent.setup()
    renderDashboard()

    await user.click(screen.getAllByRole("checkbox", { name: "Select jira:IPG-1" })[0]!)
    await user.click(screen.getByRole("button", { name: "Bulk actions" }))
    await user.click(screen.getByRole("button", { name: "Sync (1)" }))

    expect(mutateAsync).not.toHaveBeenCalled()
    expect(screen.getByRole("alertdialog")).toBeInTheDocument()
  })

  it("navigates to Launch Sync card on StatusTable row Sync overlay click without calling mutateAsync", async () => {
    mockStatusAll.mockReturnValue({
      "jira:IPG-1": {
        issue: "IPG-1",
        branch: "feat/IPG-1",
        worktree: "/tmp/wt-1",
        wt_valid: true,
      },
    })
    const user = userEvent.setup()
    renderDashboard()

    await user.click(screen.getAllByRole("button", { name: "Sync jira:IPG-1" })[0]!)

    expect(mutateAsync).not.toHaveBeenCalled()
    expect(screen.getByTestId("location-echo")).toHaveTextContent(
      "/launch?mode=sync&ref=jira%3AIPG-1",
    )
  })
})

describe("Dashboard page-wide repo filter", () => {
  const REPOS = [
    { name: "alpha", path: "/repos/alpha", release_branch: "release" },
    { name: "beta", path: "/repos/beta", release_branch: "release" },
    { name: "gamma", path: "/repos/gamma", release_branch: "release" },
  ]

  it("omits inline RepoScopeBar and duplicate inner Filter by repo, and filters banners + sections via active repo", async () => {
    mockRepos.mockReturnValue(REPOS)
    mockStatusAll.mockReturnValue({
      "a-1": { repo: "/repos/alpha", branch: "feat/a1", worktree: "/wt/a1", wt_valid: true },
      "b-1": { repo: "/repos/beta", branch: "feat/b1", worktree: "/wt/b1", wt_valid: false },
    })
    mockFlows.mockReturnValue({
      flows: [
        { id: "f1", status: "paused", worktree_ref: "b-1", repo_snapshot: { repo: "/repos/beta" } },
      ],
    })

    const { unmount } = renderDashboard()
    expect(screen.queryByRole("region", { name: "Repository filter" })).toBeNull()
    expect(screen.queryByRole("tablist", { name: /filter by repo/i })).toBeNull()
    expect(screen.getByText(/1 paused flow/i)).toBeInTheDocument()
    expect(screen.getByText(/1 worktree is invalid/i)).toBeInTheDocument()
    unmount()

    // Filter to alpha: beta's invalid worktree and paused flow disappear
    renderDashboard("/?repo=alpha")
    expect(screen.queryByText(/paused flow/i)).toBeNull()
    expect(screen.queryByText(/worktree is invalid/i)).toBeNull()
  })

  it("shows in-section empty state for a repo with 0 active worktrees while keeping Candidates & Release visible", async () => {
    const user = userEvent.setup()
    mockRepos.mockReturnValue(REPOS)
    mockStatusAll.mockReturnValue({
      "a-1": { repo: "/repos/alpha", branch: "feat/a1", worktree: "/wt/a1", wt_valid: true },
    })

    renderDashboard("/?repo=gamma")
    expect(screen.getByText("No active worktrees in gamma")).toBeInTheDocument()
    expect(screen.getByText("Candidates")).toBeInTheDocument()
    expect(screen.getByText(/Ready to release/)).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Show all repos" }))
    expect(screen.queryByText("No active worktrees in gamma")).toBeNull()
  })

  it("scopes bulk Sync and Cleanup merged to the selected repo when 0 checkboxes are selected", async () => {
    const user = userEvent.setup()
    mockRepos.mockReturnValue(REPOS)
    mockStatusAll.mockReturnValue({
      "a-open": {
        repo: "/repos/alpha",
        branch: "feat/open",
        worktree: "/wt/a-open",
        wt_valid: true,
        pr_detail: { number: 1, state: "open", url: "https://x/1" },
      },
      "a-merged": {
        repo: "/repos/alpha",
        branch: "feat/merged",
        worktree: "/wt/a-merged",
        wt_valid: true,
        pr_detail: { number: 2, state: "merged", url: "https://x/2" },
      },
      "b-merged": {
        repo: "/repos/beta",
        branch: "feat/b-merged",
        worktree: "/wt/b-merged",
        wt_valid: true,
        pr_detail: { number: 3, state: "merged", url: "https://x/3" },
      },
    })

    renderDashboard("/?repo=alpha")

    // Sync alpha (2): dispatches per-key for alpha only, never --all
    await user.click(screen.getByRole("button", { name: "Bulk actions" }))
    await user.click(screen.getByRole("button", { name: "Sync alpha (2)" }))
    await user.click(screen.getByRole("button", { name: "Sync 2" }))

    expect(mutateAsync).toHaveBeenCalledTimes(2)
    expect(mutateAsync).toHaveBeenCalledWith({ command: "sync", args: ["a-merged"], confirm: true })
    expect(mutateAsync).toHaveBeenCalledWith({ command: "sync", args: ["a-open"], confirm: true })

    mutateAsync.mockClear()

    // Cleanup merged in alpha: only dispatches cleanup for a-merged, never a-open or b-merged
    await user.click(screen.getByRole("button", { name: "Bulk actions" }))
    await user.click(screen.getByRole("button", { name: "Cleanup alpha (1)" }))
    await user.click(screen.getByRole("button", { name: "Cleanup 1" }))

    expect(mutateAsync).toHaveBeenCalledTimes(1)
    expect(mutateAsync).toHaveBeenCalledWith({
      command: "cleanup",
      args: ["a-merged", "--no-run-tests", "--no-auto-fix-tests", "--no-auto-sync"],
      confirm: true,
    })
  })

  it("omits Copy JSON and Download CSV from the Bulk actions menu", async () => {
    const user = userEvent.setup()
    renderDashboard()
    await user.click(screen.getByRole("button", { name: "Bulk actions" }))
    expect(screen.queryByRole("button", { name: /Copy JSON/i })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /Download CSV/i })).not.toBeInTheDocument()
  })
})
