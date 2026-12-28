import { toast } from "sonner"
import { Copy, ExternalLink, SquareTerminal } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { errorText } from "@/components/StatusFeedback"
import type { OrchestratorMetadata } from "@/lib/api"
import { copyToClipboard } from "@/lib/format"
import { resolveOrchestratorTarget } from "@/lib/orchestratorUri"
import { usePtyDrawer } from "@/lib/ptyDrawer"
import { useResumeOrchestratorPty } from "@/lib/queries"
import { cn } from "@/lib/utils"

export interface OrchestratorLinkButtonProps {
  /** Canonical orchestrator URI (e.g. `gmd://chat/https://...`, `agy://conversation/...`, `omp://session/...`). */
  uri?: string | null
  /** Optional backend-resolved orchestrator metadata. */
  orchestrator?: OrchestratorMetadata | null
  /** Optional flow context forwarded when spawning a PTY session. */
  flowId?: number
  /** Optional worktree ref forwarded when spawning a PTY session. */
  worktreeRef?: string
  /** Optional working directory forwarded when spawning a PTY session. */
  cwd?: string
  size?: "sm" | "xs"
  className?: string
}

/** Harness-aware action button to jump back into or resume a flow/pipeline's
 * orchestrating agent: external tab for Web AI (`gmd://`), Web PTY drawer +
 * copy-CLI-command button for TUI harnesses (`agy://`, `omp://`). */
export function OrchestratorLinkButton({
  uri,
  orchestrator,
  flowId,
  worktreeRef,
  cwd,
  size = "sm",
  className,
}: OrchestratorLinkButtonProps) {
  const { openPty } = usePtyDrawer()
  const resumePty = useResumeOrchestratorPty()

  const resolved = resolveOrchestratorTarget(uri, orchestrator)
  if (!resolved) return null

  if (resolved.mode === "web") {
    return (
      <Button variant="outline" size={size} asChild className={className}>
        <a
          href={resolved.url}
          target="_blank"
          rel="noopener noreferrer"
          title={resolved.url}
        >
          <ExternalLink className="size-3.5" aria-hidden />
          Open Orchestrator
        </a>
      </Button>
    )
  }

  const handleResume = () => {
    void resumePty
      .mutateAsync({
        uri: resolved.uri,
        ...(flowId != null ? { flow_id: flowId } : {}),
        ...(worktreeRef ? { worktree_ref: worktreeRef } : {}),
        ...(cwd ? { cwd } : {}),
      })
      .then((session) => {
        openPty(session.pty_id)
      })
      .catch((err: unknown) => {
        toast.error(errorText(err))
      })
  }

  const handleCopy = () => {
    void copyToClipboard(resolved.resumeCommand)
      .then(() => toast.success("Orchestrator resume command copied"))
      .catch((err: unknown) => toast.error(errorText(err)))
  }

  return (
    <div
      className={cn("inline-flex items-stretch", className)}
      role="group"
      aria-label="Orchestrator session actions"
    >
      <Button
        type="button"
        variant="outline"
        size={size}
        disabled={resumePty.isPending}
        title={resolved.resumeCommand}
        onClick={handleResume}
        className="rounded-r-none"
      >
        <SquareTerminal className="size-3.5" aria-hidden />
        {resumePty.isPending ? "Resuming…" : "Resume Orchestrator"}
      </Button>
      <Button
        type="button"
        variant="outline"
        size={size === "xs" ? "icon-xs" : "icon-sm"}
        aria-label="Copy orchestrator resume command"
        title={resolved.resumeCommand}
        onClick={handleCopy}
        className="rounded-l-none border-l-0"
      >
        <Copy className="size-3.5" aria-hidden />
      </Button>
    </div>
  )
}
