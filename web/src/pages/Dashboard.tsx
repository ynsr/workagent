import { useEffect, useMemo, useState } from "react"
import { Link, useNavigate, useSearchParams } from "react-router-dom"
import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import {
  FolderGit2,
  Kanban,
  Plus,
  RefreshCw,
  Rocket,
  SearchX,
  Table2,
} from "@/components/ui/icon"
import { CandidatesCard } from "@/components/CandidatesCard"
import { LaunchDrawer } from "@/components/LaunchDrawer"
import { Launch } from "@/pages/Launch"
import { ReleaseCard } from "@/components/ReleaseCard"
import { ActionsMenu } from "@/components/ActionsMenu"
import { DashboardBulkMenu } from "@/components/DashboardBulkMenu"
import { FlowsMenu } from "@/components/FlowsMenu"
import { HarnessPicker } from "@/components/HarnessPicker"
import { CleanupDialog, type CleanupDialogResult, type CleanupRecoveryOptions } from "@/components/CleanupDialog"
import { DeactivatedTable } from "@/components/DeactivatedTable"
import { DeletedTable } from "@/components/DeletedTable"
import { PageHeader } from "@/components/PageHeader"
import { RepoScopeBar } from "@/components/RepoScopeBar"
import { StatusTable } from "@/components/StatusTable"
import { WorktreeBoard } from "@/components/WorktreeBoard"
import { WorktreeFilterForm } from "@/components/WorktreeFilterForm"
import { useListHotkeys } from "@/hooks/useHotkeys"
import { prStatusOf, type IssueFilter, type PrStatusFilter, type WorktreeFilterState } from "@/lib/worktreeFilter"
import {
  EmptyState,
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
  errorText,
} from "@/components/StatusFeedback"
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion"
import { Button } from "@/components/ui/button"
import { CheckRow } from "@/components/FieldHelp"
import { Switch } from "@/components/ui/switch"
import { ApiError, api, type Repo, type WorktreeMap } from "@/lib/api"
import { useConfirm } from "@/lib/confirm"
import { copyToClipboard, downloadText, toCsv } from "@/lib/format"
import { queryKeys, useCandidatesIssues, useCandidatesPrs, useCandidatesWorktrees, useCreateRun, useFlows, useInfo, useRepos, useStatusAll, useStatusDeleted, useStatusInactive, useStopTerminal } from "@/lib/queries"
import { useDashboardRepoScope } from "@/lib/useDashboardRepoScope"
import { repoKeyForItem } from "@/lib/useRepoTabs"
import {
  type DashboardView,
  getDashboardView,
  getShowWorktree,
  setDashboardView as persistDashboardView,
  setShowWorktree as persistShowWorktree,
} from "@/lib/settings"

const CSV_HEADERS = [
  "key",
  "issue",
  "repo",
  "branch",
  "worktree",
  "commits",
  "pr",
  "pr_url",
  "pr_state",
  "reviews",
  "reviews_unresolved",
  "reviews_resolved",
]

function worktreeRows(worktrees: WorktreeMap): string[][] {
  return Object.entries(worktrees).map(([key, e]) => [
    key,
    e.issue ?? "",
    e.repo ?? "",
    e.branch ?? "",
    e.worktree ?? "",
    e.commits_detail
      ? `${e.commits_detail.behind}|${e.commits_detail.ahead}`
      : e.commits ?? "",
    e.pr ?? "",
    e.pr_detail?.url ?? "",
    e.pr_detail?.state ?? "",
    e.reviews ?? "",
    String(e.reviews_detail?.unresolved ?? ""),
    String(e.reviews_detail?.resolved ?? ""),
  ])
}

function filterWorktreesByRepo(
  map: WorktreeMap | undefined,
  repoFilter: string,
  repos: Repo[],
): WorktreeMap {
  if (!map) return {}
  if (!repoFilter) return map
  return Object.fromEntries(
    Object.entries(map).filter(([, entry]) => repoKeyForItem(entry, repos) === repoFilter),
  )
}

/** Drop keys that no longer exist; returns the same Set when nothing changed
 * (stable reference → no extra renders from the prune effects). */
function pruneSet(keys: Set<string>, keep: Set<string>): Set<string> {
  if (keys.size === 0) return keys
  const next = new Set([...keys].filter((k) => keep.has(k)))
  return next.size === keys.size ? keys : next
}

const DESTROY_POLL_MS = 750
/** Generous bound for one `link destroy-deleted` run (a large
 * `git worktree remove` can take minutes). */
const DESTROY_RUN_TIMEOUT_MS = 10 * 60_000

/** Stateful extras rendered inside ConfirmDialog so checkbox/harness toggles
 * update visually and populate caller refs without re-opening the dialog. */
/** Caller-supplied refs populated from the dialog extras (harness + model + effort). */
export interface BulkLaunchRefs {
  harnessRef: { current: string }
  modelRef: { current: string }
  effortRef: { current: string }
}

function BulkConfirmExtras({
  idPrefix,
  harnessRef,
  modelRef,
  effortRef,
  checkbox,
}: BulkLaunchRefs & {
  idPrefix: string
  checkbox?: {
    id: string
    label: string
    flag: string
    description: string
    checkedRef: { current: boolean }
  }
}) {
  const [harness, setHarness] = useState("")
  const [model, setModel] = useState("")
  const [effort, setEffort] = useState("")
  const [checked, setChecked] = useState(false)
  return (
    <div className="grid gap-2.5">
      {checkbox ? (
        <CheckRow
          id={checkbox.id}
          checked={checked}
          onChange={(v) => {
            setChecked(v)
            checkbox.checkedRef.current = v
          }}
          label={checkbox.label}
          flag={checkbox.flag}
          description={checkbox.description}
        />
      ) : null}
      <HarnessPicker
        idPrefix={idPrefix}
        harness={harness}
        model={model}
        effort={effort}
        onHarnessChange={(v) => {
          setHarness(v)
          harnessRef.current = v
          setModel("")
          setEffort("")
          modelRef.current = ""
          effortRef.current = ""
        }}
        onModelChange={(v) => {
          setModel(v)
          modelRef.current = v
        }}
        onEffortChange={(v) => {
          setEffort(v)
          effortRef.current = v
        }}
        allowDefault
      />
    </div>
  )
}

