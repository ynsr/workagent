import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { RunRerunMenu } from "@/components/RunRerunMenu"
import type { RunLine } from "@/lib/api"

const { mockCreateRun, mockStartTerminal, mockToastSuccess, mockToastError } = vi.hoisted(() => ({
  mockCreateRun: vi.fn(),
  mockStartTerminal: vi.fn(),
  mockToastSuccess: vi.fn(),
  mockToastError: vi.fn(),
}))

vi.mock("sonner", () => ({
  toast: {
    success: mockToastSuccess,
    error: mockToastError,
    info: vi.fn(),
  },
}))

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
  return {
    ...actual,
    api: {
      ...actual.api,
      createRun: mockCreateRun,
      startTerminal: mockStartTerminal,
    },
  }
})

function renderMenu(props: {
  command?: string
  args?: string[]
  lines?: RunLine[]
  isRunning?: boolean
  onRerun?: () => void
  onOpenFlowWizard?: (parsed: unknown) => void
}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <RunRerunMenu
          run={{
            id: "db-100",
            command: props.command ?? "review",
            args: props.args ?? ["jira:IPG-1"],
            target: "review:jira:IPG-1",
          }}
          lines={props.lines ?? []}
          isRunning={props.isRunning ?? false}
          onRerun={props.onRerun ?? vi.fn()}
          onOpenFlowWizard={props.onOpenFlowWizard}
        />
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe("RunRerunMenu", () => {
  afterEach(() => cleanup())
  beforeEach(() => {
    vi.clearAllMocks()
    mockCreateRun.mockResolvedValue({ run_id: "run-new" })
    mockStartTerminal.mockResolvedValue({ ok: true })
  })

  it("triggers primary onRerun click and hides harness items when log has none", () => {
    const onRerun = vi.fn()
    renderMenu({ onRerun, lines: [{ seq: 1, text: "plain log line" }] })

    fireEvent.click(screen.getByRole("button", { name: /^Re-run$/i }))
    expect(onRerun).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole("button", { name: /More command actions/i }))
    expect(screen.getByText(/Edit & re-run/i)).toBeInTheDocument()
    expect(screen.getByText(/Copy workagent command/i)).toBeInTheDocument()
    expect(screen.queryByText(/Start in terminal/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Copy harness command/i)).not.toBeInTheDocument()
  })

  it("shows harness items in dropdown when harness command is logged", () => {
    renderMenu({
      lines: [{ seq: 1, text: "harness command: cd '/tmp/wt' && omp -p 'hi'" }],
    })

    fireEvent.click(screen.getByRole("button", { name: /More command actions/i }))
    expect(screen.getByText(/Start in terminal/i)).toBeInTheDocument()
    expect(screen.getByText(/Copy harness command/i)).toBeInTheDocument()
  })

  it("submits edited command and validates parse errors inline", async () => {
    renderMenu({ command: "review", args: ["jira:IPG-1"] })

    fireEvent.click(screen.getByRole("button", { name: /More command actions/i }))
    fireEvent.click(screen.getByText(/Edit & re-run/i))

    const textarea = screen.getByLabelText<HTMLTextAreaElement>(/workagent command/i)
    expect(textarea.value).toBe("workagent review jira:IPG-1")

    fireEvent.change(textarea, { target: { value: "workagent bogus foo" } })
    fireEvent.click(screen.getByRole("button", { name: /^Run$/i }))
    expect(screen.getByRole("alert")).toHaveTextContent(/Unknown command/i)
    expect(mockCreateRun).not.toHaveBeenCalled()

    fireEvent.change(textarea, { target: { value: "workagent review jira:IPG-2 --fix-comments" } })
    fireEvent.click(screen.getByRole("button", { name: /^Run$/i }))
    await waitFor(() => {
      expect(mockCreateRun).toHaveBeenCalledWith({
        command: "review",
        args: ["jira:IPG-2", "--fix-comments"],
        confirm: true,
      })
    })
  })

  it("offers Open in Flow Wizard for flow run commands", () => {
    const onOpenFlowWizard = vi.fn()
    renderMenu({
      command: "flow",
      args: ["run", "ship_it", "wt-1", "--harness", "omp", "--steps", '[{"kind":"review"}]'],
      onOpenFlowWizard,
    })

    fireEvent.click(screen.getByRole("button", { name: /More command actions/i }))
    fireEvent.click(screen.getByText(/Edit & re-run/i))
    fireEvent.click(screen.getByRole("button", { name: /Open in Flow Wizard/i }))

    expect(onOpenFlowWizard).toHaveBeenCalledWith({
      templateLabel: "ship_it",
      targetRef: "wt-1",
      harness: "omp",
      model: undefined,
      effort: undefined,
      steps: [{ kind: "review" }],
    })
  })

  it("hides Re-run while running and shows compact menu", () => {
    renderMenu({ isRunning: true })
    expect(screen.queryByRole("button", { name: /^Re-run$/i })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: /More command actions/i }))
    expect(screen.queryByText(/Edit & re-run/i)).not.toBeInTheDocument()
    expect(screen.getByText(/Copy workagent command/i)).toBeInTheDocument()
  })
})
