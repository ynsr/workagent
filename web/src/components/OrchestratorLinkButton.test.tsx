import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { OrchestratorLinkButton } from "@/components/OrchestratorLinkButton"

const {
  mockResumePty,
  mockAttach,
  mockOpenPty,
  mockCopy,
  mockToastSuccess,
  mockToastError,
  attachState,
  configState,
} = vi.hoisted(() => ({
  mockResumePty: vi.fn(),
  mockAttach: vi.fn(),
  mockOpenPty: vi.fn(),
  mockCopy: vi.fn<(text: string) => Promise<void>>(),
  mockToastSuccess: vi.fn<(...args: unknown[]) => void>(),
  mockToastError: vi.fn<(...args: unknown[]) => void>(),
  attachState: { isPending: false },
  configState: { auto_orchestrator_harness: "gmd" },
}))

vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...args),
    error: (...args: unknown[]) => mockToastError(...args),
  },
}))

vi.mock("@/lib/queries", () => ({
  useResumeOrchestratorPty: () => ({ mutateAsync: mockResumePty, isPending: false }),
  useAttachOrchestrator: () => ({
    mutateAsync: mockAttach,
    get isPending() {
      return attachState.isPending
    },
  }),
  useConfig: () => ({ data: configState }),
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
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  beforeEach(() => {
    vi.clearAllMocks()
    attachState.isPending = false
    configState.auto_orchestrator_harness = "gmd"
    mockResumePty.mockResolvedValue({ pty_id: "pty-orch-1", state: "running" })
    mockCopy.mockResolvedValue(undefined)
  })

  it("renders Open Orchestrator external link for gmd://chat/https://... URI in any status", () => {
    render(
      <OrchestratorLinkButton
        uri="gmd://chat/https://gemini.google.com/app/abc123"
        ownerType="pipeline"
        ownerId="pipe_1"
        status="running"
      />,
    )
    const link = screen.getByRole("link", { name: /Open Orchestrator/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/abc123")
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
    expect(screen.queryByRole("button", { name: /Start Orchestrator/i })).not.toBeInTheDocument()
  })

  it("renders Open Orchestrator for bare https:// chat URL", () => {
    render(<OrchestratorLinkButton uri="https://gemini.google.com/app/xyz" />)
    const link = screen.getByRole("link", { name: /Open Orchestrator/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/xyz")
  })

  it("omits button for empty, missing, or non-https gmd:// URIs when status is not attachable", () => {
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

    for (const status of ["running", "done", "finished", "pending"]) {
      const { container } = render(
        <OrchestratorLinkButton ownerType="run" ownerId="db-1" status={status} />,
      )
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

  it("renders Start Orchestrator split button on failed, stopped, and cancelled items without URI", () => {
    for (const status of ["failed", "stopped", "cancelled"]) {
      render(
        <OrchestratorLinkButton ownerType="flow" ownerId={42} status={status} />,
      )
      expect(screen.getByRole("button", { name: /Start Orchestrator/i })).toBeInTheDocument()
      expect(screen.getByRole("button", { name: /Choose orchestrator harness/i })).toBeInTheDocument()
      cleanup()
    }
  })

  it("initiates gmd orchestrator, opens tab, shows toast fallback, and flips to Open Orchestrator", async () => {
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null)
    mockAttach.mockResolvedValue({
      uri: "gmd://chat/https://gemini.google.com/app/started-1",
      orchestrator: {
        uri: "gmd://chat/https://gemini.google.com/app/started-1",
        harness: "gmd",
        kind: "chat",
        mode: "web",
        url: "https://gemini.google.com/app/started-1",
        resume_command: "",
      },
      resolved_owner_type: "pipeline",
      resolved_owner_id: "pipe_9",
      already_existed: false,
    })

    render(
      <OrchestratorLinkButton ownerType="run" ownerId="db-7" status="failed" />,
    )
    fireEvent.click(screen.getByRole("button", { name: /Start Orchestrator/i }))

    await waitFor(() => {
      expect(mockAttach).toHaveBeenCalledWith({
        owner_type: "run",
        owner_id: "db-7",
      })
      expect(openSpy).toHaveBeenCalledWith(
        "https://gemini.google.com/app/started-1",
        "_blank",
        "noopener,noreferrer",
      )
      expect(mockToastSuccess).toHaveBeenCalledTimes(1)
      const [toastMsg, toastOpts] = mockToastSuccess.mock.calls[0] as [
        string,
        { action?: { label: string; onClick: () => void } },
      ]
      expect(toastMsg).toBe("Orchestrator started")
      expect(toastOpts.action?.label).toBe("Open Orchestrator")
    })

    // Flipped immediately to Open Orchestrator
    const link = await screen.findByRole("link", { name: /Open Orchestrator/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/started-1")
  })

  it("allows harness override via dropdown and auto-opens Web PTY drawer for agy://", async () => {
    mockAttach.mockResolvedValue({
      uri: "agy://conversation/conv-new-1",
      orchestrator: {
        uri: "agy://conversation/conv-new-1",
        harness: "agy",
        kind: "conversation",
        mode: "pty",
        url: "",
        resume_command: "agy-guard --dangerously-skip-permissions --conversation conv-new-1",
      },
      resolved_owner_type: "flow",
      resolved_owner_id: "15",
      already_existed: false,
    })

    render(
      <OrchestratorLinkButton
        ownerType="flow"
        ownerId={15}
        status="failed"
        flowId={15}
        worktreeRef="wt-a"
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: /Choose orchestrator harness/i }))
    fireEvent.click(await screen.findByRole("button", { name: /Antigravity \(agy\)/i }))

    await waitFor(() => {
      expect(mockAttach).toHaveBeenCalledWith({
        owner_type: "flow",
        owner_id: "15",
        harness: "agy",
      })
      expect(mockResumePty).toHaveBeenCalledWith({
        uri: "agy://conversation/conv-new-1",
        flow_id: 15,
        worktree_ref: "wt-a",
      })
      expect(mockOpenPty).toHaveBeenCalledWith("pty-orch-1")
    })

    expect(await screen.findByRole("button", { name: /Resume Orchestrator/i })).toBeInTheDocument()
  })

  it("disables controls and renders inline loading state while initiating", () => {
    attachState.isPending = true
    render(
      <OrchestratorLinkButton ownerType="pipeline" ownerId="pipe_1" status="stopped" />,
    )
    const startBtn = screen.getByRole("button", { name: /Starting orchestrator…/i })
    const chevronBtn = screen.getByRole("button", { name: /Choose orchestrator harness/i })
    expect(startBtn).toBeDisabled()
    expect(chevronBtn).toBeDisabled()
  })
})
