import { Fragment, useMemo, useState } from "react"
import { useNavigate } from "react-router-dom"
import {
  Compass,
  FolderGit2,
  GitBranch,
  Library,
  Moon,
  Plus,
  Settings,
  SquareTerminal,
  Sun,
  Zap,
} from "@/components/ui/icon"
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
} from "@/components/ui/command"
import { useActivityDrawer } from "@/components/ActivityDrawer"
import { useHotkeys } from "@/hooks/useHotkeys"
import { shortId } from "@/lib/format"
import {
  useActions,
  useFlowTemplates,
  useRepos,
  useRuns,
  useStatusAll,
  useStatusDeleted,
  useStatusInactive,
} from "@/lib/queries"
import { useTheme } from "@/lib/theme"

export type PaletteCategory =
  | "Quick actions"
  | "Worktrees"
  | "Repos"
  | "Flow templates"
  | "Actions"
  | "Recent runs"
  | "Navigation"

export interface PaletteItem {
  id: string
  category: PaletteCategory
  label: string
  subtitle?: string
  badge?: string
  keywords?: string
  onSelect: () => void
}

const NAV_ROUTES = [
  { to: "/", label: "Dashboard", keywords: "home worktrees status board" },
  { to: "/launch", label: "Launch", keywords: "start review sync cleanup" },
  { to: "/messages", label: "Messages", keywords: "mattermost threads" },
  { to: "/message-launch", label: "Message Launch", keywords: "mattermost run" },
  { to: "/pipelines", label: "Pipelines", keywords: "waves dag orchestration batch" },
  { to: "/pipelines/new", label: "New Pipeline", keywords: "create launch builder wave dag" },
  { to: "/library?tab=pipeline-templates", label: "Pipeline Templates", keywords: "templates pipelines yaml" },
  { to: "/prodtests", label: "Prodtests", keywords: "production verification" },
  { to: "/prodtest-launch", label: "Prodtest Launch", keywords: "plan run" },
  { to: "/flow-templates", label: "Flow Templates", keywords: "templates workflows" },
  { to: "/actions", label: "Actions", keywords: "custom actions prompts" },
  { to: "/repos", label: "Repos", keywords: "repositories git" },
  { to: "/trackers", label: "Trackers", keywords: "jira github gitlab" },
  { to: "/links", label: "Links", keywords: "worktree links" },
  { to: "/doctor", label: "Doctor", keywords: "health diagnostics" },
  { to: "/settings", label: "Settings", keywords: "preferences config theme" },
] as const

const CATEGORY_ORDER: PaletteCategory[] = [
  "Quick actions",
  "Worktrees",
  "Repos",
  "Flow templates",
  "Actions",
  "Recent runs",
  "Navigation",
]

function categoryIcon(category: PaletteCategory) {
  switch (category) {
    case "Quick actions":
      return Zap
    case "Worktrees":
      return GitBranch
    case "Repos":
      return FolderGit2
    case "Flow templates":
      return Library
    case "Actions":
      return Zap
    case "Recent runs":
      return SquareTerminal
    case "Navigation":
      return Compass
  }
}

/** Rank-based filter: exact/prefix label match > substring label > subtitle/keywords/category. */
export function filterPaletteItems(items: PaletteItem[], rawQuery: string): PaletteItem[] {
  const q = rawQuery.trim().toLowerCase()
  if (!q) return items

  const tokens = q.split(/\s+/).filter(Boolean)
  const scored: { item: PaletteItem; score: number }[] = []

  for (const item of items) {
    const label = item.label.toLowerCase()
    const hay = `${label} ${(item.subtitle ?? "").toLowerCase()} ${(item.badge ?? "").toLowerCase()} ${(item.keywords ?? "").toLowerCase()} ${item.category.toLowerCase()}`
    if (!tokens.every((t) => hay.includes(t))) continue

    let score = 0
    if (label === q) score += 100
    else if (label.startsWith(q)) score += 60
    else if (label.includes(q)) score += 30
    else score += 10
    scored.push({ item, score })
  }

  scored.sort((a, b) => b.score - a.score)
  return scored.map((s) => s.item)
}

