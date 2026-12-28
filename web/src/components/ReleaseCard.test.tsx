import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { FixDefaultDialog, ReleaseCard } from "@/components/ReleaseCard"
import { ConfirmProvider } from "@/lib/confirm"
import type { ReleaseStatus, RunLine } from "@/lib/api"

const { mutateAsync, mockRun, mockReleaseStatus, mockRefreshCache, mockToastSuccess, mockToastError, mockConfig, mockRepos, mockStatuses } = vi.hoisted(() => ({
  mutateAsync: vi.fn(() => Promise.resolve({ run_id: "run-1" })),
  mockRun: vi.fn(() => Promise.resolve({ state: "succeeded", lines: [] as RunLine[] })),
  mockReleaseStatus: vi.fn(),
  mockRefreshCache: vi.fn((name: string) => Promise.resolve({ name, action: "refresh", accepted: true })),
  mockToastSuccess: vi.fn(),
  mockToastError: vi.fn(),
  mockConfig: {
    default_harness: "agy",
    supported_harnesses: ["agy", "omp"],
    harnesses: [
      { name: "agy", label: "Antigravity (agy-guard)", binary: "agy-guard", available: true },
      { name: "omp", label: "OMP (omp)", binary: "omp", available: true },
    ],
  },
  mockRepos: { value: [] as { name: string; path: string; release_branch?: string }[] },
  mockStatuses: { value: {} as Record<string, ReleaseStatus> },
}))

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
  return { ...actual, api: { ...actual.api, run: mockRun, releaseStatus: mockReleaseStatus, refreshCache: mockRefreshCache } }
})

vi.mock("sonner", () => ({
  toast: { success: mockToastSuccess, error: mockToastError, info: vi.fn() },
}))

vi.mock("@/lib/queries", () => ({
  queryKeys: {
    harnessOptions: (name: string) => ["harnesses", "options", name],
    release: (name: string) => ["release", name],
    rollbackStatus: (repo: string) => ["rollback", "status", repo],
    repos: ["repos"],
    caches: ["caches"],
  },
  useConfig: () => ({ data: mockConfig }),
  useCreateRun: () => ({ mutateAsync }),
  useRepos: () => ({ data: mockRepos.value, isPending: false, isError: false, isFetching: false }),
  useReleaseStatus: (name: string) => ({ data: mockStatuses.value[name], isPending: false, isError: false, isFetching: false }),
  useReleaseStatuses: (names: string[]) => names.map((n) => ({ data: mockStatuses.value[n] })),
  useRollbackRefs: () => ({ data: { repo: "proj", kind: "tags", refs: [] }, isPending: false, isError: false, error: null }),
  useRollbackStatus: () => ({ data: { repo: "proj", release_branch: "release", statuses: [] }, isPending: false, isError: false, error: null }),
}))

const STATUS: ReleaseStatus = {
  repo: "proj",
  path: "/repos/proj",
  default_branch: "main",
  release_branch: "release",
  diff_count: 2,
  behind: 1,
  releasable: true,
  reason: "ok",
}

function renderDialog() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <ConfirmProvider>
          <FixDefaultDialog status={STATUS} onClose={vi.fn()} />
        </ConfirmProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  localStorage.clear()
  mutateAsync.mockClear()
  mockToastSuccess.mockClear()
  mockToastError.mockClear()
  mockReleaseStatus.mockReset()
  mockRefreshCache.mockReset()
  mockRefreshCache.mockResolvedValue({ name: "release_diff_cache", action: "refresh", accepted: true })
})

afterEach(cleanup)

