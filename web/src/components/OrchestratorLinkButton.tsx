import { useState } from "react"
import { toast } from "sonner"
import {
  Bot,
  ChevronDown,
  Copy,
  ExternalLink,
  Loader2,
  SquareTerminal,
} from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { errorText } from "@/components/StatusFeedback"
import type { OrchestratorMetadata, OrchestratorOwnerType } from "@/lib/api"
import { copyToClipboard } from "@/lib/format"
import { resolveOrchestratorTarget } from "@/lib/orchestratorUri"
import { usePtyDrawer } from "@/lib/ptyDrawer"
import { useAttachOrchestrator, useConfig, useResumeOrchestratorPty } from "@/lib/queries"
import { cn } from "@/lib/utils"

const ATTACHABLE_STATUSES = new Set(["failed", "stopped", "cancelled"])

const HARNESS_OPTIONS = [
  { id: "gmd", label: "Gemini Web (gmd)" },
  { id: "agy", label: "Antigravity (agy)" },
  { id: "omp", label: "oh-my-pi (omp)" },
] as const

const MENU_ITEM_CLS =
  "flex w-full items-center justify-between gap-2 rounded-sm px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-accent hover:text-accent-foreground disabled:pointer-events-none disabled:opacity-50"

export interface OrchestratorLinkButtonProps {
  /** Canonical orchestrator URI (e.g. `gmd://chat/https://...`, `agy://conversation/...`, `omp://session/...`). */
  uri?: string | null
  /** Optional backend-resolved orchestrator metadata. */
  orchestrator?: OrchestratorMetadata | null
  /** Owner type for initiating and attaching an orchestrator when none is attached yet. */
  ownerType?: OrchestratorOwnerType
  /** Owner ID (pipeline id, numeric flow id, or run id) for initiating and attaching. */
  ownerId?: string | number | null
  /** Current status; Start Orchestrator is rendered when no URI exists and status is failed/stopped/cancelled. */
  status?: string | null
  /** Optional flow context forwarded when spawning a PTY session. */
  flowId?: number
  /** Optional worktree ref forwarded when spawning a PTY session. */
  worktreeRef?: string
  /** Optional working directory forwarded when spawning a PTY session. */
  cwd?: string
  size?: "sm" | "xs"
  className?: string
}

/** Harness-aware action button to jump back into, resume, or initiate and attach
 * a pipeline/flow/run's orchestrating agent:
 * - Attached (`gmd://`): external tab link ("Open Orchestrator").
 * - Attached (`agy://` / `omp://`): Web PTY drawer + copy CLI command ("Resume Orchestrator").
 * - Unattached on failed/stopped/cancelled items: split button ("Start Orchestrator")
 *   with harness override dropdown (`gmd`, `agy`, `omp`). */