export interface CommandPaletteProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function CommandPalette({ open, onOpenChange }: CommandPaletteProps) {
  // Global Cmd+K / Ctrl+K toggle (works even when typing in an input)
  useHotkeys([
    {
      key: "Mod+K",
      allowInInputs: true,
      handler: () => onOpenChange(!open),
    },
  ])

  if (!open) return null

  return <CommandPaletteContent onOpenChange={onOpenChange} />
}

function CommandPaletteContent({ onOpenChange }: { onOpenChange: (open: boolean) => void }) {
  const navigate = useNavigate()
  const { setOpen: setActivityOpen } = useActivityDrawer()
  const { resolved, setTheme } = useTheme()
  const [query, setQuery] = useState("")

  const { data: activeStatus } = useStatusAll()
  const { data: inactiveStatus } = useStatusInactive()
  const { data: deletedStatus } = useStatusDeleted()
  const { data: repos } = useRepos()
  const { data: flowTemplates } = useFlowTemplates()
  const { data: actions } = useActions()
  const { data: runs } = useRuns()

  function go(to: string) {
    onOpenChange(false)
    navigate(to)
  }

  const allItems = useMemo<PaletteItem[]>(() => {
    const out: PaletteItem[] = []
    const seenWorktrees = new Set<string>()

    out.push(
      {
        id: "quick:theme",
        category: "Quick actions",
        label: resolved === "dark" ? "Switch to light theme" : "Switch to dark theme",
        keywords: "theme appearance dark light mode",
        onSelect: () => {
          setTheme(resolved === "dark" ? "light" : "dark")
          onOpenChange(false)
        },
      },
      {
        id: "quick:activity",
        category: "Quick actions",
        label: "Open Activity drawer",
        keywords: "activity runs flows live global logs",
        onSelect: () => {
          onOpenChange(false)
          setActivityOpen(true)
        },
      },
      {
        id: "quick:launch",
        category: "Quick actions",
        label: "New task",
        subtitle: "/launch",
        keywords: "launch start issue new task",
        onSelect: () => go("/launch"),
      },
      {
        id: "quick:pipeline",
        category: "Quick actions",
        label: "Create pipeline",
        subtitle: "/pipelines/new",
        keywords: "pipeline wave dag launch new",
        onSelect: () => go("/pipelines/new"),
      },
      {
        id: "quick:settings",
        category: "Quick actions",
        label: "Open settings",
        subtitle: "/settings",
        keywords: "settings preferences config",
        onSelect: () => go("/settings"),
      },
    )

    const addWorktree = (
      key: string,
      entry: { branch?: string; repo?: string; pr?: string; deleted_at?: string; active?: number },
      statusLabel: string,
    ) => {
      if (seenWorktrees.has(key)) return
      seenWorktrees.add(key)
      out.push({
        id: `wt:${key}`,
        category: "Worktrees",
        label: key,
        subtitle: [entry.branch, entry.repo, entry.pr].filter(Boolean).join(" · "),
        badge: statusLabel,
        keywords: `${key} ${entry.branch ?? ""} ${entry.repo ?? ""} ${statusLabel}`,
        onSelect: () => go(`/?q=${encodeURIComponent(key)}`),
      })
    }

    for (const [key, entry] of Object.entries(activeStatus ?? {})) {
      addWorktree(key, entry, "active")
    }
    for (const [key, entry] of Object.entries(inactiveStatus ?? {})) {
      if (entry.active === 0 && !entry.deleted_at) {
        addWorktree(key, entry, "deactivated")
      }
    }
    for (const [key, entry] of Object.entries(deletedStatus ?? {})) {
      if (entry.deleted_at) {
        addWorktree(key, entry, "deleted")
      }
    }

    for (const repo of repos ?? []) {
      out.push({
        id: `repo:${repo.name}`,
        category: "Repos",
        label: repo.name,
        subtitle: repo.path,
        keywords: `${repo.name} ${repo.path} ${repo.default_branch ?? ""}`,
        onSelect: () => go(`/?repo=${encodeURIComponent(repo.name)}`),
      })
    }

    for (const tpl of flowTemplates?.templates ?? []) {
      out.push({
        id: `flow-tpl:${tpl.label}`,
        category: "Flow templates",
        label: tpl.name || tpl.label,
        subtitle: tpl.label,
        keywords: `${tpl.label} ${tpl.name} ${tpl.category ?? ""}`,
        onSelect: () => go(`/flow-templates`),
      })
    }

    for (const action of actions?.actions ?? []) {
      out.push({
        id: `action:${action.label}`,
        category: "Actions",
        label: action.name || action.label,
        subtitle: action.label,
        keywords: `${action.label} ${action.name} ${action.category ?? ""}`,
        onSelect: () => go(`/actions`),
      })
    }

    const recentRuns = [...(runs ?? [])]
      .sort((a, b) => b.created - a.created)
      .slice(0, 15)
    for (const run of recentRuns) {
      out.push({
        id: `run:${run.id}`,
        category: "Recent runs",
        label: `${run.command} · ${run.target || shortId(run.id)}`,
        subtitle: shortId(run.id),
        badge: run.state,
        keywords: `${run.id} ${run.command} ${run.target} ${run.state} ${run.worktree}`,
        onSelect: () => go(`/runs/${encodeURIComponent(run.id)}`),
      })
    }

    for (const route of NAV_ROUTES) {
      out.push({
        id: `nav:${route.to}`,
        category: "Navigation",
        label: route.label,
        subtitle: route.to,
        keywords: route.keywords,
        onSelect: () => go(route.to),
      })
    }

    return out
  }, [
    resolved,
    setTheme,
    activeStatus,
    inactiveStatus,
    deletedStatus,
    repos,
    flowTemplates,
    actions,
    runs,
  ])

  const grouped = useMemo(() => {
    const byCat = new Map<PaletteCategory, PaletteItem[]>()
    for (const cat of CATEGORY_ORDER) byCat.set(cat, [])
    for (const item of allItems) {
      byCat.get(item.category)?.push(item)
    }
    return CATEGORY_ORDER.map((category) => ({
      category,
      items: byCat.get(category) ?? [],
    })).filter((g) => g.items.length > 0)
  }, [allItems])

  function renderItemIcon(item: PaletteItem) {
    if (item.id === "quick:theme") {
      return resolved === "dark" ? Sun : Moon
    }
    if (item.id === "quick:launch") return Plus
    if (item.id === "quick:settings") return Settings
    return categoryIcon(item.category)
  }

  return (
    <CommandDialog
      open
      onOpenChange={onOpenChange}
      label="Command palette"
      commandProps={{ loop: true }}
    >
      <CommandInput
        autoFocus
        placeholder="Jump to worktree, repo, flow, action, run, or page…"
        value={query}
        onValueChange={setQuery}
      />
      <CommandList>
        <CommandEmpty>No matching commands for “{query}”.</CommandEmpty>
        {grouped.map((group, idx) => (
          <Fragment key={group.category}>
            {idx > 0 ? <CommandSeparator /> : null}
            <CommandGroup heading={group.category}>
              {group.items.map((item) => {
                const Icon = renderItemIcon(item)
                return (
                  <CommandItem
                    key={item.id}
                    value={`${item.label} ${item.subtitle ?? ""} ${item.badge ?? ""} ${item.keywords ?? ""} ${item.id}`}
                    onSelect={() => item.onSelect()}
                  >
                    <span className="flex min-w-0 flex-1 items-center gap-2.5">
                      <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                      <span className="truncate font-medium">{item.label}</span>
                    </span>
                    <span className="flex shrink-0 items-center gap-2">
                      {item.subtitle ? (
                        <span className="max-w-[200px] truncate font-mono text-xs text-muted-foreground">
                          {item.subtitle}
                        </span>
                      ) : null}
                      {item.badge ? (
                        <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
                          {item.badge}
                        </span>
                      ) : null}
                    </span>
                  </CommandItem>
                )
              })}
            </CommandGroup>
          </Fragment>
        ))}
      </CommandList>
      <div className="flex items-center justify-between border-t border-border/70 bg-muted/30 px-3.5 py-2 text-[11px] text-muted-foreground">
        <span>↑↓ navigate · ↵ select · Esc close</span>
        <span>⌘K / Ctrl+K</span>
      </div>
    </CommandDialog>
  )
}
