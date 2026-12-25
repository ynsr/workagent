import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { api, type PipelineTemplate } from "@/lib/api"
import { PipelineTemplates } from "./PipelineTemplates"

const mockUsePipelineTemplates = vi.fn()
const mockCreateMut = vi.fn()
const mockUpdateMut = vi.fn()
const mockDeleteMut = vi.fn()
const mockConfirm = vi.fn()

vi.mock("@/lib/queries", () => ({
  usePipelineTemplates: (): unknown => mockUsePipelineTemplates(),
  useCreatePipelineTemplate: () => ({ mutateAsync: mockCreateMut, isPending: false }),
  useUpdatePipelineTemplate: () => ({ mutateAsync: mockUpdateMut, isPending: false }),
  useDeletePipelineTemplate: () => ({ mutateAsync: mockDeleteMut, isPending: false }),
}))

vi.mock("@/lib/confirm", () => ({
  useConfirm: () => mockConfirm,
}))

const SAMPLE_TPL: PipelineTemplate = {
  id: 1,
  label: "release_train",
  name: "Release Train",
  description: "Two-wave release flow",
  spec: {
    name: "Release Train",
    waves: [
      { name: "w0", items: [{ id: "a", kind: "action", action: "sync", ref: "org/r#1" }] },
      { name: "w1", items: [{ id: "b", kind: "action", action: "review", ref: "org/r#2" }] },
    ],
  },
  created_at: "2026-12-25T00:00:00Z",
  modified_at: "2026-12-25T00:00:00Z",
}

function renderTemplates() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <PipelineTemplates />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe("PipelineTemplates tab", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockUsePipelineTemplates.mockReturnValue({
      isPending: false,
      isFetching: false,
      error: null,
      data: { templates: [SAMPLE_TPL] },
    })
  })

  afterEach(() => {
    cleanup()
  })

  it("lists templates with wave/item counts and launch link", () => {
    renderTemplates()
    expect(screen.getByText("Release Train")).toBeInTheDocument()
    expect(screen.getByText("2 waves · 2 items")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /Launch/i })).toHaveAttribute(
      "href",
      "/pipelines/new?template=release_train",
    )
  })

  it("validates spec via parsePipelineSpec before creating a template", async () => {
    const parseSpy = vi.spyOn(api, "parsePipelineSpec").mockResolvedValueOnce({
      spec: { name: "Nightly", waves: [] },
      normalized: {
        name: "Nightly",
        on_failure: "continue-independent",
        max_concurrency: 4,
        max_per_repo: 2,
        waves: [],
        edges: [],
      },
    })
    mockCreateMut.mockResolvedValueOnce({ template: SAMPLE_TPL })

    renderTemplates()
    fireEvent.click(screen.getByRole("button", { name: /New template/i }))
    fireEvent.change(screen.getByLabelText(/^Name$/i), { target: { value: "Nightly" } })
    fireEvent.click(screen.getByRole("button", { name: /Create template/i }))

    await waitFor(() => {
      expect(parseSpy).toHaveBeenCalled()
      expect(mockCreateMut).toHaveBeenCalledWith(
        expect.objectContaining({ name: "Nightly", spec: { name: "Nightly", waves: [] } }),
      )
    })
    parseSpy.mockRestore()
  })

  it("requires strict force confirmation when deleting a template", async () => {
    mockConfirm.mockResolvedValue(true)
    mockDeleteMut.mockResolvedValue({ deleted: "release_train" })

    renderTemplates()
    fireEvent.click(screen.getByRole("button", { name: "Delete Release Train" }))

    await waitFor(() => {
      expect(mockConfirm).toHaveBeenCalledWith(
        expect.objectContaining({
          force: true,
          destructive: true,
        }),
      )
      const confirmArg = mockConfirm.mock.calls[0]?.[0] as { description?: string } | undefined
      expect(confirmArg?.description).toContain("release_train")
      expect(mockDeleteMut).toHaveBeenCalledWith("release_train")
    })
  })

  it("supports renaming label via new_label in edit dialog", async () => {
    const parseSpy = vi.spyOn(api, "parsePipelineSpec").mockResolvedValueOnce({
      spec: SAMPLE_TPL.spec,
      normalized: {
        name: "Release Train",
        on_failure: "continue-independent",
        max_concurrency: 4,
        max_per_repo: 2,
        waves: [],
        edges: [],
      },
    })
    mockUpdateMut.mockResolvedValueOnce({ template: { ...SAMPLE_TPL, label: "release_v2" } })

    renderTemplates()
    fireEvent.click(screen.getByRole("button", { name: "Edit Release Train" }))
    const labelInput = screen.getByLabelText<HTMLInputElement>(/^Label$/i)
    expect(labelInput.value).toBe("release_train")
    fireEvent.change(labelInput, { target: { value: "release_v2" } })
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }))

    await waitFor(() => {
      expect(mockUpdateMut).toHaveBeenCalledWith(
        expect.objectContaining({
          label: "release_train",
          new_label: "release_v2",
        }),
      )
    })
    parseSpy.mockRestore()
  })
})
