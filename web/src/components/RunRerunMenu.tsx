import { useMemo, useState } from "react"
import { useNavigate } from "react-router-dom"
import { useMutation } from "@tanstack/react-query"
import { toast } from "sonner"
import {
  ChevronDown,
  Copy,
  Pencil,
  Redo,
  SquareTerminal,
  Workflow,
} from "@/components/ui/icon"
import { ActionDialog } from "@/components/LinkDialogs"
import { errorText } from "@/components/StatusFeedback"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { api, type RunDetail, type RunLine } from "@/lib/api"
import { copyToClipboard, shellJoin } from "@/lib/format"
import { useCreateRun } from "@/lib/queries"
import {
  buildRerunArgs,
  extractHarnessCommand,
  needsConfirm,
  parseFlowRunArgs,
  parseWorkagentCommand,
  type ParsedFlowRunArgs,
} from "@/lib/runs"

export interface RunRerunMenuProps {
  run: Pick<RunDetail, "id" | "command" | "args" | "target">
  lines: readonly RunLine[]
  isRunning: boolean
  onRerun: () => void | Promise<void>
  onOpenFlowWizard?: (parsed: ParsedFlowRunArgs) => void
  rerunDisabled?: boolean
}

const MENU_ITEM_CLS =
  "flex w-full items-center gap-2 rounded-sm px-2.5 py-1.5 text-left text-sm transition-colors hover:bg-accent hover:text-accent-foreground disabled:pointer-events-none disabled:opacity-50"

