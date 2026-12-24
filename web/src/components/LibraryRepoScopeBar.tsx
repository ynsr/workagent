import { FolderGit2 } from "@/components/ui/icon"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

/** Compact scope banner for Automation Library tabs (shows matching repo + global items by default). */
export function LibraryRepoScopeBar({
  activeRepo,
  includeGlobal,
  onIncludeGlobalChange,
  hiddenGlobalCount,
  hiddenOtherRepoCount,
  onClearRepo,
}: {
  activeRepo: string
  includeGlobal: boolean
  onIncludeGlobalChange: (next: boolean) => void
  hiddenGlobalCount: number
  hiddenOtherRepoCount: number
  onClearRepo: () => void
}) {
  if (!activeRepo) return null

  return (
    <div
      role="region"
      aria-label="Library repository scope"
      className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/30 bg-primary/[0.04] px-3 py-2 text-xs"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
          <FolderGit2 aria-hidden className="size-3.5 text-primary" />
          Scoped to <Badge variant="secondary" className="font-mono">{activeRepo}</Badge>
        </span>
        {hiddenOtherRepoCount > 0 ? (
          <span className="text-muted-foreground">
            {hiddenOtherRepoCount} other-repo hidden
          </span>
        ) : null}
        {!includeGlobal && hiddenGlobalCount > 0 ? (
          <span className="text-muted-foreground">
            {hiddenGlobalCount} global hidden
          </span>
        ) : null}
      </div>
      <div className="flex items-center gap-3">
        <label className="flex cursor-pointer items-center gap-1.5 text-muted-foreground hover:text-foreground">
          <input
            type="checkbox"
            checked={includeGlobal}
            onChange={(e) => onIncludeGlobalChange(e.target.checked)}
          />
          Include global
        </label>
        <Button variant="ghost" size="xs" onClick={onClearRepo}>
          Show all repos
        </Button>
      </div>
    </div>
  )
}
