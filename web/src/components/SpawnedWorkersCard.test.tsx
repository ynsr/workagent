import { cleanup, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it } from "vitest"
import { SpawnedWorkersCard } from "./SpawnedWorkersCard"
import type { SpawnedRunSummary } from "@/lib/api"

afterEach(cleanup)

const SAMPLE_WORKERS: SpawnedRunSummary[] = [
  {
    id: "db-101",
    command: "start",
    state: "running",
    exit_code: null,
    created: 1700000000,
    target: "start:github:o/r#201",
    harness_name: "omp",
    worktree: "/tmp/wt-1",
    worktree_ref: "github:o/r#201",
    branch: "feat/201-auth",
  },
  {
    id: "db-102",
    command: "start",
    state: "succeeded",
    exit_code: 0,
    created: 1700000010,
    target: "start:github:o/r#202",
    harness_name: "agy",
    worktree: "/tmp/wt-2",
    worktree_ref: "github:o/r#202",
    branch: "feat/202-billing",
  },
]

describe("SpawnedWorkersCard", () => {
  it("renders nothing when workers list is empty", () => {
    const { container } = render(
      <MemoryRouter>
        <SpawnedWorkersCard workers={[]} />
      </MemoryRouter>,
    )
    expect(container.firstChild).toBeNull()
  })

  it("renders horizontal flow with arrows, live spinner, harness badges, branch slugs, and workspace links", () => {
    render(
      <MemoryRouter>
        <SpawnedWorkersCard workers={SAMPLE_WORKERS} />
      </MemoryRouter>,
    )

    expect(screen.getByText("2 workers")).toBeInTheDocument()
    expect(screen.getByTestId("worker-spinner")).toBeInTheDocument()
    expect(screen.getByText("OMP")).toBeInTheDocument()
    expect(screen.getByText("AGY")).toBeInTheDocument()
    expect(screen.getByText("feat/201-auth")).toBeInTheDocument()
    expect(screen.getByText("feat/202-billing")).toBeInTheDocument()
    expect(screen.getByText("→")).toBeInTheDocument()

    const runLink1 = screen.getByRole("link", { name: /feat\/201-auth/i })
    expect(runLink1).toHaveAttribute("href", "/runs/db-101")

    const links = screen.getAllByRole("link", { name: "workspace" })
    expect(links).toHaveLength(2)
    expect(links[0]).toHaveAttribute("href", "/worktrees/github%3Ao%2Fr%23201")
    expect(links[1]).toHaveAttribute("href", "/worktrees/github%3Ao%2Fr%23202")
  })

  it("renders step labels and a single header workspace link for same-worktree flow steps", () => {
    const stepWorkers: SpawnedRunSummary[] = [
      {
        id: "db-201",
        command: "action",
        state: "succeeded",
        exit_code: 0,
        created: 1700000000,
        target: "action:adhoc_prompt",
        harness_name: "omp",
        worktree_ref: "feat-x",
        branch: "feat-x",
        step_index: 0,
        label: "adhoc_prompt",
      },
      {
        id: "db-202",
        command: "sync",
        state: "succeeded",
        exit_code: 0,
        created: 1700000010,
        target: "sync:feat-x",
        worktree_ref: "feat-x",
        branch: "feat-x",
        step_index: 1,
        label: "Sync",
      },
    ]
    render(
      <MemoryRouter>
        <SpawnedWorkersCard workers={stepWorkers} />
      </MemoryRouter>,
    )

    expect(screen.getByText("2 steps")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Open workspace" })).toHaveAttribute("href", "/worktrees/feat-x")
    expect(screen.getByRole("link", { name: /adhoc_prompt/i })).toHaveAttribute("href", "/runs/db-201")
    expect(screen.getByRole("link", { name: /Sync/i })).toHaveAttribute("href", "/runs/db-202")
    expect(screen.getByText("→")).toBeInTheDocument()
  })
})
