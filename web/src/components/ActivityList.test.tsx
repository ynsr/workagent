import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import { ActivityList } from "./ActivityList"
import {
  ActivityDrawer,
  ActivityDrawerProvider,
  ActivitySidebarTrigger,
} from "./ActivityDrawer"
import type { ActivityFlowItem, ActivityResponse, FlowEventsResponse, RunDetail } from "@/lib/api"
import type * as QueriesModule from "@/lib/queries"

let mockActivityData: ActivityResponse = { items: [], active_count: 0, total: 0 }
let mockRunDetails: Record<string, RunDetail> = {}
let mockFlowEvents: FlowEventsResponse = { flow_id: 1, status: "running", last_id: 0, events: [] }
let mockPtySessions: { pty_id: string; state: string; flow_id: number | null; orchestrator_uri?: string }[] = []
const mockUseActivity = vi.fn()
const mockCreateRun = vi.fn()
const mockCancelRun = vi.fn()
const mockCancelFlow = vi.fn()

vi.mock("@/lib/queries", async () => {
  const actual = await vi.importActual<typeof QueriesModule>("@/lib/queries")
  return {
    ...actual,
    useActivity: (opts?: unknown) => {
      mockUseActivity(opts)
      return {
        data: mockActivityData,
        isPending: false,
        isError: false,
        error: null,
        refetch: vi.fn(),
      }
    },
    useFlowTemplates: () => ({
      data: { templates: [] },
      isPending: false,
      isError: false,
    }),
    usePtySessions: () => ({
      data: { sessions: mockPtySessions },
      isPending: false,
      isError: false,
    }),
    useRun: (id: string) => ({
      data: mockRunDetails[id],
      isPending: false,
      isError: false,
      error: null,
    }),
    useFlowEvents: () => ({
      data: mockFlowEvents,
      isPending: false,
    }),
    useCreateRun: () => ({ mutate: mockCreateRun, mutateAsync: mockCreateRun, isPending: false }),
    useCancelRun: () => ({ mutate: mockCancelRun, isPending: false }),
    useCancelFlow: () => ({ mutate: mockCancelFlow, isPending: false }),
  }
})

afterEach(() => {
  cleanup()
  mockActivityData = { items: [], active_count: 0, total: 0 }
  mockRunDetails = {}
  mockFlowEvents = { flow_id: 1, status: "running", last_id: 0, events: [] }
  mockPtySessions = []
  mockUseActivity.mockReset()
  mockCreateRun.mockReset()
  mockCancelRun.mockReset()
  mockCancelFlow.mockReset()
})

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  )
}

