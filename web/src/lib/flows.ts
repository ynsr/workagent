import type { FlowRow } from "@/lib/api"

/** Return the most recently updated/created flow run for a worktree, regardless of status. */
export function latestFlowForWorktree(
  flows: FlowRow[] | undefined,
  key: string,
): FlowRow | undefined {
  if (!flows?.length) return undefined
  let best: FlowRow | undefined
  for (const f of flows) {
    if (f.worktree_ref !== key) continue
    if (!best) {
      best = f
      continue
    }
    const fTs = f.modified_at || f.created_at || ""
    const bestTs = best.modified_at || best.created_at || ""
    if (fTs > bestTs || (fTs === bestTs && f.id > best.id)) {
      best = f
    }
  }
  return best
}