describe("FixDefaultDialog harness", () => {
  it("renders HarnessPicker and emits --harness in release fix-default args", async () => {
    const user = userEvent.setup()
    renderDialog()

    await user.click(screen.getByRole("button", { name: /^Harness, model, and effort/ }))
    await user.click(screen.getByRole("radio", { name: "omp" }))
    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Fix default" }))
    await user.click(screen.getByRole("button", { name: "Fix default" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "release",
      args: ["fix-default", "proj", "--action", "both", "--run-mode", "headless", "--harness", "omp"],
      confirm: true,
    })
  })
})

function renderCard(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <ConfirmProvider>
          <ReleaseCard />
        </ConfirmProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe("ReleaseRow Pull button", () => {
  it("pulls remote changes when local repo is clean and invalidates queries", async () => {
    const user = userEvent.setup()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const invalidateSpy = vi.spyOn(client, "invalidateQueries")
    mockRepos.value = [{ name: "proj", path: "/repos/proj", release_branch: "release" }]
    mockStatuses.value = { proj: { ...STATUS, dirty: false, dirty_files: [] } }
    renderCard(client)

    const pullBtn = screen.getByRole("button", { name: "Pull proj from remote" })
    expect(pullBtn).toBeEnabled()
    await user.click(pullBtn)

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "repo",
      args: ["pull", "proj"],
      confirm: false,
    })
    expect(mockRun).toHaveBeenCalledWith("run-1")
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["release", "proj"] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["repos"] })
  })

  it("disables Pull with (!) tooltip when local repo has uncommitted changes", () => {
    mockRepos.value = [{ name: "proj", path: "/repos/proj", release_branch: "release" }]
    mockStatuses.value = { proj: { ...STATUS, dirty: true, dirty_files: ["M README.md", "?? tmp.txt"] } }
    renderCard()

    const pullBtn = screen.getByRole("button", { name: "Pull proj from remote" })
    expect(pullBtn).toBeDisabled()
    expect(pullBtn.getAttribute("title")).toContain("uncommitted changes")
    expect(pullBtn.getAttribute("title")).toContain("M README.md")
  })

  it("hides Pull button when has_remote_diff is false and shows it when true", () => {
    mockRepos.value = [{ name: "proj", path: "/repos/proj", release_branch: "release" }]
    mockStatuses.value = { proj: { ...STATUS, has_remote_diff: false } }
    const { rerender } = renderCard()
    expect(screen.queryByRole("button", { name: "Pull proj from remote" })).toBeNull()

    mockStatuses.value = { proj: { ...STATUS, has_remote_diff: true } }
    rerender(
      <MemoryRouter>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <ConfirmProvider>
            <ReleaseCard />
          </ConfirmProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )
    expect(screen.getByRole("button", { name: "Pull proj from remote" })).toBeInTheDocument()
  })

  it("toasts the old branch when the pull auto-switched to the default branch", async () => {
    const user = userEvent.setup()
    mockRepos.value = [{ name: "proj", path: "/repos/proj", release_branch: "release" }]
    mockStatuses.value = { proj: { ...STATUS, dirty: false, dirty_files: [] } }
    mockRun.mockResolvedValueOnce({
      state: "succeeded",
      lines: [
        { seq: 0, text: "pulled: proj" },
        { seq: 1, text: "branch: main" },
        { seq: 2, text: "switched_from: feat/old-branch" },
      ],
    })
    renderCard()

    await user.click(screen.getByRole("button", { name: "Pull proj from remote" }))

    expect(mockToastSuccess).toHaveBeenCalledWith(
      "Pulled proj from remote (switched from feat/old-branch to main)",
    )
  })
})

describe("ReleaseCard manual Refresh", () => {
  it("renders Refresh button on Ready to release header", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <ConfirmProvider>
            <ReleaseCard />
          </ConfirmProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )
    expect(screen.getByRole("button", { name: /Refresh/i })).toBeInTheDocument()
  })

  it("queues background refresh for release caches and reports errors", async () => {
    const user = userEvent.setup()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    mockRepos.value = [
      { name: "alpha", path: "/repos/alpha", release_branch: "release" },
      { name: "beta", path: "/repos/beta", release_branch: "release" },
    ]
    mockStatuses.value = {
      alpha: { ...STATUS, repo: "alpha", diff_count: 1 },
      beta: { ...STATUS, repo: "beta", diff_count: 1 },
    }
    mockRefreshCache.mockImplementation((name: string) => {
      if (name === "release_diff_cache") {
        return Promise.resolve({ name, action: "refresh", accepted: true })
      }
      return Promise.reject(new Error("beta offline"))
    })
    renderCard(qc)

    await user.click(screen.getByRole("button", { name: /Refresh/i }))

    expect(mockRefreshCache).toHaveBeenCalledWith("release_diff_cache")
    expect(mockRefreshCache).toHaveBeenCalledWith("release_caps")
    expect(mockToastError).toHaveBeenCalledWith("beta offline")
    expect(mockToastSuccess).not.toHaveBeenCalled()
  })
})

