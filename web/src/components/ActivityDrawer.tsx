import { createContext, useContext, useEffect, useState, type ReactNode } from "react"
import { ActivityIcon, X } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { ActivityList } from "@/components/ActivityList"
import { useActivity } from "@/lib/queries"
import { cn } from "@/lib/utils"

interface ActivityDrawerContextValue {
  open: boolean
  setOpen: (open: boolean) => void
  toggle: () => void
}

const ActivityDrawerContext = createContext<ActivityDrawerContextValue | null>(null)
const noop = () => undefined

export function ActivityDrawerProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <ActivityDrawerContext.Provider
      value={{ open, setOpen, toggle: () => setOpen((v) => !v) }}
    >
      {children}
    </ActivityDrawerContext.Provider>
  )
}

// eslint-disable-next-line react-refresh/only-export-components
export function useActivityDrawer() {
  const ctx = useContext(ActivityDrawerContext)
  if (!ctx) {
    return { open: false, setOpen: noop, toggle: noop }
  }
  return ctx
}

/** Compact sidebar trigger (parallels ActivePtySidebarTrigger) surfacing active & global runs. */
export function ActivitySidebarTrigger({ collapsed = false, compact = false }: { collapsed?: boolean; compact?: boolean }) {
  const { open, toggle } = useActivityDrawer()
  const { data } = useActivity({ scope: "sidebar", limit: 30 })
  const activeCount = data?.active_count ?? 0
  const iconOnly = collapsed || compact

  return (
    <Button
      variant="ghost"
      type="button"
      onClick={toggle}
      aria-label={activeCount > 0 ? `Activity (${activeCount} active)` : "Activity"}
      title={activeCount > 0 ? `Activity (${activeCount} active)` : "Activity"}
      aria-expanded={open}
      data-testid={compact ? "activity-mobile-trigger" : "activity-sidebar-trigger"}
      className={cn(
        "flex h-9 w-full items-center justify-start gap-2 rounded-md border bg-background/60 px-2.5 text-xs font-medium transition-colors",
        open
          ? "bg-accent text-foreground"
          : "text-muted-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
        iconOnly && "size-9 w-9 justify-center px-0",
        compact && "h-8 w-8",
      )}
    >
      <span className="relative flex shrink-0 items-center justify-center">
        <ActivityIcon aria-hidden className="size-3.5" />
        {activeCount > 0 && (
          <span className="absolute -right-1 -top-1 flex size-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-75" />
            <span className="relative inline-flex size-2 rounded-full bg-sky-500" />
          </span>
        )}
      </span>
      {!iconOnly && (
        <>
          <span className="truncate">Activity</span>
          {activeCount > 0 && (
            <span className="ml-auto rounded-full bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-sky-600 dark:text-sky-400">
              {activeCount}
            </span>
          )}
        </>
      )}
    </Button>
  )
}

/** Slide-over drawer showing active runs and global/unscoped activity. */
export function ActivityDrawer() {
  const { open, setOpen } = useActivityDrawer()
  const [filterScope, setFilterScope] = useState<"sidebar" | "active" | "global">("sidebar")

  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false)
      }
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [open, setOpen])

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/30 backdrop-blur-[1px]"
      onClick={() => setOpen(false)}
      data-testid="activity-drawer"
    >
      <aside
        className="flex h-full w-full max-w-xl flex-col border-l border-border bg-background shadow-xl"
        onClick={(e) => e.stopPropagation()}
        aria-label="Activity drawer"
      >
        <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div className="flex items-center gap-2">
            <ActivityIcon aria-hidden className="size-4 text-muted-foreground" />
            <h2 className="text-sm font-semibold">Activity</h2>
          </div>
          <div className="flex items-center gap-1">
            {(
              [
                { id: "sidebar", label: "Active & Global" },
                { id: "active", label: "Active" },
                { id: "global", label: "Global" },
              ] as const
            ).map((tab) => (
              <Button
                key={tab.id}
                variant="ghost"
                size="xs"
                type="button"
                onClick={() => setFilterScope(tab.id)}
                className={cn(
                  "h-auto rounded-md px-2 py-1 text-[11px] font-medium transition-colors",
                  filterScope === tab.id
                    ? "bg-accent text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {tab.label}
              </Button>
            ))}
            <Button
              size="icon-sm"
              variant="quiet"
              aria-label="Close activity drawer"
              onClick={() => setOpen(false)}
            >
              <X aria-hidden className="size-4" />
            </Button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-4">
          <ActivityList
            scope={filterScope}
            compact
            limit={40}
            emptyText={
              filterScope === "active"
                ? "No active runs or flows right now."
                : "No active or global activity yet."
            }
          />
        </div>
      </aside>
    </div>
  )
}
