import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { ConfirmProvider } from "@/lib/confirm"
import { ReleaseButton } from "@/components/ReleaseButton"

const { mockMutateAsync, mockToastSuccess } = vi.hoisted(() => ({
  mockMutateAsync: vi.fn(),
  mockToastSuccess: vi.fn(),
}))

vi.mock("sonner", () => ({
  toast: {
    success: mockToastSuccess,
    error: vi.fn(),
    info: vi.fn(),
  },
}))

vi.mock("@/lib/queries", async () => {
  const actual = await vi.importActual<typeof import("@/lib/queries")>("@/lib/queries")
  return {
    ...actual,
    useReleaseStatus: () => ({
      data: {
        repo: "my-repo",
        releasable: true,
        releasing: false,
        default_branch: "main",
        release_branch: "release",
        diff_count: 3,
      },
      isPending: false,
      isFetching: false,
    }),
    useCreateRun: () => ({
      mutateAsync: mockMutateAsync,
      isPending: false,
    }),
  }
})

beforeEach(() => {
  mockMutateAsync.mockReset()
  mockToastSuccess.mockReset()
  mockMutateAsync.mockResolvedValue({ run_id: "run-42" })
})

afterEach(cleanup)

describe("ReleaseButton", () => {
  it("toasts started (never released) on 202 run spawn", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <ConfirmProvider>
            <ReleaseButton repo="my-repo" />
          </ConfirmProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )

    await user.click(screen.getByRole("button", { name: "Release my-repo" }))
    const confirmBtn = await screen.findByRole("button", { name: /^Release$/i })
    await user.click(confirmBtn)

    await waitFor(() => {
      expect(mockMutateAsync).toHaveBeenCalledTimes(1)
    })
    expect(mockMutateAsync).toHaveBeenCalledWith(
      expect.objectContaining({
        command: "release",
        confirm: true,
      }),
    )
    expect(mockToastSuccess).toHaveBeenCalledTimes(1)
    const toastMsg = String(mockToastSuccess.mock.calls[0]?.[0] ?? "")
    expect(toastMsg).toBe("Release main → release started")
    expect(toastMsg.toLowerCase()).not.toContain("released")
  })
})