describe("ActivityList", () => {
  it("expands a flow row inline with step selector, attempt switcher, raw log toggle, and cancel button", async () => {
    const user = userEvent.setup()
    mockActivityData = {
      active_count: 1,
      total: 1,
      items: [
        {
          kind: "flow",
          id: "flow-7",
          flow_id: 7,
          status: "running",
          created_at: "2026-12-27T09:50:00Z",
          updated_at: "2026-12-27T10:00:00Z",
          sort_at: "2026-12-27T10:00:00Z",
          worktree_ref: "github:ynsr/workagent#413",
          repo: "workagent",
          title: "start-review",
          flow: {
            id: 7,
            template_label: "start-review",
            worktree_ref: "github:ynsr/workagent#413",
            repo_snapshot: { repo: "workagent" },
            status: "running",
            current_step: 1,
            created_at: "2026-12-27T09:50:00Z",
            modified_at: "2026-12-27T10:00:00Z",
            effective_steps: [{ kind: "start" }, { kind: "review" }],
            step_results: [
              { kind: "start", status: "ok", run_id: "db-10" },
              { kind: "review", status: "running", run_id: "db-12" },
            ],
            step_run_ids: { "0": "db-10", "1": "db-12" },
            step_attempts: {
              "0": [
                {
                  run_id: "db-10",
                  attempt_number: 1,
                  state: "finished",
                  exit_code: 0,
                  retry_of_run_id: null,
                  continued_from_run_id: null,
                  failure_phase: "",
                  created_at: "2026-12-27T09:50:00Z",
                  finished_at: "2026-12-27T09:51:00Z",
                  resumable: true,
                },
              ],
              "1": [
                {
                  run_id: "db-11",
                  attempt_number: 1,
                  state: "failed",
                  exit_code: 1,
                  retry_of_run_id: null,
                  continued_from_run_id: null,
                  failure_phase: "agent",
                  created_at: "2026-12-27T09:55:00Z",
                  finished_at: "2026-12-27T09:56:00Z",
                  resumable: true,
                },
                {
                  run_id: "db-12",
                  attempt_number: 2,
                  state: "running",
                  exit_code: null,
                  retry_of_run_id: "db-11",
                  continued_from_run_id: null,
                  failure_phase: "",
                  created_at: "2026-12-27T09:59:00Z",
                  finished_at: "",
                  resumable: false,
                },
              ],
            },
          },
        },
      ],
    }
    mockFlowEvents = {
      flow_id: 7,
      status: "running",
      last_id: 1,
      events: [
        {
          id: 1,
          run_id: null,
          flow_id: 7,
          step_run_id: null,
          seq: 1,
          stream: "stdout",
          kind: "stdout",
          payload: "=== Step 1/2: start ===",
          created_at: 1766829000,
        },
      ],
    }
    mockRunDetails = {
      "db-11": {
        id: "db-11",
        command: "review",
        args: ["github:ynsr/workagent#413"],
        state: "failed",
        exit_code: 1,
        truncated: false,
        created: 1766829300,
        target: "github:ynsr/workagent#413",
        session_file: "",
        transcript_ready: false,
        session_type: null,
        worktree: "",
        last_seq: 1,
        lines: [{ seq: 1, stream: "stderr", text: "attempt 1 failed log" }],
      },
      "db-12": {
        id: "db-12",
        command: "review",
        args: ["github:ynsr/workagent#413"],
        state: "running",
        exit_code: null,
        truncated: false,
        created: 1766829540,
        target: "github:ynsr/workagent#413",
        session_file: "",
        transcript_ready: false,
        session_type: null,
        worktree: "",
        last_seq: 1,
        lines: [{ seq: 1, stream: "stdout", text: "attempt 2 live output" }],
      },
    }

    wrap(<ActivityList worktree="github:ynsr/workagent#413" />)

    // Click flow row to expand inline
    await user.click(screen.getByText("start-review"))

    // Step selector pills and attempt switcher appear
    expect(screen.getByRole("tab", { name: /2\.\s*review/i })).toHaveAttribute("aria-selected", "true")
    expect(screen.getByRole("button", { name: /#1 \(failed\)/i })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /#2 \(running\)/i })).toBeInTheDocument()

    // Switch to attempt #1 and toggle Raw log
    await user.click(screen.getByRole("button", { name: /#1 \(failed\)/i }))
    await user.click(screen.getByRole("button", { name: /Raw log/i }))
    expect(screen.getByText("attempt 1 failed log")).toBeInTheDocument()

    // Switch to Flow log tab
    await user.click(screen.getByRole("tab", { name: /Flow log/i }))
    expect(screen.getByText("=== Step 1/2: start ===")).toBeInTheDocument()

    // Cancel flow button calls cancelFlow
    await user.click(screen.getByRole("button", { name: /Cancel flow/i }))
    expect(mockCancelFlow).toHaveBeenCalledWith(7, expect.any(Object))
  })

  it("renders ActivitySidebarTrigger with active count badge and opens ActivityDrawer", async () => {
    const user = userEvent.setup()
    mockActivityData = {
      active_count: 2,
      total: 1,
      items: [
        {
          kind: "run",
          id: "db-55",
          run_id: "db-55",
          status: "running",
          created_at: "2026-12-27T10:05:00Z",
          updated_at: "2026-12-27T10:05:00Z",
          sort_at: "2026-12-27T10:05:00Z",
          worktree_ref: "",
          repo: "",
          title: "doctor",
          run: {
            id: "db-55",
            command: "doctor",
            args: [],
            state: "running",
            exit_code: null,
            truncated: false,
            created: 1766829900,
            target: "",
            session_file: "",
            transcript_ready: false,
            session_type: null,
            worktree: "",
            last_seq: 0,
          },
        },
      ],
    }

    wrap(
      <ActivityDrawerProvider>
        <ActivitySidebarTrigger collapsed={false} />
        <ActivityDrawer />
      </ActivityDrawerProvider>,
    )

    const trigger = screen.getByTestId("activity-sidebar-trigger")
    expect(trigger).toHaveAttribute("aria-label", "Activity (2 active)")
    expect(screen.queryByTestId("activity-drawer")).toBeNull()

    await user.click(trigger)
    expect(screen.getByTestId("activity-drawer")).toBeInTheDocument()
    expect(screen.getAllByText("doctor").length).toBeGreaterThan(0)

    await user.click(screen.getByRole("button", { name: "Close activity drawer" }))
    expect(screen.queryByTestId("activity-drawer")).toBeNull()
  })

  it("renders Start Orchestrator on failed flow/run rows and Open Orchestrator when attached (#424)", () => {
    mockActivityData = {
      active_count: 0,
      total: 2,
      items: [
        {
          kind: "flow",
          id: "flow-99",
          flow_id: 99,
          status: "failed",
          created_at: "2026-12-27T10:00:00Z",
          updated_at: "2026-12-27T10:05:00Z",
          sort_at: "2026-12-27T10:05:00Z",
          worktree_ref: "wt-a",
          repo: "workagent",
          title: "broken-flow",
          flow: {
            id: 99,
            template_label: "broken-flow",
            worktree_ref: "wt-a",
            repo_snapshot: { repo: "workagent" },
            status: "failed",
            current_step: 0,
            step_results: [],
            effective_steps: [{ kind: "start" }],
            created_at: "2026-12-27T10:00:00Z",
            modified_at: "2026-12-27T10:05:00Z",
          },
        },
        {
          kind: "run",
          id: "db-88",
          run_id: "db-88",
          status: "failed",
          created_at: "2026-12-27T10:06:00Z",
          updated_at: "2026-12-27T10:06:00Z",
          sort_at: "2026-12-27T10:06:00Z",
          worktree_ref: "wt-a",
          repo: "workagent",
          title: "sync",
          run: {
            id: "db-88",
            command: "sync",
            args: [],
            state: "failed",
            exit_code: 1,
            truncated: false,
            created: 1766829900,
            target: "",
            session_file: "",
            transcript_ready: false,
            session_type: null,
            worktree: "",
            last_seq: 0,
            notify_orchestrator_uri: "gmd://chat/https://gemini.google.com/app/attached-run",
          },
        },
      ],
    }

    wrap(<ActivityList />)
    expect(screen.getByRole("button", { name: /^Start Orchestrator$/i })).toBeInTheDocument()
    const openLink = screen.getByRole("link", { name: /^Open Orchestrator$/i })
    expect(openLink).toHaveAttribute("href", "https://gemini.google.com/app/attached-run")
  })

  it("renders Skip step & continue and Resume from… step picker on failed flow with remaining steps (#432)", async () => {
    const user = userEvent.setup()
    mockActivityData = {
      active_count: 0,
      total: 1,
      items: [
        {
          kind: "flow",
          id: "flow-50",
          flow_id: 50,
          status: "failed",
          created_at: "2026-12-27T10:00:00Z",
          updated_at: "2026-12-27T10:05:00Z",
          sort_at: "2026-12-27T10:05:00Z",
          worktree_ref: "wt-a",
          repo: "workagent",
          title: "ship-prodtest",
          flow: {
            id: 50,
            template_label: "ship-prodtest",
            worktree_ref: "wt-a",
            repo_snapshot: { repo: "workagent" },
            status: "failed",
            current_step: 0,
            effective_steps: [{ kind: "start" }, { kind: "prodtest_plan" }, { kind: "review" }],
            step_results: [{ kind: "start", status: "failed", detail: "headless fail" }],
            created_at: "2026-12-27T10:00:00Z",
            modified_at: "2026-12-27T10:05:00Z",
          },
        },
      ],
    }

    wrap(<ActivityList defaultExpandedId="flow-50" />)

    // Mark step done stays paused-only
    expect(screen.queryByRole("button", { name: /Mark step done/i })).toBeNull()

    const skipBtn = screen.getByRole("button", { name: /Skip step & continue/i })
    expect(skipBtn).toHaveAttribute("title", "Skip start & resume from prodtest_plan")
    await user.click(skipBtn)
    expect(mockCreateRun).toHaveBeenCalledWith(
      {
        command: "flow",
        args: ["run", "--resume", "50", "--from-step", "1"],
        confirm: true,
      },
      expect.any(Object),
    )

    mockCreateRun.mockClear()
    await user.click(screen.getByRole("button", { name: /Resume from…/i }))
    await user.click(screen.getByRole("button", { name: /3\.\s*review/i }))
    expect(mockCreateRun).toHaveBeenCalledWith(
      {
        command: "flow",
        args: ["run", "--resume", "50", "--from-step", "2"],
        confirm: true,
      },
      expect.any(Object),
    )
  })

  it("hides Skip step & continue on the final step and disables resume controls while a step run is active (#432)", () => {
    mockActivityData = {
      active_count: 0,
      total: 2,
      items: [
        {
          kind: "flow",
          id: "flow-51",
          flow_id: 51,
          status: "failed",
          created_at: "2026-12-27T10:00:00Z",
          updated_at: "2026-12-27T10:05:00Z",
          sort_at: "2026-12-27T10:05:00Z",
          worktree_ref: "wt-a",
          repo: "workagent",
          title: "final-step-fail",
          flow: {
            id: 51,
            template_label: "final-step-fail",
            worktree_ref: "wt-a",
            repo_snapshot: { repo: "workagent" },
            status: "failed",
            current_step: 1,
            effective_steps: [{ kind: "start" }, { kind: "review" }],
            step_results: [
              { kind: "start", status: "ok" },
              { kind: "review", status: "failed" },
            ],
            created_at: "2026-12-27T10:00:00Z",
            modified_at: "2026-12-27T10:05:00Z",
          },
        },
        {
          kind: "flow",
          id: "flow-52",
          flow_id: 52,
          status: "failed",
          created_at: "2026-12-27T10:00:00Z",
          updated_at: "2026-12-27T10:05:00Z",
          sort_at: "2026-12-27T10:05:00Z",
          worktree_ref: "wt-b",
          repo: "workagent",
          title: "active-attempt-flow",
          flow: {
            id: 52,
            template_label: "active-attempt-flow",
            worktree_ref: "wt-b",
            repo_snapshot: { repo: "workagent" },
            status: "failed",
            current_step: 0,
            effective_steps: [{ kind: "start" }, { kind: "review" }],
            step_results: [{ kind: "start", status: "failed" }],
            step_attempts: {
              "0": [
                {
                  run_id: "db-active",
                  attempt_number: 1,
                  state: "running",
                  exit_code: null,
                  retry_of_run_id: null,
                  continued_from_run_id: null,
                  failure_phase: "",
                  created_at: "2026-12-27T10:00:00Z",
                  finished_at: "",
                  resumable: false,
                },
              ],
            },
            created_at: "2026-12-27T10:00:00Z",
            modified_at: "2026-12-27T10:05:00Z",
          },
        },
      ],
    }

    const { unmount } = wrap(<ActivityList defaultExpandedId="flow-51" />)
    expect(screen.queryByRole("button", { name: /Skip step & continue/i })).toBeNull()
    expect(screen.getByRole("button", { name: /Resume from…/i })).toBeEnabled()
    unmount()

    wrap(<ActivityList defaultExpandedId="flow-52" />)
    expect(screen.getByRole("button", { name: /Skip step & continue/i })).toBeDisabled()
    expect(screen.getByRole("button", { name: /^Resume$/i })).toBeDisabled()
    expect(screen.getByRole("button", { name: /Resume from…/i })).toBeDisabled()
  })

  it("keeps Mark step done intact and shows Skip step & continue on paused flows (#432)", async () => {
    const user = userEvent.setup()
    mockActivityData = {
      active_count: 0,
      total: 1,
      items: [
        {
          kind: "flow",
          id: "flow-53",
          flow_id: 53,
          status: "paused",
          created_at: "2026-12-27T10:00:00Z",
          updated_at: "2026-12-27T10:05:00Z",
          sort_at: "2026-12-27T10:05:00Z",
          worktree_ref: "wt-c",
          repo: "workagent",
          title: "paused-flow",
          flow: {
            id: 53,
            template_label: "paused-flow",
            worktree_ref: "wt-c",
            repo_snapshot: { repo: "workagent" },
            status: "paused",
            current_step: 0,
            effective_steps: [{ kind: "start" }, { kind: "review" }],
            step_results: [{ kind: "start", status: "paused" }],
            created_at: "2026-12-27T10:00:00Z",
            modified_at: "2026-12-27T10:05:00Z",
          },
        },
      ],
    }

    wrap(<ActivityList defaultExpandedId="flow-53" />)
    await user.click(screen.getByRole("button", { name: /Mark step done/i }))
    expect(mockCreateRun).toHaveBeenCalledWith(
      {
        command: "flow",
        args: ["run", "--resume", "53", "--mark-step-done"],
        confirm: true,
      },
      expect.any(Object),
    )
    expect(screen.getByRole("button", { name: /Skip step & continue/i })).toBeInTheDocument()
  })

  it("disables resume and skip controls when a live PTY session is active for the flow (#432)", () => {
    mockPtySessions = [{ pty_id: "pty-54", state: "running", flow_id: 54 }]
    mockActivityData = {
      active_count: 0,
      total: 1,
      items: [
        {
          kind: "flow",
          id: "flow-54",
          flow_id: 54,
          status: "failed",
          created_at: "2026-12-27T10:00:00Z",
          updated_at: "2026-12-27T10:05:00Z",
          sort_at: "2026-12-27T10:05:00Z",
          worktree_ref: "wt-d",
          repo: "workagent",
          title: "pty-busy-flow",
          flow: {
            id: 54,
            template_label: "pty-busy-flow",
            worktree_ref: "wt-d",
            repo_snapshot: { repo: "workagent" },
            status: "failed",
            current_step: 0,
            effective_steps: [{ kind: "start" }, { kind: "review" }],
            step_results: [{ kind: "start", status: "failed" }],
            created_at: "2026-12-27T10:00:00Z",
            modified_at: "2026-12-27T10:05:00Z",
          },
        },
      ],
    }

    wrap(<ActivityList defaultExpandedId="flow-54" />)
    expect(screen.getByRole("button", { name: /Skip step & continue/i })).toBeDisabled()
    expect(screen.getByRole("button", { name: /^Resume$/i })).toBeDisabled()
    expect(screen.getByRole("button", { name: /Resume from…/i })).toBeDisabled()
  })

  it("keeps running and paused flows/runs on a soft-deleted worktree visible in Activity drawer and hides them once terminal unless includeDeleted is enabled (#436)", async () => {
    const user = userEvent.setup()
    const runningFlowItem: ActivityFlowItem = {
      kind: "flow",
      id: "flow-436",
      flow_id: 436,
      status: "running",
      created_at: "2026-12-29T10:00:00Z",
      updated_at: "2026-12-29T10:05:00Z",
      sort_at: "2026-12-29T10:05:00Z",
      worktree_ref: "github:ynsr/workagent#436",
      repo: "workagent",
      title: "cleanup-install",
      flow: {
        id: 436,
        template_label: "cleanup-install",
        worktree_ref: "github:ynsr/workagent#436",
        repo_snapshot: { repo: "workagent" },
        status: "running",
        current_step: 1,
        effective_steps: [{ kind: "cleanup" }, { kind: "install" }],
        step_results: [
          { kind: "cleanup", status: "ok", run_id: "db-401" },
          { kind: "install", status: "running", run_id: "db-402" },
        ],
        step_run_ids: { "0": "db-401", "1": "db-402" },
        created_at: "2026-12-29T10:00:00Z",
        modified_at: "2026-12-29T10:05:00Z",
      },
    }
    const inProgressItems: ActivityResponse["items"] = [
      runningFlowItem,
      {
        kind: "flow",
        id: "flow-437",
        flow_id: 437,
        status: "paused",
        created_at: "2026-12-29T10:01:00Z",
        updated_at: "2026-12-29T10:04:00Z",
        sort_at: "2026-12-29T10:04:00Z",
        worktree_ref: "github:ynsr/workagent#436",
        repo: "workagent",
        title: "cleanup-paused",
        flow: {
          id: 437,
          template_label: "cleanup-paused",
          worktree_ref: "github:ynsr/workagent#436",
          repo_snapshot: { repo: "workagent" },
          status: "paused",
          current_step: 1,
          effective_steps: [{ kind: "cleanup" }, { kind: "install" }],
          step_results: [
            { kind: "cleanup", status: "ok", run_id: "db-403" },
            { kind: "install", status: "paused", run_id: "db-404" },
          ],
          step_run_ids: { "0": "db-403", "1": "db-404" },
          created_at: "2026-12-29T10:01:00Z",
          modified_at: "2026-12-29T10:04:00Z",
        },
      },
      {
        kind: "run",
        id: "db-405",
        run_id: "db-405",
        status: "running",
        created_at: "2026-12-29T10:02:00Z",
        updated_at: "2026-12-29T10:02:00Z",
        sort_at: "2026-12-29T10:02:00Z",
        worktree_ref: "github:ynsr/workagent#436",
        repo: "workagent",
        title: "install",
        run: {
          id: "db-405",
          command: "install",
          args: ["workagent"],
          state: "running",
          exit_code: null,
          truncated: false,
          created: 1767002520,
          target: "github:ynsr/workagent#436",
          worktree_ref: "github:ynsr/workagent#436",
          session_file: "",
          transcript_ready: false,
          session_type: null,
          worktree: "",
          last_seq: 0,
        },
      },
    ]

    mockActivityData = {
      active_count: 3,
      total: 3,
      items: inProgressItems,
    }

    const { unmount } = wrap(
      <ActivityDrawerProvider>
        <ActivitySidebarTrigger collapsed={false} />
        <ActivityDrawer />
      </ActivityDrawerProvider>,
    )

    // Active badge counts running + paused items even without includeDeleted
    const trigger = screen.getByTestId("activity-sidebar-trigger")
    expect(trigger).toHaveAttribute("aria-label", "Activity (3 active)")

    await user.click(trigger)
    expect(screen.getByTestId("activity-row-flow-436")).toBeInTheDocument()
    expect(screen.getByTestId("activity-row-flow-437")).toBeInTheDocument()
    expect(screen.getByTestId("activity-row-db-405")).toBeInTheDocument()
    expect(mockUseActivity).toHaveBeenCalledWith(
      expect.objectContaining({ scope: "sidebar", includeDeleted: undefined }),
    )
    unmount()

    // Once terminal and filtered out by default (/api/activity returns empty without include_deleted)
    mockUseActivity.mockClear()
    mockActivityData = { active_count: 0, total: 0, items: [] }
    const { unmount: unmountEmpty } = wrap(<ActivityList emptyText="No activity yet." />)
    expect(screen.getByText("No activity yet.")).toBeInTheDocument()
    expect(mockUseActivity).toHaveBeenCalledWith(
      expect.objectContaining({ includeDeleted: undefined }),
    )
    unmountEmpty()

    // With includeDeleted enabled, terminal item on the soft-deleted worktree is requested and rendered
    mockUseActivity.mockClear()
    mockActivityData = {
      active_count: 0,
      total: 1,
      items: [
        {
          ...runningFlowItem,
          status: "done",
          flow: {
            ...runningFlowItem.flow,
            status: "done",
          },
        },
      ],
    }
    wrap(<ActivityList includeDeleted />)
    expect(screen.getByTestId("activity-row-flow-436")).toBeInTheDocument()
    expect(mockUseActivity).toHaveBeenCalledWith(
      expect.objectContaining({ includeDeleted: true }),
    )
  })
})
