import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { GmdSummaryCard } from "./GmdSummaryCard"

describe("GmdSummaryCard", () => {
  afterEach(() => cleanup())

  it("renders outcome, summary, changed_files, and commands_run", () => {
    render(
      <GmdSummaryCard
        result={{
          outcome: "completed",
          status: "ok",
          summary: "Fixed the timeout handling.",
          changed_files: ["src/a.py", "tests/test_a.py"],
          commands_run: ["pytest -q"],
          task_id: "task-42",
        }}
      />,
    )
    expect(screen.getByText("Gemini Web Result")).toBeInTheDocument()
    expect(screen.getByText("completed")).toBeInTheDocument()
    expect(screen.getByText("Fixed the timeout handling.")).toBeInTheDocument()
    expect(screen.getByText("src/a.py")).toBeInTheDocument()
    expect(screen.getByText("pytest -q")).toBeInTheDocument()
    expect(screen.getByText("task-42")).toBeInTheDocument()
  })

  it("hides empty changed_files and commands_run sections", () => {
    render(
      <GmdSummaryCard
        result={{
          outcome: "blocked",
          status: "ok",
          summary: "Need credentials",
          changed_files: [],
          commands_run: [],
          task_id: "",
        }}
      />,
    )
    expect(screen.getByText("blocked")).toBeInTheDocument()
    expect(screen.queryByText(/Changed files/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Commands run/i)).not.toBeInTheDocument()
  })
})
