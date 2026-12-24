import { useMemo, useState } from "react"
import { Check, ChevronDown, FolderGit2 } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/components/ui/command"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { useActiveRepo } from "@/lib/activeRepo"
import { cn } from "@/lib/utils"

/** Compact active-repo selector trigger (sidebar / mobile top bar) with a searchable Command popover. */
export function RepoScopeTrigger({
  collapsed = false,
  compact = false,
}: {
  collapsed?: boolean
  compact?: boolean
}) {
  const { activeRepo, setActiveRepo, isExcluded, repos } = useActiveRepo()
  const [open, setOpen] = useState(false)

  const sortedNames = useMemo(
    () => [...new Set(repos.map((r) => r.name))].sort((a, b) => a.localeCompare(b)),
    [repos],
  )

  const isFiltered = activeRepo !== ""
  const displayLabel = isFiltered ? activeRepo : "All repos"
  const dotClass = isFiltered
    ? isExcluded
      ? "bg-muted-foreground/60"
      : "bg-primary"
    : null

  const ariaLabel = isFiltered
    ? isExcluded
      ? `Active repo: ${activeRepo} (not applied on this page)`
      : `Active repo: ${activeRepo}`
    : "Active repo: All repos"

  function selectRepo(next: string) {
    setActiveRepo(next)
    setOpen(false)
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        {compact ? (
          <Button
            variant="ghost"
            type="button"
            aria-label={ariaLabel}
            title={ariaLabel}
            className={cn(
              "relative flex size-8 items-center justify-center rounded-md border bg-background text-muted-foreground transition-colors hover:text-foreground",
              isFiltered && !isExcluded && "border-primary/40 text-foreground",
              isFiltered && isExcluded && "opacity-75",
            )}
          >
            <FolderGit2 aria-hidden className="size-3.5" />
            {dotClass ? (
              <span
                aria-hidden
                className={cn("absolute top-1 right-1 size-1.5 rounded-full", dotClass)}
              />
            ) : null}
          </Button>
        ) : (
          <Button
            variant="ghost"
            type="button"
            aria-label={ariaLabel}
            title={ariaLabel}
            className={cn(
              "relative flex items-center gap-2 rounded-md border bg-background/60 text-xs text-muted-foreground transition-colors hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
              collapsed ? "size-9 justify-center" : "h-9 w-full px-2.5",
              isFiltered && !isExcluded && "border-primary/40 text-foreground",
              isFiltered && isExcluded && "opacity-75",
            )}
          >
            <FolderGit2 aria-hidden className="size-3.5 shrink-0" />
            {collapsed ? null : (
              <>
                <span className="flex-1 truncate text-left">{displayLabel}</span>
                {dotClass ? (
                  <span aria-hidden className={cn("size-2 shrink-0 rounded-full", dotClass)} />
                ) : null}
                <ChevronDown aria-hidden className="size-3 shrink-0 opacity-60" />
              </>
            )}
            {collapsed && dotClass ? (
              <span
                aria-hidden
                className={cn("absolute top-1.5 right-1.5 size-2 rounded-full", dotClass)}
              />
            ) : null}
          </Button>
        )}
      </PopoverTrigger>
      <PopoverContent
        align="start"
        side={collapsed ? "right" : "bottom"}
        className="w-72 p-0"
      >
        <Command>
          {isExcluded ? (
            <div className="border-b bg-muted/50 px-3 py-2 text-[11px] leading-snug text-muted-foreground">
              Not applied on this page — applies to Dashboard, Messages, Runs &amp; Flows, Prodtests, and Library.
            </div>
          ) : null}
          <CommandInput placeholder="Filter repositories…" />
          <CommandList className="max-h-64">
            <CommandEmpty>No matching repository.</CommandEmpty>
            <CommandItem
              value="__all__ All repos"
              onSelect={() => selectRepo("")}
              className="flex items-center gap-2 px-2.5 py-1.5 text-xs"
            >
              <Check className={cn("size-3.5 shrink-0", !isFiltered ? "opacity-100" : "opacity-0")} aria-hidden />
              <span className="font-medium">All repos</span>
            </CommandItem>
            {sortedNames.map((name) => {
              const active = activeRepo === name
              return (
                <CommandItem
                  key={name}
                  value={name}
                  onSelect={() => selectRepo(active ? "" : name)}
                  className="flex items-center gap-2 px-2.5 py-1.5 text-xs"
                >
                  <Check className={cn("size-3.5 shrink-0", active ? "opacity-100" : "opacity-0")} aria-hidden />
                  <span className="truncate">{name}</span>
                </CommandItem>
              )
            })}
            {activeRepo === "(other)" ? (
              <CommandItem
                value="(other)"
                onSelect={() => selectRepo("")}
                className="flex items-center gap-2 px-2.5 py-1.5 text-xs"
              >
                <Check className="size-3.5 shrink-0 opacity-100" aria-hidden />
                <span className="truncate">(other)</span>
              </CommandItem>
            ) : null}
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  )
}
