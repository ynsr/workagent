import { useMemo } from "react"

import type { WorktreeEntry } from "@/lib/api"

const DELETED_SUFFIX = " (deleted)"

export function stripDeletedSuffix(label: string): string {
  return label.endsWith(DELETED_SUFFIX) ? label.slice(0, -DELETED_SUFFIX.length) : label
}

export function useWorktreeFilterOptions<T extends { worktree_ref?: string | null }>(
  allWorktrees: Record<string, WorktreeEntry> | undefined,
  rows: T[] | undefined,
  worktreeFilter: string,
) {
  const deletedWorktreeKeys = useMemo(() => {
    const set = new Set<string>()
    for (const [k, entry] of Object.entries(allWorktrees ?? {})) {
      if (entry?.deleted_at) set.add(k)
    }
    return set
  }, [allWorktrees])

  const worktreeOptions = useMemo(() => {
    const map = new Map<string, string>()
    for (const [k, entry] of Object.entries(allWorktrees ?? {})) {
      map.set(k, entry?.deleted_at ? `${k}${DELETED_SUFFIX}` : k)
    }
    for (const row of rows ?? []) {
      if (row.worktree_ref && !map.has(row.worktree_ref)) {
        map.set(row.worktree_ref, row.worktree_ref)
      }
    }
    if (worktreeFilter && !map.has(worktreeFilter)) {
      map.set(worktreeFilter, worktreeFilter)
    }
    return ["(all worktrees)", ...[...map.values()].sort()]
  }, [allWorktrees, rows, worktreeFilter])

  const selectedWorktreeLabel = !worktreeFilter
    ? "(all worktrees)"
    : deletedWorktreeKeys.has(worktreeFilter)
      ? `${worktreeFilter}${DELETED_SUFFIX}`
      : worktreeFilter

  return { worktreeOptions, selectedWorktreeLabel }
}
