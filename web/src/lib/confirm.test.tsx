import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it } from "vitest"
import { ConfirmProvider, useConfirm } from "@/lib/confirm"

function Trigger({
  destructive,
  onResult,
}: {
  destructive?: boolean
  onResult: (ok: boolean) => void
}) {
  const confirm = useConfirm()
  return (
    <button
      type="button"
      onClick={() => {
        void confirm({
          title: destructive ? "Delete item?" : "Proceed?",
          description: "Test dialog",
          confirmLabel: destructive ? "Delete" : "Confirm",
          destructive,
        }).then(onResult)
      }}
    >
      Open
    </button>
  )
}

function renderWithConfirm(destructive: boolean | undefined, onResult: (ok: boolean) => void) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ConfirmProvider>
        <Trigger destructive={destructive} onResult={onResult} />
      </ConfirmProvider>
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe("ConfirmDialog focus behavior", () => {
  it("focuses Cancel when destructive is true", async () => {
    const user = userEvent.setup()
    let result: boolean | undefined
    renderWithConfirm(true, (ok) => {
      result = ok
    })

    await user.click(screen.getByRole("button", { name: "Open" }))

    const cancelBtn = await screen.findByRole("button", { name: "Cancel" })
    const deleteBtn = screen.getByRole("button", { name: "Delete" })

    await waitFor(() => {
      expect(cancelBtn).toHaveFocus()
    })
    expect(deleteBtn).not.toHaveFocus()

    await user.click(cancelBtn)
    await waitFor(() => {
      expect(result).toBe(false)
    })
  })

  it("renders confirm and resolves true/false when destructive is false", async () => {
    const user = userEvent.setup()
    let result: boolean | undefined
    renderWithConfirm(false, (ok) => {
      result = ok
    })

    await user.click(screen.getByRole("button", { name: "Open" }))

    const confirmBtn = await screen.findByRole("button", { name: "Confirm" })
    const cancelBtnInitial = screen.getByRole("button", { name: "Cancel" })
    await waitFor(() => {
      expect(confirmBtn).toHaveFocus()
    })
    expect(cancelBtnInitial).not.toHaveFocus()
    await user.click(confirmBtn)
    await waitFor(() => {
      expect(result).toBe(true)
    })

    await user.click(screen.getByRole("button", { name: "Open" }))
    const cancelBtn = await screen.findByRole("button", { name: "Cancel" })
    await user.click(cancelBtn)
    await waitFor(() => {
      expect(result).toBe(false)
    })
  })
})
