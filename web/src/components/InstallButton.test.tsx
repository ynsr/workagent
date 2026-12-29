import { describe, expect, it, vi, beforeEach } from "vitest"
import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { InstallButton, InstallCard } from "@/components/InstallButton"
import { validateChain } from "@/components/ChainEditor"
import type { Repo } from "@/lib/api"

const mutateAsync = vi.fn()
const mockRepos = vi.fn<() => Repo[]>(() => [])

vi.mock("@/lib/queries", () => ({
  useCreateRun: () => ({ mutateAsync }),
  useRepos: () => ({ data: mockRepos() }),
}))

describe("InstallButton", () => {
  beforeEach(() => {
    mutateAsync.mockReset()
    mutateAsync.mockResolvedValue({ run_id: "r-1" })
    mockRepos.mockReset()
  })

  it("renders nothing when commands.install is unset", () => {
    const repo: Repo = { name: "svc", path: "/repos/svc", commands: {} }
    const { container } = render(
      <MemoryRouter>
        <InstallButton repo={repo} />
      </MemoryRouter>,
    )
    expect(container.firstChild).toBeNull()
  })

  it("opens dialog and submits dry-run preview or real install with options", async () => {
    const user = userEvent.setup()
    const repo: Repo = {
      name: "workagent",
      path: "/repos/workagent",
      default_branch: "main",
      commands: { install: "./install.sh" },
    }
    render(
      <MemoryRouter>
        <InstallButton repo={repo} />
      </MemoryRouter>,
    )

    await user.click(screen.getByRole("button", { name: "Install workagent" }))
    expect(screen.getByText("./install.sh")).toBeInTheDocument()

    // Dry-run preview
    await user.click(screen.getByRole("button", { name: "Dry-run preview" }))
    expect(mutateAsync).toHaveBeenCalledWith({
      command: "install",
      args: ["workagent", "--dry-run", "--json"],
      confirm: false,
    })

    // Re-open and run with --no-pull, --no-release, and custom timeout
    mutateAsync.mockClear()
    await user.click(screen.getByRole("button", { name: "Install workagent" }))
    await user.click(screen.getByLabelText("Skip git pull (--no-pull)"))
    await user.click(screen.getByLabelText("Skip release.sh (--no-release)"))
    const timeoutInput = screen.getByLabelText("Timeout (--timeout)")
    await user.clear(timeoutInput)
    await user.type(timeoutInput, "5m")
    await user.click(screen.getByRole("button", { name: "Install" }))

    expect(mutateAsync).toHaveBeenCalledWith({
      command: "install",
      args: ["workagent", "--no-pull", "--no-release", "--timeout", "5m", "--yes"],
      confirm: true,
    })
  })
})

describe("InstallCard", () => {
  beforeEach(() => {
    mockRepos.mockReset()
  })

  it("renders only repos with commands.install and respects repoFilter", () => {
    mockRepos.mockReturnValue([
      { name: "workagent", path: "/r/workagent", default_branch: "main", commands: { install: "./install.sh" } },
      { name: "gitsmith", path: "/r/gitsmith", default_branch: "main", commands: { install: "./install.sh" } },
      { name: "backend", path: "/r/backend", default_branch: "develop", commands: {} },
    ])
    const { rerender } = render(
      <MemoryRouter>
        <InstallCard />
      </MemoryRouter>,
    )
    expect(screen.getByText("workagent")).toBeInTheDocument()
    expect(screen.getByText("gitsmith")).toBeInTheDocument()
    expect(screen.queryByText("backend")).not.toBeInTheDocument()

    rerender(
      <MemoryRouter>
        <InstallCard repoFilter="gitsmith" />
      </MemoryRouter>,
    )
    expect(screen.queryByText("workagent")).not.toBeInTheDocument()
    expect(screen.getByText("gitsmith")).toBeInTheDocument()
  })
})

describe("validateChain install rules", () => {
  it("accepts standalone install and cleanup -> install", () => {
    expect(validateChain([{ kind: "install", config: {} }])).toEqual([])
    expect(
      validateChain([
        { kind: "cleanup", config: {} },
        { kind: "install", config: { skip_if_unconfigured: true } },
      ]),
    ).toEqual([])
  })

  it("rejects install before another step, duplicate install, and parallel install", () => {
    expect(
      validateChain([
        { kind: "install", config: {} },
        { kind: "cleanup", config: {} },
      ]).some((e) => e.includes("'install' must be the last step")),
    ).toBe(true)

    expect(
      validateChain([
        { kind: "install", config: {} },
        { kind: "install", config: {} },
      ]).some((e) => e.includes("At most one 'install'")),
    ).toBe(true)

    expect(
      validateChain([
        { kind: "install", execution_mode: "parallel", config: {} },
      ]).some((e) => e.includes("sequentially")),
    ).toBe(true)
  })
})
