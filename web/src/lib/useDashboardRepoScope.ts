import { useMemo } from "react"
import { useSearchParams } from "react-router-dom"
import type { CandidatePr, CandidateWorktree, IssueRow, Repo, WorktreeMap } from "@/lib/api"
import { repoKeyForItem } from "@/lib/useRepoTabs"

export interface RepoSectionBreakdown {
  active: number
  deactivated: number
  deleted: number
  candidatePrs: number
  candidateIssues: number
  candidateWorktrees: number
  hasReleaseBranch: boolean
}

export interface DashboardRepoEntry {
  name: string
  activeCount: number
  breakdown: RepoSectionBreakdown
}

export interface DashboardRepoScope {
  repoFilter: string
  setRepo: (next: string) => void
  entries: DashboardRepoEntry[]
  totalActive: number
  otherCount: number
  isReady: boolean
}

export interface DashboardRepoScopeInput {
  repos: Repo[] | undefined
  active?: WorktreeMap
  deactivated?: WorktreeMap
  deleted?: WorktreeMap
  candidatePrs?: CandidatePr[]
  candidateIssues?: IssueRow[]
  candidateWorktrees?: CandidateWorktree[]
}

export function formatRepoBreakdown(b: RepoSectionBreakdown): string {
  const parts: string[] = []
  if (b.active > 0) parts.push(`${b.active} active`)
  if (b.deactivated > 0) parts.push(`${b.deactivated} deactivated`)
  if (b.deleted > 0) parts.push(`${b.deleted} deleted`)
  if (b.candidatePrs > 0) parts.push(`${b.candidatePrs} ${b.candidatePrs === 1 ? "PR" : "PRs"}`)
  if (b.candidateIssues > 0) parts.push(`${b.candidateIssues} ${b.candidateIssues === 1 ? "issue" : "issues"}`)
  if (b.candidateWorktrees > 0) parts.push(`${b.candidateWorktrees} unregistered`)
  if (b.hasReleaseBranch) parts.push("release branch")
  return parts.join(" · ") || "No items"
}

function emptyBreakdown(hasReleaseBranch: boolean): RepoSectionBreakdown {
  return {
    active: 0,
    deactivated: 0,
    deleted: 0,
    candidatePrs: 0,
    candidateIssues: 0,
    candidateWorktrees: 0,
    hasReleaseBranch,
  }
}

function hasAnyItem(b: RepoSectionBreakdown): boolean {
  return (
    b.active > 0 ||
    b.deactivated > 0 ||
    b.deleted > 0 ||
    b.candidatePrs > 0 ||
    b.candidateIssues > 0 ||
    b.candidateWorktrees > 0 ||
    b.hasReleaseBranch
  )
}

export function useDashboardRepoScope({
  repos,
  active,
  deactivated,
  deleted,
  candidatePrs,
  candidateIssues,
  candidateWorktrees,
}: DashboardRepoScopeInput): DashboardRepoScope {
  const [params, setParams] = useSearchParams()
  const isReady = repos !== undefined

  const { entries, totalActive, otherCount } = useMemo(() => {
    const list = repos ?? []
    const byName = new Map<string, RepoSectionBreakdown>()
    for (const r of list) {
      byName.set(r.name, emptyBreakdown(Boolean(r.release_branch)))
    }
    let other = 0
    let activeTotal = 0

    for (const entry of Object.values(active ?? {})) {
      activeTotal += 1
      const key = repoKeyForItem(entry, list)
      const bucket = byName.get(key)
      if (bucket) bucket.active += 1
      else other += 1
    }
    for (const entry of Object.values(deactivated ?? {})) {
      const key = repoKeyForItem(entry, list)
      const bucket = byName.get(key)
      if (bucket) bucket.deactivated += 1
      else other += 1
    }
    for (const entry of Object.values(deleted ?? {})) {
      const key = repoKeyForItem(entry, list)
      const bucket = byName.get(key)
      if (bucket) bucket.deleted += 1
      else other += 1
    }
    for (const pr of candidatePrs ?? []) {
      const key = repoKeyForItem({ repo: pr.repo_name ?? pr.repo }, list)
      const bucket = byName.get(key)
      if (bucket) bucket.candidatePrs += 1
    }
    for (const issue of candidateIssues ?? []) {
      const hint = (issue.repo_hint ?? "").trim()
      if (!hint) continue
      const bucket = byName.get(hint)
      if (bucket) bucket.candidateIssues += 1
    }
    for (const wt of candidateWorktrees ?? []) {
      const key = repoKeyForItem({ repo: wt.repo, worktree: wt.path }, list)
      const bucket = byName.get(key)
      if (bucket) bucket.candidateWorktrees += 1
    }

    const result: DashboardRepoEntry[] = []
    for (const [name, breakdown] of byName.entries()) {
      if (!hasAnyItem(breakdown)) continue
      result.push({ name, activeCount: breakdown.active, breakdown })
    }
    result.sort((a, b) => {
      if (b.activeCount !== a.activeCount) return b.activeCount - a.activeCount
      return a.name.localeCompare(b.name)
    })
    return { entries: result, totalActive: activeTotal, otherCount: other }
  }, [repos, active, deactivated, deleted, candidatePrs, candidateIssues, candidateWorktrees])

  const raw = (params.get("repo") ?? "").trim()
  const known =
    raw === "" ||
    (raw === "(other)" && otherCount > 0) ||
    (repos ?? []).some((r) => r.name === raw) ||
    entries.some((e) => e.name === raw)
  const repoFilter = !isReady ? raw : known ? raw : ""

  function setRepo(next: string) {
    const p = new URLSearchParams(params)
    if (next) p.set("repo", next)
    else p.delete("repo")
    setParams(p, { replace: true })
  }

  return { repoFilter, setRepo, entries, totalActive, otherCount, isReady }
}
