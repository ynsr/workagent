import { useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Tooltip } from "@/components/ui/tooltip"
import { Download, Eye, FileText, Trash2 } from "@/components/ui/icon"
import { Skeleton } from "@/components/ui/skeleton"
import { api, artifactContentUrl, type Artifact } from "@/lib/api"
import { exactDateTime, relativeDate } from "@/lib/format"
import { useArtifacts } from "@/lib/queries"

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

const KIND_VARIANT: Record<string, "default" | "secondary" | "outline"> = {
  spec: "default",
  plan: "secondary",
  prodtest: "default",
  doc: "outline",
  other: "outline",
}

export interface ArtifactListProps {
  worktreeRef?: string
  prodtestRef?: string
  onSelect: (artifact: Artifact) => void
}

export function ArtifactList({ worktreeRef, prodtestRef, onSelect }: ArtifactListProps) {
  const qc = useQueryClient()
  const filters = {
    worktree_ref: worktreeRef && worktreeRef.length > 0 ? worktreeRef : undefined,
    prodtest_ref: prodtestRef && prodtestRef.length > 0 ? prodtestRef : undefined,
  }
  const hasScope = Boolean(filters.worktree_ref ?? filters.prodtest_ref)
  const query = useArtifacts(filters, hasScope)
  const [confirmDelete, setConfirmDelete] = useState<Artifact | null>(null)
  const [deleting, setDeleting] = useState(false)

  const artifacts = query.data?.artifacts ?? []

  async function handleConfirmDelete() {
    if (!confirmDelete) return
    setDeleting(true)
    try {
      await api.deleteArtifact(confirmDelete.id)
      toast.success(`Deleted ${confirmDelete.filename}`)
      await qc.invalidateQueries({ queryKey: ["artifacts"] })
      setConfirmDelete(null)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to delete artifact")
    } finally {
      setDeleting(false)
    }
  }

  if (query.isLoading) {
    return (
      <div className="space-y-2" data-testid="artifact-list-loading">
        <Skeleton className="h-12 w-full" />
        <Skeleton className="h-12 w-full" />
      </div>
    )
  }

  if (query.isError) {
    return (
      <div className="border-border bg-muted/40 text-destructive rounded-md border p-3 text-xs">
        Failed to load artifacts: {query.error instanceof Error ? query.error.message : "Unknown error"}
      </div>
    )
  }

  if (artifacts.length === 0) {
    return (
      <div
        className="border-border bg-muted/20 text-muted-foreground flex flex-col items-center justify-center gap-1 rounded-md border border-dashed px-4 py-8 text-center text-xs"
        data-testid="artifact-list-empty"
      >
        <FileText className="text-muted-foreground/70 size-5" />
        <p className="text-foreground font-medium">No artifacts registered yet</p>
        <p>Run <span className="font-mono">workagent artifact add &lt;file&gt;</span> to attach specs, plans, or docs.</p>
      </div>
    )
  }

  return (
    <>
      <div className="space-y-2" data-testid="artifact-list">
        {artifacts.map((art) => (
          <div
            key={art.id}
            className="border-border bg-card hover:bg-accent/40 flex items-center justify-between gap-2 rounded-md border px-3 py-2 transition-colors"
            data-testid={`artifact-row-${art.id}`}
          >
            <div className="min-w-0 flex-1 space-y-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge variant={KIND_VARIANT[art.kind] ?? "outline"} className="text-[10px]">
                  {art.kind}
                </Badge>
                <Button
                  variant="link"
                  size="sm"
                  className="text-foreground h-auto max-w-full justify-start truncate p-0 text-xs font-medium"
                  onClick={() => onSelect(art)}
                >
                  {art.filename}
                </Button>
                <Badge variant="secondary" className="font-mono text-[10px]">
                  v{art.current_version}
                </Badge>
              </div>
              <div className="text-muted-foreground flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]">
                <span className="font-mono">{art.id}</span>
                <span>•</span>
                <span>{formatBytes(art.size_bytes)}</span>
                <span>•</span>
                <span title={exactDateTime(art.updated_at)}>{relativeDate(art.updated_at)}</span>
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <Tooltip label="Preview artifact">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={`Preview ${art.filename}`}
                  onClick={() => onSelect(art)}
                >
                  <Eye className="size-3.5" />
                </Button>
              </Tooltip>
              <Tooltip label="Download artifact">
                <Button variant="ghost" size="icon-sm" asChild>
                  <a
                    href={artifactContentUrl(art.id, { download: true })}
                    download={art.filename}
                    aria-label={`Download ${art.filename}`}
                  >
                    <Download className="size-3.5" />
                  </a>
                </Button>
              </Tooltip>
              <Tooltip label="Delete artifact">
                <Button
                  variant="destructive-ghost"
                  size="icon-sm"
                  aria-label={`Delete ${art.filename}`}
                  onClick={() => setConfirmDelete(art)}
                >
                  <Trash2 className="size-3.5" />
                </Button>
              </Tooltip>
            </div>
          </div>
        ))}
      </div>

      <AlertDialog open={confirmDelete !== null} onOpenChange={(open) => !open && setConfirmDelete(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete artifact?</AlertDialogTitle>
            <AlertDialogDescription>
              This permanently removes <span className="font-mono text-foreground">{confirmDelete?.filename}</span>{" "}
              (<span className="font-mono">{confirmDelete?.id}</span>) and all {confirmDelete?.current_version ?? 1} snapshot version(s).
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleting}>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={() => void handleConfirmDelete()} disabled={deleting}>
              {deleting ? "Deleting…" : "Delete"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
