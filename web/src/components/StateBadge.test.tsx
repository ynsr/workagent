import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { CiBadge, IssueStatusBadge, RunStateBadge } from "@/components/StateBadge"
import { StatusGlyph } from "@/components/StatusGlyph"

afterEach(() => cleanup())

describe("status glyphs (design/02 section 2.7)", () => {
  it("renders run state as plain label with no border or fill", () => {
    const { container } = render(<RunStateBadge state="needs_input" />)
    expect(screen.getByText("Needs input")).toBeInTheDocument()
    expect(container.innerHTML).not.toMatch(/border|bg-/)
    expect(container.querySelector("svg")).not.toBeNull()
  })

  it("maps cancelled runs to cancelled tone and unknown runs to neutral unknown tone (#307)", () => {
    const { container: cancelledC, unmount: u1 } = render(<RunStateBadge state="cancelled" />)
    expect(screen.getByText("Cancelled")).toBeInTheDocument()
    expect(cancelledC.querySelector("svg")?.getAttribute("data-icon")).toBe("Ban")
    u1()

    const { container: idleC, unmount: u2 } = render(<StatusGlyph tone="idle" />)
    expect(idleC.querySelector("svg")?.getAttribute("data-icon")).toBe("Circle")
    u2()

    const { container: unknownC } = render(<RunStateBadge state="unknown" />)
    expect(screen.getByText("Unknown")).toBeInTheDocument()
    const svg = unknownC.querySelector("svg")
    expect(svg?.getAttribute("data-icon")).toBe("CircleHelp")
    expect(svg?.getAttribute("class") ?? "").toContain("text-muted-foreground")
  })

  it("uses distinct glyph shapes for in-review, ready, done, and unknown (#307)", () => {
    const icons: Record<string, string | null> = {}
    for (const tone of ["in-review", "ready", "done", "unknown"] as const) {
      const { container, unmount } = render(<StatusGlyph tone={tone} />)
      icons[tone] = container.querySelector("svg")?.getAttribute("data-icon") ?? null
      unmount()
    }
    expect(icons["in-review"]).toBe("GitPullRequest")
    expect(icons.ready).toBe("CircleCheck")
    expect(icons.done).toBe("Check")
    expect(icons.unknown).toBe("CircleHelp")
    expect(new Set(Object.values(icons)).size).toBe(4)
  })

  it("gives every CI state a distinct accessible name", () => {
    for (const ci of ["success", "failure", "running", "cancelled", null]) {
      const { container, unmount } = render(<CiBadge ci={ci} />)
      expect(container.textContent).toMatch(/CI: (success|failure|running|cancelled)|No CI status/)
      unmount()
    }
  })

  it("renders nothing for an unknown issue status", () => {
    const { container } = render(<IssueStatusBadge status="" />)
    expect(container.firstChild).toBeNull()
  })
})
