import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, fireEvent } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { FlowStepper } from "./FlowStepper"
import type { FlowRow } from "@/lib/api"

afterEach(cleanup)

function makeFlow(overrides: Partial<FlowRow> = {}): FlowRow {
  return {
    id: 1,
    template_label: "ship",
    worktree_ref: "jira:IPG-1",
    repo_snapshot: {},
    status: "running",
    current_step: 1,
    effective_steps: [
      { kind: "start" },
      { kind: "review" },
      { kind: "fix_comments" },
      { kind: "cleanup" },
    ],
    step_results: [{ kind: "start", status: "ok", detail: "" }],
    created_at: "2026-01-01T00:00:00Z",
    modified_at: "2026-01-01T00:00:00Z",
    ...overrides,
  }
}

describe("FlowStepper", () => {
  it("renders step labels and status glyphs for a running flow", () => {
    render(<FlowStepper flow={makeFlow()} />)
    expect(screen.getByText("Start")).toBeTruthy()
    expect(screen.getByText("Review")).toBeTruthy()
    expect(screen.getByText("Fix")).toBeTruthy()
    expect(screen.getByText("Cleanup")).toBeTruthy()
    expect(screen.getByText("(completed)")).toBeTruthy()
    expect(screen.getByText("(running)")).toBeTruthy()
    expect(screen.getAllByText("(pending)").length).toBe(2)
  })

  it("shows inline Resume and From step buttons when paused and calls onResume", () => {
    const onResume = vi.fn()
    const flow = makeFlow({
      status: "paused",
      current_step: 1,
      step_results: [
        { kind: "start", status: "ok", detail: "" },
        { kind: "review", status: "paused", detail: "needs human" },
      ],
    })
    render(<FlowStepper flow={flow} onResume={onResume} />)
    fireEvent.click(screen.getByRole("button", { name: "Resume" }))
    expect(onResume).toHaveBeenCalledWith(flow)
    fireEvent.click(screen.getByRole("button", { name: "From step 2" }))
    expect(onResume).toHaveBeenCalledWith(flow, 2)
  })

  it("hides Resume/Skip buttons in compact mode", () => {
    const onResume = vi.fn()
    render(<FlowStepper flow={makeFlow({ status: "paused" })} compact onResume={onResume} />)
    expect(screen.queryByRole("button", { name: "Resume" })).toBeNull()
  })

  it("renders clickable step links when step_run_ids or step_results.run_id exist", () => {
    const flow = makeFlow({
      step_run_ids: { "0": "db-3401", "1": "db-3402" },
    })
    render(
      <MemoryRouter>
        <FlowStepper flow={flow} compact />
      </MemoryRouter>,
    )
    expect(screen.getByRole("link", { name: /Start/ })).toHaveAttribute("href", "/runs/db-3401")
    expect(screen.getByRole("link", { name: /Review/ })).toHaveAttribute("href", "/runs/db-3402")
    expect(screen.queryByRole("link", { name: /Fix/ })).toBeNull()
  })

  it("renders Fix CI label for fix_ci step", () => {
    const flow = makeFlow({
      effective_steps: [{ kind: "fix_ci" }, { kind: "cleanup" }],
      step_results: [],
      current_step: 0,
    })
    render(<FlowStepper flow={flow} />)
    expect(screen.getByText("Fix CI")).toBeTruthy()
  })

  it("ignores stale failed retry entries while a resumed flow is running (#328)", () => {
    const flow = makeFlow({
      status: "running",
      current_step: 1,
      effective_steps: [
        { kind: "sync" },
        { kind: "review" },
        { kind: "fix_comments" },
        { kind: "cleanup" },
      ],
      step_results: [
        { kind: "sync", status: "failed", detail: "conflict" },
        { kind: "sync", status: "ok", detail: "synced" },
      ],
    })
    render(<FlowStepper flow={flow} compact />)
    expect(screen.getAllByRole("listitem").filter((li) => !li.getAttribute("aria-hidden")).length).toBe(4)
    expect(screen.getByText("(completed)")).toBeTruthy()
    expect(screen.getByText("(running)")).toBeTruthy()
    expect(screen.getAllByText("(pending)").length).toBe(2)
    expect(screen.queryByText("(failed)")).toBeNull()
  })

  it("does not duplicate steps or show stale failure on historical retried completed flows (#328)", () => {
    const flow = makeFlow({
      status: "done",
      current_step: 4,
      effective_steps: [
        { kind: "sync" },
        { kind: "review" },
        { kind: "fix_comments" },
        { kind: "cleanup" },
      ],
      step_results: [
        { kind: "sync", status: "failed", detail: "conflict" },
        { kind: "sync", status: "ok", detail: "synced" },
        { kind: "review", status: "ok", detail: "reviewed" },
        { kind: "fix_comments", status: "ok", detail: "fixed" },
        { kind: "cleanup", status: "ok", detail: "cleaned" },
      ],
    })
    render(<FlowStepper flow={flow} compact />)
    expect(screen.getAllByRole("listitem").filter((li) => !li.getAttribute("aria-hidden")).length).toBe(4)
    expect(screen.getAllByText("(completed)").length).toBe(4)
    expect(screen.queryByText("(failed)")).toBeNull()
  })

  it("shows current step as running even when a stale failed result exists for step 0 (#328)", () => {
    const flow = makeFlow({
      status: "running",
      current_step: 0,
      effective_steps: [{ kind: "sync" }, { kind: "review" }],
      step_results: [{ kind: "sync", status: "failed", detail: "conflict" }],
    })
    render(<FlowStepper flow={flow} compact />)
    expect(screen.getByText("(running)")).toBeTruthy()
    expect(screen.getByText("(pending)")).toBeTruthy()
    expect(screen.queryByText("(failed)")).toBeNull()
  })

  it("aligns trailing on_failure rollback even when an earlier step was retried", () => {
    const flow = makeFlow({
      status: "failed",
      current_step: 3,
      effective_steps: [
        { kind: "start" },
        { kind: "cleanup" },
        { kind: "release" },
        { kind: "rollback" },
      ],
      step_results: [
        { kind: "start", status: "failed", detail: "flake", run_id: "db-1" },
        { kind: "start", status: "ok", detail: "", run_id: "db-2" },
        { kind: "cleanup", status: "ok", detail: "", run_id: "db-3" },
        { kind: "release", status: "failed", detail: "ci red", run_id: "db-4" },
        { kind: "rollback", status: "ok", detail: "https://ex/rb", run_id: "db-5" },
      ],
    })
    render(
      <MemoryRouter>
        <FlowStepper flow={flow} compact />
      </MemoryRouter>,
    )
    expect(screen.getByRole("link", { name: /Start/ })).toHaveAttribute("href", "/runs/db-2")
    expect(screen.getByRole("link", { name: /Cleanup/ })).toHaveAttribute("href", "/runs/db-3")
    expect(screen.getByRole("link", { name: /Release/ })).toHaveAttribute("href", "/runs/db-4")
    expect(screen.getByRole("link", { name: /Rollback/ })).toHaveAttribute("href", "/runs/db-5")
    expect(screen.getAllByText("(completed)").length).toBe(3)
    expect(screen.getAllByText("(failed)").length).toBe(1)
  })

  it("shows ×N attempt badge when step_attempts has attempt_number > 1 (#364)", () => {
    const flow = makeFlow({
      step_attempts: {
        "1": [
          {
            run_id: "db-10",
            state: "failed",
            exit_code: 1,
            attempt_number: 1,
            retry_of_run_id: null,
            continued_from_run_id: null,
            failure_phase: "harness",
            created_at: "2026-01-01T00:00:00Z",
            finished_at: "2026-01-01T00:01:00Z",
            resumable: true,
          },
          {
            run_id: "db-11",
            state: "finished",
            exit_code: 0,
            attempt_number: 2,
            retry_of_run_id: "db-10",
            continued_from_run_id: null,
            failure_phase: "",
            created_at: "2026-01-01T00:02:00Z",
            finished_at: "2026-01-01T00:03:00Z",
            resumable: true,
          },
        ],
      },
    })
    render(<FlowStepper flow={flow} />)
    expect(screen.getByText("×2")).toBeTruthy()
  })

  it("shows inline Skip step button on failed flow with remaining steps and hides on final step (#432)", () => {
    const onResume = vi.fn()
    const failedMid = makeFlow({
      status: "failed",
      current_step: 0,
      step_results: [{ kind: "start", status: "failed", detail: "boom" }],
    })
    const { unmount } = render(<FlowStepper flow={failedMid} onResume={onResume} />)
    const skipBtn = screen.getByRole("button", { name: "Skip step" })
    expect(skipBtn).toHaveAttribute("title", "Skip Start & resume from Review")
    fireEvent.click(skipBtn)
    expect(onResume).toHaveBeenCalledWith(failedMid, 1)
    unmount()

    const failedLast = makeFlow({
      status: "failed",
      current_step: 3,
      step_results: [
        { kind: "start", status: "ok", detail: "" },
        { kind: "review", status: "ok", detail: "" },
        { kind: "fix_comments", status: "ok", detail: "" },
        { kind: "cleanup", status: "failed", detail: "boom" },
      ],
    })
    render(<FlowStepper flow={failedLast} onResume={onResume} />)
    expect(screen.queryByRole("button", { name: "Skip step" })).toBeNull()
  })

  it("disables inline Skip step when an active PTY or running step attempt exists (#432)", () => {
    const onResume = vi.fn()
    const failedWithRunningAttempt = makeFlow({
      status: "failed",
      current_step: 0,
      step_results: [{ kind: "start", status: "failed", detail: "boom" }],
      step_attempts: {
        "0": [
          {
            run_id: "db-active",
            attempt_number: 2,
            state: "running",
            exit_code: null,
            retry_of_run_id: "db-1",
            continued_from_run_id: null,
            failure_phase: "",
            created_at: "2026-01-01T00:00:00Z",
            finished_at: "",
            resumable: false,
          },
        ],
      },
    })
    const { unmount } = render(<FlowStepper flow={failedWithRunningAttempt} onResume={onResume} />)
    expect(screen.getByRole("button", { name: "Skip step" })).toBeDisabled()
    unmount()

    const failedWithPty = makeFlow({
      status: "failed",
      current_step: 0,
      step_results: [{ kind: "start", status: "failed", detail: "boom" }],
    })
    render(<FlowStepper flow={failedWithPty} onResume={onResume} activePtyId="pty-1" />)
    expect(screen.getByRole("button", { name: "Skip step" })).toBeDisabled()
  })
})
