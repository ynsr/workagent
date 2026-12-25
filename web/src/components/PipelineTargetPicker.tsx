import { useMemo, useState } from "react"
import { Button } from "@/components/ui/button"
import { ChevronsUpDown } from "@/components/ui/icon"
import { Input } from "@/components/ui/input"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { useCandidatesIssues, useCandidatesPrs, useStatusAll } from "@/lib/queries"

interface TargetOption {
  value: string
  label: string
  group: "Worktree" | "Open PR" | "Issue"
}

export interface PipelineTargetPickerProps {
  value: string
  onChange: (next: string) => void
  placeholder?: string
  ariaLabel?: string
}

export function PipelineTargetPicker({
  value,
  onChange,
  placeholder = "Ref, issue key, or PR URL…",
  ariaLabel = "Target ref",
}: PipelineTargetPickerProps) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState("")

  const statusQ = useStatusAll()
  const prsQ = useCandidatesPrs()
  const issuesQ = useCandidatesIssues()

  const options = useMemo<TargetOption[]>(() => {
    const out: TargetOption[] = []
    const seen = new Set<string>()

    const statusMap = statusQ.data ?? {}
    for (const [key, entry] of Object.entries(statusMap)) {
      if (!entry || entry.deleted_at) continue
      if (!seen.has(key)) {
        seen.add(key)
        const label = entry.branch ? `${key} (${entry.branch})` : key
        out.push({ value: key, label, group: "Worktree" })
      }
    }

    for (const pr of prsQ.data?.prs ?? []) {
      const ref = pr.url || `${pr.repo}#${pr.number}`
      if (!ref || seen.has(ref)) continue
      seen.add(ref)
      out.push({
        value: ref,
        label: `${pr.repo}#${pr.number} — ${pr.title}`,
        group: "Open PR",
      })
    }

    for (const issue of issuesQ.data?.issues ?? []) {
      const ref = issue.key
      if (!ref || seen.has(ref)) continue
      seen.add(ref)
      out.push({
        value: ref,
        label: `${issue.key} — ${issue.title}`,
        group: "Issue",
      })
    }

    return out
  }, [statusQ.data, prsQ.data, issuesQ.data])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return options.slice(0, 25)
    return options
      .filter(
        (o) =>
          o.value.toLowerCase().includes(q) || o.label.toLowerCase().includes(q),
      )
      .slice(0, 25)
  }, [options, query])

  return (
    <div className="flex items-center gap-1">
      <Input
        aria-label={ariaLabel}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="h-8 text-xs font-mono"
      />
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            size="icon-sm"
            variant="outline"
            aria-label="Pick target from worktrees, PRs, or issues"
          >
            <ChevronsUpDown className="size-3.5" />
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-80 space-y-2 p-2" align="end">
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter worktrees, PRs, issues…"
            className="h-8 text-xs"
          />
          <div className="max-h-56 divide-y divide-border/60 overflow-y-auto">
            {filtered.length === 0 ? (
              <p className="px-2 py-3 text-xs text-muted-foreground">
                No matching targets. Type any ref directly in the field.
              </p>
            ) : (
              filtered.map((opt) => (
                <Button
                  key={opt.value}
                  variant="ghost"
                  size="xs"
                  onClick={() => {
                    onChange(opt.value)
                    setOpen(false)
                  }}
                  className="flex h-auto w-full flex-col items-start gap-0.5 rounded-none px-2 py-1.5 text-left"
                >
                  <span className="w-full truncate text-xs font-medium text-foreground">
                    {opt.label}
                  </span>
                  <span className="text-[11px] text-muted-foreground">
                    {opt.group}
                  </span>
                </Button>
              ))
            )}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  )
}
