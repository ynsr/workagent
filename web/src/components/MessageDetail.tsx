import { useState } from "react"
import { Link, useNavigate } from "react-router-dom"
import { toast } from "sonner"
import { ExternalLink, FileText, MessageSquare, Send } from "@/components/ui/icon"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { RunResumeActions } from "@/components/RunActions"
import { errorText } from "@/components/StatusFeedback"
import { exactDateTime, relativeDate, safeHttpUrl } from "@/lib/format"
import { useMessageRuns } from "@/lib/queries"
import { api, type MessageRow, type Run } from "@/lib/api"

function runActionLabel(run: Run): string {
  const firstArg = run.args[0]
  if (run.command === "message" && firstArg && !firstArg.startsWith("-")) {
    return `message ${firstArg}`
  }
  return run.session_type ?? (run.command || "run")
}

function stateBadgeVariant(state: Run["state"]): "default" | "secondary" | "destructive" | "outline" {
  if (state === "failed") return "destructive"
  if (state === "running") return "default"
  if (state === "succeeded") return "secondary"
  return "outline"
}

/** Expandable detail: full content, timestamps, repo list, thread-sibling link, and linked sessions. */
export function MessageDetail({ row }: { row: MessageRow }) {
  const navigate = useNavigate()
  const { data: runsData, isPending: runsPending } = useMessageRuns(row.message_id)
  const [followUpRunId, setFollowUpRunId] = useState<string | null>(null)
  const [followUpPrompt, setFollowUpPrompt] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const repos = row.repos ?? []
  const runs = runsData?.runs ?? []

  async function handleFollowUp(run: Run) {
    const prompt = followUpPrompt.trim()
    if (!prompt || submitting) return
    setSubmitting(true)
    try {
      const { run_id } = await api.followUpRun(run.id, {
        prompt,
        ...(run.harness_name ? { harness: run.harness_name } : {}),
        run_mode: "headless",
      })
      toast.success("Follow-up started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
      setFollowUpPrompt("")
      setFollowUpRunId(null)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="space-y-3">
      <div className="whitespace-pre-wrap rounded-md border bg-muted/40 p-3 text-sm">
        {row.content || <span className="text-muted-foreground">(no content)</span>}
      </div>
      <dl className="grid grid-cols-[110px_1fr] gap-x-3 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Message</dt>
        <dd className="font-mono">{row.message_id}</dd>
        <dt className="text-muted-foreground">Thread</dt>
        <dd>
          <Link className="underline" to={`/messages?thread=${encodeURIComponent(row.thread_id)}`}>
            {row.thread_id || "—"}
          </Link>
        </dd>
        <dt className="text-muted-foreground">App</dt>
        <dd>{row.app_name}</dd>
        <dt className="text-muted-foreground">Sender</dt>
        <dd>{row.sender_username || "—"}</dd>
        <dt className="text-muted-foreground">Sent</dt>
        <dd title={exactDateTime(row.ts)}>{row.ts ? relativeDate(row.ts) : "—"}</dd>
        <dt className="text-muted-foreground">Recorded</dt>
        <dd title={exactDateTime(row.added_at)}>{relativeDate(row.added_at)}</dd>
      </dl>
      <div className="flex flex-wrap gap-1">
        {repos.length === 0 ? (
          <span className="text-sm text-muted-foreground">No linked repos</span>
        ) : (
          repos.map((r) => <Badge key={r} variant="secondary">{r}</Badge>)
        )}
      </div>
      <div className="flex flex-wrap gap-1">
        {(row.related_repos ?? []).length === 0 ? (
          <span className="text-sm text-muted-foreground">No related repos</span>
        ) : (
          (row.related_repos ?? []).map((r) => <Badge key={r} variant="outline">{r}</Badge>)
        )}
      </div>
      <div className="flex flex-wrap gap-1">
        {(row.worktrees ?? []).length === 0 ? (
          <span className="text-sm text-muted-foreground">No linked worktrees</span>
        ) : (
          (row.worktrees ?? []).map((w) => <Badge key={w} variant="outline">{w}</Badge>)
        )}
      </div>

      <div className="space-y-2 rounded-md border p-3">
        <div className="flex items-center justify-between">
          <h4 className="text-sm font-medium">
            Sessions / Runs{" "}
            <Badge variant="secondary" className="ml-1">{runs.length}</Badge>
          </h4>
          {runs.length > 0 ? (
            <Link
              to={`/runs?message=${encodeURIComponent(row.message_id)}`}
              className="text-xs text-muted-foreground underline hover:text-foreground"
            >
              View all in Runs
            </Link>
          ) : null}
        </div>
        {runsPending && !runsData ? (
          <p className="text-xs text-muted-foreground">Loading sessions…</p>
        ) : runs.length === 0 ? (
          <p className="text-xs text-muted-foreground">No AI harness sessions recorded for this message yet.</p>
        ) : (
          <ul className="space-y-2">
            {runs.slice(0, 10).map((run) => {
              const workdir = run.workdir ?? run.worktree
              const createdIso = run.created ? new Date(run.created * 1000).toISOString() : ""
              const isFollowUpOpen = followUpRunId === run.id
              return (
                <li key={run.id} className="space-y-1.5 rounded-md border bg-background/60 p-2 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono font-medium">{run.id}</span>
                      <Badge variant={stateBadgeVariant(run.state)}>{run.state}</Badge>
                      <span className="text-muted-foreground">{runActionLabel(run)}</span>
                      {run.harness_name ? (
                        <Badge variant="outline" className="font-mono text-[11px]">
                          {run.harness_name}{run.model_id ? `/${run.model_id}` : ""}
                        </Badge>
                      ) : null}
                      {createdIso ? (
                        <span className="text-muted-foreground" title={exactDateTime(createdIso)}>
                          {relativeDate(createdIso)}
                        </span>
                      ) : null}
                    </div>
                    <div className="flex flex-wrap items-center gap-1">
                      <Button variant="ghost" size="sm" asChild>
                        <Link to={`/runs/${run.id}`}>
                          <FileText aria-hidden /> View transcript
                        </Link>
                      </Button>
                      {run.harness_name === "gmd" && safeHttpUrl(run.chat_url) ? (
                        <Button variant="ghost" size="sm" asChild title={safeHttpUrl(run.chat_url)!}>
                          <a href={safeHttpUrl(run.chat_url)!} target="_blank" rel="noreferrer">
                            <ExternalLink aria-hidden /> Open chat
                          </a>
                        </Button>
                      ) : workdir && run.session_file ? (
                        <RunResumeActions
                          runId={run.id}
                          worktree={workdir}
                          sessionFile={run.session_file}
                          transcriptReady={run.transcript_ready}
                          harnessName={run.harness_name}
                          resumeCommand={run.resume_command}
                          variant="icon"
                        />
                      ) : null}
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setFollowUpRunId(isFollowUpOpen ? null : run.id)
                          setFollowUpPrompt("")
                        }}
                      >
                        <MessageSquare aria-hidden /> Follow-up
                      </Button>
                    </div>
                  </div>
                  {isFollowUpOpen ? (
                    <div className="flex items-center gap-1.5 pt-1">
                      <Input
                        className="h-8 flex-1 text-xs"
                        placeholder={`Follow-up prompt continuing ${run.id}…`}
                        value={followUpPrompt}
                        onChange={(e) => setFollowUpPrompt(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && !e.shiftKey) {
                            e.preventDefault()
                            void handleFollowUp(run)
                          }
                        }}
                      />
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={!followUpPrompt.trim() || submitting}
                        onClick={() => void handleFollowUp(run)}
                      >
                        <Send aria-hidden /> Send
                      </Button>
                    </div>
                  ) : null}
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </div>
  )
}
