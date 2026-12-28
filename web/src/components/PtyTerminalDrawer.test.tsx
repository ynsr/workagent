import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { PtyTerminalDrawer } from "./PtyTerminalDrawer"
import { ConfirmProvider } from "@/lib/confirm"
import { PtyDrawerProvider, usePtyDrawer } from "@/lib/ptyDrawer"
import { ThemeProvider } from "@/lib/theme"
import { api } from "@/lib/api"

const termInstances: {
  focus: ReturnType<typeof vi.fn>
  reset: ReturnType<typeof vi.fn>
  write: ReturnType<typeof vi.fn>
}[] = []

vi.mock("@xterm/xterm", () => {
  class MockTerminal {
    cols = 120
    rows = 36
    options: Record<string, unknown> = {}
    loadAddon = vi.fn()
    open = vi.fn()
    focus = vi.fn()
    reset = vi.fn()
    write = vi.fn()
    dispose = vi.fn()
    onData = vi.fn(() => ({ dispose: vi.fn() }))
    constructor() {
      termInstances.push(this)
    }
  }
  return { Terminal: MockTerminal }
})

vi.mock("@xterm/addon-fit", () => {
  class MockFitAddon {
    fit = vi.fn()
  }
  return { FitAddon: MockFitAddon }
})

const wsInstances: MockWebSocket[] = []

class MockWebSocket {
  static OPEN = 1
  readyState = MockWebSocket.OPEN
  binaryType = "arraybuffer"
  onopen: (() => void) | null = null
  onmessage: ((ev: MessageEvent) => void) | null = null
  onclose: ((ev: CloseEvent) => void) | null = null
  onerror: (() => void) | null = null
  send = vi.fn()
  close = vi.fn()
  constructor() {
    wsInstances.push(this)
    setTimeout(() => this.onopen?.(), 0)
  }
}

function Opener({ ptyId }: { ptyId: string }) {
  const { openPty } = usePtyDrawer()
  return (
    <button type="button" onClick={() => openPty(ptyId)}>
      open-pty
    </button>
  )
}

function renderDrawer(ptyId = "pty-1") {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={qc}>
      <ThemeProvider>
        <ConfirmProvider>
          <PtyDrawerProvider>
            <Opener ptyId={ptyId} />
            <PtyTerminalDrawer />
          </PtyDrawerProvider>
        </ConfirmProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  )
}

