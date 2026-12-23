import { useEffect, useState } from "react"
import { toast } from "sonner"
import {
  AlertCircle,
  Clock,
  Database,
  RefreshCw,
  Trash2,
} from "@/components/ui/icon"
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { errorText } from "@/components/StatusFeedback"
import type { CacheEntry, CacheStatus } from "@/lib/api"
import { useCaches, useClearCache, useRefreshCache } from "@/lib/queries"
import { cn } from "@/lib/utils"

/** Format remaining freshness seconds as a compact human countdown (e.g. `8m 42s`, `2h 15m`, `0s`). */
/* eslint-disable-next-line react-refresh/only-export-components */
export function formatRemaining(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  const remS = s % 60
  if (m < 60) return remS > 0 ? `${m}m ${remS}s` : `${m}m`
  const h = Math.floor(m / 60)
  const remM = m % 60
  if (h < 24) return remM > 0 ? `${h}h ${remM}m` : `${h}h`
  const d = Math.floor(h / 24)
  const remH = h % 24
  return remH > 0 ? `${d}d ${remH}h` : `${d}d`
}

function formatUpdatedRelative(iso: string | null): string {
  if (!iso) return "never"
  const ms = Date.parse(iso)
  if (Number.isNaN(ms)) return "—"
  const diff = Math.max(0, Date.now() - ms)
  if (diff < 10_000) return "just now"
  const s = Math.floor(diff / 1000)
  if (s < 60) return `${s}s ago`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ago`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ago`
  const d = Math.floor(h / 24)
  return `${d}d ago`
}

function statusBadgeClass(status: CacheStatus): string {
  switch (status) {
    case "fresh":
      return "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
    case "refreshing":
      return "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300"
    case "stale":
      return "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
    case "error":
      return "border-destructive/40 bg-destructive/10 text-destructive"
    case "empty":
    default:
      return "border-border bg-muted text-muted-foreground"
  }
}

export function CacheStatusDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { data, isPending, isError, error, dataUpdatedAt, refetch } = useCaches(open)
  const refreshCache = useRefreshCache()
  const clearCache = useClearCache()
  const [elapsedSec, setElapsedSec] = useState(0)
  const [busyCache, setBusyCache] = useState<string | null>(null)

  useEffect(() => {
    setElapsedSec(0)
  }, [dataUpdatedAt])

  useEffect(() => {
    if (!open) return
    const id = setInterval(() => {
      setElapsedSec((prev) => prev + 1)
    }, 1000)
    return () => clearInterval(id)
  }, [open])

  const caches = data?.caches ?? []

  async function handleRefresh(entry: CacheEntry) {
    setBusyCache(`refresh:${entry.name}`)
    try {
      await refreshCache.mutateAsync(entry.name)
      toast.success(`Refreshing ${entry.label}`)
      void refetch()
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setBusyCache(null)
    }
  }

  async function handleClear(entry: CacheEntry) {
    setBusyCache(`clear:${entry.name}`)
    try {
      await clearCache.mutateAsync(entry.name)
      toast.success(`Cleared ${entry.label}; rebuilding in background`)
      void refetch()
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setBusyCache(null)
    }
  }

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent className="max-w-2xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <Database aria-hidden className="size-4" />
            Cache status
          </AlertDialogTitle>
          <AlertDialogDescription>
            Persistent SQLite caches kept fresh by the background scheduler. Refreshing keeps
            existing rows visible; clearing deletes rows and rebuilds automatically.
          </AlertDialogDescription>
        </AlertDialogHeader>

        <div className="max-h-[60vh] space-y-2 overflow-y-auto pr-1">
          {isPending && caches.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-foreground">Loading cache status…</p>
          ) : isError && caches.length === 0 ? (
            <p className="py-6 text-center text-sm text-destructive">{errorText(error)}</p>
          ) : (
            caches.map((entry) => {
              const remaining =
                entry.status === "fresh"
                  ? Math.max(0, entry.remaining_seconds - elapsedSec)
                  : 0
              const isRefreshing =
                entry.status === "refreshing" || busyCache === `refresh:${entry.name}`
              const isClearing = busyCache === `clear:${entry.name}`
              const nextTooltip = entry.next_refresh_at
                ? `Next scheduled poll: ${new Date(entry.next_refresh_at).toLocaleString()}`
                : "No scheduled poll yet"

              return (
                <div
                  key={entry.name}
                  className="flex flex-col gap-2 rounded-lg border bg-card p-3 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium">{entry.label}</span>
                      <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                        {entry.name}
                      </code>
                      <Badge
                        variant="outline"
                        className={cn("text-[11px] capitalize", statusBadgeClass(entry.status))}
                      >
                        {entry.status}
                      </Badge>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                      <span>
                        {entry.row_count} {entry.row_count === 1 ? "row" : "rows"}
                      </span>
                      <span title={entry.updated_at ?? "Never updated"}>
                        Updated {formatUpdatedRelative(entry.updated_at)}
                      </span>
                      <span className="inline-flex items-center gap-1" title={nextTooltip}>
                        <Clock aria-hidden className="size-3" />
                        <span>Fresh: {formatRemaining(remaining)}</span>
                      </span>
                    </div>
                    {entry.last_error ? (
                      <p className="flex items-start gap-1.5 text-xs text-destructive">
                        <AlertCircle aria-hidden className="mt-0.5 size-3.5 shrink-0" />
                        <span className="break-words">{entry.last_error}</span>
                      </p>
                    ) : null}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => void handleRefresh(entry)}
                      disabled={isRefreshing || isClearing}
                      aria-label={`Refresh ${entry.label}`}
                    >
                      <RefreshCw
                        aria-hidden
                        className={cn("size-3.5", isRefreshing && "animate-spin")}
                      />
                      Refresh now
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => void handleClear(entry)}
                      disabled={isClearing}
                      aria-label={`Clear ${entry.label}`}
                      title={`Delete all ${entry.name} rows and rebuild`}
                    >
                      <Trash2 aria-hidden className="size-3.5" />
                      Clear
                    </Button>
                  </div>
                </div>
              )
            })
          )}
        </div>

        <AlertDialogFooter>
          <AlertDialogCancel>Close</AlertDialogCancel>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** Compact trigger button (sidebar / top bar) showing an indicator dot when any cache needs attention. */
