import { useMemo, useState } from "react"
import { Link } from "react-router-dom"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { ChevronDown, Copy, FolderOpen, Rocket, SquareTerminal, Workflow, Zap } from "@/components/ui/icon"
import type { WorktreeEntry } from "@/lib/api"
import { prLabel, prUrl } from "@/lib/api"
import { queryKeys, useConfig } from "@/lib/queries"
import { getHarnessInfo, isBareTerminalSupported, resolveEffectiveHarness } from "@/lib/harness"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import {
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { CiBadge } from "@/components/StateBadge"
import { CopyCell } from "@/components/CopyCell"
import { ReviewsCell } from "@/components/StatusCells"
import { ActionsMenu } from "@/components/ActionsMenu"
import { HarnessPicker } from "@/components/HarnessPicker"
import { WorktreeFeedbackTimeline } from "@/components/WorktreeFeedbackTimeline"
import { WorktreeWatcherOverrides } from "@/components/WorktreeWatcherOverrides"
import { ProdtestPlanViewer } from "@/components/ProdtestPlanViewer"
import { copyToClipboard } from "@/lib/format"
import { errorText } from "@/components/StatusFeedback"
/** Editable subset rendered in edit mode; strings are trimmed by the caller. */
export interface WorktreeDetailDraft {
  branch: string
  worktree: string
  repo: string
  pr: string
}

export type WorktreeDetailMode = "view" | "edit"

/**
 * Detail card for one worktree entry. View mode shows text; edit mode binds
 * Inputs to a local draft and calls `onSave(draft)` (Save) / `onClose()`
 * (Cancel). Field names follow `StatusTable.tsx` / `WorktreeEntry`.
 */
export function WorktreeDetail({
  entry,
  worktreeKey,
  mode,
  onSave,
  onClose,
  onOpenWorktree,
  onOpenRun,
  onOpenFlows,
  onAdhoc,
  onCleanup,
  rowActions,
  networkExposed = false,
}: {
  entry: WorktreeEntry
  worktreeKey?: string
  mode: WorktreeDetailMode
  onSave: (draft: WorktreeDetailDraft) => void
  onClose: () => void
  onOpenWorktree?: (key: string) => void
  onOpenRun?: (key: string) => void
  /** Navigate to the Flows page filtered to this worktree. */
  onOpenFlows?: (key: string) => void
  /** Navigate to Launch adhoc tab prefilled with this worktree. */
  onAdhoc?: (key: string) => void
  /** Open the Cleanup confirmation dialog for this worktree. */
  onCleanup?: (key: string) => void
  /** Row actions rendered as the dialog "Actions" row (Sync/Review/Fix/…); omitted in edit mode. */
  rowActions?: React.ReactNode
  networkExposed?: boolean
}) {
  // ActionsMenu takes the Dashboard selection set; scope it to this worktree.
  const scoped = useMemo(
    () => new Set(worktreeKey ? [worktreeKey] : []),
    [worktreeKey],
  )
  // Bare-harness + prodtest terminal launches: the backend precreates the
  // run row with its transcript path, spawns the terminal, and records the
  // invocation so the StatusTable overlay re-run path finds it like other
  // harness modes.
  const qc = useQueryClient()
  const [terminalHarness, setTerminalHarness] = useState("")
  const { data: cfg } = useConfig()
  const bareTerminalSupported = isBareTerminalSupported(cfg, terminalHarness)
  const terminalHarnessLabel = getHarnessInfo(cfg, terminalHarness)?.label ?? resolveEffectiveHarness(cfg, terminalHarness)
  const [terminalModel, setTerminalModel] = useState("")
  const [terminalEffort, setTerminalEffort] = useState("")
  const [pendingMode, setPendingMode] = useState<"harness" | "prodtest" | null>(null)
  const [viewTab, setViewTab] = useState<"overview" | "prodtest">("overview")
  const prodtestIssueKey = entry.prodtest_detail?.issue_key ?? null
  const launchTerminal = useMutation({
    mutationFn: async (mmode: "harness" | "prodtest") => {
      const res = await fetch(`/api/worktrees/${encodeURIComponent(worktreeKey ?? "")}/terminal`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: mmode,
          ...(terminalHarness ? { harness: terminalHarness } : {}),
          ...(terminalModel.trim() ? { model: terminalModel.trim() } : {}),
          ...(terminalEffort.trim() ? { effort: terminalEffort.trim() } : {}),
        }),
      })
      if (!res.ok) throw new Error(`terminal launch failed: ${res.status}`)
      return res.json() as Promise<{ id: number | null; session_file: string; worktree: string; mode: string }>
    },
    onSuccess: () => {
      toast.success("Terminal opened")
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
      void qc.invalidateQueries({ queryKey: queryKeys.statusAll })
    },
    onError: (err: unknown) => toast.error(errorText(err)),
  })
  const launchMode = (mmode: "harness" | "prodtest") => {
    setPendingMode(mmode)
    launchTerminal.mutate(mmode, { onSettled: () => setPendingMode(null) })
  }
  const [draft, setDraft] = useState<WorktreeDetailDraft>(() => ({
    branch: entry.branch ?? "",
    worktree: entry.worktree ?? "",
    repo: entry.repo ?? "",
    pr: entry.pr ?? "",
  }))

  const update = (field: keyof WorktreeDetailDraft, value: string) =>
    setDraft((d) => ({ ...d, [field]: value }))

  if (mode === "edit") {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="font-mono text-[13px]">{entry.branch ?? "—"}</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label htmlFor="wd-branch">Branch</Label>
              <Input
                id="wd-branch"
                value={draft.branch}
                onChange={(e) => update("branch", e.target.value)}
                placeholder="main"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="wd-worktree">Worktree</Label>
              <Input
                id="wd-worktree"
                value={draft.worktree}
                onChange={(e) => update("worktree", e.target.value)}
                placeholder="/path/to/worktree"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="wd-repo">Repo</Label>
              <Input
                id="wd-repo"
                value={draft.repo}
                onChange={(e) => update("repo", e.target.value)}
                placeholder="owner/repo"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="wd-pr">PR / MR URL</Label>
              <Input
                id="wd-pr"
                value={draft.pr}
                onChange={(e) => update("pr", e.target.value)}
                placeholder="https://…"
              />
            </div>
          </div>
        </CardContent>
        <CardFooter className="justify-end gap-2">
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => onSave(draft)}>Save</Button>
        </CardFooter>
      </Card>
    )
  }

  const cardTitle = entry.pr_detail?.title?.trim() || entry.branch || "—"

  return (
    <Card>
      <CardHeader className="min-w-0 overflow-hidden">
        <div className="flex min-w-0 items-center justify-between gap-2 overflow-hidden">
          <CardTitle className="min-w-0 flex-1 truncate overflow-hidden font-mono text-[13px]" title={cardTitle}>{cardTitle}</CardTitle>
          {worktreeKey && prodtestIssueKey ? (
            <div className="flex shrink-0 items-center gap-1" role="tablist" aria-label="Worktree inspector">
              <Button
                type="button"
                role="tab"
                aria-selected={viewTab === "overview"}
                size="sm"
                variant={viewTab === "overview" ? "default" : "ghost"}
                onClick={() => setViewTab("overview")}
              >
                Overview
              </Button>
              <Button
                type="button"
                role="tab"
                aria-selected={viewTab === "prodtest"}
                size="sm"
                variant={viewTab === "prodtest" ? "default" : "ghost"}
                onClick={() => setViewTab("prodtest")}
              >
                Prodtest
              </Button>
            </div>
          ) : null}
        </div>
      </CardHeader>
      <CardContent>
        {viewTab === "prodtest" && prodtestIssueKey ? (
          <ProdtestPlanViewer issueKey={prodtestIssueKey} />
        ) : (
        <>
        <dl className="space-y-1.5 text-sm">
          <div className="flex items-baseline gap-2">
            <dt className="w-16 shrink-0 text-xs text-muted-foreground">Branch</dt>
            <dd className="min-w-0 flex-1 font-mono text-[13px]">
              <CopyCell text={entry.branch} />
            </dd>
          </div>
          {entry.harness ? (
            <div className="flex items-baseline gap-2">
              <dt className="w-16 shrink-0 text-xs text-muted-foreground">Harness</dt>
              <dd className="min-w-0 flex-1 font-mono text-[13px] text-muted-foreground">
                <CopyCell text={entry.harness}
                  title={entry.harness.startsWith("terminal ")
                    ? "terminal agent (pid) — stoppable from the Dashboard row"
                    : "live harness (name, pid)"} />
              </dd>
            </div>
          ) : null}
          <div className="flex items-baseline gap-2">
            <dt className="w-16 shrink-0 text-xs text-muted-foreground">Path</dt>
            <dd className="min-w-0 flex-1 font-mono text-[13px]">
              <CopyCell text={entry.worktree} />
            </dd>
          </div>
          <div className="flex items-baseline gap-2">
            <dt className="w-16 shrink-0 text-xs text-muted-foreground">Repo</dt>
            <dd className="min-w-0 flex-1 font-mono text-[13px]">
              <CopyCell text={entry.repo} />
            </dd>
          </div>
          <div className="flex items-baseline gap-2">
            <dt className="w-16 shrink-0 text-xs text-muted-foreground">PR</dt>
            <dd className="min-w-0 truncate">
              {prUrl(entry) ? (
                <a
                  href={prUrl(entry)}
                  target="_blank"
                  rel="noreferrer"
                  className="underline-offset-2 hover:underline"
                  title={prUrl(entry)}
                >
                  {prLabel(prUrl(entry))}
                </a>
              ) : (
                <span className="text-muted-foreground">—</span>
              )}
            </dd>
          </div>
          <div className="flex items-baseline gap-2">
            <dt className="w-16 shrink-0 text-xs text-muted-foreground">CI</dt>
            <dd>
              <CiBadge ci={entry.ci} ciUrl={entry.ci_url} prUrl={prUrl(entry)} />
            </dd>
          </div>
          {rowActions ? (
            <div className="flex items-baseline gap-2">
              <dt className="w-16 shrink-0 text-xs text-muted-foreground">Actions</dt>
              <dd className="min-w-0 flex-1">
                <div className="[&_button]:size-8">{rowActions}</div>
              </dd>
            </div>
          ) : null}
          {entry.reviews_detail ? (
            <div className="flex items-baseline gap-2">
              <dt className="w-16 shrink-0 text-xs text-muted-foreground">Reviews</dt>
              <dd>
                <ReviewsCell entry={entry} />
              </dd>
            </div>
          ) : null}
        </dl>
        {worktreeKey ? (
          <div className="mt-4 space-y-3">
            <WorktreeWatcherOverrides worktreeKey={worktreeKey} />
            <WorktreeFeedbackTimeline
              worktreeKey={worktreeKey}
              entry={entry}
              onCleanup={onCleanup ? () => onCleanup(worktreeKey) : undefined}
            />
          </div>
        ) : null}
        </>
        )}
      </CardContent>
      <CardFooter className="flex flex-col items-stretch gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {worktreeKey ? (
            <Button variant="default" size="sm" asChild>
              <Link to={`/worktrees/${encodeURIComponent(worktreeKey)}`}>
                Open Workspace
              </Link>
            </Button>
          ) : null}
          {worktreeKey && onOpenRun ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => onOpenRun(worktreeKey)}
            >
              <Rocket aria-hidden className="size-4" />
              Runs
            </Button>
          ) : null}
          {worktreeKey && onOpenFlows ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => onOpenFlows(worktreeKey)}
            >
              <Workflow aria-hidden className="size-4" />
              Flows
            </Button>
          ) : null}
          {worktreeKey && onOpenWorktree ? (
            <Button
              variant="outline"
              size="sm"
              aria-label={
                networkExposed
                  ? `Cannot open ${worktreeKey}: disabled while the server is network-exposed`
                  : `Open worktree folder of ${worktreeKey}`
              }
              title={
                networkExposed
                  ? `Cannot open ${worktreeKey}: disabled while the server is network-exposed`
                  : `Open worktree folder of ${worktreeKey}`
              }
              disabled={networkExposed}
              onClick={() => onOpenWorktree(worktreeKey)}
            >
              <FolderOpen aria-hidden className="size-4" />
              Open
            </Button>
          ) : null}
          <Button
            variant="outline"
            size="sm"
            aria-label={entry.worktree ? `Copy worktree path ${entry.worktree}` : "Nothing to copy"}
            title={entry.worktree ? `Copy worktree path ${entry.worktree}` : "Nothing to copy"}
            disabled={!entry.worktree?.trim()}
            onClick={() => {
              void copyToClipboard(entry.worktree ?? "")
                .then(() => toast.success("Worktree path copied"))
                .catch((err: unknown) => toast.error(errorText(err)))
            }}
          >
            <Copy aria-hidden className="size-4" />
            Path
          </Button>
          <Button variant="outline" size="sm" className="ml-auto" onClick={onClose}>
            Close
          </Button>
        </div>
        {worktreeKey ? (
          <div className="flex flex-wrap items-center gap-2 border-t border-border/60 pt-2">
            {onAdhoc ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => onAdhoc(worktreeKey)}
                title={`Run adhoc prompt on ${worktreeKey}`}
              >
                <Zap aria-hidden className="size-4" />
                Adhoc Prompt
              </Button>
            ) : null}
            <ActionsMenu selected={scoped} compact />
            <Popover>
              <PopoverTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  title={
                    networkExposed
                      ? "Terminal launches are disabled while the server is network-exposed"
                      : "Launch harness or prodtest in OS terminal"
                  }
                >
                  <SquareTerminal aria-hidden className="size-4" />
                  Terminal
                  <ChevronDown aria-hidden className="size-3.5 opacity-70" />
                </Button>
              </PopoverTrigger>
              <PopoverContent className="w-72 space-y-3 p-3" align="start">
                <HarnessPicker
                  idPrefix="wd-terminal"
                  compact
                  allowDefault
                  harness={terminalHarness}
                  model={terminalModel}
                  effort={terminalEffort}
                  onHarnessChange={(v) => { setTerminalHarness(v); setTerminalModel(""); setTerminalEffort("") }}
                  onModelChange={setTerminalModel}
                  onEffortChange={setTerminalEffort}
                />
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={launchTerminal.isPending || networkExposed || !bareTerminalSupported}
                    title={
                      !bareTerminalSupported
                        ? `Not supported by ${terminalHarnessLabel}`
                        : "Open a bare AI harness in the OS terminal (no initial prompt)"
                    }
                    onClick={() => launchMode("harness")}
                  >
                    <SquareTerminal aria-hidden className="size-4" />
                    {pendingMode === "harness" && launchTerminal.isPending ? "Opening…" : "Harness"}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={launchTerminal.isPending || networkExposed || !bareTerminalSupported}
                    title={
                      !bareTerminalSupported
                        ? `Not supported by ${terminalHarnessLabel}`
                        : "Run the prod test plan in the OS terminal"
                    }
                    onClick={() => launchMode("prodtest")}
                  >
                    <SquareTerminal aria-hidden className="size-4" />
                    {pendingMode === "prodtest" && launchTerminal.isPending ? "Opening…" : "ProdTest"}
                  </Button>
                </div>
                {networkExposed ? (
                  <p className="text-xs text-muted-foreground">
                    Disabled while server is network-exposed.
                  </p>
                ) : null}
              </PopoverContent>
            </Popover>
          </div>
        ) : null}
      </CardFooter>
    </Card>
  )
}
