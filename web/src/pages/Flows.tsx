import { useMemo, useState } from "react"
import { Link, useNavigate, useSearchParams } from "react-router-dom"
import { CheckCircle2, Circle, Loader2, Workflow, XCircle } from "@/components/ui/icon"
import { toast } from "sonner"
import { getVerbose } from "@/lib/settings"
import { PageHeader } from "@/components/PageHeader"
import { ActionDialog } from "@/components/LinkDialogs"
import { FlowStepper } from "@/components/FlowStepper"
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
import type { FlowRow } from "@/lib/api"
import { defaultExecutionMode, effectiveExecutionMode } from "@/lib/flowExecution"
import { exactDateTime, relativeDate, copyToClipboard } from "@/lib/format"
import { useCreateRun, useFlows, useStatusDeleted } from "@/lib/queries"

function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "done"
      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
      : status === "failed"
        ? "bg-red-500/15 text-red-700 dark:text-red-300"
        : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
  return <Badge className={tone}>{status}</Badge>
}

function StepIcon({ status }: { status: string }) {
  if (status === "ok") return <CheckCircle2 aria-hidden className="size-4 text-emerald-500" />
  if (status === "failed") return <XCircle aria-hidden className="size-4 text-destructive" />
  if (status === "paused") return <Circle aria-hidden className="size-4 text-amber-500" />
  if (status === "running") return <Loader2 aria-hidden className="size-4 animate-spin text-primary" />
  if (status === "skipped") return <Circle aria-hidden className="size-4 text-muted-foreground" />
  return <Circle aria-hidden className="size-4 text-muted-foreground" />
}

const DELETED_SUFFIX = " (deleted)"

function stripDeletedSuffix(label: string): string {
  return label.endsWith(DELETED_SUFFIX) ? label.slice(0, -DELETED_SUFFIX.length) : label
}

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
  const [detail, setDetail] = useState<FlowRow | null>(null)
  const [resuming, setResuming] = useState(false)
  const pausedCmd = (detail?.step_results ?? []).find((r) => r.status === "paused")?.detail ?? ""

  async function handleResumeFor(flow: FlowRow, skipStep = false) {
    if (resuming) return
    const ref = flow.worktree_ref || flow.repo_snapshot?.launch_ref || ""
    if (!ref) {
      toast.error("No worktree or launch ref to resume from")
      return
    }
    setResuming(true)
    try {
      const args = ["run", flow.template_label, ref, "--yes"]
      if (skipStep) args.push("--skip-steps", String(flow.current_step))
      const { run_id } = await createRun.mutateAsync({
        command: "flow",
        args,
        confirm: true,
      })
      toast.success(skipStep ? `Step ${flow.current_step} marked done — flow resumed` : `Flow ${flow.template_label} resumed`, {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
      setDetail(null)
      void refetch()
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setResuming(false)
    }
  }

  async function handleResume(skipStep = false) {
    if (!detail) return
    await handleResumeFor(detail, skipStep)
  }
  const allRows: FlowRow[] = useMemo(() => {
    const rows: FlowRow[] = [...(data?.flows ?? [])]
    const filtered = statusFilter ? rows.filter((f) => f.status === statusFilter) : rows
    filtered.sort((a, b) => {
      const ta = a.latest_run_at || a.modified_at || a.created_at || ""
      const tb = b.latest_run_at || b.modified_at || b.created_at || ""
      if (tb !== ta) return tb.localeCompare(ta)
      return b.id - a.id
    })
    return filtered
  }, [data, statusFilter])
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
    for (const f of allRows) {
      if (f.worktree_ref && !map.has(f.worktree_ref)) {
        map.set(f.worktree_ref, f.worktree_ref)
      }
    }
    if (worktreeFilter && !map.has(worktreeFilter)) {
      map.set(worktreeFilter, worktreeFilter)
    }
    return ["(all worktrees)", ...[...map.values()].sort()]
  }, [allWorktrees, allRows, worktreeFilter])
  const selectedWorktreeLabel = !worktreeFilter
    ? "(all worktrees)"
    : deletedWorktreeKeys.has(worktreeFilter)
      ? `${worktreeFilter}${DELETED_SUFFIX}`
      : worktreeFilter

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
              <button type="button" onClick={() => void refetch()} className="underline underline-offset-2">
                Retry
              </button>
            </p>
          ) : null}
          {allRows.length === 0 ? (
            <EmptyState
              icon={<Workflow className="size-10" aria-hidden />}
              title="No flow runs yet"
              description="Run a flow template from the Dashboard Flows dropdown or Launch — every run appears here."
            >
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
                          <button
                            type="button"
                            className="underline decoration-dotted underline-offset-2"
                            onClick={() => setDetail(f)}
                          >
                            #{f.id}
                          </button>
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
                            onResume={(flow, skip) => void handleResumeFor(flow, skip)}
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

      {detail ? (
        <ActionDialog
          title={`Flow #${detail.id} — ${detail.template_label}`}
          description={`${detail.worktree_ref || "no worktree yet"} · ${detail.status}`}
          onClose={() => setDetail(null)}
          footer={
            <>
              {detail.status === "paused" ? (
                <Button
                  size="sm"
                  onClick={() => void handleResume()}
                  disabled={resuming}
                  title={pausedCmd ? `Resume from step ${detail.current_step}: ${pausedCmd}` : "Resume from the paused step"}
                >
                  {resuming ? "Resuming…" : "Resume"}
                </Button>
              ) : null}
              {detail.status === "paused" ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleResume(true)}
                  disabled={resuming}
                  title={`Mark step ${detail.current_step} done (already finished by hand) and continue from step ${detail.current_step + 1}`}
                >
                  Skip step {detail.current_step}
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
            {(detail.step_results ?? []).map((r, i) => {
              const stepRunId = detail.step_run_ids?.[String(i)] ?? r.run_id ?? undefined
              return (
              <li key={i} className="flex items-start gap-2 rounded-md border p-2 text-sm">
                <StepIcon status={r.status} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="font-mono text-[13px]">
                      {i + 1}. {r.kind} — {r.status}
                      {(() => {
                        const effStep = detail.effective_steps?.[i]
                        const mode = effStep ? effectiveExecutionMode(effStep) : defaultExecutionMode(r.kind)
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
                    {stepRunId ? (
                      <Link
                        to={`/runs/${encodeURIComponent(stepRunId)}`}
                        className="font-mono text-xs text-primary underline-offset-2 hover:underline"
                      >
                        Run {stepRunId}
                      </Link>
                    ) : null}
                  </div>
                  {r.detail ? (
                    <p className="truncate text-muted-foreground" title={r.detail}>
                      {r.detail}
                    </p>
                  ) : null}
                </div>
              </li>
              )
            })}
            {(detail.step_results ?? []).length === 0 ? (
              <li className="text-sm text-muted-foreground">No steps executed yet.</li>
            ) : null}
          </ol>
          {detail.repo_snapshot?.repo ? (
            <p className="text-sm text-muted-foreground">
              Repo snapshot: <span className="font-mono text-[13px]">{detail.repo_snapshot.repo}</span>
            </p>
          ) : null}
        </ActionDialog>
      ) : null}
    </div>
  )
}
