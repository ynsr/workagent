import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { DeletedTable } from "./DeletedTable"
import type { StatusTableActions } from "./StatusTable"

afterEach(cleanup)

const noopActions: StatusTableActions = {
  onOpenWorktree: vi.fn(),
  onOpenRun: vi.fn(),
}

describe("DeletedTable", () => {
  it("renders nothing when empty and onPruneStale is not provided", () => {
    const { container } = render(<DeletedTable worktrees={{}} actions={noopActions} />)
    expect(container.firstChild).toBeNull()
  })

  it("renders empty state with Prune stale worktrees button when onPruneStale is provided", () => {
    const onPruneStale = vi.fn()
    render(<DeletedTable worktrees={{}} actions={noopActions} onPruneStale={onPruneStale} />)
    expect(screen.getByText("No deleted worktrees")).toBeTruthy()
    const btn = screen.getByRole("button", { name: "Prune stale worktrees" })
    fireEvent.click(btn)
    expect(onPruneStale).toHaveBeenCalledTimes(1)
  })
})
