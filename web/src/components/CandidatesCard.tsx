import { useEffect, useMemo, useState } from "react"
import { useNavigate } from "react-router-dom"
import { useConfirmedRun, useCopyFeedback } from "@/components/RunActions"
import { CopyCell } from "@/components/CopyCell"
import { ActionDialog } from "@/components/LinkDialogs"
import { StartFormFields, buildRegisterArgs, buildStartArgs, registerFlagList, startFlagList, useStartForm } from "@/components/StartForm"
import { Label } from "@/components/ui/label"
import { useQueryClient } from "@tanstack/react-query"
import { Copy, GitPullRequest, Play, RefreshCw, Ticket, UserPlus } from "@/components/ui/icon"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  EmptyState,
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
  errorText,
} from "@/components/StatusFeedback"
import { api, type IssueRow, type Repo } from "@/lib/api"
import { repoKeyForItem } from "@/lib/useRepoTabs"
import { IssuesFilterForm, NoFilteredIssues, filterIssues, useIssuesFilter, type IssuesFilterState } from "@/components/IssuesFilter"
import type { UseQueryResult } from "@tanstack/react-query"
import { queryKeys, useCandidatesIssues, useCandidatesPrs, useCandidatesWorktrees } from "@/lib/queries"
import { exactDateTime, relativeDate } from "@/lib/format"
import { cn } from "@/lib/utils"
import { toast } from "sonner"
type Tab = "prs" | "issues" | "worktrees"

const TABS: readonly { value: Tab; label: (n: number) => string }[] = [
  { value: "prs", label: (n) => `Unlinked PR/MRs (${n})` },
  { value: "issues", label: (n) => `Recent issues (${n})` },
  { value: "worktrees", label: (n) => `Worktrees (${n})` },
]

/**
 * Unlinked PR/MRs + recent issues + unregistered worktrees from
 * GET /api/candidates.
 * Per-row copy-ref plus explicit Start/Review/Register actions through the
 * run pipeline (confirm modal for start/review). Never auto-starts or links.
 */
