import { useState } from "react"
import { Link } from "react-router-dom"
import { toast } from "sonner"
import {
  EmptyState,
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
} from "@/components/StatusFeedback"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Layers, Pencil, Play, Plus, Trash2 } from "@/components/ui/icon"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Tooltip } from "@/components/ui/tooltip"
import { api, type PipelineTemplate } from "@/lib/api"
import { useConfirm } from "@/lib/confirm"
import { exactDateTime, relativeDate } from "@/lib/format"
import {
  useCreatePipelineTemplate,
  useDeletePipelineTemplate,
  usePipelineTemplates,
  useUpdatePipelineTemplate,
} from "@/lib/queries"

const DEFAULT_TEMPLATE_SPEC = JSON.stringify(
  {
    name: "New template",
    on_failure: "continue-independent",
    max_concurrency: 4,
    max_per_repo: 2,
    waves: [
      {
        name: "wave-0",
        items: [
          { id: "w0_i0", kind: "action", action: "review", ref: "org/repo#1" },
        ],
      },
    ],
  },
  null,
  2,
)

function templateCounts(spec: Record<string, unknown>): { waves: number; items: number } {
  const waves = Array.isArray(spec?.waves) ? spec.waves : []
  let items = 0
  for (const w of waves) {
    if (w && typeof w === "object" && Array.isArray((w as Record<string, unknown>).items)) {
      items += ((w as Record<string, unknown>).items as unknown[]).length
    }
  }
  return { waves: waves.length, items }
}

