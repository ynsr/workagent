import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { CleanupDialog } from "./CleanupDialog"

afterEach(cleanup)

function renderDialog(props: Partial<Parameters<typeof CleanupDialog>[0]> = {}) {
  const onClose = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <CleanupDialog
        worktreeKey="PROJ-42"
        invalid={false}
        sourceBranch="feat/proj-42"
        onClose={onClose}
        {...props}
      />
    </QueryClientProvider>,
  )
  return { onClose }
}

describe("CleanupDialog redesign", () => {
  it("renders 4 mode tabs for valid worktrees and enables recovery options by default", () => {
    renderDialog()
    expect(screen.getByRole("tab", { name: "Remove" })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "Merge PR" })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "Deactivate" })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "DB only" })).toBeInTheDocument()
    expect(screen.getByLabelText<HTMLInputElement>("Run whole repo tests").checked).toBe(true)
    expect(screen.getByLabelText<HTMLInputElement>("Auto-fix test failures & retry").checked).toBe(true)
    expect(screen.getByLabelText<HTMLInputElement>("Auto-sync & retry").checked).toBe(true)
    expect(screen.getByText("Limits & timeouts")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Remove worktree" })).toBeInTheDocument()
  })

  it("couples auto-fix-tests with run-tests and hides recovery panel when opted out", () => {
    const { onClose } = renderDialog()
    const autoFix = screen.getByLabelText<HTMLInputElement>("Auto-fix test failures & retry")
    const runTests = screen.getByLabelText<HTMLInputElement>("Run whole repo tests")
    const autoSync = screen.getByLabelText<HTMLInputElement>("Auto-sync & retry")
    expect(runTests.checked).toBe(true)
    expect(autoFix.checked).toBe(true)
    expect(autoSync.checked).toBe(true)

    // Unchecking runTests also unchecks autoFixTests
    fireEvent.click(runTests)
    expect(runTests.checked).toBe(false)
    expect(autoFix.checked).toBe(false)
    expect(screen.getByText("Limits & timeouts")).toBeInTheDocument()

    // Unchecking autoSync too hides recovery panel
    fireEvent.click(autoSync)
    expect(screen.queryByText("Limits & timeouts")).not.toBeInTheDocument()

    // Re-enabling autoFix re-enables runTests and reveals recovery panel
    fireEvent.click(autoFix)
    expect(runTests.checked).toBe(true)
    expect(screen.getByText("Limits & timeouts")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Remove worktree" }))
    expect(onClose).toHaveBeenCalledWith(
      expect.objectContaining({
        runTests: true,
        autoFixTests: true,
        autoSync: false,
        maxSyncRetries: 2,
        maxFixRetries: 2,
        runMode: "headless",
      }),
    )
  })

  it("skips tabs for invalid worktrees and uses direct destructive CTA with recovery opted out", () => {
    const { onClose } = renderDialog({ invalid: true })
    expect(screen.queryByRole("tab", { name: "Remove" })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Delete invalid worktree" }))
    expect(onClose).toHaveBeenCalledWith(
      expect.objectContaining({
        force: true,
        runTests: false,
        autoFixTests: false,
        autoSync: false,
      }),
    )
  })
})
