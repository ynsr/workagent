import { useState, type ReactNode } from "react"
import { useNavigate } from "react-router-dom"
import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { ChevronDown, Copy, SquareTerminal } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { errorText } from "@/components/StatusFeedback"
import { copyToClipboard, resumeCommand } from "@/lib/format"
import { queryKeys, useCreateRun, useResumeRun } from "@/lib/queries"
import type { RunCommand } from "@/lib/api"
import type { ConfirmDetailRow } from "@/lib/confirm"
import type { OptOutAction } from "@/lib/settings"
import { useConfirm } from "@/lib/confirm"
import { Pressable } from "@/components/ui/pressable"

/** Copy-to-clipboard with transient "Copied" feedback (replaces the three
 * ad-hoc `copied` states in CandidatesCard/Runs). */
export function useCopyFeedback(timeoutMs = 1200) {
  const [copied, setCopied] = useState(false)
  async function copy(text: string, label = "Copied") {
    try {
      await copyToClipboard(text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), timeoutMs)
      toast.success(label)
    } catch (err) {
      toast.error(errorText(err))
    }
  }
  return { copied, copy }
}

/** Resume-in-terminal + copy-resume-command buttons for a run that owns a
 * transcript (shared by the Runs table icon variant and the RunDetail
 * outline variant). */
export function RunResumeActions({
  runId,
  worktree,
  sessionFile,
  transcriptReady,
  harnessName,
  resumeCommand: serverResumeCommand,
  variant = "icon",
}: {
  runId: string
  worktree: string
  sessionFile: string
  /** Backend readiness: the stored path is a non-empty transcript on disk. */
  transcriptReady: boolean
  harnessName?: string
  resumeCommand?: string
  variant?: "icon" | "outline"
}) {
  const resumeRun = useResumeRun()
  const [menuOpen, setMenuOpen] = useState(false)
  const label = `run ${runId}`
  // The backend owns transcript creation/readiness and builds the exact
  // `resume_command`; fall back to the harness-aware shell command when absent.
  const cmd = worktree && sessionFile
    ? (serverResumeCommand?.trim() || resumeCommand(worktree, sessionFile, harnessName))
    : ""
  const icon = variant === "icon"
  const resumePending = resumeRun.isPending
  const canResume = Boolean(!resumePending && worktree && sessionFile)
  const canCopy = Boolean(canResume && transcriptReady)
  const resume = (e: React.MouseEvent) => {
    if (icon) e.preventDefault()
    const done = () => toast.success("Terminal opened on the transcript")
    const fail = (err: unknown) => toast.error(errorText(err))
    void resumeRun.mutateAsync(runId).then(done).catch(fail)
  }
  const copy = (e: React.MouseEvent) => {
    if (icon) e.preventDefault()
    setMenuOpen(false)
    void copyToClipboard(cmd)
      .then(() => toast.success("Resume command copied"))
      .catch((err: unknown) => toast.error(errorText(err)))
  }
  if (icon) {
    return (
      <div className="inline-flex items-stretch" role="group" aria-label={`Resume transcript of ${label}`}>
        <Button
          variant="ghost"
          size="icon"
          aria-label={`Resume transcript of ${label} in terminal`}
          title={cmd || `Resume ${label} in terminal (nothing to resume yet)`}
          disabled={!canResume}
          onClick={resume}
          className="size-9 rounded-r-none text-muted-foreground hover:text-foreground"
        >
          <SquareTerminal aria-hidden />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          aria-label={`Copy resume command for ${label}`}
          title={canCopy ? cmd : `No transcript on disk for ${label} yet`}
          disabled={!canCopy}
          onClick={copy}
          className="size-9 rounded-l-none border-l-0 text-muted-foreground hover:text-foreground"
        >
          <Copy aria-hidden />
        </Button>
      </div>
    )
  }
  return (
    <div className="inline-flex items-stretch" role="group" aria-label={`Resume transcript of ${label}`}>
      <Button
        variant="outline"
        size="sm"
        aria-label={`Resume transcript of ${label} in terminal`}
        title={cmd || `Resume ${label} in terminal (nothing to resume yet)`}
        disabled={!canResume}
        onClick={resume}
        className="rounded-r-none"
      >
        <SquareTerminal aria-hidden /> Resume
      </Button>
      <Popover open={menuOpen} onOpenChange={setMenuOpen}>
        <PopoverTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            aria-label={`More resume options for ${label}`}
            className="rounded-l-none border-l-0 px-2"
          >
            <ChevronDown className="size-3.5" aria-hidden />
          </Button>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-56 p-1">
          <Pressable
            type="button"
            disabled={!canCopy}
            title={canCopy ? cmd : `No transcript on disk for ${label} yet`}
            onClick={copy}
            className="flex w-full items-center gap-2 rounded-sm px-2.5 py-1.5 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground disabled:pointer-events-none disabled:opacity-50"
          >
            <Copy className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <span>Copy resume command</span>
          </Pressable>
        </PopoverContent>
      </Popover>
    </div>
  )
}

/** Confirm → createRun → success toast with "View run" → invalidate
 * links/status (shared by CandidatesCard/Launch/Dashboard/Links/RunDetail). */
export function useConfirmedRun() {
  const confirm = useConfirm()
  const createRun = useCreateRun()
  const qc = useQueryClient()
  const navigate = useNavigate()
  return async function run(input: {
    action: OptOutAction | null
    title: string
    description: string
    warning?: string
    confirmLabel: string
    details?: ConfirmDetailRow[]
    extras?: ReactNode
    ref?: string
    force?: boolean
    destructive?: boolean
    command: RunCommand
    args: string[]
    confirm?: boolean
    successLabel?: string
    successMessage?: string
    navigateToRun?: boolean
  }) {
    const ok = await confirm({
      action: input.action,
      title: input.title,
      description: input.description,
      warning: input.warning,
      confirmLabel: input.confirmLabel,
      details: input.details,
      extras: input.extras,
      ref: input.ref,
      force: input.force,
      destructive: input.destructive,
    })
    if (!ok) return null
    try {
      const { run_id } = await createRun.mutateAsync({
        command: input.command,
        args: input.args,
        confirm: input.confirm ?? true,
        ...(input.force ? { force: true } : {}),
      })
      const label = input.successMessage ?? `${input.title} ${input.successLabel ?? "started"}`
      toast.success(label, {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
      if (input.navigateToRun ?? true) navigate(`/runs/${run_id}`)
      void qc.invalidateQueries({ queryKey: queryKeys.links })
      void qc.invalidateQueries({ queryKey: queryKeys.statusAll })
      return run_id
    } catch (err) {
      toast.error(errorText(err))
      return null
    }
  }
}
