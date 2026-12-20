import type { FlowRow } from "@/lib/api"

function flowTimestamp(f: FlowRow): string {
  for (const ts of [f.latest_run_at, f.modified_at, f.created_at]) {
    if (ts) return ts
  }
  return ""
}

/** Return the most relevant flow run for a worktree, prioritizing any active (running) flow. */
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
    const fRunning = f.status === "running"
    const bestRunning = best.status === "running"
    if (fRunning !== bestRunning) {
      if (fRunning) best = f
      continue
    }
    const fTs = flowTimestamp(f)
    const bestTs = flowTimestamp(best)
    if (fTs > bestTs || (fTs === bestTs && f.id > best.id)) {
      best = f
    }
  }
  return best
}
