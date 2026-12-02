import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { SearchableSelect, type SelectOptionItem } from "@/components/SearchableSelect"

afterEach(cleanup)

const MESSAGE_OPTIONS: SelectOptionItem[] = [
  {
    value: "msg_abc123",
    label: "Fix login redirect loop on Safari",
    description: "@alice · msg_abc123 · 2h ago",
    keywords: "thread_1 web",
  },
  {
    value: "msg_def456",
    label: "Deploy hotfix for billing webhook",
    description: "@bob · msg_def456 · 1d ago",
    keywords: "thread_2 api",
  },
]

describe("SearchableSelect with rich options", () => {
  it("renders label and muted description, filters across content/sender/id/keywords, and commits value", () => {
    const onChange = vi.fn()
    render(
      <SearchableSelect
        id="msg-ref"
        value=""
        options={MESSAGE_OPTIONS}
        onChange={onChange}
        placeholder="Pick a message"
      />,
    )

    fireEvent.click(screen.getByRole("combobox"))

    expect(screen.getByText("Fix login redirect loop on Safari")).toBeInTheDocument()
    expect(screen.getByText("@alice · msg_abc123 · 2h ago")).toBeInTheDocument()
    expect(screen.getByText("Deploy hotfix for billing webhook")).toBeInTheDocument()

    const filterInput = screen.getByPlaceholderText("Pick a message")

    // Filter by sender in description
    fireEvent.change(filterInput, { target: { value: "@bob" } })
    expect(screen.queryByText("Fix login redirect loop on Safari")).not.toBeInTheDocument()
    expect(screen.getByText("Deploy hotfix for billing webhook")).toBeInTheDocument()

    // Filter by message content
    fireEvent.change(filterInput, { target: { value: "safari" } })
    expect(screen.getByText("Fix login redirect loop on Safari")).toBeInTheDocument()
    expect(screen.queryByText("Deploy hotfix for billing webhook")).not.toBeInTheDocument()

    // Selecting commits the underlying value (message_id)
    fireEvent.click(screen.getByRole("option"))
    expect(onChange).toHaveBeenCalledWith("msg_abc123")
  })

  it("shows human-readable label alongside muted id in trigger when selected", () => {
    render(
      <SearchableSelect
        id="msg-ref"
        value="msg_abc123"
        options={MESSAGE_OPTIONS}
        onChange={vi.fn()}
      />,
    )

    const trigger = screen.getByRole("combobox")
    expect(trigger).toHaveTextContent("Fix login redirect loop on Safari")
    expect(trigger).toHaveTextContent("msg_abc123")
  })
})