export function PipelineTemplates() {
  const confirm = useConfirm()
  const templatesQ = usePipelineTemplates()
  const createMut = useCreatePipelineTemplate()
  const updateMut = useUpdatePipelineTemplate()
  const deleteMut = useDeletePipelineTemplate()

  const [dialogOpen, setDialogOpen] = useState(false)
  const [editing, setEditing] = useState<PipelineTemplate | null>(null)
  const [name, setName] = useState("")
  const [label, setLabel] = useState("")
  const [description, setDescription] = useState("")
  const [specText, setSpecText] = useState(DEFAULT_TEMPLATE_SPEC)
  const [formError, setFormError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const openCreate = () => {
    setEditing(null)
    setName("")
    setLabel("")
    setDescription("")
    setSpecText(DEFAULT_TEMPLATE_SPEC)
    setFormError(null)
    setDialogOpen(true)
  }

  const openEdit = (tpl: PipelineTemplate) => {
    setEditing(tpl)
    setName(tpl.name)
    setLabel(tpl.label)
    setDescription(tpl.description)
    setSpecText(JSON.stringify(tpl.spec, null, 2))
    setFormError(null)
    setDialogOpen(true)
  }

  const handleSave = async () => {
    setFormError(null)
    if (!name.trim()) {
      setFormError("Template name is required")
      return
    }
    setSaving(true)
    try {
      const parsed = await api.parsePipelineSpec(specText)
      if (editing) {
        const trimmedLabel = label.trim()
        await updateMut.mutateAsync({
          label: editing.label,
          name: name.trim(),
          description: description.trim(),
          spec: parsed.spec,
          new_label:
            trimmedLabel && trimmedLabel !== editing.label ? trimmedLabel : undefined,
        })
        toast.success(`Updated template ${name.trim()}`)
      } else {
        await createMut.mutateAsync({
          name: name.trim(),
          label: label.trim() || undefined,
          description: description.trim(),
          spec: parsed.spec,
        })
        toast.success(`Created template ${name.trim()}`)
      }
      setDialogOpen(false)
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Failed to save template")
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async (tpl: PipelineTemplate) => {
    const ok = await confirm({
      title: `Delete pipeline template ${tpl.name}?`,
      description: `Template ${tpl.label} will be permanently deleted and cannot be recovered.`,
      confirmLabel: "Delete template",
      destructive: true,
      force: true,
    })
    if (!ok) return
    try {
      await deleteMut.mutateAsync(tpl.label)
      toast.success(`Deleted template ${tpl.name}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to delete template")
    }
  }

  const templates = templatesQ.data?.templates ?? []

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          Reusable multi-wave pipeline specs for one-click launch in the Pipeline Builder.
        </p>
        <Button size="sm" onClick={openCreate}>
          <Plus className="size-3.5" />
          New template
        </Button>
      </div>

      {templatesQ.isPending ? (
        <TableSkeleton rows={4} />
      ) : templatesQ.error ? (
        <ErrorState
          error={templatesQ.error}
          onRetry={() => void templatesQ.refetch()}
        />
      ) : (
        <div className="relative">
          {templatesQ.isFetching ? <RefreshOverlay /> : null}
          {templates.length === 0 ? (
            <EmptyState
              icon={<Layers className="size-5" />}
              title="No pipeline templates yet"
              description="Save a reusable multi-wave pipeline spec to launch coordinated work faster."
            >
              <Button size="sm" onClick={openCreate}>
                <Plus className="size-3.5" />
                New template
              </Button>
            </EmptyState>
          ) : (
            <div className="divide-y divide-border/70 rounded-md border border-border/70 bg-card">
              {templates.map((tpl) => {
                const counts = templateCounts(tpl.spec)
                return (
                  <div
                    key={tpl.label}
                    className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 text-sm transition-colors hover:bg-muted/30"
                  >
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="truncate font-medium text-foreground">
                          {tpl.name}
                        </span>
                        <span className="font-mono text-xs text-muted-foreground">
                          {tpl.label}
                        </span>
                      </div>
                      {tpl.description ? (
                        <p className="truncate text-xs text-muted-foreground">
                          {tpl.description}
                        </p>
                      ) : null}
                      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                        <span className="tabular-nums">
                          {counts.waves} {counts.waves === 1 ? "wave" : "waves"} · {counts.items}{" "}
                          {counts.items === 1 ? "item" : "items"}
                        </span>
                        {tpl.modified_at ? (
                          <Tooltip label={exactDateTime(tpl.modified_at)}>
                            <span className="tabular-nums">
                              Updated {relativeDate(tpl.modified_at)}
                            </span>
                          </Tooltip>
                        ) : null}
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-1">
                      <Button asChild size="xs" variant="outline">
                        <Link to={`/pipelines/new?template=${encodeURIComponent(tpl.label)}`}>
                          <Play className="size-3" />
                          Launch
                        </Link>
                      </Button>
                      <Tooltip label="Edit template">
                        <Button
                          size="icon-sm"
                          variant="quiet"
                          aria-label={`Edit ${tpl.name}`}
                          onClick={() => openEdit(tpl)}
                        >
                          <Pencil className="size-3.5" />
                        </Button>
                      </Tooltip>
                      <Tooltip label="Delete template">
                        <Button
                          size="icon-sm"
                          variant="destructive-ghost"
                          aria-label={`Delete ${tpl.name}`}
                          disabled={deleteMut.isPending}
                          onClick={() => void handleDelete(tpl)}
                        >
                          <Trash2 className="size-3.5" />
                        </Button>
                      </Tooltip>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader className="flex-col items-start gap-1">
            <DialogTitle>
              {editing ? `Edit template ${editing.name}` : "New pipeline template"}
            </DialogTitle>
            <DialogDescription>
              Specs are validated via the backend parser (JSON or YAML supported).
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-3 overflow-y-auto p-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <Label htmlFor="ptpl-name" className="text-xs">Name</Label>
                <Input
                  id="ptpl-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="h-8 text-sm"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="ptpl-label" className="text-xs">
                  {editing ? "Label" : "Label (optional)"}
                </Label>
                <Input
                  id="ptpl-label"
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  placeholder="auto-generated"
                  className="h-8 font-mono text-xs"
                />
              </div>
            </div>

            <div className="space-y-1">
              <Label htmlFor="ptpl-desc" className="text-xs">Description</Label>
              <Input
                id="ptpl-desc"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="h-8 text-xs"
              />
            </div>

            <div className="space-y-1">
              <Label htmlFor="ptpl-spec" className="text-xs">Pipeline spec (JSON or YAML)</Label>
              <textarea
                id="ptpl-spec"
                value={specText}
                onChange={(e) => setSpecText(e.target.value)}
                rows={12}
                className="w-full rounded-md border border-input bg-card p-2.5 font-mono text-xs text-foreground shadow-xs focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
              />
            </div>

            {formError ? (
              <p role="alert" className="text-xs text-destructive">
                {formError}
              </p>
            ) : null}
          </div>

          <div className="flex justify-end gap-2 border-t border-border px-4 py-3">
            <Button variant="quiet" onClick={() => setDialogOpen(false)} disabled={saving}>
              Cancel
            </Button>
            <Button onClick={() => void handleSave()} disabled={saving}>
              {saving ? "Saving…" : editing ? "Save changes" : "Create template"}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