export function CacheStatusTrigger({
  collapsed = false,
  compact = false,
  onOpen,
}: {
  collapsed?: boolean
  compact?: boolean
  onOpen: () => void
}) {
  const { data } = useCaches(true)
  const caches = data?.caches ?? []
  const hasError = caches.some((c) => c.status === "error")
  const hasRefreshing = caches.some((c) => c.status === "refreshing")
  const hasStale = caches.some((c) => c.status === "stale")

  const dotClass = hasError
    ? "bg-destructive"
    : hasRefreshing
      ? "animate-pulse bg-sky-500"
      : hasStale
        ? "bg-amber-500"
        : null

  const label = hasError
    ? "Caches (error)"
    : hasRefreshing
      ? "Caches (refreshing)"
      : hasStale
        ? "Caches (stale)"
        : "Caches"

  if (compact) {
    return (
      <Button variant="ghost"
        type="button"
        onClick={onOpen}
        aria-label={label}
        title={label}
        className="relative flex size-8 items-center justify-center rounded-md border bg-background text-muted-foreground transition-colors hover:text-foreground"
      >
        <Database aria-hidden className="size-3.5" />
        {dotClass ? (
          <span
            aria-hidden
            className={cn("absolute top-1 right-1 size-1.5 rounded-full", dotClass)}
          />
        ) : null}
      </Button>
    )
  }

  return (
    <Button variant="ghost"
      type="button"
      onClick={onOpen}
      aria-label={label}
      title={label}
      className={cn(
        "relative flex items-center gap-2 rounded-md border bg-background/60 text-xs text-muted-foreground transition-colors hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
        collapsed ? "size-9 justify-center" : "h-9 w-full px-2.5",
      )}
    >
      <Database aria-hidden className="size-3.5 shrink-0" />
      {collapsed ? null : <span className="flex-1 text-left">Caches</span>}
      {dotClass ? (
        <span
          aria-hidden
          className={cn(
            "size-2 shrink-0 rounded-full",
            collapsed && "absolute top-1.5 right-1.5",
            dotClass,
          )}
        />
      ) : null}
    </Button>
  )
}
