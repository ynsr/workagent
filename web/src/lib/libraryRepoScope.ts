import type { ActionRow, FlowTemplateRow, Repo, ScheduleRecord } from "@/lib/api"
import { repoKeyForItem } from "@/lib/useRepoTabs"

function collectRepoField(obj: Record<string, unknown> | undefined, out: string[]): void {
  if (!obj) return
  if (typeof obj.repo === "string" && obj.repo.trim()) {
    out.push(obj.repo.trim())
  }
  if (Array.isArray(obj.repos)) {
    for (const r of obj.repos) {
      if (typeof r === "string" && r.trim()) out.push(r.trim())
    }
  }
}

export function extractTemplateRepos(t: FlowTemplateRow): string[] {
  const out: string[] = []
  for (const step of t.steps ?? []) {
    collectRepoField(step.config, out)
  }
  return [...new Set(out)]
}

export function extractActionRepos(a: ActionRow): string[] {
  const out: string[] = []
  collectRepoField(a.default_options, out)
  return [...new Set(out)]
}

export function extractScheduleRepos(s: ScheduleRecord): string[] {
  const out: string[] = []
  const args = s.args
  if (Array.isArray(args)) {
    for (let i = 0; i < args.length; i++) {
      const token = args[i]
      if (typeof token !== "string") continue
      const next = args[i + 1]
      if (token === "--repo" && typeof next === "string" && next.trim()) {
        out.push(next.trim())
        i += 1
      } else if (token.startsWith("--repo=") && token.slice(7).trim()) {
        out.push(token.slice(7).trim())
      }
    }
  } else if (args && typeof args === "object") {
    collectRepoField(args, out)
  }
  return [...new Set(out)]
}

export interface LibraryRepoScopeResult<T> {
  visible: T[]
  hiddenGlobalCount: number
  hiddenOtherRepoCount: number
}

export function filterByLibraryRepoScope<T>(
  items: T[],
  getRepos: (item: T) => string[],
  activeRepo: string,
  repos: Repo[],
  includeGlobal: boolean,
): LibraryRepoScopeResult<T> {
  if (!activeRepo) {
    return { visible: items, hiddenGlobalCount: 0, hiddenOtherRepoCount: 0 }
  }
  const visible: T[] = []
  let hiddenGlobalCount = 0
  let hiddenOtherRepoCount = 0

  for (const item of items) {
    const pinned = getRepos(item)
    if (pinned.length === 0) {
      if (includeGlobal) visible.push(item)
      else hiddenGlobalCount += 1
      continue
    }
    const matches = pinned.some((raw) => repoKeyForItem({ repo: raw }, repos) === activeRepo)
    if (matches) visible.push(item)
    else hiddenOtherRepoCount += 1
  }

  return { visible, hiddenGlobalCount, hiddenOtherRepoCount }
}