export function Dashboard({ initialLaunchOpen = false }: { initialLaunchOpen?: boolean } = {}) {
  const navigate = useNavigate()
  const [launchOpen, setLaunchOpen] = useState(initialLaunchOpen)
  useEffect(() => {
    setLaunchOpen(initialLaunchOpen)
  }, [initialLaunchOpen])
  const qc = useQueryClient()
  const confirm = useConfirm()
  const createRun = useCreateRun()
  const { data: worktrees, isPending, isFetching, isError, error, refetch } = useStatusAll()
  const { data: inactiveAll } = useStatusInactive()
  const { data: deletedAll } = useStatusDeleted()
  const { data: info } = useInfo()
  const { data: repos } = useRepos()
  const { data: flowsData } = useFlows()
  const prsQuery = useCandidatesPrs()
  const issuesQuery = useCandidatesIssues(false, 90, true)
  const candidateWtsQuery = useCandidatesWorktrees()

  const inactiveMap = useMemo<WorktreeMap>(
    () =>
      Object.fromEntries(
        Object.entries(inactiveAll ?? {}).filter(
          ([k, e]) => !(k in (worktrees ?? {})) && !e.deleted_at,
        ),
      ),
    [inactiveAll, worktrees],
  )
  const deletedMap = useMemo<WorktreeMap>(
    () =>
      Object.fromEntries(
        Object.entries(deletedAll ?? {}).filter(([, e]) => !!e.deleted_at),
      ),
    [deletedAll],
  )

  const repoScope = useDashboardRepoScope({
    repos,
    active: worktrees,
    deactivated: inactiveMap,
    deleted: deletedMap,
    candidatePrs: prsQuery.data?.prs,
    candidateIssues: issuesQuery.data?.issues,
    candidateWorktrees: candidateWtsQuery.data?.worktrees,
  })
  const repoFilter = repoScope.repoFilter

  const scopedWorktrees = useMemo(
    () => filterWorktreesByRepo(worktrees, repoFilter, repos ?? []),
    [worktrees, repoFilter, repos],
  )
  const scopedInactive = useMemo(
    () => filterWorktreesByRepo(inactiveMap, repoFilter, repos ?? []),
    [inactiveMap, repoFilter, repos],
  )
  const scopedDeleted = useMemo(
    () => filterWorktreesByRepo(deletedMap, repoFilter, repos ?? []),
    [deletedMap, repoFilter, repos],
  )
  const scopedActiveKeys = useMemo(() => Object.keys(scopedWorktrees).sort(), [scopedWorktrees])
  const eligibleMergedKeys = useMemo(
    () =>
      Object.entries(scopedWorktrees)
        .filter(
          ([, e]) =>
            (prStatusOf(e) === "merged" || prStatusOf(e) === "closed") &&
            !e.harness &&
            e.wt_valid !== false,
        )
        .map(([k]) => k)
        .sort(),
    [scopedWorktrees],
  )

  const pausedCount = useMemo(() => {
    const paused = (flowsData?.flows ?? []).filter((f) => f.status === "paused")
    if (!repoFilter) return paused.length
    const repoList = repos ?? []
    return paused.filter(
      (f) =>
        repoKeyForItem(
          { repo: f.repo_snapshot?.repo, worktree: worktrees?.[f.worktree_ref]?.worktree },
          repoList,
        ) === repoFilter,
    ).length
  }, [flowsData?.flows, repoFilter, repos, worktrees])

  const [showWorktree, setShowWorktreeState] = useState<boolean>(getShowWorktree)
  function setShowWorktree(value: boolean): void {
    setShowWorktreeState(value)
    persistShowWorktree(value)
  }
  const [viewMode, setViewModeState] = useState<DashboardView>(getDashboardView)
  function setViewMode(next: DashboardView): void {
    setViewModeState(next)
    persistDashboardView(next)
  }
  const [refreshingPr, setRefreshingPr] = useState(false)
  const [refreshingKeys, setRefreshingKeys] = useState<Set<string>>(new Set())
  const [cleanupTarget, setCleanupTarget] = useState<string | null>(null)
  // Bulk-action selection (StatusTable `?sel=` column). Empty = all linked.
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [deletedSel, setDeletedSel] = useState<Set<string>>(new Set())
  // Selections must not outlive their rows: destroy/undelete (here or in a
  // second tab) and every 15 s refetch drop keys. A ghost key would inflate
  // the selection counts and send `cleanup <ghost> --released` for a link
  // that no longer exists, so prune both sets against the live maps. `null`
  // = data not loaded yet: never prune on a missing map.
  const activeKeys = useMemo(
    () => (worktrees && (!repoFilter || repoScope.isReady) ? new Set(Object.keys(scopedWorktrees)) : null),
    [worktrees, repoFilter, repoScope.isReady, scopedWorktrees],
  )
  const deletedKeys = useMemo(
    () => (deletedAll && (!repoFilter || repoScope.isReady) ? new Set(Object.keys(scopedDeleted)) : null),
    [deletedAll, repoFilter, repoScope.isReady, scopedDeleted],
  )
  useEffect(() => {
    if (activeKeys) setSelected((prev) => pruneSet(prev, activeKeys))
  }, [activeKeys])
  useEffect(() => {
    if (deletedKeys) setDeletedSel((prev) => pruneSet(prev, deletedKeys))
  }, [deletedKeys])
  const selCount = selected.size
  // Shared worktree filter (issue #102): one form above the tables drives
  // StatusTable + DeletedTable + DeactivatedTable. URL-backed (?q, ?q_pr,
  // ?q_issue, ?q_author) so refresh/share preserves the operator's filter.
  const [searchParams, setSearchParams] = useSearchParams()
  const sharedFilter: WorktreeFilterState = {
    q: searchParams.get("q") ?? "",
    pr: (searchParams.get("q_pr") ?? "") as PrStatusFilter,
    issue: (searchParams.get("q_issue") ?? "") as IssueFilter,
    author: searchParams.get("q_author") ?? "",
  }
  function setSharedFilter(next: WorktreeFilterState) {
    const p = new URLSearchParams(searchParams)
    if (next.q.trim()) p.set("q", next.q.trim())
    else p.delete("q")
    if (next.pr) p.set("q_pr", next.pr)
    else p.delete("q_pr")
    if (next.issue) p.set("q_issue", next.issue)
    else p.delete("q_issue")
    if (next.author.trim()) p.set("q_author", next.author.trim())
    else p.delete("q_author")
    setSearchParams(p, { replace: true })
  }
  function scopeLabel(verb: string): string {
    if (selCount > 0) return `${verb} (${selCount})`
    if (repoFilter) return `${verb} ${repoFilter} (${scopedActiveKeys.length})`
    return `${verb} all`
  }
  function scopeDetail(allText: string): { label: string; value: string } {
    if (selCount > 0) {
      const keys = [...selected].sort()
      const shown = keys.slice(0, 5).join(", ") + (keys.length > 5 ? ` +${keys.length - 5} more` : "")
      return { label: "Scope", value: `${keys.length} selected: ${shown}` }
    }
    if (repoFilter) {
      return { label: "Scope", value: `${repoFilter} (${scopedActiveKeys.length} active)` }
    }
    return { label: "Scope", value: allText }
  }
  async function handleRefreshPr() {
    setRefreshingPr(true)
    try {
      const fresh = await qc.fetchQuery({
        queryKey: [...queryKeys.statusAll, true],
        queryFn: () => api.statusAll({ includeInactive: true, includeDeleted: true, refresh: true }),
        staleTime: 0,
      })
      qc.setQueryData([...queryKeys.statusAll, false], fresh)
      toast.success("PR status re-queried")
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setRefreshingPr(false)
    }
  }

  async function handleRefreshWorktree(key: string) {
    setRefreshingKeys((prev) => {
      const next = new Set(prev)
      next.add(key)
      return next
    })
    try {
      await api.statusDetail(key, { refresh: true, includeInactive: true, includeDeleted: true })
      await qc.invalidateQueries({ queryKey: queryKeys.statusAll })
      toast.success(`Refreshed ${key}`)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setRefreshingKeys((prev) => {
        const next = new Set(prev)
        next.delete(key)
        return next
      })
    }
  }

  function runCreated(runId: string, label: string) {
    toast.success(`${label} started`, {
      action: { label: "View", onClick: () => navigate(`/runs/${runId}`) },
    })
    navigate(`/runs/${runId}`)
  }

  async function handleSyncAll() {
    const mergeRef = { current: false }
    const harnessRef = { current: "" }
    const modelRef = { current: "" }
    const effortRef = { current: "" }
    const targetKeys = selCount > 0 ? [...selected].sort() : repoFilter ? scopedActiveKeys : null
    if (targetKeys !== null && targetKeys.length === 0) {
      toast.info(`No active worktrees in ${repoFilter}`)
      return
    }
    const targeting = targetKeys !== null
    const ok = await confirm({
      action: "sync",
      title: selCount > 0
        ? `Sync ${selCount} selected worktrees`
        : repoFilter
          ? `Sync ${repoFilter} (${targetKeys!.length} worktrees)`
          : "Sync all worktrees",
      description: targeting
        ? "Runs sync for each targeted worktree (implies --yes). Same strategy as a single sync: remote rebase by default, local merge with -m."
        : "Runs sync for every active linked worktree (implies --yes). Same strategy as a single sync: remote rebase by default, local merge with -m.",
      destructive: true,
      confirmLabel: targetKeys ? `Sync ${targetKeys.length}` : "Sync all",
      details: [scopeDetail("Every active linked worktree")],
      extras: (
        <BulkConfirmExtras
          idPrefix="syncall"
          harnessRef={harnessRef}
          modelRef={modelRef}
          effortRef={effortRef}
          checkbox={{
            id: "syncall-merge",
            label: "Merge locally",
            flag: "--merge (-m)",
            description: "Merge locally instead of the remote rebase",
            checkedRef: mergeRef,
          }}
        />
      ),
    })
    if (!ok) return
    const extraArgs = [
      ...(mergeRef.current ? ["--merge"] : []),
      ...(harnessRef.current ? ["--harness", harnessRef.current] : []),
      ...(modelRef.current ? ["--model", modelRef.current] : []),
      ...(effortRef.current ? ["--effort", effortRef.current] : []),
    ]
    if (!targeting) {
      try {
        const { run_id } = await createRun.mutateAsync({
          command: "sync",
          args: ["--all", ...extraArgs],
          confirm: true,
        })
        runCreated(run_id, "Sync all")
      } catch (err) {
        toast.error(errorText(err))
      }
      return
    }
    for (const key of targetKeys) {
      try {
        const { run_id } = await createRun.mutateAsync({
          command: "sync",
          args: [key, ...extraArgs],
          confirm: true,
        })
        toast.success(`Sync ${key} started`, {
          action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) },
        })
      } catch (err) {
        toast.error(`${key}: ${errorText(err)}`)
      }
    }
  }

  async function handleReviewAll() {
    const forceAllRef = { current: false }
    const harnessRef = { current: "" }
    const modelRef = { current: "" }
    const effortRef = { current: "" }
    const targetKeys = selCount > 0 ? [...selected].sort() : repoFilter ? scopedActiveKeys : null
    if (targetKeys !== null && targetKeys.length === 0) {
      toast.info(`No active worktrees in ${repoFilter}`)
      return
    }
    const targeting = targetKeys !== null
    const ok = await confirm({
      action: "review",
      title: selCount > 0
        ? `Review ${selCount} selected worktrees`
        : repoFilter
          ? `Review ${repoFilter} (${targetKeys!.length} worktrees)`
          : "Review all worktrees",
      description: targeting
        ? "Reviews each targeted worktree (non-TTY). Skips worktrees without a PR/MR, with a live harness, or with unresolved PR comments."
        : "Reviews every not-reviewed active linked worktree in parallel (non-TTY). Skips worktrees without a PR/MR, with a live harness, or with unresolved PR comments. Reviewed worktrees whose tip moved are reviewed again.",
      destructive: true,
      confirmLabel: targetKeys ? `Review ${targetKeys.length}` : "Review all",
      details: [scopeDetail("Every active linked worktree")],
      extras: (
        <BulkConfirmExtras
          idPrefix="reviewall"
          harnessRef={harnessRef}
          modelRef={modelRef}
          effortRef={effortRef}
          checkbox={{
            id: "reviewall-force",
            label: "Include already-reviewed worktrees",
            flag: "--force-all",
            description: "Include already-reviewed and unresolved-comment worktrees too",
            checkedRef: forceAllRef,
          }}
        />
      ),
    })
    if (!ok) return
    const extraArgs = [
      ...(forceAllRef.current ? ["--force-all"] : []),
      ...(harnessRef.current ? ["--harness", harnessRef.current] : []),
      ...(modelRef.current ? ["--model", modelRef.current] : []),
      ...(effortRef.current ? ["--effort", effortRef.current] : []),
    ]
    if (!targeting) {
      try {
        const { run_id } = await createRun.mutateAsync({
          command: "review",
          args: ["--all", ...extraArgs],
          confirm: true,
        })
        runCreated(run_id, "Review all")
      } catch (err) {
        toast.error(errorText(err))
      }
      return
    }
    for (const key of targetKeys) {
      try {
        const { run_id } = await createRun.mutateAsync({
          command: "review",
          args: [key, ...extraArgs],
          confirm: true,
        })
        toast.success(`Review ${key} started`, {
          action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) },
        })
      } catch (err) {
        toast.error(`${key}: ${errorText(err)}`)
      }
    }
  }

  async function handleFixAll() {
    const harnessRef = { current: "" }
    const modelRef = { current: "" }
    const effortRef = { current: "" }
    const targetKeys = selCount > 0 ? [...selected].sort() : repoFilter ? scopedActiveKeys : null
    if (targetKeys !== null && targetKeys.length === 0) {
      toast.info(`No active worktrees in ${repoFilter}`)
      return
    }
    const targeting = targetKeys !== null
    const ok = await confirm({
      action: "review",
      title: selCount > 0
        ? `Fix PR comments on ${selCount} selected worktrees`
        : repoFilter
          ? `Fix PR comments in ${repoFilter} (${targetKeys!.length} worktrees)`
          : "Fix PR comments on all worktrees",
      description: targeting
        ? "Fixes open (not-resolved) PR/MR review comments on each targeted worktree (non-TTY). Validates each finding against the code and PR/MR description, resolves/closes fixed comments, then commits and pushes."
        : "Fixes open (not-resolved) PR/MR review comments on every active linked worktree with a PR/MR (non-TTY). Validates each finding against the code and PR/MR description, resolves/closes fixed comments (bot comments get a `Status: RESOLVED` second line), then commits and pushes.",
      destructive: true,
      confirmLabel: targetKeys ? `Fix ${targetKeys.length}` : "Fix all",
      details: [scopeDetail("Every active linked worktree with a PR/MR")],
      extras: <BulkConfirmExtras idPrefix="fixall" harnessRef={harnessRef} modelRef={modelRef} effortRef={effortRef} />,
    })
    if (!ok) return
    const harnessArgs = [...(harnessRef.current ? ["--harness", harnessRef.current] : []), ...(modelRef.current ? ["--model", modelRef.current] : []), ...(effortRef.current ? ["--effort", effortRef.current] : [])]
    if (!targeting) {
      try {
        const { run_id } = await createRun.mutateAsync({
          command: "review",
          args: ["--all", "--fix-comments", ...harnessArgs],
          confirm: true,
        })
        runCreated(run_id, "Fix all PR comments")
      } catch (err) {
        toast.error(errorText(err))
      }
      return
    }
    for (const key of targetKeys) {
      try {
        const { run_id } = await createRun.mutateAsync({
          command: "review",
          args: [key, "--fix-comments", ...harnessArgs],
          confirm: true,
        })
        toast.success(`Fix ${key} started`, {
          action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) },
        })
      } catch (err) {
        toast.error(`${key}: ${errorText(err)}`)
      }
    }
  }

  // Active + deleted selections: per-ref `cleanup <ref> --released` falls
  // back to the deleted-row path on NoLinkedState, so deleted-table picks
  // close here; empty both = all-mode sweep (active + inactive + deleted).
  // Intersect with the live maps: the prune effects run after paint, and a
  // ghost key must never widen the scope (it fails as `no linked state`).
  const scopeKeys = [...selected, ...deletedSel]
    .filter((k) => !!activeKeys?.has(k) || !!deletedKeys?.has(k))
    .sort()
  async function handleCloseReleased() {
    const repoAllKeys = repoFilter
      ? [...new Set([...Object.keys(scopedWorktrees), ...Object.keys(scopedInactive), ...Object.keys(scopedDeleted)])].sort()
      : null
    const targetKeys = scopeKeys.length > 0 ? scopeKeys : repoAllKeys
    if (targetKeys !== null && targetKeys.length === 0) {
      toast.info(`No linked worktrees in ${repoFilter}`)
      return
    }
    const targeting = targetKeys !== null
    const ok = await confirm({
      action: "cleanup",
      title: scopeKeys.length > 0
        ? `Close released issues (${scopeKeys.length} selected)`
        : repoFilter
          ? `Close released issues in ${repoFilter} (${targetKeys!.length})`
          : "Close released issues",
      description: targeting
        ? "Closes the tracker issue for each targeted worktree whose branch is contained in its repo release branch (merge-base --is-ancestor). Deactivated, deleted, or release-branch-less rows still close when their Jira issue is already in Product Test. Worktrees, branches, and PRs are left untouched — issue state only."
        : "Closes the tracker issue for every linked worktree (active, deactivated, and soft-deleted) whose branch is contained in its repo release branch (merge-base --is-ancestor). Deactivated, deleted, or release-branch-less rows still close when their Jira issue is already in Product Test. Worktrees, branches, and PRs are left untouched — issue state only.",
      destructive: true,
      confirmLabel: targetKeys ? `Close ${targetKeys.length}` : "Close released",
      details: [{ label: "Scope", value: repoFilter && scopeKeys.length === 0 ? `${repoFilter} (release-branch-contained links only)` : "Release-branch-contained links only" }],
    })
    if (!ok) return
    if (!targeting) {
      try {
        const { run_id } = await createRun.mutateAsync({
          command: "cleanup",
          args: ["--released", "--yes"],
          confirm: true,
        })
        runCreated(run_id, "Close released")
      } catch (err) {
        toast.error(errorText(err))
      }
      return
    }
    for (const key of targetKeys) {
      try {
        const { run_id } = await createRun.mutateAsync({
          command: "cleanup",
          args: [key, "--released", "--yes"],
          confirm: true,
        })
        toast.success(`Close ${key} started`, {
          action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) },
        })
      } catch (err) {
        toast.error(`${key}: ${errorText(err)}`)
      }
    }
  }

  async function handleCleanupMerged() {
    if (repoFilter) {
      if (eligibleMergedKeys.length === 0) {
        toast.info(`No merged or closed worktrees in ${repoFilter}`)
        return
      }
      const ok = await confirm({
        action: "cleanup",
        title: `Cleanup merged worktrees in ${repoFilter} (${eligibleMergedKeys.length})`,
        description:
          "Removes every active linked worktree in this repo whose PR/MR is merged or closed. Live harnesses and invalid worktrees are skipped, never torn down.",
        destructive: true,
        confirmLabel: `Cleanup ${eligibleMergedKeys.length}`,
        details: [{ label: "Scope", value: `${repoFilter} (${eligibleMergedKeys.length} merged/closed)` }],
      })
      if (!ok) return
      for (const key of eligibleMergedKeys) {
        try {
          const { run_id } = await createRun.mutateAsync({
            command: "cleanup",
            args: [key],
            confirm: true,
          })
          toast.success(`Cleanup ${key} started`, {
            action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) },
          })
        } catch (err) {
          toast.error(`${key}: ${errorText(err)}`)
        }
      }
      return
    }
    const ok = await confirm({
      action: "cleanup",
      title: "Cleanup merged worktrees",
      description:
        "Removes every active linked worktree whose PR/MR is merged or closed. Cleanup closes the tracker issue, removes the worktree, deletes the branch and closes the PR. Live harnesses and invalid worktrees are skipped, never torn down.",
      destructive: true,
      confirmLabel: "Cleanup merged",
      details: [{ label: "Scope", value: "Merged/closed PRs only" }],
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "cleanup",
        args: ["--merged"],
        confirm: true,
      })
      runCreated(run_id, "Cleanup merged")
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleCleanup(key: string) {
    // Local dialog owns force state (CleanupDialog);
    // the shared confirm() extras snapshot would go stale on toggle.
    setCleanupTarget(key)
  }

  function recoveryArgs(opts: CleanupRecoveryOptions): string[] {
    const out: string[] = []
    if (opts.runTests) out.push("--run-tests")
    if (opts.autoFixTests) out.push("--auto-fix-tests")
    if (opts.autoSync) out.push("--auto-sync")
    if (opts.testTimeout) out.push("--test-timeout", opts.testTimeout)
    if (opts.autoSync || opts.autoFixTests) {
      if (opts.maxSyncRetries) out.push("--max-sync-retries", String(opts.maxSyncRetries))
      if (opts.maxFixRetries) out.push("--max-fix-retries", String(opts.maxFixRetries))
      if (opts.ciTimeout) out.push("--ci-timeout", opts.ciTimeout)
      if (opts.harness) out.push("--harness", opts.harness)
      if (opts.model) out.push("--model", opts.model)
      if (opts.effort) out.push("--effort", opts.effort)
      if (opts.runMode) out.push("--run-mode", opts.runMode)
    }
    return out
  }

  async function submitCleanup(key: string, opts: Exclude<CleanupDialogResult, false>) {
    setCleanupTarget(null)
    if ("action" in opts) {
      if (opts.action === "mergeOnly") {
        try {
          const { run_id } = await createRun.mutateAsync({ command: "cleanup", args: [key, "--merge-only", ...recoveryArgs(opts)], confirm: true })
          runCreated(run_id, `Merge PR ${key}`)
        } catch (err) {
          toast.error(errorText(err))
        }
        return
      }
      try {
        const cmd = opts.action === "deactivate" ? ["deactivate", key] : ["remove", key, ...(opts.hardDelete ? ["--hard-delete"] : [])]
        const { run_id } = await createRun.mutateAsync({ command: "link", args: cmd, confirm: true })
        runCreated(run_id, opts.action === "deactivate" ? `Deactivated ${key}` : `Deleted ${key} from DB`)
      } catch (err) {
        toast.error(errorText(err))
      }
      return
    }
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "cleanup",
        args: [key, ...(opts.force ? ["--force"] : []), ...(opts.hardDelete ? ["--hard-delete"] : []), ...(opts.createProdtest ? ["--create-prodtest"] : []), ...recoveryArgs(opts)],
        confirm: true,
        force: opts.force || undefined,
      })
      runCreated(run_id, `Cleanup ${key}`)
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleOpenWorktree(key: string) {
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "open",
        args: [key],
        confirm: false,
      })
      toast.success(`Opening ${key}`)
      navigate(`/runs/${run_id}`)
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  function handleOpenRun(key: string) {
    navigate(`/runs?tab=runs&target=${encodeURIComponent(key)}`)
  }

  async function handleReactivate(key: string) {
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "link",
        args: ["reactivate", key],
        confirm: true,
      })
      runCreated(run_id, `Reactivated ${key}`)
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleUndelete(key: string) {
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "link",
        args: ["undelete", key],
        confirm: true,
      })
      runCreated(run_id, `Undeleted ${key}`)
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleDestroyDeleted(key: string) {
    const ok = await confirm({
      action: "link destroy",
      title: `Destroy ${key} permanently?`,
      description:
        "Removes the worktree directory, deletes the local branch, prunes associated stale git worktrees, and drops the database row plus its runs. Remote branches are NOT touched. This cannot be undone.",
      destructive: true,
      confirmLabel: `Destroy ${key}`,
      details: [{ label: "Scope", value: key }],
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "link",
        args: ["destroy-deleted", key],
        confirm: true,
      })
      runCreated(run_id, `Destroyed ${key}`)
      void qc.invalidateQueries({ queryKey: queryKeys.statusAll })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleDestroyDeletedMany(keys: string[]) {
    const ok = await confirm({
      action: "link destroy",
      title: `Destroy ${keys.length} deleted row(s) permanently?`,
      description:
        "Removes each worktree directory, deletes local branches, and drops the database rows plus their runs. Remote branches are NOT touched. This cannot be undone.",
      destructive: true,
      confirmLabel: `Destroy ${keys.length}`,
      details: [{ label: "Scope", value: keys.slice(0, 5).join(", ") + (keys.length > 5 ? ` +${keys.length - 5} more` : "") }],
    })
    if (!ok) return
    // Destroy runs share the constant `link:destroy-deleted` target key
    // (web_args SPECS), so only one create can hold it: run them strictly
    // one at a time, wait for each to become terminal (the backend marks
    // the run finished just before it releases the target, so "terminal"
    // and "target free" differ by microseconds), and treat a 409 on the
    // create as "wait and retry" instead of a per-key failure.
    async function createDestroyRun(key: string): Promise<{ run_id: string }> {
      const deadline = Date.now() + DESTROY_RUN_TIMEOUT_MS
      for (;;) {
        try {
          return await createRun.mutateAsync({ command: "link", args: ["destroy-deleted", key], confirm: true })
        } catch (err) {
          if (!(err instanceof ApiError && err.status === 409) || Date.now() >= deadline) throw err
          await new Promise<void>((resolve) => setTimeout(resolve, DESTROY_POLL_MS))
        }
      }
    }
    let destroyedCount = 0
    let failedCount = 0
    for (const key of [...keys].sort()) {
      try {
        const { run_id } = await createDestroyRun(key)
        toast.success(`Destroy ${key} started`, {
          action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) },
        })
        await waitForRunTerminal(run_id)
        destroyedCount += 1
      } catch (err) {
        failedCount += 1
        toast.error(`${key}: ${errorText(err)}`)
      } finally {
        // Refresh per row: a destroyed row must leave the table (and the
        // selection) before the next create — a stale list keeps the row
        // selectable and a second Destroy click queues an overlapping loop.
        await qc.invalidateQueries({ queryKey: queryKeys.statusAll })
      }
    }
    if (destroyedCount > 0 || failedCount > 0) {
      const summary = failedCount > 0
        ? `Destroyed ${destroyedCount} worktree(s), ${failedCount} failed`
        : `Destroyed ${destroyedCount} worktree(s)`
      if (failedCount > 0) toast.error(summary)
      else toast.success(summary)
    }
  }

  async function waitForRunTerminal(runId: string) {
    const deadline = Date.now() + DESTROY_RUN_TIMEOUT_MS
    for (;;) {
      try {
        const run = await api.run(runId)
        if (run.state !== "running") return run
      } catch {
        // transient poll failure: keep waiting until the bound
      }
      if (Date.now() >= deadline) return null
      await new Promise<void>((resolve) => setTimeout(resolve, DESTROY_POLL_MS))
    }
  }

  async function handlePruneStaleWorktrees() {
    const ok = await confirm({
      action: "link destroy",
      title: "Prune stale git worktrees?",
      description:
        "Prunes missing git worktree metadata and removes ALL clean untracked git worktrees across registered repos regardless of age. Tracked, dirty, and locked worktrees are left untouched.",
      destructive: true,
      confirmLabel: "Prune stale worktrees",
    })
    if (!ok) return
    let runId: string | null = null
    try {
      const created = await createRun.mutateAsync({
        command: "link",
        args: ["prune-worktrees", "--json"],
        confirm: true,
      })
      runId = created.run_id
      runCreated(runId, "Stale git worktree cleanup started")
      const terminal = await waitForRunTerminal(runId)
      if (!terminal) {
        toast.info("Stale git worktree cleanup still running", {
          action: { label: "View", onClick: () => navigate(`/runs/${runId}`) },
        })
        return
      }
      if (terminal.state !== "succeeded") {
        toast.error(`Stale git worktree cleanup ${terminal.state}`, {
          action: { label: "View", onClick: () => navigate(`/runs/${runId}`) },
        })
        return
      }
      const stdout = terminal.lines
        .filter((l) => !l.stream || l.stream === "stdout")
        .map((l) => l.text)
        .join("\n")
      try {
        const parsed = JSON.parse(stdout) as { results?: { status?: string }[] }
        const results = Array.isArray(parsed.results) ? parsed.results : []
        const cleaned = results.filter((r) => r.status === "pruned" || r.status === "removed").length
        const skipped = results.length - cleaned
        if (results.length === 0) {
          toast.success("No stale git worktrees found")
        } else {
          toast.success(`Stale worktrees: ${cleaned} cleaned, ${skipped} skipped`)
        }
      } catch {
        toast.success("Stale git worktree cleanup completed")
      }
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      if (runId) {
        await qc.invalidateQueries({ queryKey: queryKeys.statusAll })
      }
    }
  }

  async function handleCopyJson() {
    if (!worktrees) return
    try {
      await copyToClipboard(JSON.stringify(scopedWorktrees, null, 2))
      toast.success("Status JSON copied")
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  function handleDownloadCsv() {
    if (!worktrees) return
    downloadText(
      "workagent-status.csv",
      toCsv(CSV_HEADERS, worktreeRows(scopedWorktrees)),
      "text/csv",
    )
  }
  const stopTerminal = useStopTerminal()
  // Row Sync/Review go to Launch, which renders the flow prefilled with this
  // worktree key (exact query contract Launch reads back).
  const tableActions = {
    onStopTerminal: (key: string) => {
      stopTerminal.mutate(key, {
        onSuccess: (res) => {
          toast.success(`Stopped terminal agent on ${res.worktree_ref}`)
        },
        onError: (err) => {
          toast.error(errorText(err))
        },
      })
    },
    onSync: (key: string) =>
      navigate("/launch?mode=sync&ref=" + encodeURIComponent(key)),
    onReview: (key: string) =>
      navigate("/launch?mode=review&ref=" + encodeURIComponent(key)),
    onFixComments: (key: string) =>
      navigate("/launch?mode=review&fixComments=1&ref=" + encodeURIComponent(key)),
    onGenerateProdtest: (key: string) =>
      navigate("/prodtest-launch?ref=" + encodeURIComponent(key)),
    onAdhoc: (key: string) =>
      navigate("/launch?mode=adhoc&ref=" + encodeURIComponent(key)),
    onCleanup: handleCleanup,
    onOpenWorktree: handleOpenWorktree,
    onOpenRun: handleOpenRun,
    onOpenFlows: (key: string) =>
      navigate("/flows?worktree=" + encodeURIComponent(key)),
    onRefresh: handleRefreshWorktree,
    refreshingKeys,
  }
  const [visibleKeys, setVisibleKeys] = useState<string[]>([])
  const scopedVisibleKeys = useMemo(() => {
    if (scopedActiveKeys.length === 0) return []
    const allowed = new Set(scopedActiveKeys)
    return visibleKeys.filter((k) => allowed.has(k))
  }, [visibleKeys, scopedActiveKeys])
  const { activeItem: focusedKey } = useListHotkeys({
    items: scopedVisibleKeys,
    onOpen: (key) => handleOpenWorktree(key),
    onSync: (key) => tableActions.onSync?.(key),
    onReview: (key) => tableActions.onReview?.(key),
    onCleanup: (key) => tableActions.onCleanup?.(key),
    onFocusSearch: () => document.getElementById("dashboard-q")?.focus(),
  })
  const invalidCount = Object.values(scopedWorktrees).filter((e) => e.wt_valid === false).length

  return (
    <div className="min-w-0">
      <PageHeader
        title="Dashboard"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={() => setLaunchOpen(true)}>
              <Plus aria-hidden /> New Task
            </Button>
            <ActionsMenu selected={selected} />
            <FlowsMenu selected={selected} />
            <span aria-hidden className="mx-1 hidden h-6 w-px self-center bg-border sm:block" />
            <Button
              variant="outline"
              size="sm"
              onClick={handleRefreshPr}
              disabled={refreshingPr}
            >
              <RefreshCw className={refreshingPr ? "animate-spin" : undefined} aria-hidden />
              Refresh PR
            </Button>
            <DashboardBulkMenu
              adhocLabel={selCount > 0 ? `Adhoc (${selCount})` : "Adhoc prompt…"}
              adhocTitle={selCount > 0 ? `Run an adhoc prompt on ${selCount} selected worktrees` : "Run an adhoc prompt (pick worktrees on the Launch tab)"}
              onAdhoc={() => navigate("/launch?mode=adhoc" + (selCount > 0 ? `&ref=${encodeURIComponent([...selected].sort().join("\n"))}` : ""))}
              syncLabel={scopeLabel("Sync")}
              syncTitle={selCount > 0 ? `Sync ${selCount} selected worktrees` : repoFilter ? `Sync ${repoFilter} active worktrees` : "Sync every active linked worktree"}
              onSync={() => void handleSyncAll()}
              reviewLabel={scopeLabel("Review")}
              reviewTitle={selCount > 0 ? `Review ${selCount} selected worktrees` : repoFilter ? `Review ${repoFilter} active worktrees` : "Review every active linked worktree"}
              onReview={() => void handleReviewAll()}
              fixLabel={selCount > 0 ? `Fix (${selCount})` : repoFilter ? `Fix ${repoFilter} (${scopedActiveKeys.length})` : "Fix all PR comments"}
              fixTitle={selCount > 0 ? `Fix PR comments on ${selCount} selected worktrees` : repoFilter ? `Fix PR comments on ${repoFilter} active worktrees` : "Fix PR comments on every active linked worktree"}
              onFix={() => void handleFixAll()}
              cleanupLabel={
                selCount > 0
                  ? `Cleanup (${selCount})`
                  : repoFilter
                    ? `Cleanup ${repoFilter} (${eligibleMergedKeys.length})`
                    : "Cleanup all"
              }
              cleanupDisabled={selCount > 0 || (Boolean(repoFilter) && eligibleMergedKeys.length === 0)}
              cleanupTitle={
                selCount > 0
                  ? "Clear selection to clean all merged (or Delete per row)"
                  : repoFilter
                    ? eligibleMergedKeys.length > 0
                      ? `Clean ${eligibleMergedKeys.length} merged/closed worktrees in ${repoFilter}`
                      : `No merged/closed worktrees in ${repoFilter}`
                    : "Clean every merged/closed linked worktree"
              }
              onCleanup={() => void handleCleanupMerged()}
              onCopyJson={() => void handleCopyJson()}
              onDownloadCsv={handleDownloadCsv}
            />
            <span title={scopeKeys.length > 0 ? `Close issues for ${scopeKeys.length} selected worktrees (active + deleted) contained in the release branch` : repoFilter ? `Close released issues in ${repoFilter}` : "Close every released linked issue"}>
              <Button variant="outline" size="sm" onClick={handleCloseReleased}>
                {scopeKeys.length > 0 ? `Close released (${scopeKeys.length})` : repoFilter ? `Close released (${repoFilter})` : "Close released"}
              </Button>
            </span>
            <div
              role="group"
              aria-label="Dashboard view"
              className="inline-flex items-center rounded-md border bg-muted/40 p-0.5"
            >
              <button
                type="button"
                aria-pressed={viewMode === "board"}
                onClick={() => setViewMode("board")}
                className={[
                  "inline-flex min-h-8 items-center gap-1.5 rounded-sm px-2.5 text-xs font-medium transition-colors",
                  viewMode === "board"
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                ].join(" ")}
              >
                <Kanban className="size-3.5" aria-hidden />
                Board
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "table"}
                onClick={() => setViewMode("table")}
                className={[
                  "inline-flex min-h-8 items-center gap-1.5 rounded-sm px-2.5 text-xs font-medium transition-colors",
                  viewMode === "table"
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                ].join(" ")}
              >
                <Table2 className="size-3.5" aria-hidden />
                Table
              </button>
            </div>
            <label className="flex min-h-9 items-center gap-2 rounded-md border px-3 text-sm">
              <Switch
                checked={showWorktree}
                onCheckedChange={setShowWorktree}
                aria-label="Show worktree paths"
              />
              Worktree paths
            </label>
          </div>
        }
      />

      <RepoScopeBar scope={repoScope} />

      {pausedCount > 0 ? (
        <div className="mb-3">
          <Button variant="outline" size="sm" asChild title={`${pausedCount} paused flow${pausedCount === 1 ? "" : "s"} — review and resume`}>
            <Link to="/flows?status=paused">
              ⏸ {pausedCount} paused flow{pausedCount === 1 ? "" : "s"} — resume
            </Link>
          </Button>
        </div>
      ) : null}
      {(isPending && !worktrees) ? (
        <TableSkeleton rows={6} />
      ) : (isError && !worktrees) ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : !worktrees || Object.keys(worktrees).length === 0 ? (
        <EmptyState
          icon={<FolderGit2 className="size-10" aria-hidden />}
          title="No linked worktrees yet"
          description="Register a repo, link a tracker, then launch start from an issue ref — worktrees appear here."
        >
          <Button asChild size="sm">
            <Link to="/launch">
              <Rocket aria-hidden /> Launch
            </Link>
          </Button>
          <Button asChild variant="outline" size="sm">
            <Link to="/repos">
              <FolderGit2 aria-hidden /> Repos
            </Link>
          </Button>
        </EmptyState>
      ) : (
        <div className="relative">
          {isFetching && !isPending ? <RefreshOverlay /> : null}
          {isError ? (
            <p role="alert" className="mb-3 text-sm text-destructive">
              {errorText(error)}{" "}
              <button type="button" onClick={() => void refetch()} className="underline underline-offset-2">
                Retry
              </button>
            </p>
          ) : null}
          {invalidCount > 0 ? (
            <p
              role="alert"
              className="mb-3 flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2.5 text-sm text-destructive"
            >
              <SearchX aria-hidden className="mt-0.5 size-4 shrink-0" />
              <span>
                {invalidCount === 1
                  ? "1 worktree is invalid (path missing or not a live git worktree)."
                  : `${invalidCount} worktrees are invalid (path missing or not a live git worktree).`}{" "}
                Use the Delete action to remove them.
              </span>
            </p>
          ) : null}
          <WorktreeFilterForm
            filter={sharedFilter}
            onChange={setSharedFilter}
            worktrees={{ ...scopedWorktrees, ...scopedInactive, ...scopedDeleted }}
            idPrefix="dashboard"
          />
          {repoFilter && repoScope.isReady && scopedActiveKeys.length === 0 ? (
            <EmptyState
              icon={<FolderGit2 className="size-10" aria-hidden />}
              title={`No active worktrees in ${repoFilter}`}
              description="Other sections below still show candidates, deactivated, deleted, and release items for this repository."
            >
              <Button variant="outline" size="sm" onClick={() => repoScope.setRepo("")}>
                Show all repos
              </Button>
            </EmptyState>
          ) : viewMode === "board" ? (
            <WorktreeBoard
              worktrees={scopedWorktrees}
              actions={tableActions}
              filter={sharedFilter}
              selection={{ selected, onSelectionChange: setSelected, onVisibleKeys: setVisibleKeys }}
              flows={flowsData?.flows}
            />
          ) : (
            <>
              <div className="md:hidden">
                <WorktreeBoard
                  worktrees={scopedWorktrees}
                  actions={tableActions}
                  filter={sharedFilter}
                  selection={{ selected, onSelectionChange: setSelected, onVisibleKeys: setVisibleKeys }}
                  flows={flowsData?.flows}
                  stacked
                />
              </div>
              <div className="hidden md:block">
                <StatusTable
                  worktrees={scopedWorktrees}
                  actions={tableActions}
                  showWorktree={showWorktree}
                  networkExposed={info?.network_exposed ?? false}
                  repos={repos}
                  selection={{ selected, onSelectionChange: setSelected, onVisibleKeys: setVisibleKeys }}
                  embed={{ externalFilter: sharedFilter, onExternalFilterChange: setSharedFilter, filterParam: null, hideFilter: true }}
                  focusedKey={focusedKey}
                  flows={flowsData?.flows}
                />
              </div>
            </>
          )}
        </div>
      )}
      <DeactivatedTable
        worktrees={scopedInactive}
        filter={sharedFilter}
        actions={{
          onOpenWorktree: handleOpenWorktree,
          onOpenRun: handleOpenRun,
          onReactivate: handleReactivate,
        }}
      />
      <DeletedTable
        worktrees={scopedDeleted}
        repos={repos}
        filter={sharedFilter}
        onDestroyDeleted={handleDestroyDeletedMany}
        onPruneStale={handlePruneStaleWorktrees}
        selection={{ selected: deletedSel, onSelectionChange: setDeletedSel }}
        actions={{
          onDestroyDeleted: handleDestroyDeleted,
          onOpenWorktree: handleOpenWorktree,
          onOpenRun: handleOpenRun,
          onUndelete: handleUndelete,
        }}
      />
      <div className="mt-6">
        <CandidatesCard repoFilter={repoFilter} repos={repos} />
      </div>
      <div className="mt-6">
        <ReleaseCard repoFilter={repoFilter} />
      </div>
      <Accordion type="single" collapsible className="mt-3 rounded-md border border-border/70 px-3">
        <AccordionItem value="cache-ttls">
          <AccordionTrigger className="py-2 text-xs">Remote calls &amp; cache TTLs</AccordionTrigger>
          <AccordionContent>
            <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
              <li><span className="font-mono">gh pr list</span> / <span className="font-mono">glab mr list</span> per branch — PR result cached 3d, no-PR result 30min (refresh: Refresh PR).</li>
              <li>CI pipeline lookup per PR branch — cached 10min.</li>
              <li>Linked-issue status (jira/gh) — cached 10min (refresh: Refresh PR).</li>
              <li>Tracker issue lists (jira / gh) — cached 1h (Issues/Candidates pages).</li>
            </ul>
          </AccordionContent>
        </AccordionItem>
      </Accordion>
      {cleanupTarget ? (
        <CleanupDialog
          worktreeKey={cleanupTarget}
          invalid={(worktrees ?? {})[cleanupTarget]?.wt_valid === false}
          sourceBranch={(worktrees ?? {})[cleanupTarget]?.branch}
          onClose={(res) => {
            if (!res) {
              setCleanupTarget(null)
              return
            }
            void submitCleanup(cleanupTarget, res)
          }}
        />
      ) : null}
      <LaunchDrawer
        open={launchOpen}
        onClose={() => {
          setLaunchOpen(false)
          if (initialLaunchOpen) navigate("/", { replace: true })
        }}
        title="New Task"
        description="Start an agent, review a PR/MR, sync a worktree, run an adhoc prompt, or launch a flow."
      >
        <Launch embedded />
      </LaunchDrawer>
    </div>
  )
}
