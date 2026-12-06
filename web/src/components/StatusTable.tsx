import type { WorktreeMap } from "@/lib/api"
export interface StatusTableActions {
  /** Navigate to Launch with mode=sync&ref=key (prefill contract). */
  onSync?: (key: string) => void
  /** Navigate to Launch with mode=review&ref=key (prefill contract). */
  onReview?: (key: string) => void
  /** Navigate to Launch with mode=review&fixComments=1&ref=key. */
  onFixComments?: (key: string) => void
  /** Generate a prodtest plan for this worktree (overlay button). */
  onGenerateProdtest?: (key: string) => void
  onCleanup?: (key: string) => void
  /** Navigate to Launch with mode=adhoc&ref=key (prefill contract). */
  onAdhoc?: (key: string) => void
  /** Reactivate a deactivated worktree (`link reactivate` confirmed run). */
  onReactivate?: (key: string) => void
  /** Restore a soft-deleted worktree (`link undelete` confirmed run). */
  onUndelete?: (key: string) => void
  /** Permanently destroy a soft-deleted row: worktree dir + local branch + row. */
  onDestroyDeleted?: (key: string) => void
  onOpenWorktree: (key: string) => void
  onOpenRun: (key: string) => void
  /** Navigate to the Flows page filtered to this worktree. */
  onOpenFlows?: (key: string) => void
  /** Stop the terminal-origin agent running on this worktree (404 when none). */
  onStopTerminal?: (key: string) => void
  /** Manually refresh CI/issue/PR status for a single worktree. */
  onRefresh?: (key: string) => void
  /** Worktree keys currently refreshing. */
  refreshingKeys?: Set<string>
}

export { StatusTable } from "@/components/StatusTableMain"
export type { WorktreeMap }

/** Optional row-selection contract (Dashboard bulk actions). */
export interface StatusTableSelection {
  /** Selected worktree keys (controlled). */
  selected?: Set<string>
  /** Called with the next selection set on toggle/select-all/clear. */
  onSelectionChange?: (next: Set<string>) => void
  /** Called with the filtered visible keys whenever they change. */
  onVisibleKeys?: (keys: string[]) => void
}

/** Embedded-table options: hide the inner filter toolbar and namespace URL params. */
export interface StatusTableEmbed {
  /** Skip the inner filter form (text/PR/issue/author inputs,
   * Clear-filters button). Repo tabs still render: the shared form has no
   * repo control and `?repo=` keeps filtering rows. The selection pill
   * still renders so embedded tables (Deleted, issue #102/105) keep their
   * clear-selection control. Parent owns the single shared filter input
   * (Dashboard). */
  hideFilter?: boolean
  /** URL param carrying the selection (default "sel"); null = internal-only, never touches the URL. */
  selParam?: string | null
  /** URL param carrying the filter text (default "q"); null = ignore the URL filter. */
  filterParam?: string | null
  /** Parent-owned shared filter (issue #102): skips the table's own URL filter.
   * Structural copy of WorktreeFilterState (no import: StatusTable is the
   * type root for StatusTableMain/WorktreeFilterForm). */
  externalFilter?: { q: string; pr: "" | "open" | "merged" | "closed" | "none"; issue: "" | "none" | "not-done" | string; author: string }
  /** Called when the shared filter changes (toolbar edits in shared mode). */
  onExternalFilterChange?: (next: { q: string; pr: "" | "open" | "merged" | "closed" | "none"; issue: "" | "none" | "not-done" | string; author: string }) => void
}
