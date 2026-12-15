import { describe, expect, it, vi } from "vitest"
import { render, screen, fireEvent } from "@testing-library/react"
import { RepoScopeBar } from "@/components/RepoScopeBar"
import { formatRepoBreakdown, type DashboardRepoEntry, type DashboardRepoScope } from "@/lib/useDashboardRepoScope"

function makeEntry(
  name: string,
  active: number,
  extra: Partial<DashboardRepoEntry["breakdown"]> = {},
): DashboardRepoEntry {
  return {
    name,
    activeCount: active,
    breakdown: {
      active,
      deactivated: 0,
      deleted: 0,
      candidatePrs: 0,
      candidateIssues: 0,
      candidateWorktrees: 0,
      hasReleaseBranch: false,
      ...extra,
    },
  }
}

function makeScope(overrides: Partial<DashboardRepoScope> = {}): DashboardRepoScope {
  return {
    repoFilter: "",
    setRepo: vi.fn(),
    entries: [makeEntry("alpha", 3), makeEntry("beta", 0, { candidatePrs: 2 })],
    totalActive: 3,
    otherCount: 0,
    isReady: true,
    ...overrides,
  }
}

describe("RepoScopeBar", () => {
  it("formats breakdown tooltip cleanly omitting zero sections", () => {
    expect(
      formatRepoBreakdown({
        active: 3,
        deactivated: 1,
        deleted: 0,
        candidatePrs: 2,
        candidateIssues: 1,
        candidateWorktrees: 0,
        hasReleaseBranch: true,
      }),
    ).toBe("3 active · 1 deactivated · 2 PRs · 1 issue · release branch")
  })

  it("renders All repos + repo pills, marks active with aria-pressed, and shows Clear when filtered", () => {
    const setRepo = vi.fn()
    render(<RepoScopeBar scope={makeScope({ repoFilter: "alpha", setRepo })} />)
    expect(screen.getByRole("region", { name: "Repository filter" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /alpha/i })).toHaveAttribute("aria-pressed", "true")
    const clearBtn = screen.getByRole("button", { name: /clear repository filter/i })
    fireEvent.click(clearBtn)
    expect(setRepo).toHaveBeenCalledWith("")
  })

  it("promotes active repo beyond top 6 into visible row and renders More (+N) overflow", () => {
    const entries = Array.from({ length: 8 }, (_, i) => makeEntry(`repo-${i + 1}`, 8 - i))
    render(<RepoScopeBar scope={makeScope({ entries, repoFilter: "repo-8", totalActive: 36 })} />)
    expect(screen.getByRole("button", { name: /repo-8/i })).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("button", { name: /more \(\+2\)/i })).toBeInTheDocument()
  })

  it("returns null when there are no repos and no (other) items", () => {
    const { container } = render(<RepoScopeBar scope={makeScope({ entries: [], otherCount: 0 })} />)
    expect(container.firstChild).toBeNull()
  })
})
