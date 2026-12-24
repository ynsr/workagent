import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { RollbackDialog } from "@/components/RollbackDialog"
import type { Repo, RollbackRef, RollbackStatusEntry, RunLine } from "@/lib/api"

const { mutateAsync, mockRun, mockRefsState, mockStatusState } = vi.hoisted(() => ({
  mutateAsync: vi.fn(() => Promise.resolve({ run_id: "run-rb-1" })),
  mockRun: vi.fn(() =>
    Promise.resolve({
      state: "succeeded",
      lines: [{ seq: 0, text: '{"dry_run": true, "target_ref": "v1.2.0"}' }] as RunLine[],
    }),
  ),
  mockRefsState: {
    value: {
      data: { repo: "svc", kind: "tags", refs: [] as RollbackRef[] },
      isPending: false,
      isError: false,
      error: null as Error | null,
    },
  },
  mockStatusState: {
    value: {
      data: { repo: "svc", release_branch: "master", statuses: [] as RollbackStatusEntry[] },
      isPending: false,
      isError: false,
      error: null as Error | null,
    },
  },
}))

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
  return { ...actual, api: { ...actual.api, run: mockRun } }
})

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}))

vi.mock("@/lib/queries", () => ({
  useCreateRun: () => ({ mutateAsync }),
  useRollbackRefs: () => mockRefsState.value,
  useRollbackStatus: () => mockStatusState.value,
}))

const REPO: Repo = {
  name: "svc",
  path: "/repos/svc",
  release_branch: "master",
  rollback_var: "APP_VER",
  rollback_workflow: "rb.yml",
  rollback_ref_kind: "tags",
}

function renderDialog(onClose = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return {
    onClose,
    ...render(
      <QueryClientProvider client={client}>
        <RollbackDialog repo={REPO} onClose={onClose} />
      </QueryClientProvider>,
    ),
  }
}

beforeEach(() => {
  mutateAsync.mockClear()
  mockRun.mockClear()
  mockRefsState.value = {
    data: {
      repo: "svc",
      kind: "tags",
      refs: [
        { kind: "tags", ref: "v1.2.0", sha: "deadbeef1234", date: "2026-12-01", subject: "prev" },
        { kind: "tags", ref: "v1.1.0", sha: "cafebabe5678", date: "2026-11-20", subject: "older" },
      ],
    },
    isPending: false,
    isError: false,
    error: null,
  }
  mockStatusState.value = {
    data: {
      repo: "svc",
      release_branch: "master",
      statuses: [
        {
          pipeline_id: 99,
          status: "success",
          branch: "master",
          rollback_version: "v1.1.0",
          web_url: "https://example.com/pipelines/99",
        },
      ],
    },
    isPending: false,
    isError: false,
    error: null,
  }
})

afterEach(cleanup)

describe("RollbackDialog", () => {
  it("renders refs and status history with external link", () => {
    renderDialog()
    expect(screen.getByLabelText("Select rollback target")).toHaveValue("v1.2.0")
    expect(screen.getByRole("link", { name: /#99/ })).toHaveAttribute(
      "href",
      "https://example.com/pipelines/99",
    )
  })

  it("shows empty refs guidance gracefully", () => {
    mockRefsState.value = {
      data: { repo: "svc", kind: "tags", refs: [] },
      isPending: false,
      isError: false,
      error: null,
    }
    renderDialog()
    expect(screen.getByText(/No tags found for svc/i)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Rollback" })).toBeDisabled()
  })

  it("shows inline error when status fetch fails", () => {
    mockStatusState.value = {
      data: { repo: "svc", release_branch: "master", statuses: [] },
      isPending: false,
      isError: true,
      error: new Error("status endpoint 502"),
    }
    renderDialog()
    expect(screen.getByRole("alert")).toHaveTextContent("status endpoint 502")
  })

  it("shows inline error when refs fetch fails", () => {
    mockRefsState.value = {
      data: { repo: "svc", kind: "tags", refs: [] },
      isPending: false,
      isError: true,
      error: new Error("refs endpoint 502"),
    }
    renderDialog()
    expect(screen.getByRole("alert")).toHaveTextContent("refs endpoint 502")
  })

  it("runs dry-run preview and displays output inline", async () => {
    const user = userEvent.setup()
    renderDialog()
    await user.click(screen.getByRole("button", { name: "Preview (dry-run)" }))
    expect(mutateAsync).toHaveBeenCalledWith({
      command: "rollback",
      args: ["apply", "svc", "v1.2.0", "--var", "APP_VER", "--workflow", "rb.yml", "--dry-run"],
      confirm: false,
    })
    expect(await screen.findByText(/dry_run/)).toBeInTheDocument()
  })

  it("supports --raw input and triggers destructive rollback with confirm: true", async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    renderDialog(onClose)
    await user.click(screen.getByLabelText("Use raw image/version tag"))
    await user.type(screen.getByLabelText("Raw target ref"), "1.4.0-hotfix")
    await user.click(screen.getByRole("button", { name: "Rollback" }))
    expect(mutateAsync).toHaveBeenCalledWith({
      command: "rollback",
      args: ["apply", "svc", "1.4.0-hotfix", "--raw", "--var", "APP_VER", "--workflow", "rb.yml", "--yes"],
      confirm: true,
    })
    expect(onClose).toHaveBeenCalled()
  })
})