describe("PtyTerminalDrawer", () => {
  afterEach(() => {
    cleanup()
  })

  beforeEach(() => {
    vi.restoreAllMocks()
    termInstances.length = 0
    wsInstances.length = 0
    vi.stubGlobal("WebSocket", MockWebSocket)
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    })
    vi.spyOn(api, "listPtySessions").mockResolvedValue({
      sessions: [
        {
          pty_id: "pty-1",
          state: "running",
          pid: 1234,
          exit_code: null,
          cols: 120,
          rows: 36,
          cwd: "/tmp/wt",
          flow_id: 7,
          step_index: 0,
          run_id: 10,
          worktree_ref: "github:o/r#7",
          harness: "agy",
          created_at: "2026-12-25T12:00:00+00:00",
          finished_at: null,
          subscriber_count: 1,
        },
      ],
    })
  })

  it("opens, finishes planning, confirms stop, and detaches without stopping", async () => {
    const user = userEvent.setup()
    const finishSpy = vi.spyOn(api, "finishPtySession").mockResolvedValue({
      ok: true,
      pty_id: "pty-1",
      state: "running",
    })
    const stopSpy = vi.spyOn(api, "stopPtySession").mockResolvedValue({
      ok: true,
      pty_id: "pty-1",
      state: "running",
    })

    renderDrawer("pty-1")
    await user.click(screen.getByRole("button", { name: "open-pty" }))

    expect(await screen.findByRole("dialog", { name: "Interactive terminal" })).toBeInTheDocument()
    expect(await screen.findByText(/Flow #7 · step 0/)).toBeInTheDocument()

    // Detach closes the drawer without calling stop.
    await user.click(screen.getByRole("button", { name: "Detach terminal" }))
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Interactive terminal" })).not.toBeInTheDocument()
    })
    expect(stopSpy).not.toHaveBeenCalled()

    // Reopen and click Finish Planning & Continue Flow.
    await user.click(screen.getByRole("button", { name: "open-pty" }))
    await user.click(await screen.findByRole("button", { name: "Finish Planning & Continue Flow" }))
    await waitFor(() => {
      expect(finishSpy).toHaveBeenCalledWith("pty-1")
    })

    // Click Stop Session -> requires confirmation before calling API.
    await user.click(screen.getByRole("button", { name: "Stop Session" }))
    expect(stopSpy).not.toHaveBeenCalled()
    const confirmBtns = await screen.findAllByRole("button", { name: "Stop Session" })
    const confirmBtn = confirmBtns[confirmBtns.length - 1]
    expect(confirmBtn).toBeDefined()
    await user.click(confirmBtn!)
    await waitFor(() => {
      expect(stopSpy).toHaveBeenCalledWith("pty-1")
    })
  })

  it("focuses terminal on open, resets on reconnect, and disconnects cleanly on 4401/4404", async () => {
    const user = userEvent.setup()
    renderDrawer("pty-1")
    await user.click(screen.getByRole("button", { name: "open-pty" }))
    await screen.findByRole("dialog", { name: "Interactive terminal" })

    const term = termInstances[0]
    expect(term).toBeDefined()
    expect(term!.focus).toHaveBeenCalled()

    await waitFor(() => {
      expect(wsInstances.length).toBe(1)
    })
    const ws1 = wsInstances[0]!
    // First open does not reset.
    await waitFor(() => {
      expect(screen.getByText("Connected")).toBeInTheDocument()
    })
    expect(term!.reset).not.toHaveBeenCalled()

    // Simulate reconnect -> second onopen calls term.reset() and term.focus().
    ws1.onclose?.({ code: 1006 } as CloseEvent)
    await waitFor(() => {
      expect(screen.getByText("Reconnecting…")).toBeInTheDocument()
    })
    await waitFor(
      () => {
        expect(wsInstances.length).toBe(2)
      },
      { timeout: 2000 },
    )
    await waitFor(() => {
      expect(term!.reset).toHaveBeenCalledTimes(1)
    })

    // Simulate permanent auth failure 4401 -> immediately shows Disconnected and does not retry.
    const countBefore = wsInstances.length
    wsInstances[wsInstances.length - 1]!.onclose?.({ code: 4401 } as CloseEvent)
    await waitFor(() => {
      expect(screen.getByText("Disconnected")).toBeInTheDocument()
    })
    expect(wsInstances.length).toBe(countBefore)
  })

  it("hides Finish Planning & Continue Flow for orchestrator PTY sessions with flow_id", async () => {
    const user = userEvent.setup()
    vi.spyOn(api, "listPtySessions").mockResolvedValue({
      sessions: [
        {
          pty_id: "pty-orch",
          state: "running",
          pid: 4321,
          exit_code: null,
          cols: 120,
          rows: 36,
          cwd: "/tmp/wt",
          flow_id: 7,
          step_index: null,
          run_id: null,
          worktree_ref: "github:o/r#7",
          harness: "agy",
          orchestrator_uri: "agy://conversation/conv-7",
          created_at: "2026-12-25T12:00:00+00:00",
          finished_at: null,
          subscriber_count: 1,
        },
      ],
    })

    renderDrawer("pty-orch")
    await user.click(screen.getByRole("button", { name: "open-pty" }))
    expect(await screen.findByText(/Orchestrator \(agy\) · Flow #7/)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /Finish Planning & Continue Flow/i })).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Stop Session" })).toBeInTheDocument()
  })
})
