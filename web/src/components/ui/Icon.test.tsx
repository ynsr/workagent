import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"
import { ACTION_ICONS } from "@/components/IconPicker"
import { ACTION_ICON_REGISTRY, Check, Zap, resolveActionIcon } from "./icon"

describe("ui/icon", () => {
  it("sets aria-hidden='true' by default when unlabeled and preserves aria-label when provided", () => {
    const { container } = render(
      <div>
        <Check data-testid="unlabeled" />
        <Check data-testid="labeled" aria-label="Verified" />
      </div>,
    )

    const unlabeled = screen.getByTestId("unlabeled")
    expect(unlabeled.getAttribute("aria-hidden")).toBe("true")
    expect(unlabeled.getAttribute("stroke-width") ?? unlabeled.getAttribute("stroke")).toBeTruthy()

    const labeled = screen.getByTestId("labeled")
    expect(labeled.getAttribute("aria-label")).toBe("Verified")
    expect(labeled.getAttribute("aria-hidden")).toBeNull()
    expect(container.querySelectorAll("svg").length).toBe(2)
  })

  it("resolves every name in ACTION_ICONS to a valid SVG icon", () => {
    for (const name of ACTION_ICONS) {
      expect(ACTION_ICON_REGISTRY[name]).toBeDefined()
      const Icon = resolveActionIcon(name)
      const { container, unmount } = render(<Icon />)
      expect(container.querySelector("svg")).not.toBeNull()
      unmount()
    }
  })

  it("resolves lowercase/trimmed names and falls back to Zap for unknown or empty names", () => {
    expect(resolveActionIcon("zap")).toBe(ACTION_ICON_REGISTRY.Zap)
    expect(resolveActionIcon("  rocket  ")).toBe(ACTION_ICON_REGISTRY.Rocket)
    expect(resolveActionIcon("non-existent-icon")).toBe(Zap)
    expect(resolveActionIcon("")).toBe(Zap)
    expect(resolveActionIcon(null)).toBe(Zap)
    expect(resolveActionIcon(undefined)).toBe(Zap)
  })
})
