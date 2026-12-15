import { useEffect, useMemo, useRef, useState } from "react"
import { Link, useNavigate, useParams } from "react-router-dom"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { ArrowLeft, Ban, Copy, ExternalLink, Redo, SquareTerminal } from "@/components/ui/icon"
import { PageHeader } from "@/components/PageHeader"
import { RunStateBadge } from "@/components/StateBadge"
import { ErrorState, errorText } from "@/components/StatusFeedback"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { mergeLines, useRunEvents } from "@/hooks/useRunEvents"
import { api, type CreateRunInput, type RunDetail as RunDetailData, type RunLine } from "@/lib/api"
import { hasAcpStructuredEvents } from "@/lib/harness"
import { useConfirm } from "@/lib/confirm"
import { queryKeys, useCancelRun, useCreateRun, useRun } from "@/lib/queries"
import { copyToClipboard, formatCostUsd, formatDurationMs, formatTokens, relativeTime, shellJoin, shortId } from "@/lib/format"
import { annotateValidationLines, buildRerunArgs, commandAction, commandLabel, logLineClassName, needsConfirm, runKind } from "@/lib/runs"
import { RunResumeActions } from "@/components/RunActions"
import { AcpTranscript } from "@/components/AcpTranscript"
import { SpawnedWorkersCard } from "@/components/SpawnedWorkersCard"
import { GmdSummaryCard } from "@/components/GmdSummaryCard"
import { QuestionCard } from "@/components/QuestionCard"
import { Badge } from "@/components/ui/badge"

function LogViewer({
  lines,
  connected,
  terminal,
}: {
  lines: RunLine[]
  connected: boolean
  terminal: boolean
}) {
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const programmaticRef = useRef(false)
  const [follow, setFollow] = useState(true)

  useEffect(() => {
    if (!follow) return
    const el = scrollRef.current
    if (!el) return
    programmaticRef.current = true
    el.scrollTop = el.scrollHeight
    window.requestAnimationFrame(() => {
      programmaticRef.current = false
    })
  }, [lines, follow])

  function handleScroll() {
    if (programmaticRef.current) return
    const el = scrollRef.current
    if (!el) return
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    if (distance > 48) setFollow(false)
  }

  return (
    <div className="log-shell overflow-hidden rounded-lg border">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 px-3 py-2 text-xs">
        <span className="flex items-center gap-1.5 text-white/70">
          <span
            aria-hidden
            className={
              connected
                ? "inline-block size-2 rounded-full bg-emerald-400 animate-pulse"
                : terminal
                  ? "inline-block size-2 rounded-full bg-white/30"
                  : "inline-block size-2 rounded-full bg-amber-400"
            }
          />
          {connected ? "Live" : terminal ? "Finished" : "Connecting…"}
        </span>
        <span className="flex items-center gap-4">
          <span className="text-white/50">{lines.length} lines</span>
          <label className="flex items-center gap-2 text-white/80">
            <Checkbox
              checked={follow}
              onCheckedChange={(v) => setFollow(v === true)}
              aria-label="Follow output"
            />
            Follow output
          </label>
        </span>
      </div>
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="log-scroll h-[60vh] overflow-auto px-3 py-2.5 font-mono text-[12.5px] leading-relaxed"
      >
        {lines.length === 0 ? (
          <p className="text-white/40">Waiting for output…</p>
        ) : (
          annotateValidationLines(lines).map(({ line, inValidation }) => (
            <div key={line.seq} className={logLineClassName(line, { inValidation })}>
              {line.text || "\u00a0"}
            </div>
          ))
        )}
      </div>
    </div>
  )
}
/** Copy the full cd-prefixed harness command parsed from the log, plus a
 * "Start in terminal" button executing that same command (mirrors the
 * "Resume in terminal" button: same enabled/disabled state, backend
 * re-parses the run log so the tooltip stays the exact command). */
