import { useEffect, useMemo, useRef, useState } from "react"
import { Check, ChevronsUpDown, Loader2, RefreshCw, TriangleAlert } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"
import { cn } from "@/lib/utils"
import { Pressable } from "@/components/ui/pressable"

export interface SelectOptionItem {
  value: string
  /** Primary display text (defaults to `value`). */
  label?: string
  /** Secondary muted line shown underneath `label`. */
  description?: string
  /** Extra searchable text (matched in addition to value, label, description). */
  keywords?: string
}

export type SelectOption = string | SelectOptionItem

interface NormalizedOption {
  value: string
  label: string
  description?: string
  searchText: string
}

function normalizeOption(o: SelectOption): NormalizedOption {
  if (typeof o === "string") {
    return { value: o, label: o, searchText: o.toLowerCase() }
  }
  const label = o.label ?? o.value
  const searchText = [o.value, label, o.description, o.keywords]
    .filter(Boolean)
    .join(" ")
    .toLowerCase()
  return { value: o.value, label, description: o.description, searchText }
}

export interface AsyncOptions {
  options: SelectOption[]
  warning?: string
}

/**
 * Searchable combobox: a button trigger opens a Radix Popover whose panel
 * holds the filter input + option list. Nothing renders until the trigger
 * is clicked/focused-opened; selecting or Enter commits and closes.
 */
export function SearchableSelect({ value, options, onChange, placeholder, allowCustom, fetchOptions, mapOption, id }: {
  value: string
  options: SelectOption[]
  onChange: (v: string) => void
  placeholder?: string
  /** Escape hatch: submit a raw value outside the option list (backends that accept free text). */
  allowCustom?: boolean
  /** Async mode: extra options loaded on first open (client-side filtered
   * with the sync `options`). Loading/error/warning states included. */
  fetchOptions?: () => Promise<AsyncOptions>
  /** Transform option-list selections before onChange (e.g. strip a display
   * suffix). Free-text commits pass through untouched. */
  mapOption?: (o: string) => string
  /** Forwarded to the trigger button (label association). */
  id?: string
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState("")
  const [fetched, setFetched] = useState<SelectOption[] | null>(null)
  const [warning, setWarning] = useState<string | undefined>(undefined)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fetchRef = useRef(fetchOptions)
  fetchRef.current = fetchOptions
  const loadedRef = useRef(false)

  function load() {
    const fn = fetchRef.current
    if (!fn || loadedRef.current) return
    loadedRef.current = true
    setLoading(true)
    setError(null)
    fn()
      .then((res) => {
        setFetched(res.options)
        setWarning(res.warning)
      })
      .catch((err: unknown) => {
        loadedRef.current = false
        setError(err instanceof Error ? err.message : "Failed to load options")
      })
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    if (open) {
      load()
      setQ("")
    }
  }, [open])

  function retry() {
    loadedRef.current = false
    load()
  }

  const all = useMemo<NormalizedOption[]>(() => {
    const sync = options.map(normalizeOption)
    if (!fetched) return sync
    const seen: Record<string, true> = {}
    for (const o of sync) seen[o.value] = true
    const extra = fetched.map(normalizeOption).filter((o) => !seen[o.value])
    return [...sync, ...extra]
  }, [options, fetched])

  const selectedItem = useMemo(() => all.find((o) => o.value === value), [all, value])

  const query = q.trim()
  const known = all.some((o) => o.value === query)
  const filtered = useMemo(
    () => (query ? all.filter((o) => o.searchText.includes(query.toLowerCase())) : all),
    [all, query],
  )

  function pick(o: NormalizedOption) {
    onChange(mapOption ? mapOption(o.value) : o.value)
    setOpen(false)
  }

  function commitCustom() {
    if (!query) return
    onChange(query)
    setOpen(false)
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          id={id}
          type="button"
          variant="outline"
          role="combobox"
          aria-expanded={open}
          className="w-full justify-between font-normal"
        >
          {value ? (
            <span className="flex min-w-0 items-center gap-2">
              <span dir="auto" className="truncate">{selectedItem ? selectedItem.label : value}</span>
              {selectedItem && selectedItem.label !== selectedItem.value ? (
                <span className="max-w-[40%] shrink-0 truncate font-mono text-xs text-muted-foreground">{selectedItem.value}</span>
              ) : null}
            </span>
          ) : (
            <span className="truncate text-muted-foreground/60 italic">{placeholder ?? "Select…"}</span>
          )}
          <ChevronsUpDown aria-hidden className="ml-2 size-4 shrink-0 opacity-50" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="p-1">
        <Input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && allowCustom && query && !known) {
              e.preventDefault()
              if (filtered.length === 1 && filtered[0]) {
                pick(filtered[0])
              } else if (filtered.length === 0) {
                commitCustom()
              }
            }
          }}
          placeholder={placeholder ?? "Type to filter…"}
          autoComplete="off"
          spellCheck={false}
        />
        {loading ? (
          <p className="flex items-center gap-1.5 px-2 py-2 text-sm text-muted-foreground" role="status">
            <Loader2 aria-hidden className="size-4 animate-spin" /> Loading options…
          </p>
        ) : null}
        {error ? (
          <p className="flex items-center gap-2 px-2 py-2 text-sm text-destructive" role="alert">
            <span>{error}</span>
            <Button variant="ghost"
              type="button"
              onClick={retry}
              className="inline-flex items-center gap-1 underline underline-offset-2"
            >
              <RefreshCw aria-hidden className="size-3.5" /> Retry
            </Button>
          </p>
        ) : null}
        {warning ? (
          <p className="mt-1.5 flex items-start gap-1.5 rounded-md border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-xs text-amber-800 dark:text-amber-200">
            <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0" />
            <span>{warning}</span>
          </p>
        ) : null}
        <div className="max-h-60 overflow-auto py-1">
          {allowCustom && query && !known ? (
            <Pressable
              type="button"
              onClick={commitCustom}
              className="block w-full rounded-sm px-2 py-1.5 text-left text-sm hover:bg-accent hover:text-accent-foreground"
            >
              Use &ldquo;{query}&rdquo;
            </Pressable>
          ) : null}
          {filtered.length === 0 && !(allowCustom && query && !known) ? (
            <p className="px-2 py-1.5 text-sm text-muted-foreground">No matches.</p>
          ) : null}
          {filtered.map((o) => (
            <Button variant="ghost"
              key={o.value}
              type="button"
              role="option"
              aria-selected={o.value === value}
              onClick={() => pick(o)}
              className={cn(
                "flex w-full items-start gap-2 rounded-sm px-2 py-1.5 text-left text-sm hover:bg-accent hover:text-accent-foreground",
                o.value === value && "font-medium",
              )}
            >
              <Check aria-hidden className={cn("mt-0.5 size-4 shrink-0", o.value === value ? "opacity-100" : "opacity-0")} />
              <span className="min-w-0 flex-1">
                <span className="block truncate">{o.label}</span>
                {o.description ? (
                  <span className="block truncate text-xs font-normal text-muted-foreground">{o.description}</span>
                ) : null}
              </span>
            </Button>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  )
}
