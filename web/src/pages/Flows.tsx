import { useMemo, useState } from "react"
import { Link, useNavigate, useSearchParams } from "react-router-dom"
import { CheckCircle2, Circle, Loader2, Workflow, XCircle } from "@/components/ui/icon"
import { toast } from "sonner"
import { getVerbose } from "@/lib/settings"
import { PageHeader } from "@/components/PageHeader"
import { ActionDialog } from "@/components/LinkDialogs"
import { FlowStepper } from "@/components/FlowStepper"
import { OrchestratorLinkButton } from "@/components/OrchestratorLinkButton"
import { SearchableSelect } from "@/components/SearchableSelect"
import {
  EmptyState,
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
  errorText,
} from "@/components/StatusFeedback"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import type { FlowRow, FlowStep } from "@/lib/api"
import { defaultExecutionMode, effectiveExecutionMode } from "@/lib/flowExecution"
import { exactDateTime, relativeDate, copyToClipboard } from "@/lib/format"
import { useActiveRepo } from "@/lib/activeRepo"
import { usePtyDrawer } from "@/lib/ptyDrawer"
import { repoKeyForItem } from "@/lib/useRepoTabs"
import { useCreateRun, useFlows, usePtySessions, useRepos, useStatusDeleted } from "@/lib/queries"

function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "done"
      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
      : status === "failed"
        ? "bg-red-500/15 text-red-700 dark:text-red-300"
        : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
  return <Badge className={tone}>{status}</Badge>
}

function stepDisplayLabel(step: FlowStep | undefined, fallbackIdx: number): string {
  if (!step) return `step ${fallbackIdx}`
  return step.kind === "action" && step.action_label ? step.action_label : step.kind
}

function StepIcon({ status }: { status: string }) {
  if (status === "ok") return <CheckCircle2 aria-hidden className="size-4 text-emerald-500" />
  if (status === "failed") return <XCircle aria-hidden className="size-4 text-destructive" />
  if (status === "paused") return <Circle aria-hidden className="size-4 text-amber-500" />
  if (status === "running") return <Loader2 aria-hidden className="size-4 animate-spin text-primary" />
  if (status === "skipped") return <Circle aria-hidden className="size-4 text-muted-foreground" />
  return <Circle aria-hidden className="size-4 text-muted-foreground" />
}

import { useWorktreeFilterOptions, stripDeletedSuffix } from "@/hooks/useWorktreeFilterOptions"

