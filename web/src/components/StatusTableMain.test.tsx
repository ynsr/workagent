import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { StatusTable } from "./StatusTableMain"
import type { StatusTableActions } from "./StatusTable"
import type { PrDetail, Repo, WorktreeMap } from "@/lib/api"

afterEach(cleanup)

const noopActions: StatusTableActions = {
  onOpenWorktree: vi.fn(),
  onOpenRun: vi.fn(),
}

function renderTable(worktrees: WorktreeMap) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <StatusTable worktrees={worktrees} actions={noopActions} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe("StatusTable PR column", () => {
  it("shows a visible link label and clean tooltip for a minimal recorded PR without title", () => {
    // Matches backend _recorded_pr(): { number, state: "", url } (no title/author/tool)
    const minimalPr: PrDetail = {
      number: 270,
      state: "",
      url: "https://github.com/ynsr/workagent/pull/270",
    }

    renderTable({
      "github:ynsr/workagent#267": {
        worktree: "/home/bs/dev/worktrees/workagent/267--impl",
        branch: "267--impl",
        repo: "/home/bs/projects/personal/workagent",
        pr: "PR #270",
        pr_detail: minimalPr,
        wt_valid: true,
      },
    })

    const links = screen.getAllByRole("link", { name: "PR #270" })
    expect(links.length).toBeGreaterThanOrEqual(1)
    expect(links[0]!.getAttribute("href")).toBe("https://github.com/ynsr/workagent/pull/270")
    expect(links[0]!.getAttribute("title")).not.toContain("undefined")

    const badges = screen.getAllByText("#270")
    expect(badges.length).toBeGreaterThanOrEqual(1)
    const badgeTip = badges[0]!.closest("[title]")?.getAttribute("title") ?? ""
    expect(badgeTip).toBe("#270")
    expect(badgeTip).not.toContain("undefined")
  })

  it("shows PR title when pr_detail.title is present", () => {
    renderTable({
      "github:ynsr/workagent#267": {
        worktree: "/home/bs/dev/worktrees/workagent/267--impl",
        branch: "267--impl",
        repo: "/home/bs/projects/personal/workagent",
        pr: "PR #270 (open)",
        pr_detail: {
          number: 270,
          state: "open",
          title: "Implement Gemini web harness",
          author: "ynsr",
          url: "https://github.com/ynsr/workagent/pull/270",
          tool: "gh",
        },
        wt_valid: true,
      },
    })

    const link = screen.getByRole("link", { name: "Implement Gemini web harness" })
    expect(link.getAttribute("href")).toBe("https://github.com/ynsr/workagent/pull/270")
  })
})

describe("StatusTable parent_key_ref visibility", () => {
  it("renders a worktree whose parent_key_ref points to itself without a child badge", () => {
    renderTable({
      "github:ynsr/workagent#267": {
        worktree: "/home/bs/dev/worktrees/workagent/267--impl",
        branch: "267--impl",
        repo: "/home/bs/projects/personal/workagent",
        parent_key_ref: "github:ynsr/workagent#267",
        wt_valid: true,
      },
    })

    expect(screen.getAllByText("github:ynsr/workagent#267").length).toBeGreaterThanOrEqual(1)
    expect(screen.queryByText("child")).toBeNull()
  })

  it("never drops rows involved in a parent_key_ref cycle or multi-level chain", () => {
    renderTable({
      "github:ynsr/workagent#1": {
        worktree: "/tmp/wt1",
        branch: "b1",
        repo: "/tmp/repo",
        parent_key_ref: "github:ynsr/workagent#2",
        wt_valid: true,
      },
      "github:ynsr/workagent#2": {
        worktree: "/tmp/wt2",
        branch: "b2",
        repo: "/tmp/repo",
        parent_key_ref: "github:ynsr/workagent#1",
        wt_valid: true,
      },
      "github:ynsr/workagent#3": {
        worktree: "/tmp/wt3",
        branch: "b3",
        repo: "/tmp/repo",
        parent_key_ref: "github:ynsr/workagent#4",
        wt_valid: true,
      },
      "github:ynsr/workagent#4": {
        worktree: "/tmp/wt4",
        branch: "b4",
        repo: "/tmp/repo",
        parent_key_ref: "github:ynsr/workagent#5",
        wt_valid: true,
      },
      "github:ynsr/workagent#5": {
        worktree: "/tmp/wt5",
        branch: "b5",
        repo: "/tmp/repo",
        wt_valid: true,
      },
    })

    expect(screen.getAllByText("github:ynsr/workagent#1").length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText("github:ynsr/workagent#2").length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText("github:ynsr/workagent#3").length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText("github:ynsr/workagent#4").length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText("github:ynsr/workagent#5").length).toBeGreaterThanOrEqual(1)
  })
})

describe("StatusTable standalone repos prop", () => {
  it("accepts repos without repoTabs, omits inner Filter by repo pills, and hides configured overlay buttons", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const repos: Repo[] = [
      {
        name: "workagent",
        path: "/home/bs/projects/personal/workagent",
        overlay_buttons: { review: false },
      },
    ]
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <StatusTable
            worktrees={{
              "github:ynsr/workagent#284": {
                worktree: "/home/bs/dev/worktrees/workagent/284--impl",
                branch: "284--impl",
                repo: "/home/bs/projects/personal/workagent",
                wt_valid: true,
              },
            }}
            actions={{ ...noopActions, onReview: vi.fn() }}
            repos={repos}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(screen.queryByRole("tablist", { name: /filter by repo/i })).toBeNull()
    expect(screen.queryByRole("button", { name: /^review$/i })).toBeNull()
  })
})
