import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, renderHook } from "@testing-library/react"
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"
import type { ReactNode } from "react"
import {
  ACTIVE_REPO_STORAGE_KEY,
  ActiveRepoProvider,
  isRepoScopeExcludedPath,
  useActiveRepo,
} from "@/lib/activeRepo"
import type { Repo } from "@/lib/api"

const mockRepos = vi.fn<() => Repo[] | undefined>()

vi.mock("@/lib/queries", () => ({
  useRepos: () => ({ data: mockRepos() }),
}))

const REPOS: Repo[] = [
  { name: "alpha", path: "/repos/alpha" },
  { name: "beta", path: "/repos/beta" },
]

function makeWrapper(initialEntry = "/", withProvider = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return function Wrapper({ children }: { children: ReactNode }) {
    const inner = withProvider ? <ActiveRepoProvider>{children}</ActiveRepoProvider> : children
    return (
      <MemoryRouter initialEntries={[initialEntry]}>
        <QueryClientProvider client={client}>{inner}</QueryClientProvider>
      </MemoryRouter>
    )
  }
}

describe("isRepoScopeExcludedPath", () => {
  it("excludes admin/config routes and includes workspace routes", () => {
    for (const p of ["/repos", "/repos/foo", "/trackers", "/links", "/settings", "/settings/auth", "/doctor"]) {
      expect(isRepoScopeExcludedPath(p)).toBe(true)
    }
    for (const p of ["/", "/messages", "/runs", "/runs/db-1", "/flows", "/prodtests", "/library", "/launch"]) {
      expect(isRepoScopeExcludedPath(p)).toBe(false)
    }
  })
})

describe("ActiveRepoProvider & useActiveRepo", () => {
  beforeEach(() => {
    localStorage.clear()
    mockRepos.mockReturnValue(REPOS)
  })

  it("persists selection to localStorage and keeps it across navigation", () => {
    const { result } = renderHook(
      () => ({ repo: useActiveRepo(), navigate: useNavigate() }),
      { wrapper: makeWrapper("/") },
    )
    expect(result.current.repo.activeRepo).toBe("")

    act(() => result.current.repo.setActiveRepo("alpha"))
    expect(result.current.repo.activeRepo).toBe("alpha")
    expect(localStorage.getItem(ACTIVE_REPO_STORAGE_KEY)).toBe("alpha")

    act(() => result.current.navigate("/runs"))
    expect(result.current.repo.activeRepo).toBe("alpha")
    expect(result.current.repo.isExcluded).toBe(false)

    act(() => result.current.navigate("/settings"))
    expect(result.current.repo.activeRepo).toBe("alpha")
    expect(result.current.repo.isExcluded).toBe(true)
  })

  it("updates and persists active repo from ?repo= deep links", () => {
    localStorage.setItem(ACTIVE_REPO_STORAGE_KEY, "alpha")
    const { result } = renderHook(() => useActiveRepo(), {
      wrapper: makeWrapper("/?repo=beta"),
    })
    expect(result.current.activeRepo).toBe("beta")
    expect(localStorage.getItem(ACTIVE_REPO_STORAGE_KEY)).toBe("beta")
  })

  it("waits for repos to load and clears stale unknown repo", () => {
    localStorage.setItem(ACTIVE_REPO_STORAGE_KEY, "deleted-repo")
    mockRepos.mockReturnValue(undefined)
    const { result, rerender } = renderHook(() => useActiveRepo(), {
      wrapper: makeWrapper("/"),
    })
    expect(result.current.isReady).toBe(false)
    expect(result.current.activeRepo).toBe("deleted-repo")

    mockRepos.mockReturnValue(REPOS)
    rerender()
    expect(result.current.isReady).toBe(true)
    expect(result.current.activeRepo).toBe("")
    expect(localStorage.getItem(ACTIVE_REPO_STORAGE_KEY)).toBeNull()
  })

  it("ignores ?repo= on excluded routes and preserves their URL params when changing activeRepo", () => {
    localStorage.setItem(ACTIVE_REPO_STORAGE_KEY, "alpha")
    const { result } = renderHook(
      () => ({ repo: useActiveRepo(), location: useLocation(), navigate: useNavigate() }),
      { wrapper: makeWrapper("/repos?tab=mappings&repo=beta") },
    )
    expect(result.current.repo.isExcluded).toBe(true)
    expect(result.current.repo.activeRepo).toBe("alpha")
    expect(localStorage.getItem(ACTIVE_REPO_STORAGE_KEY)).toBe("alpha")

    // Changing local ?repo= tab on excluded route does not overwrite activeRepo
    act(() => result.current.navigate("/repos?tab=mappings&repo=beta"))
    expect(result.current.repo.activeRepo).toBe("alpha")

    // Changing global activeRepo from sidebar does not strip Links' ?repo= param
    act(() => result.current.repo.setActiveRepo("beta"))
    expect(result.current.repo.activeRepo).toBe("beta")
    expect(result.current.location.search).toContain("repo=beta")
  })

  it("falls back to URL ?repo= when rendered without ActiveRepoProvider", () => {
    const { result } = renderHook(() => useActiveRepo(), {
      wrapper: makeWrapper("/?repo=alpha", false),
    })
    expect(result.current.activeRepo).toBe("alpha")
    expect(result.current.isExcluded).toBe(false)
    act(() => result.current.setActiveRepo("beta"))
    expect(result.current.activeRepo).toBe("beta")
  })
})
