import { useState } from "react"
import { useNavigate } from "react-router-dom"
import { toast } from "sonner"
import { Zap } from "@/components/ui/icon"
import { ActionIcon } from "@/components/ActionIcon"
import { ImmediateRunDialog } from "@/components/ImmediateRunForm"
import { Button } from "@/components/ui/button"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"
import { errorText } from "@/components/StatusFeedback"
import { useActions, useCreateRun } from "@/lib/queries"
import { actionEffortOf, actionHarnessOf, actionModelOf, actionRunModeOf, buildImmediateActionArgs, isRunImmediateAction, messageScoped } from "@/lib/messageRunConfig"
import type { ActionRow } from "@/lib/api"
export function ActionsMenu({ selected, compact = false }: { selected: Set<string>; compact?: boolean }) {
  const navigate = useNavigate()
  const createRun = useCreateRun()
  const { data } = useActions()
  const actions = messageScoped(data?.actions ?? [], "worktree")
  const sorted = [...actions]
    .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || a.id - b.id)
  const topBar = sorted.filter((a) => a.dedicated_top_bar)
  const [open, setOpen] = useState(false)
  const [running, setRunning] = useState<string | null>(null)
  const [formAction, setFormAction] = useState<ActionRow | null>(null)

  function handlePick(action: ActionRow) {
    // run_immediately actions launch straight away (standard confirm, one run
    // per worktree); everything else opens the shared run form first.
    if (isRunImmediateAction(action)) void handleRun(action.label)
    else {
      setOpen(false)
      setFormAction(action)
    }
  }

  async function handleRun(label: string) {
    setRunning(label)
    setOpen(false)
    const action = data?.actions.find((r) => r.label === label)
    for (const key of [...selected].sort()) {
      try {
        const args = action
          ? buildImmediateActionArgs(label, key, actionRunModeOf(action), actionHarnessOf(action), actionModelOf(action), actionEffortOf(action))
          : ["run", label, key, "--launch", "--yes"]
        const { run_id } = await createRun.mutateAsync({ command: "action", args, confirm: true })
        toast.success(`Action ${label} on ${key} started`, {
          action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) },
        })
      } catch (err) {
        toast.error(`${key}: ${errorText(err)}`)
      }
    }
    setRunning(null)
  }

  return (
    <>
      {topBar.map((a) => (
        <Button
          key={`top-${a.label}`}
          variant="outline"
          size="sm"
          disabled={selected.size === 0 || running !== null}
          title={`Run ${a.name} on ${selected.size} selected worktrees (headless)`}
          onClick={() => handlePick(a)}
        >
          <ActionIcon name={a.icon} />
          {a.name}
        </Button>
      ))}
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        {compact ? (
          <Button
            variant="outline"
            size="sm"
            disabled={selected.size === 0}
            title={
              selected.size > 0
                ? `Run a custom action on ${[...selected][0]}`
                : "No worktree"
            }
          >
            <Zap aria-hidden className="size-4" />
            Actions
          </Button>
        ) : (
        <Button
          variant="outline"
          size="sm"
          disabled={selected.size === 0}
          title={
            selected.size > 0
              ? `Run a custom action on ${selected.size} selected worktrees`
              : "Select one or more worktrees to run a custom action"
          }
        >
          <Zap aria-hidden />
          {selected.size > 0 ? `Actions (${selected.size})` : "Actions"}
        </Button>
        )}
      </PopoverTrigger>
      <PopoverContent className="w-64 p-1" align="end">
        {sorted.length === 0 ? (
          <p className="px-2 py-3 text-sm text-muted-foreground">
            No custom actions yet.{" "}
            <a href="/actions" className="underline underline-offset-2">Add one</a>.
          </p>
        ) : (
          sorted.map((a) => (
            <Button variant="ghost"
              key={a.label}
              type="button"
              disabled={running !== null}
              onClick={() => handlePick(a)}
              className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-sm hover:bg-accent"
              title={isRunImmediateAction(a) ? `Run ${a.name} on ${selected.size} selected worktrees (headless)` : `Run ${a.name} on ${selected.size} selected worktrees…`}
            >
              <ActionIcon name={a.icon} className="size-4 shrink-0" />
              <span className="min-w-0 flex-1 truncate">{a.name}</span>
              {running === a.label ? (
                <span className="text-xs text-muted-foreground">…</span>
              ) : null}
            </Button>
          ))
        )}
      </PopoverContent>
    </Popover>
    {formAction ? (
      <ImmediateRunDialog
        kind="action"
        category="worktree"
        lockCategory
        preset={formAction.label}
        worktreeRefs={[...selected].sort()}
        onClose={() => setFormAction(null)}
      />
    ) : null}
    </>
  )
}
