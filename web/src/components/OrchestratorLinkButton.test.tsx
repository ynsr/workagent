import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { OrchestratorLinkButton } from "@/components/OrchestratorLinkButton"

const { mockResumePty, mockOpenPty, mockCopy } = vi.hoisted(() => ({
  mockResumePty: vi.fn(),
  mockOpenPty: vi.fn(),
  mockCopy: vi.fn<(text: string) => Promise<void>>(),
}))

vi.mock("@/lib/queries", () => ({
  useResumeOrchestratorPty: () => ({ mutateAsync: mockResumePty, isPending: false }),
}))

vi.mock("@/lib/ptyDrawer", () => ({
  usePtyDrawer: () => ({ activePtyId: null, openPty: mockOpenPty, closePty: vi.fn() }),
}))

vi.mock("@/lib/format", async () => {
  const actual = await vi.importActual<typeof import("@/lib/format")>("@/lib/format")
  return {
    ...actual,
    copyToClipboard: (text: string) => mockCopy(text),
  }
})

describe("OrchestratorLinkButton", () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    mockResumePty.mockResolvedValue({ pty_id: "pty-orch-1", state: "running" })
    mockCopy.mockResolvedValue(undefined)
  })

  it("renders Open Orchestrator external link for gmd://chat/https://... URI", () => {
    render(<OrchestratorLinkButton uri="gmd://chat/https://gemini.google.com/app/abc123" />)
    const link = screen.getByRole("link", { name: /Open Orchestrator/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/abc123")
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
    expect(screen.queryByRole("button", { name: /Resume Orchestrator/i })).not.toBeInTheDocument()
  })

  it("renders Open Orchestrator for bare https:// chat URL", () => {
    render(<OrchestratorLinkButton uri="https://gemini.google.com/app/xyz" />)
    const link = screen.getByRole("link", { name: /Open Orchestrator/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/xyz")
  })

  it("omits button for empty, missing, or non-https gmd:// URIs", () => {
    for (const bad of [
      undefined,
      null,
      "",
      "   ",
      "gmd://chat/http://gemini.google.com/app/insecure",
      "gmd://chat/javascript:alert(1)",
      "gmd://chat/data:text/html,hi",
      "http://example.com/chat",
      "https://example.com/not-gemini",
      "omp://file//tmp/bad\x00path.jsonl",
      "omp://file//tmp/bad\npath.jsonl",
      "unknown://foo/bar",
    ]) {
      const { container } = render(<OrchestratorLinkButton uri={bad} />)
      expect(container.firstChild).toBeNull()
      cleanup()
    }
  })

  it("renders Resume Orchestrator + copy button for agy:// URI and opens PTY drawer", async () => {
    render(
      <OrchestratorLinkButton
        uri="agy://conversation/conv-42"
        flowId={12}
        worktreeRef="wt-1"
      />,
    )
    const resumeBtn = screen.getByRole("button", { name: /Resume Orchestrator/i })
    const copyBtn = screen.getByRole("button", { name: /Copy orchestrator resume command/i })
    expect(resumeBtn).toBeInTheDocument()
    expect(copyBtn).toBeInTheDocument()

    fireEvent.click(resumeBtn)
    await waitFor(() => {
      expect(mockResumePty).toHaveBeenCalledWith({
        uri: "agy://conversation/conv-42",
        flow_id: 12,
        worktree_ref: "wt-1",
      })
      expect(mockOpenPty).toHaveBeenCalledWith("pty-orch-1")
    })

    fireEvent.click(copyBtn)
    await waitFor(() => {
      expect(mockCopy).toHaveBeenCalledWith(
        "agy-guard --dangerously-skip-permissions --conversation conv-42",
      )
    })
  })

  it("renders Resume Orchestrator + copy button for omp://session and omp://file URIs", async () => {
    const { rerender } = render(<OrchestratorLinkButton uri="omp://session/sess-7" />)
    fireEvent.click(screen.getByRole("button", { name: /Copy orchestrator resume command/i }))
    await waitFor(() => {
      expect(mockCopy).toHaveBeenCalledWith("omp --approval-mode=yolo --resume sess-7")
    })

    mockCopy.mockClear()
    rerender(<OrchestratorLinkButton uri="omp://file//tmp/orch/session.jsonl" />)
    fireEvent.click(screen.getByRole("button", { name: /Copy orchestrator resume command/i }))
    await waitFor(() => {
      expect(mockCopy).toHaveBeenCalledWith(
        "omp --approval-mode=yolo --resume /tmp/orch/session.jsonl",
      )
    })
  })

  it("falls back to orchestrator metadata when uri prop is empty string", () => {
    render(
      <OrchestratorLinkButton
        uri=""
        orchestrator={{
          uri: "gmd://chat/https://gemini.google.com/app/meta-only",
          harness: "gmd",
          kind: "chat",
          mode: "web",
          url: "https://gemini.google.com/app/meta-only",
          resume_command: "",
        }}
      />,
    )
    const link = screen.getByRole("link", { name: /Open Orchestrator/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/meta-only")
  })
})
