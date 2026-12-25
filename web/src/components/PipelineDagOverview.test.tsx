import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import type { PipelineEdge, PipelineItem, PipelineWave } from "@/lib/api"
import { PipelineDagOverview } from "./PipelineDagOverview"

function makeWave(wave_index: number, name: string): PipelineWave {
  return {
    id: wave_index + 1,
    pipeline_id: "pipe_dag",
    wave_index,
    name,
    status: "done",
    on_failure: "",
    approval_gate: null,
    approval_gate_json: "",
    approved_at: "",
    pre_wave: [],
    post_wave: [],
    hook_status: "",
    hook_phase: "",
    hook_error: "",
    started_at: "",
    finished_at: "",
    updated_at: "",
  }
}

function makeItem(item_id: string, wave_index: number): PipelineItem {
  return {
    id: wave_index + 10,
    pipeline_id: "pipe_dag",
    item_id,
    wave_index,
    kind: "action",
    ref: `org/repo#${wave_index + 1}`,
    canonical_target: "",
    repo_key: "org/repo",
    spec: {},
    spec_json: "{}",
    status: "done",
    attempt_number: 1,
    child_pid: null,
    flow_id: null,
    run_id: null,
    retry_fresh: false,
    retry_prompt: "",
    outputs: {},
    outputs_json: "{}",
    error: "",
    skip_reason: "",
    started_at: "",
    finished_at: "",
    updated_at: "",
  }
}

describe("PipelineDagOverview", () => {
  it("renders nodes grouped by wave, SVG edge paths, and fires onSelectItem on click", () => {
    const waves = [makeWave(0, "Init"), makeWave(1, "Build")]
    const items = [makeItem("w0_i0", 0), makeItem("w1_i0", 1)]
    const edges: PipelineEdge[] = [{ from: "w0_i0", to: "w1_i0" }]
    const onSelectItem = vi.fn()

    const { container } = render(
      <PipelineDagOverview
        waves={waves}
        items={items}
        edges={edges}
        onSelectItem={onSelectItem}
      />,
    )

    expect(screen.getByText(/W0/)).toBeInTheDocument()
    expect(screen.getByText(/W1/)).toBeInTheDocument()
    const paths = container.querySelectorAll("svg[data-testid='pipeline-dag-edges'] path")
    expect(paths).toHaveLength(1)

    fireEvent.click(screen.getByRole("button", { name: /w1_i0/i }))
    expect(onSelectItem).toHaveBeenCalledWith(items[1])
  })

  it("routes intra-wave edges cleanly without backward curves", () => {
    const waves = [makeWave(0, "Single")]
    const items = [makeItem("w0_i0", 0), makeItem("w0_i1", 0)]
    const edges: PipelineEdge[] = [{ from: "w0_i0", to: "w0_i1" }]

    const { container } = render(
      <PipelineDagOverview
        waves={waves}
        items={items}
        edges={edges}
        onSelectItem={vi.fn()}
      />,
    )

    const path = container.querySelector("svg[data-testid='pipeline-dag-edges'] path")
    expect(path).not.toBeNull()
    expect(path?.getAttribute("d")).toMatch(/^M \d+ \d+ L \d+ \d+$/)
  })
})
