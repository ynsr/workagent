import { useState } from "react"
import { useNavigate } from "react-router-dom"
import { toast } from "sonner"
import { Copy, Download, Lock, Pencil, Play, Trash2, Zap } from "@/components/ui/icon"
import { ActionIcon } from "@/components/ActionIcon"
import { ActionFormCard } from "@/components/ActionForm"
import { LibraryRepoScopeBar } from "@/components/LibraryRepoScopeBar"
import { ImmediateRunDialog, ImmediateRunForm } from "@/components/ImmediateRunForm"
import { PageHeader } from "@/components/PageHeader"
import { ScriptBlock } from "@/components/ScriptBlock"
import {
  EmptyState,
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
  errorText,
} from "@/components/StatusFeedback"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { ActionDialog } from "@/components/LinkDialogs"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Badge } from "@/components/ui/badge"
import { useConfirm } from "@/lib/confirm"
import { getVerbose } from "@/lib/settings"
import { copyToClipboard, downloadText, exactDateTime, relativeDate, toCsv } from "@/lib/format"
import { useActiveRepo } from "@/lib/activeRepo"
import { extractActionRepos, filterByLibraryRepoScope } from "@/lib/libraryRepoScope"
import { useActions, useCreateRun, useFlowTemplates } from "@/lib/queries"
import type { ActionRow } from "@/lib/api"
import { actionRunModeOf, isRunImmediateAction, type RowCategory } from "@/lib/messageRunConfig"
export function Actions() {
  const navigate = useNavigate()
  const confirm = useConfirm()
  const createRun = useCreateRun()
  const { data, isPending, isFetching, isError, error, refetch } = useActions()
  const { activeRepo, setActiveRepo, repos } = useActiveRepo()
  const [includeGlobal, setIncludeGlobal] = useState(true)
  const { data: templatesData } = useFlowTemplates()
  const actions: ActionRow[] = data?.actions ?? []
  const allSortedActions = [...actions].sort(
    (a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || a.id - b.id,
  )
  const repoScope = filterByLibraryRepoScope(
    allSortedActions,
    extractActionRepos,
    activeRepo,
    repos,
    includeGlobal,
  )
  const sortedActions = repoScope.visible

  const [detail, setDetail] = useState<ActionRow | null>(null)
  const [editing, setEditing] = useState<ActionRow | null>(null)
  const [runRow, setRunRow] = useState<ActionRow | null>(null)

  function handleEdit(row: ActionRow) {
    setDetail(null)
    setEditing(row)
  }

  function handleQuickRun(row: ActionRow) {
    // Both immediate and form-first rows go through the shared run dialog
    // (prefilled with the row's label); the dialog's own confirm copy covers
    // the immediate case. A worktree ref is required — HEAD is not a link key.
    setRunRow(row)
  }

  async function handleRemove(row: ActionRow) {
    const ok = await confirm({
      action: "action delete",
      title: `Delete action ${row.name}`,
      description: "Deletes the custom action row. Linked worktrees are untouched.",
      destructive: true,
      confirmLabel: "Delete action",
      details: [
        { label: "Label", value: row.label, mono: true },
        { label: "Name", value: row.name },
      ],
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "action",
        args: ["delete", row.label, "--yes"],
        confirm: true,
      })
      toast.success("Action delete started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }
  async function handleToggle(row: ActionRow, field: "protected" | "dedicated_top_bar" | "dedicated_overlay") {
    try {
      const on = !(row as unknown as Record<string, unknown>)[field]
      const flag = field.replaceAll("_", "-")
      await createRun.mutateAsync({
        command: "action",
        confirm: false,
        args: ["update", row.label, on ? `--${flag}` : `--no-${flag}`, "--yes"],
      })
      toast.success(`Action ${row.label} ${field} ${on ? "on" : "off"}`)
      void refetch()
    } catch (err) {
      toast.error(errorText(err))
    }
  }
  async function handleMove(row: ActionRow, dir: -1 | 1) {
    const idx = sortedActions.findIndex((a) => a.label === row.label)
    const other = sortedActions[idx + dir]
    if (idx < 0 || !other) return
    try {
      const aOrder = row.sort_order ?? 0
      const bOrder = other.sort_order ?? 0
      const target = bOrder === aOrder ? aOrder + dir : bOrder
      await createRun.mutateAsync({
        command: "action",
        confirm: false,
        args: ["update", row.label, "--sort-order", String(target), "--yes"],
      })
      if (bOrder === aOrder) {
        await createRun.mutateAsync({
          command: "action",
          confirm: false,
          args: ["update", other.label, "--sort-order", String(aOrder), "--yes"],
        })
      }
      toast.success(`Action ${row.label} moved ${dir < 0 ? "up" : "down"}`)
      void refetch()
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleCopyJson() {
    try {
      await copyToClipboard(JSON.stringify(actions, null, 2))
      toast.success("Action list JSON copied")
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  function handleDownloadCsv() {
    downloadText(
      "workagent-actions.csv",
      toCsv(
        ["label", "name", "icon", "mode"],
        actions.map((a) => [a.label, a.name, a.icon, actionRunModeOf(a)]),
      ),
      "text/csv",
    )
  }

  return (
    <div>
      <PageHeader
        title="Actions"
        actions={
          <>
            <Button variant="outline" size="sm" onClick={handleCopyJson}>
              <Copy aria-hidden /> JSON
            </Button>
            <Button variant="outline" size="sm" onClick={handleDownloadCsv}>
              <Download aria-hidden /> CSV
            </Button>
          </>
        }
      />

      <LibraryRepoScopeBar
        activeRepo={activeRepo}
        includeGlobal={includeGlobal}
        onIncludeGlobalChange={setIncludeGlobal}
        hiddenGlobalCount={repoScope.hiddenGlobalCount}
        hiddenOtherRepoCount={repoScope.hiddenOtherRepoCount}
        onClearRepo={() => setActiveRepo("")}
      />

      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <Card className="order-2 lg:order-1">
          <CardHeader>
            <CardTitle>Custom actions</CardTitle>
            {getVerbose() ? <CardDescription>GET /api/actions</CardDescription> : null}
          </CardHeader>
          <CardContent>
            {(isPending && !data) ? (
              <TableSkeleton rows={4} />
            ) : (isError && !data) ? (
              <ErrorState error={error} onRetry={() => void refetch()} />
            ) : actions.length === 0 ? (
              <EmptyState
                icon={<Zap className="size-10" aria-hidden />}
                title="No custom actions"
                description="Add one with the form — a name plus a prompt and/or a pre-execution script."
              />
            ) : sortedActions.length === 0 ? (
              <EmptyState
                icon={<Zap className="size-10" aria-hidden />}
                title={`No custom actions match ${activeRepo}`}
                description="Toggle Include global or switch back to All repos to see other actions."
              >
                {!includeGlobal ? (
                  <Button variant="outline" size="sm" onClick={() => setIncludeGlobal(true)}>
                    Include global
                  </Button>
                ) : null}
                <Button variant="outline" size="sm" onClick={() => setActiveRepo("")}>
                  Show all repos
                </Button>
              </EmptyState>
            ) : (
              <div className="relative">
                {isFetching && !isPending ? <RefreshOverlay /> : null}
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead aria-label="Icon" />
                      <TableHead>Name</TableHead>
                      <TableHead>Label</TableHead>
                      <TableHead>Mode</TableHead>
                      <TableHead>Run</TableHead>
                      <TableHead>Category</TableHead>
                      <TableHead>Updated</TableHead>
                      <TableHead className="text-right">Controls</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {sortedActions.map((a) => (
                      <TableRow key={a.label}>
                        <TableCell>
                          <ActionIcon name={a.icon} className="size-4" />
                        </TableCell>
                        <TableCell>
                          <Button variant="ghost"
                            type="button"
                            className="font-medium underline-offset-2 hover:underline"
                            onClick={() => setDetail(a)}
                          >
                            {a.name}
                          </Button>
                        </TableCell>
                        <TableCell className="max-w-[140px] truncate font-mono text-xs" title={a.label}>{a.label}</TableCell>
                        <TableCell>
                          <Badge variant="secondary">{actionRunModeOf(a)}</Badge>
                          {isRunImmediateAction(a) ? (
                            <Badge variant="outline" className="ml-1">immediate</Badge>
                          ) : null}
                        </TableCell>
                        <TableCell>
                          <Button variant="ghost" size="sm" title={`Run ${a.name}…`} onClick={() => void handleQuickRun(a)}>
                            <Play aria-hidden />
                          </Button>
                        </TableCell>
                        <TableCell className="font-mono text-xs">{a.category ?? "worktree"}</TableCell>
                        <TableCell title={exactDateTime(a.modified_at)}>
                          {relativeDate(a.modified_at)}
                        </TableCell>
                        <TableCell className="text-right">
                          <div className="inline-flex items-center justify-end gap-0.5">
                            <span className="mr-0.5 font-mono text-xs text-muted-foreground" title={`Sort order: ${a.sort_order ?? 0}`}>
                              #{a.sort_order ?? 0}
                            </span>
                            <Button variant="ghost" size="sm" className="size-7 px-1" title={`Move ${a.name} up`} aria-label={`Move ${a.name} up`} onClick={() => void handleMove(a, -1)}>▲</Button>
                            <Button variant="ghost" size="sm" className="size-7 px-1" title={`Move ${a.name} down`} aria-label={`Move ${a.name} down`} onClick={() => void handleMove(a, 1)}>▼</Button>
                            <Button variant="ghost" size="sm" className="size-7 px-1" title={a.protected ? `Unprotect ${a.name}` : `Protect ${a.name}`} aria-label={a.protected ? `Unprotect ${a.name}` : `Protect ${a.name}`} onClick={() => void handleToggle(a, "protected")}>
                              <Lock
                                aria-hidden
                                className={a.protected ? "size-3.5 text-foreground" : "size-3.5 text-muted-foreground/50"}
                              />
                            </Button>
                            <Button variant="ghost" size="sm" className="size-7 px-1" title={a.dedicated_top_bar ? `Remove top-bar button for ${a.name}` : `Add top-bar button for ${a.name}`} aria-label={a.dedicated_top_bar ? `Remove top-bar button for ${a.name}` : `Add top-bar button for ${a.name}`} onClick={() => void handleToggle(a, "dedicated_top_bar")}>
                              {a.dedicated_top_bar ? "★" : "☆"}
                            </Button>
                            <Button variant="ghost" size="sm" className="size-7 px-1" title={a.dedicated_overlay ? `Remove overlay button for ${a.name}` : `Add overlay button for ${a.name}`} aria-label={a.dedicated_overlay ? `Remove overlay button for ${a.name}` : `Add overlay button for ${a.name}`} onClick={() => void handleToggle(a, "dedicated_overlay")}>
                              {a.dedicated_overlay ? "◉" : "○"}
                            </Button>
                            {a.protected ? null : (
                              <>
                                <span aria-hidden className="mx-0.5 h-4 w-px bg-border" />
                                <Button variant="ghost" size="sm" className="size-7 px-1" title={`Edit ${a.name}`} aria-label={`Edit ${a.name}`} onClick={() => handleEdit(a)}>
                                  <Pencil aria-hidden />
                                </Button>
                                <Button variant="ghost" size="sm" className="size-7 px-1" title={`Delete ${a.name}`} aria-label={`Delete ${a.name}`} onClick={() => void handleRemove(a)}>
                                  <Trash2 aria-hidden />
                                </Button>
                              </>
                            )}
                          </div>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>

        <div className="order-1 grid gap-6 lg:order-2">
          <Card className="h-fit">
            <CardHeader>
              <CardTitle>Run an action now</CardTitle>
              <CardDescription>
                Runs immediately with the standard confirm. Rows flagged run immediately skip this form.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <ImmediateRunForm kind="action" />
            </CardContent>
          </Card>
          <ActionFormCard
            key={editing?.label ?? "new"}
            editing={editing}
            usedIcons={[...sortedActions.filter((a) => a.label !== editing?.label).map((a) => a.icon), ...(templatesData?.templates ?? []).map((t) => t.icon)].filter((v): v is string => Boolean(v?.trim()))}
            onDone={() => { setEditing(null); void refetch() }}
            onCancel={() => setEditing(null)}
          />
        </div>
      </div>

      {detail ? (
        <ActionDialog
          title={detail.name}
          description={detail.label}
          onClose={() => setDetail(null)}
          footer={
            <Button variant="outline" size="sm" onClick={() => handleEdit(detail)}>
              <Pencil aria-hidden /> Edit
            </Button>
          }
        >
          <div className="flex items-center gap-2 text-sm">
            <ActionIcon name={detail.icon} className="size-4" />
            <Badge variant="secondary">{actionRunModeOf(detail)}</Badge>
            <span className="text-muted-foreground" title={exactDateTime(detail.modified_at)}>
              updated {relativeDate(detail.modified_at)}
            </span>
          </div>
          {detail.prompt ? (
            <div className="grid gap-1 text-sm">
              <span className="font-medium">Prompt</span>
              <pre className="max-h-48 overflow-auto rounded-md border p-2 font-mono text-xs whitespace-pre-wrap">{detail.prompt}</pre>
            </div>
          ) : null}
          {detail.pre_execution ? (
            <div className="grid gap-1 text-sm">
              <span className="font-medium">Pre-execution</span>
              <ScriptBlock code={detail.pre_execution} />
            </div>
          ) : null}
          {detail.post_execution ? (
            <div className="grid gap-1 text-sm">
              <span className="font-medium">Post-execution</span>
              <ScriptBlock code={detail.post_execution} />
            </div>
          ) : null}
        </ActionDialog>
      ) : null}
      {runRow ? (
        <ImmediateRunDialog
          kind="action"
          category={(runRow.category as RowCategory | undefined) ?? "worktree"}
          lockCategory
          preset={runRow.label}
          onClose={() => setRunRow(null)}
        />
      ) : null}
    </div>
  )
}
