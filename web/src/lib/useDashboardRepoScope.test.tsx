import { describe, expect, it } from "vitest"
import { renderHook, act } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import type { ReactNode } from "react"
import { useDashboardRepoScope } from "@/lib/useDashboardRepoScope"
import type { Repo, WorktreeMap } from "@/lib/api"

const REPOS: Repo[] = [
  { name: "alpha", path: "/repos/alpha", release_branch: "release" },
  { name: "beta", path: "/repos/beta" },
  { name: "gamma", path: "/repos/gamma" },
]

function wrapper(initialEntry = "/") {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <MemoryRouter initialEntries={[initialEntry]}>{children}</MemoryRouter>
  }
}

describe("useDashboardRepoScope", () => {
  it("includes repos with any Dashboard item and sorts by activeCount desc then name asc", () => {
    const active: WorktreeMap = {
      "b-1": { repo: "/repos/beta", branch: "feat/1" },
      "b-2": { repo: "/repos/beta", branch: "feat/2" },
    }
    const { result } = renderHook(
      () =>
        useDashboardRepoScope({
          repos: REPOS,
          active,
          candidatePrs: [
            {
              key: "1",
              number: 1,
              title: "PR",
              url: "https://x/1",
              branch: "b",
              updated: "",
              state: "open",
              repo: "/repos/gamma",
              repo_name: "gamma",
            },
          ],
        }),
      { wrapper: wrapper() },
    )
    expect(result.current.entries.map((e) => [e.name, e.activeCount])).toEqual([
      ["beta", 2],
      ["alpha", 0],
      ["gamma", 0],
    ])
    expect(result.current.entries[1]?.breakdown.hasReleaseBranch).toBe(true)
    expect(result.current.entries[2]?.breakdown.candidatePrs).toBe(1)
    expect(result.current.totalActive).toBe(2)
  })

  it("preserves ?repo= deep-link while repos is undefined and clears unknown repo once loaded", () => {
    const { result, rerender } = renderHook(
      ({ repos }: { repos: Repo[] | undefined }) => useDashboardRepoScope({ repos, active: {} }),
      {
        initialProps: { repos: undefined as Repo[] | undefined },
        wrapper: wrapper("/?repo=unknown"),
      },
    )
    expect(result.current.isReady).toBe(false)
    expect(result.current.repoFilter).toBe("unknown")

    rerender({ repos: REPOS })
    expect(result.current.isReady).toBe(true)
    expect(result.current.repoFilter).toBe("")
  })

  it("tracks (other) worktrees and updates ?repo= via setRepo", () => {
    const active: WorktreeMap = {
      "x-1": { repo: "/unregistered/foo", branch: "feat/x" },
    }
    const { result } = renderHook(() => useDashboardRepoScope({ repos: REPOS, active }), {
      wrapper: wrapper(),
    })
    expect(result.current.otherCount).toBe(1)
    act(() => result.current.setRepo("(other)"))
    expect(result.current.repoFilter).toBe("(other)")
    act(() => result.current.setRepo(""))
    expect(result.current.repoFilter).toBe("")
  })
})
