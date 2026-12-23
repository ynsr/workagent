import { useState } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { WorktreeBoard } from "@/components/WorktreeBoard"
import type { FlowRow, WorktreeMap } from "@/lib/api"

afterEach(cleanup)

const noopActions = {
  onOpenWorktree: vi.fn(),
  onOpenRun: vi.fn(),
  onSync: vi.fn(),
  onReview: vi.fn(),
  onFixComments: vi.fn(),
  onCleanup: vi.fn(),
}

const sampleWorktrees: WorktreeMap = {
  "jira:IPG-1": {
    issue: "IPG-1",
    branch: "feat/IPG-1",
    harness: "agy 101",
    kanban_column: "working",
    display_status: "Working · agy",
    attention_reason: null,
  },
  "jira:IPG-2": {
    issue: "IPG-2",
    branch: "feat/IPG-2",
    ci: "failure",
    pr_detail: { number: 22, state: "open", title: "Fix CI", author: "alice", url: "https://x/22", tool: "gh" },
    reviews_detail: { reviews: 1, unresolved: 2, resolved: 0 },
    kanban_column: "needs_you",
    display_status: "CI failed",
    attention_reason: "ci_failed",
  },
  "jira:IPG-3": {
    issue: "IPG-3",
    branch: "feat/IPG-3",
    kanban_column: "needs_you",
    display_status: "Waiting for your answer",
    attention_reason: "pending_question",
  },
  "jira:IPG-4": {
    issue: "IPG-4",
    branch: "feat/IPG-4",
    ci: "running",
    pr_detail: { number: 44, state: "open", title: "In review PR", author: "bob", url: "https://x/44", tool: "gh" },
    kanban_column: "in_review",
    display_status: "CI running",
    attention_reason: null,
  },
  "jira:IPG-5": {
    issue: "IPG-5",
    branch: "feat/IPG-5",
    ci: "success",
    commits_detail: { behind: 0, ahead: 2 },
    pr_detail: { number: 55, state: "open", title: "Clean PR", author: "bob", url: "https://x/55", tool: "gh" },
    prodtest: "pending",
    kanban_column: "ready_to_merge",
    display_status: "Ready to merge",
    attention_reason: null,
  },
}