export function CandidatesCard({
  repoFilter = "",
  repos = [],
}: {
  repoFilter?: string
  repos?: Repo[]
} = {}) {
  const navigate = useNavigate()
  const runConfirmed = useConfirmedRun()
  const qc = useQueryClient()
  const [showUnmappedIssues, setShowUnmappedIssues] = useState(false)
  useEffect(() => {
    setShowUnmappedIssues(false)
  }, [repoFilter])
  // Per-tab queries: each source loads independently, so the slow live-PR
  // fetch never blocks issues/worktrees; switching tabs shows ready data
  // immediately while the rest streams in (per-tab skeletons below).
  // Unmount-safe: react-query cancels in-flight fetches on unmount.
  const prsQuery = useCandidatesPrs()
  // always warming its cache key. The client-side filter rides on it —
  // plus, when the user's selection is NOT covered by it (range "Last
  // year", scope "all"), a second gated query requeries the tracker with
  // the selection's own query under its own cache key. The table prefers
  // the broad rows the moment they land, but keeps showing the initial
  // rows (with the overlay badge) while they load — no blocking.
  const initialIssuesQuery = useCandidatesIssues(false, 90, true)
  // Background-warm the broad (Last year, mine) variant once the initial
  // rows land: one idle remote round now, so switching to Last year later
  // is instant. The All-scope variant stays lazy — it is a wider search
  // most users never pick, and its key is fetched on demand.
  useEffect(() => {
    if (!initialIssuesQuery.data) return
    void qc.prefetchQuery({
      queryKey: queryKeys.candidatesIssues(false, 365, true),
      queryFn: () => api.candidatesIssues({ days: 365, mine: true }),
    })
  }, [initialIssuesQuery.data, qc])
  // The filter state (scope/range/search/status) lives in filterProbe,
  // probed against the initial rows — but the FILTERED list must ride the
  // DISPLAYED rows (initial or broad), not the initial rows. Filtering the
  // stale initial set while showing "of <broad total>" produced impossible
  // counts (e.g. "Showing 28 of 999" with an unchanged 28 across scopes).
  const filterProbe = useIssuesFilter(initialIssuesQuery.data?.issues ?? [])
  const broadRange = filterProbe.range === "365" ? 365 : 90
  const broadMine = !filterProbe.scope.all
  const needsBroad = filterProbe.range === "365" || filterProbe.scope.all
  const broadIssuesQuery = useCandidatesIssues(false, broadRange, broadMine, needsBroad)
  const issuesQuery = broadIssuesQuery.data ? broadIssuesQuery : initialIssuesQuery
  const { scopedIssues, unmappedIssueCount } = useMemo(() => {
    const issues = issuesQuery.data?.issues ?? []
    if (!repoFilter) return { scopedIssues: issues, unmappedIssueCount: 0 }
    let unmapped = 0
    const matched: IssueRow[] = []
    for (const issue of issues) {
      const hint = (issue.repo_hint ?? "").trim()
      if (!hint) {
        unmapped += 1
        if (showUnmappedIssues) matched.push(issue)
      } else if (hint === repoFilter) {
        matched.push(issue)
      }
    }
    return { scopedIssues: matched, unmappedIssueCount: unmapped }
  }, [issuesQuery.data?.issues, repoFilter, showUnmappedIssues])
  const filter: IssuesFilterState = {
    ...filterProbe,
    filtered: useMemo(
      () => filterIssues(scopedIssues, filterProbe.scope, filterProbe.after, filterProbe.query, filterProbe.status),
      [scopedIssues, filterProbe.scope, filterProbe.after, filterProbe.query, filterProbe.status],
    ),
  }
  const worktreesQuery = useCandidatesWorktrees()
  const [tab, setTab] = useState<Tab>("prs")
  const { copied, copy } = useCopyFeedback()
  const [refreshing, setRefreshing] = useState(false)
  async function handleCopyRef(ref: string) {
    await copy(ref, `Copied ${ref}`)
  }

  async function handleRefresh() {
    setRefreshing(true)
    try {
      const [freshPrs, freshBaseIssues, freshWts, freshBroadIssues] = await Promise.all([
        api.candidatesPrs({ force: true }),
        api.candidatesIssues({ force: true, days: 90, mine: true }),
        api.candidatesWorktrees(),
        needsBroad
          ? api.candidatesIssues({ force: true, days: broadRange, mine: broadMine })
          : Promise.resolve(null),
      ])
      qc.setQueryData(queryKeys.candidatesPrs, freshPrs)
      qc.setQueryData(queryKeys.candidatesIssues(false, 90, true), freshBaseIssues)
      qc.setQueryData(queryKeys.candidatesWorktrees, freshWts)
      if (needsBroad && freshBroadIssues) {
        qc.setQueryData(queryKeys.candidatesIssues(false, broadRange, broadMine), freshBroadIssues)
      }
      toast.success("Candidates re-fetched live")
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setRefreshing(false)
    }
  }

  const [startKey, setStartKey] = useState<string | null>(null)
  const [registerKey, setRegisterKey] = useState<string | null>(null)

  async function handleAction(input: {
    command: "start" | "review" | "register"
    args: string[]
    label: string
    confirmText: string
  }) {
    if (input.command === "start" && !input.args.includes("--register-only")) {
      // Repo picker dialog: single linked repo auto-selects, multi linked
      // repos offer the dropdown, zero linked repos leave it blank.
      setStartKey(input.args[0] ?? "")
      return
    }
    await runConfirmed({
      action: input.command === "register" ? null : input.command,
      title: input.label,
      description: input.confirmText,
      confirmLabel: input.label,
      details: input.args.map((a, i) => ({ label: i === 0 ? "Ref" : `Arg ${i}`, value: a, mono: true })),
      command: input.command,
      args: input.args,
      successLabel: input.args.includes("--register-only") ? "registered" : "started",
    })
  }

  const prs = useMemo(() => {
    const allPrs = prsQuery.data?.prs ?? []
    return repoFilter
      ? allPrs.filter((pr) => repoKeyForItem({ repo: pr.repo_name ?? pr.repo }, repos) === repoFilter)
      : allPrs
  }, [prsQuery.data?.prs, repoFilter, repos])
  const scanned = useMemo(() => {
    const allScanned = worktreesQuery.data?.worktrees ?? []
    return repoFilter
      ? allScanned.filter((wt) => repoKeyForItem({ repo: wt.repo, worktree: wt.path }, repos) === repoFilter)
      : allScanned
  }, [worktreesQuery.data?.worktrees, repoFilter, repos])
  const warnings = [
    ...(prsQuery.data?.warnings ?? []),
    ...(issuesQuery.data?.warnings ?? []),
    ...(worktreesQuery.data?.warnings ?? []),
  ]
  const counts: Record<Tab, number> = {
    prs: prs.length,
    issues: filter.filtered.length,
    worktrees: scanned.length,
  }
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle>Candidates</CardTitle>
            <CardDescription>
              Unlinked open PR/MRs {repoFilter ? `for ${repoFilter}` : "across every registered repo"}, plus issues
              from the{" "}
              {filterProbe.range === "365"
                ? "last year"
                : filterProbe.range === "90"
                  ? "last 90 days"
                  : "last 30 days"}
              . Issue rows show the Launch default repo when one resolves.
            </CardDescription>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void handleRefresh()}
            disabled={refreshing || prsQuery.isFetching || issuesQuery.isFetching || worktreesQuery.isFetching}
          >
            <RefreshCw className={refreshing || prsQuery.isFetching || issuesQuery.isFetching || worktreesQuery.isFetching ? "animate-spin" : undefined} aria-hidden />
            Refresh
          </Button>
        </div>
        <div role="tablist" aria-label="Candidates" className="flex gap-1.5 pt-1">
          {TABS.map((t) => (
            <button
              key={t.value}
              role="tab"
              aria-selected={tab === t.value}
              onClick={() => setTab(t.value)}
              className={cn(
                "min-h-9 rounded-full px-3.5 text-sm font-medium",
                tab === t.value
                  ? "bg-primary text-primary-foreground"
                  : "border text-muted-foreground hover:text-foreground",
              )}
            >
              {t.label(counts[t.value])}
            </button>
          ))}
        </div>
      </CardHeader>
      <CardContent>
        {warnings.length > 0 ? (
          <p className="mb-3 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-800 dark:text-amber-200">
            {warnings.join("; ")}
          </p>
        ) : null}
        {tab === "prs" ? (
          (prsQuery.isPending && !prsQuery.data) ? (
            <TableSkeleton rows={3} />
          ) : (prsQuery.isError && !prsQuery.data) ? (
            <ErrorState error={prsQuery.error} onRetry={() => void prsQuery.refetch()} />
          ) : (
            <div className="relative">
              {prsQuery.isFetching && !prsQuery.isPending ? <RefreshOverlay /> : null}
              {prsQuery.isError ? (
                <p role="alert" className="mb-3 text-sm text-destructive">
                  {errorText(prsQuery.error)}{" "}
                  <button type="button" onClick={() => void prsQuery.refetch()} className="underline underline-offset-2">
                    Retry
                  </button>
                </p>
              ) : null}
              {prs.length === 0 ? (
                <EmptyState
                  icon={<GitPullRequest className="size-10" aria-hidden />}
                  title="No unlinked PRs"
                  description={
                    repoFilter
                      ? `Every open PR/MR for ${repoFilter} is already linked to a worktree.`
                      : "Every open PR/MR is already linked to a worktree."
                  }
                />
              ) : (
                <ul className="divide-y rounded-md border">
                  {prs.map((pr) => (
                    <li key={pr.url} className="flex items-center gap-2 px-3 py-2">
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium" title={pr.title}>
                          <a href={pr.url} target="_blank" rel="noreferrer" className="underline-offset-2 hover:underline">
                            {pr.title || pr.url}
                          </a>
                        </p>
                        <p className="truncate font-mono text-xs text-muted-foreground" title={`${pr.key} · ${pr.branch} · ${pr.repo}${exactDateTime(pr.updated) ? ` · updated ${exactDateTime(pr.updated)}` : ""}`}>
                          #{pr.number} · {pr.branch} · {relativeDate(pr.updated)}
                        </p>
                      </div>
                      <Badge variant="outline">{pr.state}</Badge>
                      {pr.author ? <Badge variant="accent">{pr.author}</Badge> : null}
                      <Badge variant="secondary">{pr.repo_name ?? pr.repo}</Badge>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => void handleAction({
                          command: "start",
                          args: [pr.url, "--register-only", ...(pr.repo_name ? ["--repo", pr.repo_name] : [])],
                          label: `Register #${pr.number}`,
                          confirmText: `Create and register a worktree for ${pr.url} without launching an AI harness.`,
                        })}
                        title={`Register ${pr.url}`}
                      >
                        <UserPlus aria-hidden /> Register
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => navigate(`/launch?mode=review&ref=${encodeURIComponent(pr.url)}`)}
                        title={`Review ${pr.url}`}
                      >
                        <Play aria-hidden /> Review
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )
        ) : tab === "issues" ? (
          <IssuesTab
            query={issuesQuery}
            issues={scopedIssues}
            filter={filter}
            repoFilter={repoFilter}
            unmappedIssueCount={unmappedIssueCount}
            showUnmappedIssues={showUnmappedIssues}
            onToggleUnmapped={() => setShowUnmappedIssues((v) => !v)}
            onStart={(issue) => void handleAction({
              command: "start", args: [issue.key],
              label: `Start ${issue.key}`,
              confirmText: `Start a worktree for ${issue.key}.`,
            })}
            onRegister={(issue) => setRegisterKey(issue.key)}
            onCopyRef={(key) => void handleCopyRef(key)}
            copied={copied}
          />
        ) : (worktreesQuery.isPending && !worktreesQuery.data) ? (
          <TableSkeleton rows={3} />
        ) : (worktreesQuery.isError && !worktreesQuery.data) ? (
          <ErrorState error={worktreesQuery.error} onRetry={() => void worktreesQuery.refetch()} />
        ) : (
          <div className="relative">
            {worktreesQuery.isFetching && !worktreesQuery.isPending ? <RefreshOverlay /> : null}
            {worktreesQuery.isError ? (
              <p role="alert" className="mb-3 text-sm text-destructive">
                {errorText(worktreesQuery.error)}{" "}
                <button type="button" onClick={() => void worktreesQuery.refetch()} className="underline underline-offset-2">
                  Retry
                </button>
              </p>
            ) : null}
            {scanned.length === 0 ? (
              <EmptyState
                icon={<GitPullRequest className="size-10" aria-hidden />}
                title="No unregistered worktrees"
                description={
                  repoFilter
                    ? `Every worktree for ${repoFilter} under the scan root is already linked.`
                    : "Every worktree under the scan root is already linked."
                }
              />
            ) : (
              <ul className="divide-y rounded-md border">
                {scanned.map((wt) => (
                  <li key={wt.path} className="flex items-center gap-2 px-3 py-2">
                    <div className="min-w-0 flex-1">
                      <CopyCell text={wt.branch} className="text-sm font-medium" />
                      <CopyCell text={`${wt.key_guess} · ${wt.repo} · ${wt.path}${wt.mtime ? ` · ${relativeDate(wt.mtime)}` : ""}`} title={`${wt.key_guess} · ${wt.repo} · ${wt.path}${exactDateTime(wt.mtime) ? ` · modified ${exactDateTime(wt.mtime)}` : ""}`} className="font-mono text-xs text-muted-foreground" />
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => void handleAction({
                        command: "register", args: [wt.path],
                        label: `Register ${wt.branch}`,
                        confirmText: `Register worktree ${wt.path} (key ${wt.key_guess}).`,
                      })}
                      title={`Register ${wt.path}`}
                    >
                      <UserPlus aria-hidden /> Register
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => void handleCopyRef(wt.path)}
                      title={`Copy path ${wt.path}`}
                    >
                      <Copy aria-hidden /> {copied ? "Copied" : "Copy path"}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </CardContent>
      {startKey !== null ? (
        <StartDialog issueKey={startKey} onClose={() => setStartKey(null)} />
      ) : null}
      {registerKey !== null ? (
        <StartDialog issueKey={registerKey} registerOnly onClose={() => setRegisterKey(null)} />
      ) : null}
    </Card>
  )
}
function IssuesTab({
  query,
  issues,
  filter: f,
  repoFilter,
  unmappedIssueCount,
  showUnmappedIssues,
  onToggleUnmapped,
  onStart,
  onRegister,
  onCopyRef,
  copied,
}: {
  query: UseQueryResult<{ issues: IssueRow[]; warnings: string[] }, unknown>
  issues: IssueRow[]
  filter: IssuesFilterState
  repoFilter: string
  unmappedIssueCount: number
  showUnmappedIssues: boolean
  onToggleUnmapped: () => void
  onStart: (issue: IssueRow) => void
  onRegister: (issue: IssueRow) => void
  onCopyRef: (key: string) => void
  copied: boolean
}) {
  if (query.isPending && !query.data) {
    return <TableSkeleton rows={3} />
  }
  if (query.isError && !query.data) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  }
  return (
    <div className="relative">
      {query.isFetching && !query.isPending ? <RefreshOverlay /> : null}
      {query.isError ? (
        <p role="alert" className="mb-3 text-sm text-destructive">
          {errorText(query.error)}{" "}
          <button type="button" onClick={() => void query.refetch()} className="underline underline-offset-2">
            Retry
          </button>
        </p>
      ) : null}
      <IssuesFilterForm
        scope={f.scope}
        setScope={f.setScope}
        range={f.range}
        setRange={f.setRange}
        query={f.query}
        setQuery={f.setQuery}
        status={f.status}
        setStatus={f.setStatus}
        total={issues.length}
        shown={f.filtered.length}
      />
      {repoFilter && unmappedIssueCount > 0 ? (
        <div className="mb-3 flex items-center justify-between gap-2 rounded-md border border-border/70 bg-muted/30 px-3 py-1.5 text-xs text-muted-foreground">
          <span>
            {showUnmappedIssues
              ? `Including ${unmappedIssueCount} unmapped ${unmappedIssueCount === 1 ? "issue" : "issues"} with no repo hint.`
              : `${unmappedIssueCount} unmapped ${unmappedIssueCount === 1 ? "issue" : "issues"} hidden while filtering by ${repoFilter}.`}
          </span>
          <Button variant="quiet" size="xs" onClick={onToggleUnmapped} className="h-6 text-xs">
            {showUnmappedIssues
              ? "Hide unmapped issues"
              : `Show ${unmappedIssueCount} unmapped ${unmappedIssueCount === 1 ? "issue" : "issues"}`}
          </Button>
        </div>
      ) : null}
      {issues.length === 0 ? (
        <EmptyState
          icon={<Ticket className="size-10" aria-hidden />}
          title="No recent issues"
          description="No issues created in the last 30 days."
        />
      ) : f.filtered.length === 0 ? (
        <NoFilteredIssues
          onClear={() => {
            f.setScope({ mine: false, all: false, createdByMe: true })
            f.setRange("30")
            f.setQuery("")
            f.setStatus("not done")
          }}
        />
      ) : (
        <ul className="divide-y rounded-md border">
          {f.filtered.map((issue) => (
            <li key={issue.key} className="flex items-center gap-2 px-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium" title={issue.title}>
                  <a href={issue.url} target="_blank" rel="noreferrer" className="underline-offset-2 hover:underline">
                    {issue.title || issue.key}
                  </a>
                </p>
                <p className="truncate font-mono text-xs text-muted-foreground" title={`${issue.key} · ${issue.status}${issue.repo_hint ? ` · ${issue.repo_hint}` : ""}${exactDateTime(issue.created) ? ` · created ${exactDateTime(issue.created)}` : ""}`}>
                  {issue.key} · {issue.status}{issue.repo_hint ? ` · ${issue.repo_hint}` : ""} · {relativeDate(issue.created)}
                </p>
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onRegister(issue)}
                title={`Register ${issue.key}`}
              >
                <UserPlus aria-hidden /> Register
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onStart(issue)}
                title={`Start ${issue.key}`}
              >
                <Play aria-hidden /> Start
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onCopyRef(issue.key)}
                title={`Copy ref ${issue.key}`}
              >
                <Copy aria-hidden /> {copied ? "Copied" : "Copy ref"}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Start dialog (Links → Candidates → Start): full Start form in a modal.
 * The repo dropdown prefills from /api/default-repo (linked-worktree repo
 * wins, else the single linked repo); an ambiguous tracker leaves it blank
 * until the user picks one of the linked repos. Submits through the shared
 * confirm → createRun pipeline, so no repo_ambiguous 400 can escape. */
function StartDialog({ issueKey, registerOnly = false, onClose }: { issueKey: string; registerOnly?: boolean; onClose: () => void }) {
  const runConfirmed = useConfirmedRun()
  const { form, setForm, update } = useStartForm({ ref: issueKey })
  const refValue = form.ref.trim()
  const repoValue = form.repo.trim()
  // The hook seeds ref once; keep it pinned to the clicked row.
  useEffect(() => {
    if (!refValue) setForm((f) => ({ ...f, ref: issueKey }))
  }, [refValue, issueKey, setForm])

  async function handleStart() {
    if (!refValue) return
    if (!repoValue) {
      toast.error("Pick a repo — this tracker is linked to multiple repos.")
      return
    }
    const args = registerOnly ? buildRegisterArgs(form) : buildStartArgs(form)
    onClose()
    await runConfirmed({
      action: "start",
      title: registerOnly ? `Register ${refValue}` : `Start ${refValue}`,
      description: registerOnly
        ? "Checks preconditions and creates/registers the worktree without launching an AI harness."
        : "Creates a worktree from the issue and launches the coding agent.",
      warning: registerOnly
        ? "Creates and registers the worktree without launching any AI harness. The server appends --yes."
        : form.runMode === "headless"
        ? "The agent runs headless with auto-approve (--no-tty): it can commit, push and open MRs/PRs without further prompts. The server appends --yes."
        : form.runMode === "acp"
          ? "The agent runs via ACP stdio (--acp) with structured streaming and inline question answering. The server appends --yes."
          : form.runMode === "terminal"
            ? "The agent runs in an OS terminal opened on your desktop (workagent --terminal). The server appends --yes."
            : "Preview only: prints the TTY harness command (no -p flag) without running the agent. The server appends --yes.",
      confirmLabel: registerOnly ? "Register" : "Start",
      details: [
        { label: "Ref", value: refValue, mono: true },
        { label: "Repo", value: repoValue, mono: true },
        { label: "Flags", value: registerOnly ? registerFlagList(form) : startFlagList(form) },
      ],
      command: "start",
      args,
      successLabel: registerOnly ? "registered" : "started",
    })
  }

  return (
    <ActionDialog
      title={registerOnly ? `Register ${issueKey}` : `Start ${issueKey}`}
      description={registerOnly
        ? "Pick the repo for this issue, then confirm to create and register the worktree without launching a harness."
        : "Pick the repo for this issue, then confirm to create the worktree."}
      onClose={onClose}
      footer={
        <Button type="button" onClick={() => void handleStart()} disabled={!refValue || !repoValue}>
          {registerOnly ? <UserPlus aria-hidden /> : <Play aria-hidden />} {registerOnly ? "Register" : "Start"}
        </Button>
      }
    >
      <div className="grid gap-2">
        <Label>Ref</Label>
        <p className="font-mono text-sm">{issueKey}</p>
      </div>
      <StartFormFields form={form} onChange={update} idPrefix={registerOnly ? "candidate-register" : "candidate-start"} registerOnly={registerOnly} />
    </ActionDialog>
  )
}
