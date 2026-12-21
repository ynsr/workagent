import { describe, expect, it, vi, beforeEach, afterEach } from "vitest"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { CacheStatusDialog, formatRemaining } from "./CacheStatusDialog"
import { api, type CacheEntry } from "@/lib/api"
import { queryKeys } from "@/lib/queries"

function wrap(ui: React.ReactElement, seedCaches?: CacheEntry[]) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  if (seedCaches) {
    qc.setQueryData(queryKeys.caches, { caches: seedCaches })
  }
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const SAMPLE_CACHES: CacheEntry[] = [
  {
    name: "pr_cache",
    label: "PR Status",
    row_count: 12,
    updated_at: "2026-12-21T20:00:00+00:00",
    freshness_threshold_s: 600,
    poll_interval_s: 300,
    remaining_seconds: 125,
    next_refresh_at: "2026-12-21T20:05:00+00:00",
    status: "fresh",
    last_error: null,
  },
  {
    name: "issue_cache",
    label: "Issues",
    row_count: 4,
    updated_at: "2026-12-21T19:00:00+00:00",
    freshness_threshold_s: 3600,
    poll_interval_s: 1800,
    remaining_seconds: 0,
    next_refresh_at: "2026-12-21T20:30:00+00:00",
    status: "error",
    last_error: "jira cli timeout",
  },
]

describe("formatRemaining", () => {
  it("formats seconds, minutes, hours, and days compactly", () => {
    expect(formatRemaining(0)).toBe("0s")
    expect(formatRemaining(-5)).toBe("0s")
    expect(formatRemaining(42)).toBe("42s")
    expect(formatRemaining(522)).toBe("8m 42s")
    expect(formatRemaining(3600)).toBe("1h")
    expect(formatRemaining(7500)).toBe("2h 5m")
    expect(formatRemaining(90000)).toBe("1d 1h")
  })
})

describe("CacheStatusDialog", () => {
  beforeEach(() => {
    vi.spyOn(api, "caches").mockResolvedValue({ caches: SAMPLE_CACHES })
    vi.spyOn(api, "refreshCache").mockResolvedValue({
      name: "pr_cache",
      action: "refresh",
      accepted: true,
    })
    vi.spyOn(api, "clearCache").mockResolvedValue({
      name: "issue_cache",
      action: "clear",
      deleted: 4,
      accepted: true,
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it("renders caches, status badges, error messages, and live ticking countdown", () => {
    vi.useFakeTimers()
    wrap(<CacheStatusDialog open={true} onOpenChange={vi.fn()} />, SAMPLE_CACHES)

    expect(screen.getByText("PR Status")).toBeTruthy()
    expect(screen.getByText("12 rows")).toBeTruthy()
    expect(screen.getByText("Fresh: 2m 5s")).toBeTruthy()
    expect(screen.getByText("Issues")).toBeTruthy()
    expect(screen.getByText("jira cli timeout")).toBeTruthy()
    expect(screen.getByText("Fresh: 0s")).toBeTruthy()

    act(() => {
      vi.advanceTimersByTime(3000)
    })
    expect(screen.getByText("Fresh: 2m 2s")).toBeTruthy()
  })

  it("calls refreshCache and clearCache endpoints from action buttons", async () => {
    wrap(<CacheStatusDialog open={true} onOpenChange={vi.fn()} />)

    const refreshBtn = await screen.findByRole("button", { name: "Refresh PR Status" })
    fireEvent.click(refreshBtn)
    await waitFor(() => expect(api.refreshCache).toHaveBeenCalledWith("pr_cache"))

    const clearBtn = await screen.findByRole("button", { name: "Clear Issues" })
    fireEvent.click(clearBtn)
    await waitFor(() => expect(api.clearCache).toHaveBeenCalledWith("issue_cache"))
  })
})
