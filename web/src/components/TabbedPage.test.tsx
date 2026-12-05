import { describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, useLocation } from "react-router-dom"

import { RepoTabsRow } from "./RepoTabs"
import { TabbedPage } from "./TabbedPage"

function LocationEcho() {
  const loc = useLocation()
  return <div data-testid="location">{`${loc.pathname}${loc.search}`}</div>
}

describe("TabbedPage and RepoTabsRow", () => {
  it("syncs active tab with ?tab= URL param and supports roving keyboard focus", async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={["/runs?tab=runs"]}>
        <LocationEcho />
        <TabbedPage
          label="Runs sections"
          initialTab="runs"
          tabs={[
            { id: "runs", label: "Runs", content: () => <div>Runs content</div> },
            { id: "schedules", label: "Schedules", content: () => <div>Schedules content</div> },
            { id: "watchers", label: "Watchers", content: () => <div>Watchers content</div> },
          ]}
        />
      </MemoryRouter>,
    )

    const tablist = screen.getByRole("tablist", { name: "Runs sections" })
    expect(tablist).toBeInTheDocument()

    const runsTab = screen.getByRole("tab", { name: "Runs" })
    const schedulesTab = screen.getByRole("tab", { name: "Schedules" })
    expect(runsTab).toHaveAttribute("aria-selected", "true")
    expect(screen.getByText("Runs content")).toBeInTheDocument()

    runsTab.focus()
    await user.keyboard("{ArrowRight}")
    expect(document.activeElement).toBe(schedulesTab)
    expect(schedulesTab).toHaveAttribute("aria-selected", "true")
    expect(screen.getByText("Schedules content")).toBeInTheDocument()
    expect(screen.getByTestId("location").textContent).toBe("/runs?tab=schedules")
  })

  it("RepoTabsRow renders pill tabs and supports keyboard ArrowRight", async () => {
    const user = userEvent.setup()
    const setRepo = vi.fn()
    render(
      <RepoTabsRow
        repoTabs={{
          repoFilter: "",
          setRepo,
          tabs: {
            names: ["payments", "core"],
            counts: new Map([
              ["payments", 3],
              ["core", 1],
            ]),
            other: 2,
          },
        }}
      />,
    )

    expect(screen.getByRole("tablist", { name: "Filter by repo" })).toBeInTheDocument()
    const allTab = screen.getByRole("tab", { name: "All repos" })
    const paymentsTab = screen.getByRole("tab", { name: "payments (3)" })
    expect(allTab).toHaveAttribute("aria-selected", "true")

    allTab.focus()
    await user.keyboard("{ArrowRight}")
    expect(document.activeElement).toBe(paymentsTab)
    expect(setRepo).toHaveBeenCalledWith("payments")
  })
})