export function RunRerunMenu({
  run,
  lines,
  isRunning,
  onRerun,
  onOpenFlowWizard,
  rerunDisabled,
}: RunRerunMenuProps) {
  const navigate = useNavigate()
  const createRun = useCreateRun()
  const startTerminal = useMutation({
    mutationFn: (id: string) => api.startTerminal(id),
  })
  const [menuOpen, setMenuOpen] = useState(false)
  const [editOpen, setEditOpen] = useState(false)
  const [draft, setDraft] = useState("")
  const [editError, setEditError] = useState<string | null>(null)

  const workagentCmd = useMemo(
    () => `workagent ${shellJoin([run.command, ...run.args])}`,
    [run.command, run.args],
  )
  const editableDefaultCmd = useMemo(() => {
    const rerunArgs = buildRerunArgs(run.command, run.args, lines)
    return `workagent ${shellJoin([run.command, ...rerunArgs])}`
  }, [run.command, run.args, lines])
  const harnessCmd = useMemo(() => extractHarnessCommand(lines), [lines])
  const hasHarnessCmd = Boolean(harnessCmd)

  const isFlowRun = useMemo(() => {
    if (run.command !== "flow") return false
    const rest =
      run.args[0] === "-v" || run.args[0] === "--verbose"
        ? run.args.slice(1)
        : run.args
    return rest[0] === "run"
  }, [run.command, run.args])

  function handleCopyWorkagent() {
    setMenuOpen(false)
    void copyToClipboard(workagentCmd)
      .then(() => toast.success("Command copied"))
      .catch((err: unknown) => toast.error(errorText(err)))
  }

  function handleStartTerminal() {
    setMenuOpen(false)
    void startTerminal
      .mutateAsync(run.id)
      .then(() => toast.success("Terminal opened on the harness command"))
      .catch((err: unknown) => toast.error(errorText(err)))
  }

  function handleCopyHarness() {
    setMenuOpen(false)
    void copyToClipboard(harnessCmd)
      .then(() => toast.success("Harness command copied"))
      .catch((err: unknown) => toast.error(errorText(err)))
  }

  function openEditDialog() {
    setMenuOpen(false)
    setDraft(editableDefaultCmd)
    setEditError(null)
    setEditOpen(true)
  }

  async function handleSubmitEdit() {
    const parsed = parseWorkagentCommand(draft)
    if ("error" in parsed) {
      setEditError(parsed.error)
      return
    }
    setEditError(null)
    const destructive = needsConfirm(parsed.command, parsed.args)
    try {
      const { run_id } = await createRun.mutateAsync({
        command: parsed.command,
        args: parsed.args,
        confirm: destructive ? true : undefined,
      })
      setEditOpen(false)
      toast.success("Run started")
      navigate(`/runs/${run_id}`)
    } catch (err) {
      setEditError(errorText(err))
    }
  }

  function handleOpenWizard() {
    if (!onOpenFlowWizard) return
    const parsedCmd = parseWorkagentCommand(draft)
    if ("error" in parsedCmd) {
      setEditError(parsedCmd.error)
      return
    }
    if (parsedCmd.command !== "flow") {
      setEditError("Only `workagent flow run` commands can open in Flow Wizard")
      return
    }
    const flowParsed = parseFlowRunArgs(parsedCmd.args)
    if (flowParsed.error) {
      setEditError(flowParsed.error)
      return
    }
    setEditOpen(false)
    onOpenFlowWizard(flowParsed)
  }

  const menuContent = (
    <PopoverContent align="end" className="w-60 p-1">
      {!isRunning ? (
        <Button variant="ghost" type="button" onClick={openEditDialog} className={MENU_ITEM_CLS}>
          <Pencil className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          <span>Edit &amp; re-run…</span>
        </Button>
      ) : null}
      <Button variant="ghost"
        type="button"
        onClick={handleCopyWorkagent}
        title={workagentCmd}
        className={MENU_ITEM_CLS}
      >
        <Copy className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        <span>Copy workagent command</span>
      </Button>
      {hasHarnessCmd ? (
        <>
          <div className="my-1 border-t border-border/70" role="separator" />
          <Button variant="ghost"
            type="button"
            disabled={startTerminal.isPending}
            title={harnessCmd}
            onClick={handleStartTerminal}
            className={MENU_ITEM_CLS}
          >
            <SquareTerminal className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <span>Start in terminal</span>
          </Button>
          <Button variant="ghost"
            type="button"
            title={harnessCmd}
            onClick={handleCopyHarness}
            className={MENU_ITEM_CLS}
          >
            <Copy className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <span>Copy harness command</span>
          </Button>
        </>
      ) : null}
    </PopoverContent>
  )

  return (
    <>
      {isRunning ? (
        <Popover open={menuOpen} onOpenChange={setMenuOpen}>
          <PopoverTrigger asChild>
            <Button
              variant="outline"
              size="sm"
              aria-label="More command actions"
              title="Command actions"
              className="px-2.5"
            >
              <span aria-hidden className="text-base leading-none">
                ⋮
              </span>
            </Button>
          </PopoverTrigger>
          {menuContent}
        </Popover>
      ) : (
        <div className="inline-flex items-stretch" role="group" aria-label="Re-run and command actions">
          <Button
            size="sm"
            disabled={rerunDisabled}
            onClick={() => void onRerun()}
            className="rounded-r-none"
          >
            <Redo aria-hidden /> Re-run
          </Button>
          <Popover open={menuOpen} onOpenChange={setMenuOpen}>
            <PopoverTrigger asChild>
              <Button
                size="sm"
                aria-label="More command actions"
                className="rounded-l-none border-l border-primary-foreground/20 px-2"
              >
                <ChevronDown className="size-3.5" aria-hidden />
              </Button>
            </PopoverTrigger>
            {menuContent}
          </Popover>
        </div>
      )}

      {editOpen ? (
        <ActionDialog
          title="Edit & re-run command"
          description="Adjust the command or arguments before starting a new run."
          onClose={() => setEditOpen(false)}
          footer={
            <div className="flex w-full flex-wrap items-center justify-between gap-2">
              <div>
                {isFlowRun && onOpenFlowWizard ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={handleOpenWizard}
                  >
                    <Workflow aria-hidden /> Open in Flow Wizard
                  </Button>
                ) : null}
              </div>
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setEditOpen(false)}
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  size="sm"
                  disabled={createRun.isPending}
                  onClick={() => void handleSubmitEdit()}
                >
                  {createRun.isPending ? "Starting…" : "Run"}
                </Button>
              </div>
            </div>
          }
        >
          <div className="space-y-2">
            <label htmlFor="edit-run-command" className="sr-only">
              workagent command
            </label>
            <textarea
              id="edit-run-command"
              rows={4}
              spellCheck={false}
              value={draft}
              onChange={(e) => {
                setDraft(e.target.value)
                if (editError) setEditError(null)
              }}
              className="w-full rounded-md border border-input bg-background px-3 py-2 font-mono text-[13px] leading-relaxed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
            {editError ? (
              <p role="alert" className="text-sm text-destructive">
                {editError}
              </p>
            ) : null}
          </div>
        </ActionDialog>
      ) : null}
    </>
  )
}
