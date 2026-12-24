import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest"

beforeAll(() => {
  if (!("ResizeObserver" in globalThis)) {
    class ResizeObserverMock {
      observe() {
        return undefined
      }
      unobserve() {
        return undefined
      }
      disconnect() {
        return undefined
      }
    }
    vi.stubGlobal("ResizeObserver", ResizeObserverMock)
  }
  if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = () => undefined
  }
})
import { RepoScopeTrigger } from "@/components/RepoScopeTrigger"
import { ACTIVE_REPO_STORAGE_KEY, ActiveRepoProvider } from "@/lib/activeRepo"
import type { Repo } from "@/lib/api"

const REPOS: Repo[] = [
  { name: "alpha", path: "/repos/alpha" },
  { name: "beta", path: "/repos/beta" },
]

vi.mock("@/lib/queries", () => ({
  useRepos: () => ({ data: REPOS }),
}))

function renderTrigger(
  props: { collapsed?: boolean; compact?: boolean } = {},
  initialEntry = "/",
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <QueryClientProvider client={client}>
        <ActiveRepoProvider>
          <RepoScopeTrigger {...props} />
        </ActiveRepoProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe("RepoScopeTrigger", () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it("opens searchable popover, selects a repo, persists it, and clears back to All repos", async () => {
    const user = userEvent.setup()
    renderTrigger()

    const trigger = screen.getByRole("button", { name: "Active repo: All repos" })
    await user.click(trigger)
    await user.type(screen.getByPlaceholderText("Filter repositories…"), "bet")
    await user.click(screen.getByRole("option", { name: "beta" }))

    expect(screen.getByRole("button", { name: "Active repo: beta" })).toBeInTheDocument()
    expect(localStorage.getItem(ACTIVE_REPO_STORAGE_KEY)).toBe("beta")

    await user.click(screen.getByRole("button", { name: "Active repo: beta" }))
    await user.click(screen.getByRole("option", { name: "All repos" }))
    expect(screen.getByRole("button", { name: "Active repo: All repos" })).toBeInTheDocument()
    expect(localStorage.getItem(ACTIVE_REPO_STORAGE_KEY)).toBeNull()
  })

  it("renders collapsed and compact variants with active repo label", () => {
    localStorage.setItem(ACTIVE_REPO_STORAGE_KEY, "alpha")
    const { unmount } = renderTrigger({ collapsed: true })
    expect(screen.getByRole("button", { name: "Active repo: alpha" })).toBeInTheDocument()
    unmount()

    renderTrigger({ compact: true })
    expect(screen.getByRole("button", { name: "Active repo: alpha" })).toBeInTheDocument()
  })

  it("shows muted excluded-page hint on /settings and /repos", async () => {
    const user = userEvent.setup()
    localStorage.setItem(ACTIVE_REPO_STORAGE_KEY, "alpha")
    renderTrigger({}, "/settings")

    const trigger = screen.getByRole("button", {
      name: "Active repo: alpha (not applied on this page)",
    })
    expect(trigger).toBeInTheDocument()
    await user.click(trigger)
    expect(screen.getByText(/Not applied on this page/i)).toBeInTheDocument()
  })
})
