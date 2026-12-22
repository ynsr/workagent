import { describe, expect, it, vi } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { ArtifactList } from "./ArtifactList"
import { api, type Artifact } from "@/lib/api"

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
  return {
    ...actual,
    api: {
      ...actual.api,
      artifacts: vi.fn(),
      deleteArtifact: vi.fn(),
    },
  }
})

const sample: Artifact = {
  id: "art_a1b2c3d4",
  filename: "prodtest-plan.md",
  worktree_ref: "github:ynsr/workagent#300",
  prodtest_ref: "github:ynsr/workagent#300",
  kind: "prodtest",
  mime_type: "text/markdown",
  size_bytes: 2048,
  current_version: 2,
  sha256: "deadbeef",
  created_at: "2026-12-22T00:00:00Z",
  updated_at: "2026-12-22T01:00:00Z",
}

function renderList(props: Parameters<typeof ArtifactList>[0]) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ArtifactList {...props} />
    </QueryClientProvider>,
  )
}

describe("ArtifactList", () => {
  it("renders empty state when no artifacts exist", async () => {
    vi.mocked(api.artifacts).mockResolvedValueOnce({ artifacts: [] })
    renderList({ worktreeRef: "wt:empty", onSelect: vi.fn() })
    expect(await screen.findByTestId("artifact-list-empty")).toBeInTheDocument()
  })

  it("renders artifact rows, selects on click, and deletes after confirm", async () => {
    vi.mocked(api.artifacts).mockResolvedValue({ artifacts: [sample] })
    vi.mocked(api.deleteArtifact).mockResolvedValue({ deleted: sample.id })
    const onSelect = vi.fn()
    const user = userEvent.setup()

    renderList({ worktreeRef: "github:ynsr/workagent#300", onSelect })
    expect(await screen.findByText("prodtest-plan.md")).toBeInTheDocument()
    expect(screen.getByText("v2")).toBeInTheDocument()
    expect(screen.getByText("prodtest")).toBeInTheDocument()

    await user.click(screen.getByText("prodtest-plan.md"))
    expect(onSelect).toHaveBeenCalledWith(sample)

    await user.click(screen.getByRole("button", { name: "Delete prodtest-plan.md" }))
    await user.click(await screen.findByRole("button", { name: "Delete" }))
    await waitFor(() => expect(api.deleteArtifact).toHaveBeenCalledWith(sample.id))
  })
})
