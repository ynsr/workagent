import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { CleanupDialog } from "./CleanupDialog"

afterEach(cleanup)

describe("CleanupDialog --run-tests", () => {
  it("shows --run-tests checkbox, updates outcome table, and forwards runTests on Remove worktree", async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    render(<CleanupDialog worktreeKey="jira:IPG-1" invalid={false} onClose={onClose} />)

    const checkbox = screen.getByRole("checkbox", { name: /Run whole repo tests/i })
    expect(screen.queryByText("Pre-cleanup tests")).not.toBeInTheDocument()

    await user.click(checkbox)
    expect(screen.getByText("Pre-cleanup tests")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Remove worktree" }))
    expect(onClose).toHaveBeenCalledWith(
      expect.objectContaining({ force: false, hardDelete: false, createProdtest: false, runTests: true }),
    )
  })

  it("forwards runTests on Merge PR only", async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    render(<CleanupDialog worktreeKey="jira:IPG-1" invalid={false} onClose={onClose} />)

    await user.click(screen.getByRole("checkbox", { name: /Run whole repo tests/i }))
    await user.click(screen.getByRole("button", { name: "Merge PR only" }))
    expect(onClose).toHaveBeenCalledWith({ action: "mergeOnly", runTests: true })
  })

  it("hides --run-tests checkbox when worktree is invalid", () => {
    render(<CleanupDialog worktreeKey="jira:IPG-1" invalid={true} onClose={vi.fn()} />)
    expect(screen.queryByRole("checkbox", { name: /Run whole repo tests/i })).not.toBeInTheDocument()
  })
})