describe("WorktreeBoard", () => {
  it("renders 4 semantic lanes with attention-first sorting and sr-only labels", () => {
    render(<WorktreeBoard worktrees={sampleWorktrees} actions={noopActions} />)

    const needsLane = screen.getByTestId("board-lane-needs_you")
    const workingLane = screen.getByTestId("board-lane-working")
    const reviewLane = screen.getByTestId("board-lane-in_review")
    const readyLane = screen.getByTestId("board-lane-ready_to_merge")

    // pending_question sorts before ci_failed in Needs you
    const needsCards = within(needsLane).getAllByRole("article")
    expect(needsCards).toHaveLength(2)
    expect(needsCards[0]).toHaveAttribute("data-testid", "board-card-jira:IPG-3")
    expect(needsCards[1]).toHaveAttribute("data-testid", "board-card-jira:IPG-2")

    // Coral attention border on Needs you
    expect(needsCards[0]?.className).toContain("status-needs-you")

    // Harness badge in Working
    expect(within(workingLane).getByText("agy")).toBeInTheDocument()
    expect(within(workingLane).getByText("Working · agy")).toBeInTheDocument()

    // In review & Ready to merge
    expect(within(reviewLane).getByText("CI running")).toBeInTheDocument()
    const readyCard = within(readyLane).getByTestId("board-card-jira:IPG-5")
    expect(within(readyCard).getByText("Ready to merge")).toBeInTheDocument()
    expect(within(readyCard).getByText("PT: pending")).toBeInTheDocument()
    expect(within(readyCard).getByText(/Behind and ahead commits:/)).toHaveClass("sr-only")
  })

  it("invokes quick hover actions", async () => {
    const user = userEvent.setup()
    const onSync = vi.fn()
    render(
      <WorktreeBoard
        worktrees={{ "jira:IPG-1": sampleWorktrees["jira:IPG-1"]! }}
        actions={{ ...noopActions, onSync }}
      />,
    )
    await user.click(screen.getByRole("button", { name: "Sync jira:IPG-1" }))
    expect(onSync).toHaveBeenCalledWith("jira:IPG-1")
  })

  it("supports clicking cards to select multiple worktrees for batch actions", async () => {
    const user = userEvent.setup()
    const onSelectionChange = vi.fn()
    function Harness() {
      const [selected, setSelected] = useState<Set<string>>(new Set())
      return (
        <WorktreeBoard
          worktrees={{
            "jira:IPG-1": sampleWorktrees["jira:IPG-1"]!,
            "jira:IPG-2": sampleWorktrees["jira:IPG-2"]!,
          }}
          actions={noopActions}
          selection={{
            selected,
            onSelectionChange: (next) => {
              setSelected(next)
              onSelectionChange(next)
            },
          }}
        />
      )
    }
    render(<Harness />)

    await user.click(screen.getByTestId("board-card-jira:IPG-1"))
    await user.click(screen.getByTestId("board-card-jira:IPG-2"))

    expect(screen.getByText("2 selected")).toBeInTheDocument()
    expect(screen.getByTestId("board-card-jira:IPG-1")).toHaveAttribute("data-state", "selected")
    expect(screen.getByTestId("board-card-jira:IPG-2")).toHaveAttribute("data-state", "selected")

    await user.click(screen.getByRole("button", { name: "Clear selection (2 worktrees)" }))
    expect(screen.queryByText("2 selected")).toBeNull()
  })

  it("invokes onRefresh from the reload button without toggling selection", async () => {
    const user = userEvent.setup()
    const onRefresh = vi.fn()
    const onSelectionChange = vi.fn()
    render(
      <WorktreeBoard
        worktrees={{ "jira:IPG-1": sampleWorktrees["jira:IPG-1"]! }}
        actions={{ ...noopActions, onRefresh }}
        selection={{ selected: new Set(), onSelectionChange }}
      />,
    )

    await user.click(screen.getByRole("button", { name: "Refresh jira:IPG-1" }))
    expect(onRefresh).toHaveBeenCalledWith("jira:IPG-1")
    expect(onSelectionChange).not.toHaveBeenCalled()
  })

  it("renders FlowStepper in place of display_status when a latest flow exists", () => {
    const flows: FlowRow[] = [
      {
        id: 10,
        template_label: "ship",
        worktree_ref: "jira:IPG-1",
        repo_snapshot: {},
        status: "running",
        current_step: 1,
        step_results: [{ kind: "start", status: "ok", run_id: "r1" }],
        effective_steps: [{ kind: "start" }, { kind: "review" }],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]
    render(
      <WorktreeBoard
        worktrees={{ "jira:IPG-1": sampleWorktrees["jira:IPG-1"]! }}
        actions={noopActions}
        flows={flows}
      />,
    )

    const card = screen.getByTestId("board-card-jira:IPG-1")
    expect(within(card).getByLabelText("Flow ship progress")).toBeInTheDocument()
    expect(within(card).getByText("Start")).toBeInTheDocument()
    expect(within(card).getByText("Review")).toBeInTheDocument()
    expect(within(card).queryByText("Working · agy")).toBeNull()
  })

  it("always shows display_status for needs_you cards even when a flow exists (#307)", () => {
    const flows: FlowRow[] = [
      {
        id: 20,
        template_label: "ship",
        worktree_ref: "jira:IPG-3",
        repo_snapshot: {},
        status: "running",
        current_step: 0,
        step_results: [],
        effective_steps: [{ kind: "start" }, { kind: "review" }],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]
    render(
      <WorktreeBoard
        worktrees={{ "jira:IPG-3": sampleWorktrees["jira:IPG-3"]! }}
        actions={noopActions}
        flows={flows}
      />,
    )

    const card = screen.getByTestId("board-card-jira:IPG-3")
    expect(within(card).getByText("Waiting for your answer")).toBeInTheDocument()
    expect(within(card).queryByLabelText("Flow ship progress")).toBeNull()
  })

  it("does not let a historical completed flow hide display_status (#307)", () => {
    const flows: FlowRow[] = [
      {
        id: 21,
        template_label: "ship",
        worktree_ref: "jira:IPG-4",
        repo_snapshot: {},
        status: "done",
        current_step: 1,
        step_results: [{ kind: "start", status: "ok", run_id: "r1" }],
        effective_steps: [{ kind: "start" }, { kind: "review" }],
        created_at: "2026-01-01T00:00:00Z",
        modified_at: "2026-01-01T00:01:00Z",
      },
    ]
    render(
      <WorktreeBoard
        worktrees={{ "jira:IPG-4": sampleWorktrees["jira:IPG-4"]! }}
        actions={noopActions}
        flows={flows}
      />,
    )

    const card = screen.getByTestId("board-card-jira:IPG-4")
    expect(within(card).getByText("CI running")).toBeInTheDocument()
    expect(within(card).queryByLabelText("Flow ship progress")).toBeNull()
  })

  it("styles PT: failed destructively and places post-release prodtest failure in Needs you (#307)", () => {
    render(
      <WorktreeBoard
        worktrees={{
          "jira:IPG-9": {
            issue: "IPG-9",
            branch: "feat/IPG-9",
            pr_detail: { number: 99, state: "merged", title: "Released PR", author: "alice", url: "https://x/99", tool: "gh" },
            prodtest: "failed",
            kanban_column: "needs_you",
            display_status: "Prodtest failed",
            attention_reason: "prodtest_failed",
          },
        }}
        actions={noopActions}
      />,
    )

    const needsLane = screen.getByTestId("board-lane-needs_you")
    const card = within(needsLane).getByTestId("board-card-jira:IPG-9")
    expect(within(card).getByText("Prodtest failed")).toBeInTheDocument()
    const pt = within(card).getByText("PT: failed")
    expect(pt.className).toContain("text-destructive")
  })

  it("uses semantic needs-you token for PT: blocked and renders CircleHelp for unknown run state (PR #356)", () => {
    render(
      <WorktreeBoard
        worktrees={{
          "jira:IPG-10": {
            issue: "IPG-10",
            branch: "feat/IPG-10",
            pr_detail: { number: 100, state: "merged", title: "Blocked PR", author: "alice", url: "https://x/100", tool: "gh" },
            prodtest: "blocked",
            kanban_column: "needs_you",
            display_status: "Prodtest blocked",
            attention_reason: "prodtest_blocked",
          },
          "jira:IPG-11": {
            issue: "IPG-11",
            branch: "feat/IPG-11",
            kanban_column: "in_review",
            display_status: "Run state unknown",
          },
        }}
        actions={noopActions}
      />,
    )

    const blockedCard = screen.getByTestId("board-card-jira:IPG-10")
    const pt = within(blockedCard).getByText("PT: blocked")
    expect(pt.className).toContain("text-status-needs-you")
    expect(pt.className).not.toContain("#f06445")

    const unknownCard = screen.getByTestId("board-card-jira:IPG-11")
    expect(within(unknownCard).getByText("Run state unknown")).toBeInTheDocument()
    expect(unknownCard.querySelector('svg[data-icon="CircleHelp"]')).not.toBeNull()
  })
})