describe("ReleaseCard repoFilter", () => {
  it("shows only the selected repo and queues release cache refresh", async () => {
    const user = userEvent.setup()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    mockRepos.value = [
      { name: "alpha", path: "/repos/alpha", release_branch: "release" },
      { name: "beta", path: "/repos/beta", release_branch: "release" },
    ]
    mockStatuses.value = {
      alpha: { ...STATUS, repo: "alpha" },
      beta: { ...STATUS, repo: "beta" },
    }

    render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <ConfirmProvider>
            <ReleaseCard repoFilter="alpha" />
          </ConfirmProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )

    expect(screen.getByText("alpha")).toBeInTheDocument()
    expect(screen.queryByText("beta")).toBeNull()

    await user.click(screen.getByRole("button", { name: /Refresh/i }))
    expect(mockRefreshCache).toHaveBeenCalledWith("release_diff_cache")
    expect(mockRefreshCache).toHaveBeenCalledWith("release_caps")
    expect(mockToastSuccess).toHaveBeenCalledWith("Release status refresh queued")
  })

  it("shows a repo-scoped empty state when selected repo has no release branch", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    mockRepos.value = [
      { name: "alpha", path: "/repos/alpha", release_branch: "release" },
      { name: "beta", path: "/repos/beta" },
    ]

    render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <ConfirmProvider>
            <ReleaseCard repoFilter="beta" />
          </ConfirmProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )

    expect(screen.getByText("No release branch")).toBeInTheDocument()
    expect(screen.getByText("beta has no release branch configured.")).toBeInTheDocument()
  })
})

describe("ReleaseRow Fix CI button", () => {
  it("shows Fix CI button for failed default branch CI when behind is 0 and defaults dialog to --action ci", async () => {
    const user = userEvent.setup()
    mockRepos.value = [{ name: "ap-ipg", path: "/repos/ap-ipg", release_branch: "main" }]
    mockStatuses.value = {
      "ap-ipg": {
        ...STATUS,
        repo: "ap-ipg",
        default_branch: "develop",
        release_branch: "main",
        diff_count: 13,
        behind: 0,
        ci: "failure",
        ci_url: "https://git.jibit.cloud/server/ap-ipg/-/jobs/213765",
        default_ci: "failure",
        default_ci_url: "https://git.jibit.cloud/server/ap-ipg/-/jobs/213765",
        release_ci: "success",
        release_ci_url: "https://git.jibit.cloud/server/ap-ipg/-/jobs/168766",
      },
    }
    renderCard()

    const fixBtn = screen.getByRole("button", { name: "Fix CI for ap-ipg" })
    expect(fixBtn).toHaveTextContent("Fix CI")
    expect(fixBtn.getAttribute("title")).toBe("develop CI is failing")
    expect(screen.getByRole("link", { name: /213765/ })).toHaveAttribute(
      "href",
      "https://git.jibit.cloud/server/ap-ipg/-/jobs/213765",
    )

    await user.click(fixBtn)
    expect(screen.getByRole("radio", { name: "CI" })).toHaveAttribute("aria-checked", "true")
    await user.click(screen.getByRole("button", { name: "Fix CI" }))
    await user.click(screen.getByRole("button", { name: "Fix CI" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "release",
      args: ["fix-default", "ap-ipg", "--action", "ci", "--run-mode", "headless"],
      confirm: true,
    })
  })

  it("shows Fix CI button when release branch CI fails and hides it when both branches are green", () => {
    mockRepos.value = [{ name: "sepehr-ipg", path: "/repos/sepehr-ipg", release_branch: "master" }]
    mockStatuses.value = {
      "sepehr-ipg": {
        ...STATUS,
        repo: "sepehr-ipg",
        default_branch: "develop",
        release_branch: "master",
        behind: 0,
        ci: "failure",
        default_ci: "success",
        release_ci: "failure",
      },
    }
    const { rerender } = renderCard()

    const fixBtn = screen.getByRole("button", { name: "Fix CI for sepehr-ipg" })
    expect(fixBtn.getAttribute("title")).toBe("master CI is failing")

    mockStatuses.value = {
      "sepehr-ipg": {
        ...STATUS,
        repo: "sepehr-ipg",
        default_branch: "develop",
        release_branch: "master",
        behind: 0,
        ci: "success",
        default_ci: "success",
        release_ci: "success",
      },
    }
    rerender(
      <MemoryRouter>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <ConfirmProvider>
            <ReleaseCard />
          </ConfirmProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )
    expect(screen.queryByRole("button", { name: /Fix (CI|default)/ })).toBeNull()
  })

  it("renders non-releasable release-branched repos with Rollback button while counting only releasable", async () => {
    const user = userEvent.setup()
    mockRepos.value = [
      { name: "alpha", path: "/repos/alpha", release_branch: "release" },
      { name: "beta", path: "/repos/beta", release_branch: "main" },
    ]
    mockStatuses.value = {
      alpha: { ...STATUS, repo: "alpha", releasable: true },
      beta: { ...STATUS, repo: "beta", releasable: false, release_branch: "main", diff_count: 0 },
    }
    renderCard()

    expect(screen.getByText("(1)")).toBeInTheDocument()
    const rbBtn = screen.getByRole("button", { name: "Rollback beta" })
    expect(rbBtn).toBeInTheDocument()
    await user.click(rbBtn)
    expect(screen.getByText("Rollback beta")).toBeInTheDocument()
  })
})