export function OrchestratorLinkButton({
  uri,
  orchestrator,
  ownerType,
  ownerId,
  status,
  flowId,
  worktreeRef,
  cwd,
  size = "sm",
  className,
}: OrchestratorLinkButtonProps) {
  const { openPty } = usePtyDrawer()
  const resumePty = useResumeOrchestratorPty()
  const attach = useAttachOrchestrator()
  const configQ = useConfig()

  const ownerKey =
    ownerType && ownerId != null && String(ownerId) !== "" ? `${ownerType}:${ownerId}` : ""
  const [attached, setAttached] = useState<{
    ownerKey: string
    uri: string
    orchestrator?: OrchestratorMetadata | null
  } | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)

  const localAttached = attached?.ownerKey === ownerKey ? attached : null
  const effectiveUri = uri?.trim() ? uri : (localAttached?.uri ?? null)
  const effectiveOrchestrator = orchestrator ?? localAttached?.orchestrator ?? null
  const resolved = resolveOrchestratorTarget(effectiveUri, effectiveOrchestrator)

  const configuredHarness = configQ.data?.auto_orchestrator_harness?.trim()
  const defaultHarness = (
    configuredHarness !== undefined && configuredHarness !== "" ? configuredHarness : "gmd"
  ).toLowerCase()
  const normalizedStatus = (status ?? "").toLowerCase()
  const canAttach =
    !resolved &&
    Boolean(ownerType) &&
    ownerId != null &&
    String(ownerId).trim() !== "" &&
    ATTACHABLE_STATUSES.has(normalizedStatus)

  const openPtyForUri = (targetUri: string) => {
    void resumePty
      .mutateAsync({
        uri: targetUri,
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

  const handleAttach = (harnessOverride?: string) => {
    if (!ownerType || ownerId == null || attach.isPending) return
    setMenuOpen(false)
    void attach
      .mutateAsync({
        owner_type: ownerType,
        owner_id: String(ownerId),
        ...(harnessOverride ? { harness: harnessOverride } : {}),
      })
      .then((res) => {
        if (ownerKey) {
          setAttached({
            ownerKey,
            uri: res.uri,
            orchestrator: res.orchestrator,
          })
        }
        const target = resolveOrchestratorTarget(res.uri, res.orchestrator)
        if (!target) {
          toast.success("Orchestrator attached")
          return
        }
        if (target.mode === "web") {
          window.open(target.url, "_blank", "noopener,noreferrer")
          toast.success(
            res.already_existed ? "Orchestrator already attached" : "Orchestrator started",
            {
              action: {
                label: "Open Orchestrator",
                onClick: () => {
                  window.open(target.url, "_blank", "noopener,noreferrer")
                },
              },
            },
          )
        } else {
          openPtyForUri(target.uri)
        }
      })
      .catch((err: unknown) => {
        toast.error(errorText(err))
      })
  }

  if (!resolved && !canAttach) return null

  if (!resolved && canAttach) {
    const busy = attach.isPending
    return (
      <div
        className={cn("inline-flex items-stretch", className)}
        role="group"
        aria-label="Start orchestrator actions"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.stopPropagation()}
      >
        <Button
          type="button"
          variant="outline"
          size={size}
          disabled={busy}
          title={`Start orchestrator using ${defaultHarness}`}
          onClick={() => handleAttach()}
          className="rounded-r-none"
        >
          {busy ? (
            <Loader2 className="size-3.5 animate-spin" aria-hidden />
          ) : (
            <Bot className="size-3.5" aria-hidden />
          )}
          {busy ? "Starting orchestrator…" : "Start Orchestrator"}
        </Button>
        <Popover open={menuOpen} onOpenChange={setMenuOpen}>
          <PopoverTrigger asChild>
            <Button
              type="button"
              variant="outline"
              size={size === "xs" ? "icon-xs" : "icon-sm"}
              disabled={busy}
              aria-label="Choose orchestrator harness"
              title="Choose orchestrator harness"
              className="rounded-l-none border-l-0"
            >
              <ChevronDown className="size-3.5" aria-hidden />
            </Button>
          </PopoverTrigger>
          <PopoverContent align="end" className="w-52 p-1">
            {HARNESS_OPTIONS.map((opt) => (
              <Button
                key={opt.id}
                type="button"
                variant="ghost"
                size="xs"
                className={cn("h-auto font-normal", MENU_ITEM_CLS)}
                disabled={busy}
                onClick={() => handleAttach(opt.id)}
              >
                <span>{opt.label}</span>
                {opt.id === defaultHarness ? (
                  <span className="text-[10px] text-muted-foreground">default</span>
                ) : null}
              </Button>
            ))}
          </PopoverContent>
        </Popover>
      </div>
    )
  }

  if (!resolved) return null

  if (resolved.mode === "web") {
    return (
      <Button
        variant="outline"
        size={size}
        asChild
        className={className}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.stopPropagation()}
      >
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
    openPtyForUri(resolved.uri)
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
      onClick={(e) => e.stopPropagation()}
      onKeyDown={(e) => e.stopPropagation()}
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
