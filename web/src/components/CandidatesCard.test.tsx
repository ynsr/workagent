import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { CandidatesCard } from "@/components/CandidatesCard"
import { ConfirmProvider } from "@/lib/confirm"

const { recentIso, mutateAsync, useCandidatesIssuesSpy } = vi.hoisted(() => ({
  recentIso: new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString(),
  mutateAsync: vi.fn(() => Promise.resolve({ run_id: "run-1" })),
  useCandidatesIssuesSpy: vi.fn(),
}))

vi.mock("@/lib/queries", () => ({
  queryKeys: {
    candidatesPrs: ["candidates", "prs"],
    candidatesIssues: () => ["candidates", "issues"],
    candidatesWorktrees: ["candidates", "worktrees"],
    harnessOptions: (name: string) => ["harnesses", "options", name],
  },
  useConfig: () => ({ data: { default_harness: "agy", supported_harnesses: ["agy"], harnesses: [] } }),
  useCreateRun: () => ({ mutateAsync }),
  useRepos: () => ({ data: [{ name: "proj", path: "/repos/proj" }] }),
  useCandidatesPrs: () => ({
    data: {
      prs: [
        {
          key: "github:o/r#12",
          number: 12,
          title: "Fix bug",
          url: "https://github.com/o/r/pull/12",
          branch: "fix/bug",
          updated: recentIso,
          state: "open",
          repo: "o/r",
          repo_name: "proj",
          author: "alice",
        },
        {
          key: "github:o/other#13",
          number: 13,
          title: "Other repo PR",
          url: "https://github.com/o/other/pull/13",
          branch: "feat/other",
          updated: recentIso,
          state: "open",
          repo: "o/other",
          repo_name: "other",
          author: "bob",
        },
      ],
      warnings: [],
    },
    isPending: false,
    isError: false,
    isFetching: false,
  }),
  useCandidatesIssues: (...args: unknown[]) => {
    useCandidatesIssuesSpy(...args)
    return ({
    data: {
      issues: [
        {
          key: "IPG-77",
          title: "Add feature",
          url: "https://jira.example.com/browse/IPG-77",
          status: "To Do",
          created: recentIso,
          assignee: "me",
          creator: "me",
          repo_hint: "proj",
        },
        {
          key: "IPG-88",
          title: "Unmapped issue",
          url: "https://jira.example.com/browse/IPG-88",
          status: "To Do",
          created: recentIso,
          assignee: "me",
          creator: "me",
          repo_hint: "",
        },
      ],
      warnings: [],
    },
    isPending: false,
    isError: false,
    isFetching: false,
  })
  },
  useCandidatesWorktrees: () => ({
    data: {
      worktrees: [
        { path: "/wt/proj/feat-a", branch: "feat/a", repo: "/repos/proj", key_guess: "IPG-1" },
        { path: "/wt/other/feat-b", branch: "feat/b", repo: "/repos/other", key_guess: "IPG-2" },
      ],
      warnings: [],
    },
    isPending: false,
    isError: false,
    isFetching: false,
  }),
}))

function renderCard(props: { repoFilter?: string; repos?: { name: string; path: string }[] } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <ConfirmProvider>
          <CandidatesCard {...props} />
        </ConfirmProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  localStorage.clear()
  mutateAsync.mockClear()
  useCandidatesIssuesSpy.mockClear()
})

afterEach(cleanup)

describe("CandidatesCard Register buttons", () => {
  it("registers a candidate PR/MR row with --register-only", async () => {
    const user = userEvent.setup()
    renderCard()

    await user.click(screen.getAllByRole("button", { name: "Register" })[0]!)
    await user.click(screen.getByRole("button", { name: "Register #12" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "start",
      args: ["https://github.com/o/r/pull/12", "--register-only", "--repo", "proj"],
      confirm: true,
    })
  })

  it("opens Register dialog for a candidate issue row and submits --register-only", async () => {
    const user = userEvent.setup()
    renderCard()

    await user.click(screen.getByRole("tab", { name: /Recent issues/ }))
    await user.click(screen.getAllByRole("button", { name: "Register" })[0]!)
    expect(screen.getByRole("heading", { name: "Register IPG-77" })).toBeInTheDocument()

    await user.click(screen.getByText("Select a repo…"))
    await user.click(screen.getAllByText("proj").at(-1)!)
    const registerBtns = screen.getAllByRole("button", { name: "Register" })
    await user.click(registerBtns[registerBtns.length - 1]!)
    await user.click(screen.getByRole("button", { name: "Register" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "start",
      args: ["IPG-77", "--register-only", "--repo", "proj", "--depth", "7"],
      confirm: true,
    })
  })
})

describe("CandidatesCard cache behavior", () => {
  it("passes force=false for broad issues even when range=365 is persisted", () => {
    localStorage.setItem(
      "workagent.issuesFilter",
      JSON.stringify({ range: "365", scope: { mine: true, all: false } }),
    )
    renderCard()
    expect(useCandidatesIssuesSpy).toHaveBeenCalled()
    for (const call of useCandidatesIssuesSpy.mock.calls) {
      expect(call[0]).toBe(false)
    }
  })
})

describe("CandidatesCard repoFilter", () => {
  const repos = [
    { name: "proj", path: "/repos/proj" },
    { name: "other", path: "/repos/other" },
  ]

  it("filters PRs, worktrees, and issues by repoFilter and toggles unmapped issues", async () => {
    const user = userEvent.setup()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { rerender } = render(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <ConfirmProvider>
            <CandidatesCard repoFilter="proj" repos={repos} />
          </ConfirmProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )

    // PRs tab: only proj PR
    expect(screen.getByText("Fix bug")).toBeInTheDocument()
    expect(screen.queryByText("Other repo PR")).toBeNull()

    // Worktrees tab: only proj worktree
    await user.click(screen.getByRole("tab", { name: /Worktrees \(1\)/ }))
    expect(screen.getByText("feat/a")).toBeInTheDocument()
    expect(screen.queryByText("feat/b")).toBeNull()

    // Issues tab: only proj issue, plus unmapped toggle
    await user.click(screen.getByRole("tab", { name: /Recent issues \(1\)/ }))
    expect(screen.getByText("Add feature")).toBeInTheDocument()
    expect(screen.queryByText("Unmapped issue")).toBeNull()

    const toggle = screen.getByRole("button", { name: /show 1 unmapped issue/i })
    await user.click(toggle)
    expect(screen.getByText("Unmapped issue")).toBeInTheDocument()

    // Switching repoFilter resets unmapped toggle to false
    rerender(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <ConfirmProvider>
            <CandidatesCard repoFilter="other" repos={repos} />
          </ConfirmProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )
    expect(screen.queryByText("Unmapped issue")).toBeNull()
    expect(screen.getByRole("button", { name: /show 1 unmapped issue/i })).toBeInTheDocument()
  })

  it("shows all items and hides unmapped toggle when repoFilter is empty", async () => {
    const user = userEvent.setup()
    renderCard({ repoFilter: "", repos })
    expect(screen.getByText("Fix bug")).toBeInTheDocument()
    expect(screen.getByText("Other repo PR")).toBeInTheDocument()
    await user.click(screen.getByRole("tab", { name: /Recent issues \(2\)/ }))
    expect(screen.getByText("Unmapped issue")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /unmapped/i })).toBeNull()
  })
})