function RunHarnessCommandAction({ runId, lines }: { runId: string; lines: RunLine[] }) {
  const startTerminal = useMutation({ mutationFn: (id: string) => api.startTerminal(id) })
  const cmd = useMemo(() => {
    // The CLI preview embeds the prompt as one shlex-quoted argv element;
    // prompts contain newlines, so run.append's splitlines() breaks the
    // logged command across lines. Rejoin continuation lines (indented or
    // quote-unbalanced) until quotes balance. Scan from the end: the last
    // harness command is the runnable one — earlier matches may be stale
    // previews while intermediate output (e.g. "working...") follows.
    let start = -1
    for (let i = lines.length - 1; i >= 0; i--) {
      if (/harness command:\s*\S/.test(lines[i]?.text ?? "")) {
        start = i
        break
      }
    }
    if (start < 0) return ""
    const first = (lines[start]?.text ?? "").replace(/^.*harness command:\s*/, "")
    let cmd = first.trimEnd()
    const unbalanced = (s: string) => (s.match(/'/g) ?? []).length % 2 === 1
    for (let i = start + 1; i < lines.length && unbalanced(cmd); i++) {
      cmd += `\n${lines[i]?.text ?? ""}`
    }
    return cmd.trim()
  }, [lines])
  const hasCmd = Boolean(cmd)
  const start = () => {
    void startTerminal
      .mutateAsync(runId)
      .then(() => toast.success("Terminal opened on the harness command"))
      .catch((err: unknown) => toast.error(errorText(err)))
  }
  const copy = () => {
    void copyToClipboard(cmd)
      .then(() => toast.success("Harness command copied"))
      .catch((err: unknown) => toast.error(errorText(err)))
  }
  return (
    <div className="inline-flex items-stretch" role="group" aria-label="Harness command">
      <Button
        variant="outline"
        size="sm"
        title={cmd || "Start in terminal (nothing to start yet)"}
        disabled={!hasCmd || startTerminal.isPending}
        onClick={start}
        className="rounded-r-none"
      >
        <SquareTerminal aria-hidden /> Start in terminal
      </Button>
      <Button
        variant="outline"
        size="sm"
        title={cmd || "Copy harness command (nothing to copy yet)"}
        disabled={!hasCmd}
        onClick={copy}
        className="rounded-l-none border-l-0"
      >
        <Copy aria-hidden /> Copy
      </Button>
    </div>
  )
}
export function RunDetail() {
  const { runId = "" } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const confirm = useConfirm()
  const cancel = useCancelRun()
  const createRun = useCreateRun()
  const runQ = useRun(runId)

  const sse = useRunEvents(runId || null, {
    initialLines: runQ.data?.lines,
  })

  // SSE state wins (fresher); the polled detail seeds lines and flags.
  const state = sse.state ?? runQ.data?.state ?? null
  const exitCode = sse.exitCode ?? runQ.data?.exit_code ?? null
  const lines = useMemo(
    () => mergeLines(sse.lines, runQ.data?.lines),
    [sse.lines, runQ.data?.lines],
  )
  const hasAcp = useMemo(() => hasAcpStructuredEvents(lines), [lines])
  const [viewMode, setViewMode] = useState<"structured" | "raw">("structured")
  const [finishedAt, setFinishedAt] = useState<number | null>(null)
  const wasRunningRef = useRef(false)
  useEffect(() => {
    setFinishedAt(null)
    wasRunningRef.current = false
  }, [runId])
  // A terminal SSE event updates the cached run so lists stay in sync.
  useEffect(() => {
    if (!sse.state || !runId) return
    if (sse.state === "running") {
      wasRunningRef.current = true
    } else if (wasRunningRef.current) {
      setFinishedAt((prev) => prev ?? Math.floor(Date.now() / 1000))
    }
    qc.setQueryData<RunDetailData>(queryKeys.run(runId), (prev) =>
      prev
        ? {
            ...prev,
            state: sse.state!,
            exit_code: sse.exitCode,
          }
        : prev,
    )
    void qc.invalidateQueries({ queryKey: queryKeys.runs })
    if (sse.state !== "running") {
      void qc.invalidateQueries({ queryKey: queryKeys.run(runId) })
    }
  }, [sse.state, sse.exitCode, runId, qc])

  async function handleCancel() {
    try {
      const res = await cancel.mutateAsync(runId)
      if (res.state === "failed") {
        // Nothing was running: the server closed the stuck row instead.
        toast.info("Run was no longer running — closed it")
      } else {
        toast.success("Cancellation signalled (SIGTERM to the process group)")
      }
    } catch (err) {
      const msg = errorText(err)
      if (msg.includes("409")) toast.info("Run already finished")
      else toast.error(msg)
    }
  }

  async function handleRerun() {
    const run = runQ.data
    if (!run) return
    const args = buildRerunArgs(run.command, run.args, lines)
    const addedFresh =
      !run.args.includes("--fresh") && args.includes("--fresh")
    const destructive = needsConfirm(run.command, args)
    if (destructive) {
      const ok = await confirm({
        action: commandAction(run.command, args),
        title: `Re-run ${commandLabel(run.command)}${run.target ? ` (${run.target})` : ""}`,
        description: addedFresh
          ? "Same command and arguments as the original run, with --fresh added to start a new run on the new chain."
          : "Same command and arguments as the original run.",
        destructive: true,
        confirmLabel: "Re-run",
        details: [
          { label: "Command", value: run.command, mono: true },
          { label: "Args", value: shellJoin(args), mono: true },
        ],
      })
      if (!ok) return
    }
    try {
      const { run_id } = await createRun.mutateAsync({
        command: run.command as CreateRunInput["command"],
        args,
        confirm: destructive ? true : undefined,
      })
      toast.success("Re-run started")
      navigate(`/runs/${run_id}`)
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  if (runQ.isPending) {
    return (
      <div>
        <PageHeader title="Run" description="Loading run…" />
        <Card>
          <CardContent className="py-10 text-center text-sm text-muted-foreground">
            Loading run {shortId(runId)}…
          </CardContent>
        </Card>
      </div>
    )
  }

  if (runQ.isError || !runQ.data) {
    return (
      <div>
        <PageHeader title="Run" description="The run could not be loaded." />
        <ErrorState error={runQ.error} onRetry={() => void runQ.refetch()} />
      </div>
    )
  }

  const run = runQ.data
  const isRunning = state === "running"
  const isNeedsInput = state === "needs_input"
  const willAddFresh =
    isNeedsInput &&
    !run.args.includes("--fresh") &&
    buildRerunArgs(run.command, run.args, lines).includes("--fresh")
  const terminal = state !== null && state !== "running"
  const safeChatUrl =
    run.chat_url && /^https?:\/\//i.test(run.chat_url) ? run.chat_url : null

  return (
    <div>
      <PageHeader
        title={`Run ${shortId(runId)}`}
        description={`${runKind(run.command, run.args, run.session_type)} · started ${relativeTime(run.created)} · target ${run.target}`}
        actions={
          <>
            <Button variant="ghost" size="sm" asChild>
              <Link to={`/runs?tab=runs&target=${encodeURIComponent(run.target)}`}>
                <ArrowLeft aria-hidden /> Same worktree runs
              </Link>
            </Button>
            <Button variant="ghost" size="sm" asChild>
              <Link to="/runs?tab=runs">
                <ArrowLeft aria-hidden /> All runs
              </Link>
            </Button>
            {safeChatUrl ? (
              <Button variant="outline" size="sm" asChild>
                <a href={safeChatUrl} target="_blank" rel="noopener noreferrer">
                  <ExternalLink aria-hidden /> Open in Gemini Web
                </a>
              </Button>
            ) : null}
            {run.session_file ? (
              <RunResumeActions
                runId={run.id}
                worktree={run.worktree}
                sessionFile={run.session_file}
                transcriptReady={run.transcript_ready}
                harnessName={run.harness_name}
                resumeCommand={run.resume_command}
                variant="outline"
              />
            ) : null}
            <RunHarnessCommandAction runId={run.id} lines={lines} />
            {isRunning ? (
              <Button
                variant="destructive"
                size="sm"
                onClick={() => void handleCancel()}
                disabled={cancel.isPending}
              >
                <Ban aria-hidden /> Cancel
              </Button>
            ) : null}
            {isNeedsInput ? (
              <Button size="sm" onClick={() => void handleRerun()}>
                <Redo aria-hidden /> Re-run
              </Button>
            ) : null}
          </>
        }
      />

      <div className="mb-4 flex flex-wrap items-center gap-3">
        {state ? <RunStateBadge state={state} /> : null}
        <Badge>{runKind(run.command, run.args, run.session_type)}</Badge>
        {formatDurationMs(run.duration_ms) ? (
          <Badge variant="secondary" className="font-mono">
            {formatDurationMs(run.duration_ms)}
          </Badge>
        ) : null}
        {run.model_id ? (
          <Badge variant="outline" className="font-mono">
            {run.model_id}
            {run.effort ? ` (${run.effort})` : ""}
          </Badge>
        ) : run.effort ? (
          <Badge variant="outline" className="font-mono">
            {run.effort}
          </Badge>
        ) : null}
        {run.input_tokens != null || run.output_tokens != null || run.cost_usd != null ? (
          <Badge
            variant="secondary"
            className="font-mono"
            title={[
              run.input_tokens != null ? `in: ${run.input_tokens.toLocaleString()}` : "",
              run.output_tokens != null ? `out: ${run.output_tokens.toLocaleString()}` : "",
              run.cached_tokens != null ? `cached: ${run.cached_tokens.toLocaleString()}` : "",
            ]
              .filter(Boolean)
              .join(" · ")}
          >
            {[
              run.input_tokens != null || run.output_tokens != null
                ? `${formatTokens((run.input_tokens ?? 0) + (run.output_tokens ?? 0))} tok`
                : "",
              formatCostUsd(run.cost_usd),
            ]
              .filter(Boolean)
              .join(" · ")}
          </Badge>
        ) : null}
        <span className="text-sm text-muted-foreground">
          exit code: <span className="font-mono">{exitCode ?? "—"}</span>
        </span>
        <span className="font-mono text-[13px] text-muted-foreground">
          workagent {shellJoin([run.command, ...run.args])}
        </span>
        {run.session_file ? (
          <span
            className="max-w-full truncate font-mono text-[13px] text-muted-foreground"
            title={run.session_file}
          >
            transcript: {run.session_file}
          </span>
        ) : null}
        {run.truncated ? (
          <span className="rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-xs text-amber-700 dark:text-amber-300">
            earliest output truncated (showing latest lines)
          </span>
        ) : null}
      </div>

      {isNeedsInput ? (
        <Card className="mb-4 border-amber-500/40">
          <CardHeader>
            <CardTitle className="text-base">Needs input</CardTitle>
            <CardDescription>
              The command exited with code 2 — usually an unparseable ref, no
              linked state, a missing flag, or a --force-required conflict.
              Check the captured output below, then re-run with the same
              arguments
              {willAddFresh
                ? " (--fresh will be added automatically to start a new run on the new chain)"
                : ""}
              .
            </CardDescription>
          </CardHeader>
        </Card>
      ) : null}

      {run.pending_question ? (
        <QuestionCard runId={run.id} question={run.pending_question} />
      ) : null}

      {run.gmd_result ? <GmdSummaryCard result={run.gmd_result} /> : null}

      {hasAcp ? (
        <div className="mb-2 flex items-center gap-1" role="tablist" aria-label="Log view mode">
          <Button
            size="sm"
            variant={viewMode === "structured" ? "default" : "outline"}
            role="tab"
            aria-selected={viewMode === "structured"}
            onClick={() => setViewMode("structured")}
          >
            Structured
          </Button>
          <Button
            size="sm"
            variant={viewMode === "raw" ? "default" : "outline"}
            role="tab"
            aria-selected={viewMode === "raw"}
            onClick={() => setViewMode("raw")}
          >
            Raw
          </Button>
        </div>
      ) : null}

      {hasAcp && viewMode === "structured" ? (
        <AcpTranscript
          lines={lines}
          spawnedRuns={run.spawned_runs}
          runMeta={{
            created: run.created,
            finished: run.finished ?? finishedAt,
            state,
            args: run.args,
          }}
        />
      ) : (
        <div className="space-y-3">
          {run.spawned_runs && run.spawned_runs.length > 0 ? (
            <SpawnedWorkersCard workers={run.spawned_runs} />
          ) : null}
          <LogViewer lines={lines} connected={sse.connected} terminal={terminal} />
        </div>
      )}

      <p className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground">
        <SquareTerminal className="size-3.5" aria-hidden />
        Log via SSE (/api/runs/{runId}/events) — reconnects resume with
        Last-Event-ID; ANSI is stripped server-side.
      </p>
    </div>
  )
}
