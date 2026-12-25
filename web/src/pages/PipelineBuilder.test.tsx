import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ApiError, api } from "@/lib/api"
import { PipelineBuilder } from "./PipelineBuilder"

const mockCreateMut = vi.fn()
const mockSaveTplMut = vi.fn()
const mockUsePipelineTemplates = vi.fn()

vi.mock("@/lib/queries", () => ({
  useStatusAll: () => ({ data: {} }),
  useCandidatesPrs: () => ({ data: { prs: [] } }),
  useCandidatesIssues: () => ({ data: { issues: [] } }),
  useFlowTemplates: () => ({ data: { templates: [{ label: "impl", name: "Implement" }] } }),
  useActions: () => ({ data: { actions: [] } }),
  usePipelineTemplates: (): unknown => mockUsePipelineTemplates(),
  usePipeline: () => ({ data: undefined }),
  useCreatePipeline: () => ({ mutateAsync: mockCreateMut, isPending: false }),
  useCreatePipelineTemplate: () => ({ mutateAsync: mockSaveTplMut, isPending: false }),
}))

function renderBuilder(url = "/pipelines/new") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/pipelines/new" element={<PipelineBuilder />} />
          <Route path="/pipelines/:pipelineId" element={<div data-testid="detail-route">detail</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe("PipelineBuilder page", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockUsePipelineTemplates.mockReturnValue({
      data: {
        templates: [
          {
            id: 1,
            label: "demo",
            name: "Demo Template",
            description: "Demo",
            spec: {
              name: "Demo From Template",
              waves: [
                {
                  name: "prep",
                  items: [{ id: "a1", kind: "action", action: "sync", ref: "org/repo#1" }],
                },
              ],
            },
            created_at: "",
            modified_at: "",
          },
        ],
      },
    })
  })

  afterEach(() => {
    cleanup()
  })

  it("previews dry-run and displays resolved waves and warnings", async () => {
    mockCreateMut.mockResolvedValue({
      ok: true,
      dry_run: true,
      warnings: ["worktree will be created"],
      waves: [
        {
          wave_index: 0,
          name: "wave-0",
          items: [
            { item_id: "w0_i0", kind: "action", ref: "org/repo#1", canonical_target: "github:org/repo#1" },
            { item_id: "w0_i1", kind: "action", ref: "{{items.w0_i0.pr_url}}", canonical_target: "" },
          ],
        },
      ],
    })

    renderBuilder()
    fireEvent.click(screen.getByRole("button", { name: /Preview \(--dry-run\)/i }))

    await waitFor(() => {
      expect(mockCreateMut).toHaveBeenCalledWith(
        expect.objectContaining({ dry_run: true }),
      )
      expect(screen.getByText(/Preflight preview \(1 waves\)/i)).toBeInTheDocument()
      expect(screen.getByText("worktree will be created")).toBeInTheDocument()
      expect(screen.getByText(/w0_i0 · action · github:org\/repo#1/)).toBeInTheDocument()
      expect(screen.getByText(/w0_i1 · action · \{\{items\.w0_i0\.pr_url\}\}/)).toBeInTheDocument()
    })
  })

  it("shows inline error and preserves builder state on invalid YAML/JSON apply", async () => {
    const spy = vi
      .spyOn(api, "parsePipelineSpec")
      .mockRejectedValueOnce(new Error("invalid YAML spec"))

    renderBuilder()
    const rawTab = screen.getByRole("tab", { name: /JSON \/ YAML/i })
    fireEvent.mouseDown(rawTab)
    fireEvent.click(rawTab)

    const editor = await screen.findByLabelText(/Pipeline JSON or YAML spec/i)
    fireEvent.change(editor, { target: { value: ":::bad:::" } })
    fireEvent.click(screen.getByRole("button", { name: /Apply to builder/i }))

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("invalid YAML spec")
    })
    expect(screen.getByLabelText(/Pipeline JSON or YAML spec/i)).toBeInTheDocument()
    spy.mockRestore()
  })

  it("handles 409 target_collision and allows explicit force override", async () => {
    mockCreateMut
      .mockRejectedValueOnce(new ApiError(409, "target_collision", "target github:org/repo#1 is active"))
      .mockResolvedValueOnce({ pipeline: { id: "pipe_new", name: "New pipeline" } })

    renderBuilder()
    fireEvent.click(screen.getByRole("button", { name: /Launch pipeline/i }))

    await waitFor(() => {
      expect(screen.getByText(/Active target collision detected/i)).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole("checkbox", { name: /Force past active target collision/i }))
    fireEvent.click(screen.getByRole("button", { name: /Launch pipeline/i }))

    await waitFor(() => {
      expect(mockCreateMut).toHaveBeenLastCalledWith(
        expect.objectContaining({ dry_run: false, force: true }),
      )
      expect(screen.getByTestId("detail-route")).toBeInTheDocument()
    })
  })

  it("preloads template from ?template=demo query param", async () => {
    renderBuilder("/pipelines/new?template=demo")
    await waitFor(() => {
      expect(screen.getByLabelText<HTMLInputElement>(/Pipeline name/i).value).toBe(
        "Demo From Template",
      )
    })
  })

  it("defaults auto_fix_tool_bugs off and serializes it when toggled on", async () => {
    mockCreateMut.mockResolvedValueOnce({ pipeline: { id: "pipe_af", name: "New pipeline" } })
    renderBuilder()
    const toggle = screen.getByRole("checkbox", { name: /Auto-fix detected tool bugs/i })
    expect(toggle).not.toBeChecked()

    fireEvent.click(toggle)
    expect(toggle).toBeChecked()

    fireEvent.click(screen.getByRole("button", { name: /Launch pipeline/i }))
    await waitFor(() => {
      expect(mockCreateMut).toHaveBeenCalledTimes(1)
      const [arg] = mockCreateMut.mock.calls[0] as [{ spec: { auto_fix_tool_bugs?: boolean } }]
      expect(arg.spec.auto_fix_tool_bugs).toBe(true)
    })
  })
})