export function Flows() {
  const navigate = useNavigate()
  const createRun = useCreateRun()
  const [params, setParams] = useSearchParams()
  const worktreeFilter = (params.get("worktree") ?? "").trim()
  const statusFilter = (params.get("status") ?? "").trim()
  const { data, isPending, isFetching, isError, error, refetch } = useFlows(
    worktreeFilter || undefined,
    { includeDeleted: Boolean(worktreeFilter) },
  )
  const { data: allWorktrees } = useStatusDeleted()
  const { data: repos } = useRepos()
  const { data: ptyData } = usePtySessions()
  const { openPty } = usePtyDrawer()
  const { activeRepo, setActiveRepo } = useActiveRepo()
  const activePtyByFlow = useMemo(() => {
    const map = new Map<number, string>()
    for (const s of ptyData?.sessions ?? []) {
      if (s.state === "running" && s.flow_id != null && !s.orchestrator_uri && !map.has(s.flow_id)) {
        map.set(s.flow_id, s.pty_id)
      }
    }
    return map
  }, [ptyData])
  const [detail, setDetail] = useState<FlowRow | null>(null)
  const [resuming, setResuming] = useState(false)
  const [resumePrompt, setResumePrompt] = useState("")
  const pausedCmd = (detail?.step_results ?? []).find((r) => r.status === "paused")?.detail ?? ""

  function openDetail(flow: FlowRow) {
    setResumePrompt("")
    setDetail(flow)
  }

  function closeDetail() {
    setResumePrompt("")
    setDetail(null)
  }

  async function handleResumeFor(
    flow: FlowRow,
    fromStep?: number,
    opts?: { prompt?: string; freshRetry?: boolean; markStepDone?: boolean },
  ) {
    if (resuming) return
    setResuming(true)
    try {
      const args = ["run", "--resume", String(flow.id)]
      if (opts?.markStepDone) args.push("--mark-step-done")
      else if (fromStep !== undefined) args.push("--from-step", String(fromStep))
      if (opts?.freshRetry) args.push("--fresh-retry")
      else if (opts?.prompt?.trim()) args.push("--prompt", opts.prompt.trim())
      const { run_id } = await createRun.mutateAsync({
        command: "flow",
        args,
        confirm: true,
      })
      toast.success(
        opts?.markStepDone
          ? `Flow ${flow.template_label} marked step done & continuing`
          : opts?.freshRetry
            ? `Flow ${flow.template_label} retrying fresh`
            : fromStep !== undefined
              ? `Flow ${flow.template_label} resumed from step ${fromStep}`
              : `Flow ${flow.template_label} resumed`,
        {
          action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
        },
      )
      closeDetail()
      void refetch()
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setResuming(false)
    }
  }

  async function handleResume(
    fromStep?: number,
    opts?: { prompt?: string; freshRetry?: boolean; markStepDone?: boolean },
  ) {
    if (!detail) return
    await handleResumeFor(detail, fromStep, opts)
  }
  const allRows: FlowRow[] = useMemo(() => {
    const repoList = repos ?? []
    let rows: FlowRow[] = [...(data?.flows ?? [])]
    if (activeRepo) {
      rows = rows.filter(
        (f) =>
          repoKeyForItem(
            {
              repo: f.repo_snapshot?.repo,
              worktree: allWorktrees?.[f.worktree_ref]?.worktree,
            },
            repoList,
          ) === activeRepo,
      )
    }
    const filtered = statusFilter ? rows.filter((f) => f.status === statusFilter) : rows
    filtered.sort((a, b) => {
      const ta = a.latest_run_at || a.modified_at || a.created_at || ""
      const tb = b.latest_run_at || b.modified_at || b.created_at || ""
      if (tb !== ta) return tb.localeCompare(ta)
      return b.id - a.id
    })
    return filtered
  }, [data, statusFilter, activeRepo, repos, allWorktrees])
  const scopedWorktrees = useMemo(() => {
    if (!allWorktrees || !activeRepo) return allWorktrees
    const repoList = repos ?? []
    return Object.fromEntries(
      Object.entries(allWorktrees).filter(([, entry]) => repoKeyForItem(entry, repoList) === activeRepo),
    )
  }, [allWorktrees, activeRepo, repos])
  const { worktreeOptions, selectedWorktreeLabel } = useWorktreeFilterOptions(
    scopedWorktrees,
    allRows,
    worktreeFilter,
  )

  function setParam(key: string, value: string) {
    const next = new URLSearchParams(params)
    if (value.trim()) next.set(key, value.trim())
    else next.delete(key)
    setParams(next, { replace: true })
  }

  return (
    <div>
      <PageHeader
        title="Flows"
      />
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="min-w-52 flex-1 sm:max-w-xs">
          <SearchableSelect
            value={selectedWorktreeLabel}
            options={worktreeOptions}
            onChange={(v) =>
              setParam("worktree", v === "(all worktrees)" ? "" : stripDeletedSuffix(v))
            }
            placeholder="(all worktrees)"
          />
        </div>
        {worktreeFilter ? (
          <Button variant="outline" size="sm" onClick={() => setParam("worktree", "")}>
            Clear worktree
          </Button>
        ) : null}
        {statusFilter ? (
          <Button variant="outline" size="sm" onClick={() => setParam("status", "")}>
            Clear status: {statusFilter} ✕
          </Button>
        ) : null}
      </div>

      {(isPending && !data) ? (
        <TableSkeleton rows={5} />
      ) : (isError && !data) ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : (
        <div className="relative">
          {isFetching && !isPending ? <RefreshOverlay /> : null}
          {isError ? (
            <p role="alert" className="mb-3 text-sm text-destructive">
              {errorText(error)}{" "}
              <Button variant="ghost" type="button" onClick={() => void refetch()} className="h-auto p-0 underline underline-offset-2">
                Retry
              </Button>
            </p>
          ) : null}
          {allRows.length === 0 ? (
            <EmptyState
              icon={<Workflow className="size-10" aria-hidden />}
              title={
                activeRepo && (data?.flows ?? []).length > 0
                  ? `No flow runs in ${activeRepo}`
                  : "No flow runs yet"
              }
              description="Run a flow template from the Dashboard Flows dropdown or Launch — every run appears here."
            >
              {activeRepo && (data?.flows ?? []).length > 0 ? (
                <Button variant="outline" size="sm" onClick={() => setActiveRepo("")}>
                  Show all repos
                </Button>
              ) : null}
              <Button asChild size="sm">
                <Link to="/flow-templates">Flow templates</Link>
              </Button>
            </EmptyState>
          ) : (
            <Card>
              <CardHeader>
                <CardTitle>Flow runs</CardTitle>
                {getVerbose() ? (
                  <CardDescription>GET /api/flows{worktreeFilter ? `?worktree=${worktreeFilter}` : ""}</CardDescription>
                ) : null}
              </CardHeader>
              <CardContent className="p-0">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>ID</TableHead>
                      <TableHead>Template</TableHead>
                      <TableHead>Worktree</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Step</TableHead>
                      <TableHead>Updated</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {allRows.map((f) => (
                      <TableRow key={f.id}>
                        <TableCell className="font-mono text-[13px]">
                          <Button variant="ghost"
                            type="button"
                            className="underline decoration-dotted underline-offset-2"
                            onClick={() => openDetail(f)}
                          >
                            #{f.id}
                          </Button>
                        </TableCell>
                        <TableCell className="font-mono text-[13px]">{f.template_label}</TableCell>
                        <TableCell className="max-w-48 truncate font-mono text-[13px]" title={f.worktree_ref}>
                          {f.worktree_ref || "—"}
                        </TableCell>
                        <TableCell>
                          <StatusBadge status={f.status} />
                        </TableCell>
                        <TableCell
                          title={`${f.step_results?.length ?? 0} step result${(f.step_results?.length ?? 0) === 1 ? "" : "s"} recorded`}
                        >
                          <FlowStepper
                            flow={f}
                            onResume={(flow, fromStep) => void handleResumeFor(flow, fromStep)}
                            onMarkStepDone={(flow) => void handleResumeFor(flow, undefined, { markStepDone: true })}
                            activePtyId={activePtyByFlow.get(f.id) ?? null}
                            onOpenTerminal={openPty}
                            resuming={resuming}
                          />
                        </TableCell>
                        <TableCell title={exactDateTime(f.latest_run_at || f.modified_at)}>
                          {relativeDate(f.latest_run_at || f.modified_at)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
        </div>
      )}

      {detail ? (() => {
        const isHook = (k: string) => k === "pre_execution" || k === "post_execution"
        const stepResults = (detail.step_results ?? []).filter((r) => !isHook(r.kind))
        const hasEffectiveSteps = Array.isArray(detail.effective_steps) && detail.effective_steps.length > 0
        const detailSteps: FlowStep[] = hasEffectiveSteps
          ? detail.effective_steps!
          : stepResults.map((r) => ({ kind: r.kind }))
        const hookAttempts = (["pre_execution", "post_execution"] as const)
          .map((phase) => ({ phase, list: detail.step_attempts?.[phase] ?? [] }))
          .filter((h) => h.list.length > 0)
        const canRecover = detail.status === "paused" || detail.status === "failed"
        const isResumeSession = canRecover && detail.recovery?.mode === "resume_session"
        const nextStepIdx = detail.current_step + 1
        const hasNextStep = nextStepIdx < detailSteps.length
        const currentStepLabel = stepDisplayLabel(detailSteps[detail.current_step], detail.current_step)
        const nextStepLabel = hasNextStep ? stepDisplayLabel(detailSteps[nextStepIdx], nextStepIdx) : ""
        const hasActivePty = Boolean(activePtyByFlow.get(detail.id))
        const hasActiveStepRun = Object.values(detail.step_attempts ?? {}).some((list) =>
          list.some((a) => a.state === "running"),
        )
        const resumeDisabled = resuming || detail.status === "running" || hasActivePty || hasActiveStepRun
        const completedResults = stepResults.filter(
          (r) => r.status === "ok" || r.status === "done" || r.status === "skipped",
        )
        return (
        <ActionDialog
          title={`Flow #${detail.id} — ${detail.template_label}`}
          description={`${detail.worktree_ref || "no worktree yet"} · ${detail.status}`}
          onClose={closeDetail}
          footer={
            <>
              {detail && activePtyByFlow.get(detail.id) ? (
                <Button
                  size="sm"
                  onClick={() => {
                    const pid = activePtyByFlow.get(detail.id)
                    if (pid) openPty(pid)
                  }}
                >
                  Open terminal
                </Button>
              ) : null}
              <OrchestratorLinkButton
                uri={
                  detail.notify_orchestrator_uri
                    ? detail.notify_orchestrator_uri
                    : detail.repo_snapshot?.notify_orchestrator_uri
                }
                orchestrator={detail.orchestrator}
                ownerType="flow"
                ownerId={detail.id}
                status={detail.status}
                flowId={detail.id}
                worktreeRef={detail.worktree_ref}
              />
              {isResumeSession ? (
                <>
                  <input
                    type="text"
                    value={resumePrompt}
                    onChange={(e) => setResumePrompt(e.target.value)}
                    placeholder="Optional follow-up prompt…"
                    aria-label="Follow-up prompt"
                    className="h-8 min-w-44 flex-1 rounded-md border bg-background px-2 text-xs"
                  />
                  <Button
                    size="sm"
                    onClick={() => void handleResume(undefined, { prompt: resumePrompt })}
                    disabled={resumeDisabled}
                  >
                    {resuming ? "Resuming…" : "Resume session"}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void handleResume(undefined, { freshRetry: true })}
                    disabled={resumeDisabled}
                  >
                    Fresh retry
                  </Button>
                </>
              ) : canRecover ? (
                <Button
                  size="sm"
                  onClick={() => void handleResume()}
                  disabled={resumeDisabled}
                  title={pausedCmd ? `Resume from step ${detail.current_step}: ${pausedCmd}` : "Resume from the failed/paused step"}
                >
                  {resuming ? "Resuming…" : detail.status === "failed" ? "Retry step" : "Resume"}
                </Button>
              ) : null}
              {detail.status === "paused" ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleResume(undefined, { markStepDone: true })}
                  disabled={resumeDisabled}
                  title={`Mark step ${detail.current_step} done and continue`}
                >
                  Mark step done &amp; continue
                </Button>
              ) : null}
              {canRecover && hasNextStep ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleResume(nextStepIdx)}
                  disabled={resumeDisabled}
                  title={`Skip ${currentStepLabel} & resume from ${nextStepLabel}`}
                >
                  Skip step &amp; continue
                </Button>
              ) : null}
              {detail.status === "paused" && pausedCmd ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    copyToClipboard(pausedCmd)
                      .then(() => toast.success("Manual command copied"))
                      .catch(() => toast.error("Copy failed"))
                  }}
                  title={pausedCmd}
                >
                  Copy command
                </Button>
              ) : null}
              <Button variant="outline" size="sm" asChild>
                <Link to={`/runs?tab=runs&flow=${detail.id}`}>Runs</Link>
              </Button>
            </>
          }
        >
          {(detail.effective_steps?.length ?? 0) > 0 ? (
            <p className="mb-2 text-[13px] text-muted-foreground">
              Steps modified at launch — showing the run's effective chain.
            </p>
          ) : null}
          <ol className="grid gap-2">
            {detailSteps.map((step, i) => {
              const matchedResult = hasEffectiveSteps
                ? detail.status === "done" || i < detail.current_step
                  ? completedResults[i]
                  : i === detail.current_step
                    ? detail.status === "failed" || detail.status === "paused"
                      ? [...stepResults].reverse().find((r) => r.kind === step.kind && r.status === detail.status)
                      : undefined
                    : undefined
                : stepResults[i]
              const stepStatus =
                matchedResult?.status ??
                (i < detail.current_step
                  ? "ok"
                  : i === detail.current_step
                    ? detail.status === "done"
                      ? "ok"
                      : detail.status
                    : "pending")
              const label = stepDisplayLabel(step, i)
              const stepRunId = detail.step_run_ids?.[String(i)] ?? matchedResult?.run_id ?? undefined
              const attempts = detail.step_attempts?.[String(i)] ?? []
              return (
              <li key={i} className="flex items-start gap-2 rounded-md border p-2 text-sm">
                <StepIcon status={stepStatus} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="font-mono text-[13px]">
                      {i + 1}. {label} — {stepStatus}
                      {(() => {
                        const effStep = detail.effective_steps?.[i]
                        const mode = effStep ? effectiveExecutionMode(effStep) : defaultExecutionMode(step.kind)
                        return (
                          <span
                            title={mode === "parallel" ? "Ran concurrently across worktrees" : "Ran one worktree at a time"}
                            className={mode === "parallel"
                              ? "ml-2 rounded-full bg-primary px-2 py-0.5 font-mono text-[11px] font-medium text-primary-foreground"
                              : "ml-2 rounded-full border px-2 py-0.5 font-mono text-[11px] text-muted-foreground"}
                          >
                            {mode === "parallel" ? "∥ parallel" : "→ sequential"}
                          </span>
                        )
                      })()}
                    </p>
                    <div className="flex items-center gap-2">
                      {canRecover ? (
                        <Button
                          variant="ghost"
                          size="xs"
                          disabled={resumeDisabled}
                          onClick={() => void handleResume(i)}
                          title={`Resume flow from step ${i + 1} (${label})`}
                        >
                          Resume here
                        </Button>
                      ) : null}
                      {stepRunId ? (
                        <Link
                          to={`/runs/${encodeURIComponent(stepRunId)}`}
                          className="font-mono text-xs text-primary underline-offset-2 hover:underline"
                        >
                          Run {stepRunId}
                        </Link>
                      ) : null}
                    </div>
                  </div>
                  {attempts.length > 1 ? (
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                      <span>Attempts:</span>
                      {attempts.map((a) => (
                        <Link
                          key={a.run_id}
                          to={`/runs/${encodeURIComponent(a.run_id)}`}
                          className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[11px] hover:bg-muted"
                          title={[a.state, a.failure_phase ? `phase: ${a.failure_phase}` : "", a.retry_of_run_id ? `retry of ${a.retry_of_run_id}` : "", a.continued_from_run_id ? `continued from ${a.continued_from_run_id}` : ""].filter(Boolean).join(" · ")}
                        >
                          <span>#{a.attempt_number} ({a.run_id})</span>
                          <span className="text-[10px] opacity-80">{a.state}</span>
                          {a.failure_phase ? (
                            <span className="rounded bg-muted px-1 text-[10px]">{a.failure_phase}</span>
                          ) : null}
                          {a.retry_of_run_id ? (
                            <span className="text-[10px] opacity-80">retry of {a.retry_of_run_id}</span>
                          ) : a.continued_from_run_id ? (
                            <span className="text-[10px] opacity-80">cont. {a.continued_from_run_id}</span>
                          ) : null}
                        </Link>
                      ))}
                    </div>
                  ) : null}
                  {matchedResult?.detail ? (
                    <p className="truncate text-muted-foreground" title={matchedResult.detail}>
                      {matchedResult.detail}
                    </p>
                  ) : null}
                </div>
              </li>
              )
            })}
            {detailSteps.length === 0 ? (
              <li className="text-sm text-muted-foreground">No steps executed yet.</li>
            ) : null}
          </ol>
          {hookAttempts.length > 0 ? (
            <div className="mt-3 space-y-1.5">
              <p className="text-xs font-medium text-muted-foreground">Hooks</p>
              {hookAttempts.map(({ phase, list }) => (
                <div key={phase} className="flex flex-wrap items-center gap-1.5 rounded-md border p-2 text-xs">
                  <span className="font-mono">{phase}</span>
                  {list.map((a) => (
                    <Link
                      key={a.run_id}
                      to={`/runs/${encodeURIComponent(a.run_id)}`}
                      className="rounded border px-1.5 py-0.5 font-mono text-[11px] hover:bg-muted"
                      title={a.failure_phase ? `${a.state} · ${a.failure_phase}` : a.state}
                    >
                      #{a.attempt_number} ({a.run_id})
                    </Link>
                  ))}
                </div>
              ))}
            </div>
          ) : null}
          {detail.repo_snapshot?.repo ? (
            <p className="text-sm text-muted-foreground">
              Repo snapshot: <span className="font-mono text-[13px]">{detail.repo_snapshot.repo}</span>
            </p>
          ) : null}
        </ActionDialog>
        )
      })() : null}
    </div>
  )
}
