import { describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { ArtifactReaderDialog } from "./ArtifactReaderDialog"
import { api, fetchArtifactText, type Artifact } from "@/lib/api"

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
  return {
    ...actual,
    api: {
      ...actual.api,
      artifactDetail: vi.fn(),
    },
    fetchArtifactText: vi.fn(),
  }
})

const mdArtifact: Artifact = {
  id: "art_11223344",
  filename: "spec.md",
  worktree_ref: "wt:1",
  prodtest_ref: "",
  kind: "spec",
  mime_type: "text/markdown",
  size_bytes: 512,
  current_version: 2,
  sha256: "abc",
  created_at: "2026-12-22T00:00:00Z",
  updated_at: "2026-12-22T01:00:00Z",
}

function renderDialog(artifact: Artifact) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ArtifactReaderDialog artifact={artifact} open onOpenChange={vi.fn()} />
    </QueryClientProvider>,
  )
}

describe("ArtifactReaderDialog", () => {
  it("renders markdown GFM table and toggles expand mode", async () => {
    vi.mocked(api.artifactDetail).mockResolvedValue({
      artifact: mdArtifact,
      versions: [
        {
          artifact_id: mdArtifact.id,
          version: 2,
          filename: "spec.md",
          mime_type: "text/markdown",
          size_bytes: 512,
          sha256: "abc",
          rel_path: ".versions/v2",
          note: "",
          created_at: "2026-12-22T01:00:00Z",
        },
        {
          artifact_id: mdArtifact.id,
          version: 1,
          filename: "spec.md",
          mime_type: "text/markdown",
          size_bytes: 256,
          sha256: "def",
          rel_path: ".versions/v1",
          note: "",
          created_at: "2026-12-22T00:00:00Z",
        },
      ],
    })
    vi.mocked(fetchArtifactText).mockResolvedValue("# Title\n\n| ColA | ColB |\n|---|---|\n| v1 | v2 |\n")
    const user = userEvent.setup()

    renderDialog(mdArtifact)
    expect(await screen.findByTestId("artifact-markdown-view")).toBeInTheDocument()
    expect(screen.getByText("ColA")).toBeInTheDocument()
    expect(screen.getByText("Title")).toBeInTheDocument()

    const toggle = screen.getByTestId("artifact-expand-toggle")
    expect(toggle).toHaveTextContent("Expand")
    await user.click(toggle)
    expect(toggle).toHaveTextContent("Restore")
  })

  it("renders image preview via img tag", async () => {
    const imgArt: Artifact = {
      ...mdArtifact,
      id: "art_99887766",
      filename: "diagram.svg",
      mime_type: "image/svg+xml",
    }
    vi.mocked(api.artifactDetail).mockResolvedValue({ artifact: imgArt, versions: [] })
    renderDialog(imgArt)
    const img = await screen.findByRole("img", { name: "diagram.svg" })
    expect(img).toHaveAttribute("src", "/api/artifacts/art_99887766/content?version=2")
  })

  it("renders monospace view for json and download card for binary", async () => {
    const jsonArt: Artifact = {
      ...mdArtifact,
      id: "art_55667788",
      filename: "data.json",
      mime_type: "application/json",
    }
    vi.mocked(api.artifactDetail).mockResolvedValue({ artifact: jsonArt, versions: [] })
    vi.mocked(fetchArtifactText).mockResolvedValue('{"ok":true}')
    const { unmount } = renderDialog(jsonArt)
    expect(await screen.findByTestId("artifact-text-view")).toHaveTextContent('{"ok":true}')
    unmount()

    const binArt: Artifact = {
      ...mdArtifact,
      id: "art_44332211",
      filename: "archive.bin",
      mime_type: "application/octet-stream",
    }
    vi.mocked(api.artifactDetail).mockResolvedValue({ artifact: binArt, versions: [] })
    renderDialog(binArt)
    expect(await screen.findByTestId("artifact-binary-view")).toBeInTheDocument()
  })
})
