import { useMemo, useState } from "react"
import { Check, ChevronDown, FolderGit2, X } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/components/ui/command"
import { Tooltip, TooltipProvider } from "@/components/ui/tooltip"
import type { DashboardRepoEntry, DashboardRepoScope, RepoSectionBreakdown } from "@/lib/useDashboardRepoScope"
import { cn } from "@/lib/utils"

const MAX_VISIBLE_REPOS = 6

export function formatRepoBreakdown(b: RepoSectionBreakdown): string {
  const parts: string[] = []
  if (b.active > 0) parts.push(`${b.active} active`)
  if (b.deactivated > 0) parts.push(`${b.deactivated} deactivated`)
  if (b.deleted > 0) parts.push(`${b.deleted} deleted`)
  if (b.candidatePrs > 0) parts.push(`${b.candidatePrs} ${b.candidatePrs === 1 ? "PR" : "PRs"}`)
  if (b.candidateIssues > 0) parts.push(`${b.candidateIssues} ${b.candidateIssues === 1 ? "issue" : "issues"}`)
  if (b.candidateWorktrees > 0) parts.push(`${b.candidateWorktrees} unregistered`)
  if (b.hasReleaseBranch) parts.push("release branch")
  return parts.join(" · ") || "No items"
}

function pillClass(active: boolean): string {
  return cn(
    "inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-xs transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
    active
      ? "bg-primary font-medium text-primary-foreground shadow-xs"
      : "border border-border/60 bg-background/70 text-foreground/90 hover:bg-background hover:text-foreground",
  )
}

function countClass(active: boolean, count: number): string {
  return cn(
    "rounded px-1 py-0.5 font-mono text-[11px] leading-none tabular-nums",
    active
      ? "bg-primary-foreground/20 text-primary-foreground"
      : count > 0
        ? "bg-muted text-foreground/80"
        : "text-muted-foreground",
  )
}

export function RepoScopeBar({ scope }: { scope: DashboardRepoScope }) {
  const [moreOpen, setMoreOpen] = useState(false)
  const { repoFilter, setRepo, entries, totalActive, otherCount } = scope

  const { visible, overflowCount } = useMemo(() => {
    if (entries.length <= MAX_VISIBLE_REPOS) {
      return { visible: entries, overflowCount: 0 }
    }
    const top = entries.slice(0, MAX_VISIBLE_REPOS)
    const activeInTop = !repoFilter || repoFilter === "(other)" || top.some((e) => e.name === repoFilter)
    if (activeInTop) {
      return { visible: top, overflowCount: entries.length - MAX_VISIBLE_REPOS }
    }
    const activeEntry = entries.find((e) => e.name === repoFilter)
    if (!activeEntry) {
      return { visible: top, overflowCount: entries.length - MAX_VISIBLE_REPOS }
    }
    return {
      visible: [...entries.slice(0, MAX_VISIBLE_REPOS - 1), activeEntry],
      overflowCount: entries.length - MAX_VISIBLE_REPOS,
    }
  }, [entries, repoFilter])

  if (entries.length === 0 && otherCount === 0) return null

  const isFiltered = repoFilter !== ""

  return (
    <TooltipProvider>
      <div
        role="region"
        aria-label="Repository filter"
        className={cn(
          "mb-4 flex flex-wrap items-center gap-2 rounded-lg border px-2.5 py-2 transition-colors duration-150",
          isFiltered ? "border-primary/40 bg-primary/[0.04]" : "border-border/80 bg-muted/35",
        )}
      >
        <span className="inline-flex items-center gap-1.5 pr-1 text-xs font-medium text-muted-foreground">
          <FolderGit2 className="size-3.5 shrink-0" aria-hidden />
          Repo
        </span>

        <div className="flex flex-1 flex-wrap items-center gap-1.5">
          <button
            type="button"
            aria-pressed={!isFiltered}
            onClick={() => setRepo("")}
            className={pillClass(!isFiltered)}
          >
            <span>All repos</span>
            <span className={countClass(!isFiltered, totalActive)}>{totalActive}</span>
          </button>

          {visible.map((entry: DashboardRepoEntry) => {
            const active = repoFilter === entry.name
            return (
              <Tooltip key={entry.name} label={formatRepoBreakdown(entry.breakdown)}>
                <button
                  type="button"
                  aria-pressed={active}
                  onClick={() => setRepo(active ? "" : entry.name)}
                  className={pillClass(active)}
                >
                  <span className="max-w-[160px] truncate">{entry.name}</span>
                  <span className={countClass(active, entry.activeCount)}>{entry.activeCount}</span>
                </button>
              </Tooltip>
            )
          })}

          {otherCount > 0 ? (
            <button
              type="button"
              aria-pressed={repoFilter === "(other)"}
              onClick={() => setRepo(repoFilter === "(other)" ? "" : "(other)")}
              className={pillClass(repoFilter === "(other)")}
            >
              <span>(other)</span>
              <span className={countClass(repoFilter === "(other)", otherCount)}>{otherCount}</span>
            </button>
          ) : null}

          {overflowCount > 0 ? (
            <Popover open={moreOpen} onOpenChange={setMoreOpen}>
              <PopoverTrigger asChild>
                <Button variant="outline" size="xs" className="h-7 gap-1 text-xs">
                  More (+{overflowCount})
                  <ChevronDown className="size-3" aria-hidden />
                </Button>
              </PopoverTrigger>
              <PopoverContent align="start" className="w-72 p-0">
                <Command>
                  <CommandInput placeholder="Filter repositories…" />
                  <CommandList className="max-h-64">
                    <CommandEmpty>No matching repository.</CommandEmpty>
                    {entries.map((entry) => {
                      const active = repoFilter === entry.name
                      return (
                        <CommandItem
                          key={entry.name}
                          value={entry.name}
                          onSelect={() => {
                            setRepo(active ? "" : entry.name)
                            setMoreOpen(false)
                          }}
                          className="flex items-center justify-between gap-2 px-2.5 py-1.5 text-xs"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <Check className={cn("size-3.5 shrink-0", active ? "opacity-100" : "opacity-0")} aria-hidden />
                              <span className="truncate font-medium">{entry.name}</span>
                            </div>
                            <p className="truncate pl-5 text-[11px] text-muted-foreground">
                              {formatRepoBreakdown(entry.breakdown)}
                            </p>
                          </div>
                          <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                            {entry.activeCount}
                          </span>
                        </CommandItem>
                      )
                    })}
                  </CommandList>
                </Command>
              </PopoverContent>
            </Popover>
          ) : null}
        </div>

        {isFiltered ? (
          <Button
            variant="quiet"
            size="xs"
            onClick={() => setRepo("")}
            aria-label="Clear repository filter"
            className="h-7 gap-1 text-xs"
          >
            <X className="size-3.5" aria-hidden />
            Clear
          </Button>
        ) : null}
      </div>
    </TooltipProvider>
  )
}
