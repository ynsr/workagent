import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { LinkedPipelinesCard } from "@/components/LinkedPipelinesCard"
import { parseParentRunDbId } from "@/lib/pipelines"
import { api } from "@/lib/api"

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function renderCard(runId: string) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <LinkedPipelinesCard runId={runId} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe("LinkedPipelinesCard", () => {
  it("parses db-prefixed and numeric run IDs", () => {
    expect(parseParentRunDbId("db-42")).toBe(42)
    expect(parseParentRunDbId("42")).toBe(42)
    expect(parseParentRunDbId("live-abc")).toBeNull()
    expect(parseParentRunDbId("")).toBeNull()
  })

  it("fetches linked pipelines by parent_run_id and renders links and progress", async () => {
    const spy = vi.spyOn(api, "pipelines").mockResolvedValue({
      pipelines: [
        {
          id: "pl-99",
          name: "release-train",
          template_label: "",
          spec: {},
          status: "running",
          control_state: "running",
          on_failure: "continue-independent",
          max_concurrency: 4,
          max_per_repo: 2,
          coordinator_pid: 123,
          heartbeat_at: "2026-12-25T00:01:00Z",
          parent_run_id: 42,
          waiting_gate_wave: null,
          summary_artifact_id: "",
          error: "",
          created_at: "2026-12-25T00:00:00Z",
          started_at: "2026-12-25T00:00:00Z",
          finished_at: "2026-12-25T00:02:15Z",
          updated_at: "2026-12-25T00:02:15Z",
          wave_count: 3,
          completed_waves: 1,
          item_count: 6,
          done_items: 2,
          failed_items: 0,
          running_items: 1,
          repos: ["workagent"],
        },
      ],
    })

    renderCard("db-42")

    const link = await screen.findByRole("link", { name: "release-train" })
    expect(link.getAttribute("href")).toBe("/pipelines/pl-99")
    expect(screen.getByText("2/6 items · 3 waves")).toBeTruthy()
    expect(spy).toHaveBeenCalledWith({ parent_run_id: 42 })
  })

  it("renders nothing when runId is non-numeric", () => {
    const spy = vi.spyOn(api, "pipelines").mockResolvedValue({ pipelines: [] })
    const { container } = renderCard("live-123")
    expect(container.firstChild).toBeNull()
    expect(spy).not.toHaveBeenCalled()
  })
})
