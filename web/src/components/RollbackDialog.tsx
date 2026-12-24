import { useEffect, useRef, useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { useNavigate } from "react-router-dom"
import { toast } from "sonner"
import { AlertCircle, ChevronDown, ExternalLink, RotateCcw } from "@/components/ui/icon"
import { ActionDialog } from "@/components/LinkDialogs"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Badge } from "@/components/ui/badge"
import { errorText } from "@/components/StatusFeedback"
import { api, type Repo } from "@/lib/api"
import { queryKeys, useCreateRun, useRollbackRefs, useRollbackStatus } from "@/lib/queries"

export interface RollbackDialogProps {
  repo: Repo
  onClose: () => void
}

export function RollbackDialog({ repo, onClose }: RollbackDialogProps) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const createRun = useCreateRun()
  const mountedRef = useRef(true)
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])
  const defaultKind: "tags" | "commits" =
    repo.rollback_ref_kind === "commits" ? "commits" : "tags"
  const [kind, setKind] = useState<"tags" | "commits">(defaultKind)
  const [selectedRef, setSelectedRef] = useState("")
  const [raw, setRaw] = useState(false)
  const [rawRef, setRawRef] = useState("")
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [varOverride, setVarOverride] = useState(repo.rollback_var ?? "")
  const [workflowOverride, setWorkflowOverride] = useState(repo.rollback_workflow ?? "")
  const [wait, setWait] = useState(false)
  const [previewLines, setPreviewLines] = useState<string[] | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [submitting, setSubmitting] = useState(false)

  const refsQuery = useRollbackRefs(repo.name, kind, true)
  const statusQuery = useRollbackStatus(repo.name, true)

  const refs = refsQuery.data?.refs ?? []
  const targetRef = raw ? rawRef.trim() : (selectedRef || (refs[0]?.ref ?? ""))

  function buildArgs(dryRun: boolean): string[] {
    const args = ["apply", repo.name, targetRef]
    if (raw) args.push("--raw")
    if (varOverride.trim()) args.push("--var", varOverride.trim())
    if (workflowOverride.trim()) args.push("--workflow", workflowOverride.trim())
    if (dryRun) {
      args.push("--dry-run")
    } else {
      args.push("--yes")
      if (wait) args.push("--wait")
    }
    return args
  }

  async function handlePreview() {
    if (!targetRef || previewing) return
    setPreviewing(true)
    setPreviewError(null)
    setPreviewLines(null)
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "rollback",
        args: buildArgs(true),
        confirm: false,
      })
      const deadline = Date.now() + 30_000
      let run = await api.run(run_id)
      while (mountedRef.current && run.state === "running" && Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 300))
        if (!mountedRef.current) return
        run = await api.run(run_id)
      }
      if (!mountedRef.current) return
      const lines = (run.lines ?? []).map((l) => l.text).filter(Boolean)
      if (run.state === "succeeded") {
        setPreviewLines(lines.length > 0 ? lines : ["Dry-run preview succeeded."])
      } else {
        setPreviewError(lines.at(-1) ?? `Preview ended with status: ${run.state}`)
      }
    } catch (err) {
      if (mountedRef.current) setPreviewError(errorText(err))
    } finally {
      if (mountedRef.current) setPreviewing(false)
    }
  }

  async function handleApply() {
    if (!targetRef || submitting) return
    setSubmitting(true)
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "rollback",
        args: buildArgs(false),
        confirm: true,
      })
      void qc.invalidateQueries({ queryKey: queryKeys.rollbackStatus(repo.name) })
      toast.success(`Rollback started for ${repo.name} → ${targetRef}`, {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
      onClose()
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      if (mountedRef.current) setSubmitting(false)
    }
  }

  const statusEntries = statusQuery.data?.statuses ?? []

  return (
    <ActionDialog
      title={`Rollback ${repo.name}`}
      description={`Trigger a branchless rollback on ${repo.release_branch ?? "release branch"} via gitsmith.`}
      onClose={onClose}
      footer={
        <div className="flex w-full items-center justify-between gap-2">
          <Button
            type="button"
            variant="outline"
            disabled={!targetRef || previewing || submitting}
            onClick={() => void handlePreview()}
          >
            {previewing ? "Previewing…" : "Preview (dry-run)"}
          </Button>
          <Button
            type="button"
            variant="destructive"
            disabled={!targetRef || submitting || previewing}
            onClick={() => void handleApply()}
          >
            <RotateCcw aria-hidden />
            {submitting ? "Rolling back…" : "Rollback"}
          </Button>
        </div>
      }
    >
      <div className="grid gap-4">
        <div className="flex items-center justify-between gap-2">
          <div
            role="radiogroup"
            aria-label="Rollback target kind"
            className="flex w-fit divide-x overflow-hidden rounded-md border text-sm"
          >
            {(["tags", "commits"] as const).map((k) => (
              <Button
                key={k}
                type="button"
                variant="ghost"
                role="radio"
                aria-checked={!raw && kind === k}
                onClick={() => {
                  setRaw(false)
                  setKind(k)
                  setSelectedRef("")
                }}
                className={
                  !raw && kind === k
                    ? "bg-primary px-3 py-1.5 font-medium text-primary-foreground"
                    : "bg-transparent px-3 py-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                }
              >
                {k === "tags" ? "Tags" : "Commits"}
              </Button>
            ))}
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={raw}
              onChange={(e) => setRaw(e.target.checked)}
              aria-label="Use raw image/version tag"
            />
            <span>Raw (--raw)</span>
          </label>
        </div>

        {raw ? (
          <div className="grid gap-1.5">
            <Label htmlFor="rollback-raw-ref">Raw target ref</Label>
            <Input
              id="rollback-raw-ref"
              value={rawRef}
              onChange={(e) => setRawRef(e.target.value)}
              placeholder="e.g. 1.4.2-hotfix"
              autoComplete="off"
              spellCheck={false}
            />
          </div>
        ) : (
          <div className="grid gap-1.5">
            <Label htmlFor="rollback-ref-select">Target {kind === "tags" ? "tag" : "commit"}</Label>
            {refsQuery.isPending ? (
              <p className="text-xs text-muted-foreground">Loading {kind}…</p>
            ) : refsQuery.isError ? (
              <p role="alert" className="text-xs text-destructive">
                Failed to load {kind}: {errorText(refsQuery.error)}
              </p>
            ) : refs.length === 0 ? (
              <p className="rounded-md border border-dashed p-3 text-xs text-muted-foreground">
                No {kind} found for {repo.name}. Switch to Commits or enable Raw (--raw) to enter a tag manually.
              </p>
            ) : (
              <select
                id="rollback-ref-select"
                aria-label="Select rollback target"
                value={targetRef}
                onChange={(e) => setSelectedRef(e.target.value)}
                className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 font-mono text-sm shadow-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                {refs.map((r) => (
                  <option key={`${r.ref}-${r.sha}`} value={r.ref}>
                    {r.ref} ({r.sha.slice(0, 8)}){r.subject ? ` — ${r.subject}` : ""}
                  </option>
                ))}
              </select>
            )}
          </div>
        )}

        <div className="rounded-md border">
          <Button
            type="button"
            variant="ghost"
            className="flex h-auto w-full items-center justify-between px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground"
            onClick={() => setShowAdvanced((v) => !v)}
            aria-expanded={showAdvanced}
          >
            <span>Advanced overrides (--var, --workflow, --wait)</span>
            <ChevronDown className={showAdvanced ? "size-4 rotate-180 transition-transform" : "size-4 transition-transform"} aria-hidden />
          </Button>
          {showAdvanced ? (
            <div className="grid gap-3 border-t p-3">
              <div className="grid gap-1">
                <Label htmlFor="rollback-var">CI variable (--var)</Label>
                <Input
                  id="rollback-var"
                  value={varOverride}
                  onChange={(e) => setVarOverride(e.target.value)}
                  placeholder="ROLLBACK_VERSION"
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>
              <div className="grid gap-1">
                <Label htmlFor="rollback-workflow">Workflow (--workflow)</Label>
                <Input
                  id="rollback-workflow"
                  value={workflowOverride}
                  onChange={(e) => setWorkflowOverride(e.target.value)}
                  placeholder="rollback.yml (GitHub only)"
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={wait}
                  onChange={(e) => setWait(e.target.checked)}
                />
                <span>Wait for rollback pipeline (--wait)</span>
              </label>
            </div>
          ) : null}
        </div>

        {previewError ? (
          <div role="alert" className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span>{previewError}</span>
          </div>
        ) : null}
        {previewLines ? (
          <pre className="max-h-40 overflow-auto rounded-md border bg-muted/50 p-2 font-mono text-xs">
            {previewLines.join("\n")}
          </pre>
        ) : null}

        <div className="grid gap-2 border-t pt-3">
          <p className="text-xs font-medium text-muted-foreground">Recent rollback pipelines</p>
          {statusQuery.isPending ? (
            <p className="text-xs text-muted-foreground">Loading history…</p>
          ) : statusQuery.isError ? (
            <div role="alert" className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive">
              <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span>Failed to load rollback history: {errorText(statusQuery.error)}</span>
            </div>
          ) : statusEntries.length === 0 ? (
            <p className="text-xs text-muted-foreground">No recent rollbacks recorded.</p>
          ) : (
            <ul className="space-y-1.5 text-xs">
              {statusEntries.map((entry) => (
                <li key={String(entry.pipeline_id)} className="flex items-center justify-between gap-2 rounded border px-2.5 py-1.5">
                  <span className="flex min-w-0 items-center gap-2">
                    <Badge variant="outline" className="font-mono text-[11px]">{entry.status}</Badge>
                    <span className="truncate font-mono">{entry.rollback_version || entry.branch}</span>
                  </span>
                  {entry.web_url ? (
                    <a
                      href={entry.web_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex shrink-0 items-center gap-1 text-primary hover:underline"
                    >
                      #{entry.pipeline_id}
                      <ExternalLink className="size-3" aria-hidden />
                    </a>
                  ) : (
                    <span className="font-mono text-muted-foreground">#{entry.pipeline_id}</span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </ActionDialog>
  )
}
