import { beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { PtyTerminalDrawer } from "./PtyTerminalDrawer"
import { ConfirmProvider } from "@/lib/confirm"
import { PtyDrawerProvider, usePtyDrawer } from "@/lib/ptyDrawer"
import { ThemeProvider } from "@/lib/theme"
import { api } from "@/lib/api"

vi.mock("@xterm/xterm", () => {
  class MockTerminal {
    cols = 120
    rows = 36
    options: Record<string, unknown> = {}
    loadAddon = vi.fn()
    open = vi.fn()
    write = vi.fn()
    dispose = vi.fn()
    onData = vi.fn(() => ({ dispose: vi.fn() }))
  }
  return { Terminal: MockTerminal }
})

vi.mock("@xterm/addon-fit", () => {
  class MockFitAddon {
    fit = vi.fn()
  }
  return { FitAddon: MockFitAddon }
})

class MockWebSocket {
  static OPEN = 1
  readyState = MockWebSocket.OPEN
  binaryType = "arraybuffer"
  onopen: (() => void) | null = null
  onmessage: ((ev: MessageEvent) => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  send = vi.fn()
  close = vi.fn()
  constructor() {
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
  beforeEach(() => {
    vi.restoreAllMocks()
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
})
