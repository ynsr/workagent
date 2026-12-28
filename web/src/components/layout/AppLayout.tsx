import { useState } from "react"
import { NavLink, Outlet, useNavigate } from "react-router-dom"
import { useQueryClient } from "@tanstack/react-query"
import {
  ChevronsLeft,
  ChevronsRight,
  FlaskConical,
  FolderGit2,
  GitBranch,
  Layers,
  LayoutDashboard,
  Library,
  MessageSquare,
  Search,
  Settings2,
  ShieldAlert,
  SquareTerminal,
} from "@/components/ui/icon"
import { ActivityDrawer, ActivityDrawerProvider, ActivitySidebarTrigger } from "@/components/ActivityDrawer"
import { CacheStatusDialog, CacheStatusTrigger } from "@/components/CacheStatusDialog"
import { CommandPalette } from "@/components/CommandPalette"
import { PtyTerminalDrawer } from "@/components/PtyTerminalDrawer"
import { RepoScopeTrigger } from "@/components/RepoScopeTrigger"
import { RunWatcher } from "@/components/RunWatcher"
import { useServerEvents } from "@/hooks/useServerEvents"
import { ActiveRepoProvider } from "@/lib/activeRepo"
import { api } from "@/lib/api"
import { PtyDrawerProvider, usePtyDrawer } from "@/lib/ptyDrawer"
import { queryKeys, useAuthStatus, useInfo, usePtySessions } from "@/lib/queries"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"

const NAV_TOP_GROUPS = [
  [
    { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
    { to: "/messages", label: "Messages", icon: MessageSquare },
    { to: "/pipelines", label: "Pipelines", icon: Layers },
    { to: "/prodtests", label: "Prodtests", icon: FlaskConical },
    { to: "/library", label: "Automation Library", icon: Library },
  ],
] as const

const NAV_BOTTOM_GROUPS = [
  [
    { to: "/repos", label: "Repos & Trackers", icon: FolderGit2 },
    { to: "/settings", label: "Settings", icon: Settings2 },
  ],
] as const


function NavLinkContent({ label, icon: Icon }: { label: string; icon: typeof LayoutDashboard }) {
  return (
    <>
      <Icon aria-hidden className="size-4 shrink-0" />
      <span>{label}</span>
    </>
  )
}
type SidebarNavItem = { to: string; label: string; icon: typeof LayoutDashboard; end?: boolean }

function SidebarNavLink({ item, collapsed }: { item: SidebarNavItem; collapsed: boolean }) {
  return (
    <NavLink
      to={item.to}
      end={"end" in item ? item.end : false}
      title={collapsed ? item.label : undefined}
      className={({ isActive }) =>
        cn(
          "flex min-h-11 items-center gap-3 rounded-md px-3 text-sm font-medium transition-colors",
          collapsed && "justify-center px-0",
          isActive
            ? "bg-sidebar-accent text-sidebar-accent-foreground"
            : "text-muted-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
        )
      }
    >
      {collapsed ? (
        <item.icon aria-hidden className="size-4 shrink-0" />
      ) : (
        <NavLinkContent label={item.label} icon={item.icon} />
      )}
    </NavLink>
  )
}

function SidebarGroup({
  group,
  collapsed,
  separated,
}: {
  group: readonly SidebarNavItem[]
  collapsed: boolean
  separated: boolean
}) {
  return (
    <div className={cn(separated && "border-t border-sidebar-border/70 pt-3")}>
      <div className="space-y-1">
        {group.map((item) => (
          <SidebarNavLink key={item.to} item={item} collapsed={collapsed} />
        ))}
      </div>
    </div>
  )
}

const SIDEBAR_KEY = "workagent-sidebar-collapsed";

function Sidebar({
  collapsed,
  onToggle,
  onOpenPalette,
  onOpenCaches,
}: {
  collapsed: boolean;
  onToggle: () => void;
  onOpenPalette: () => void;
  onOpenCaches: () => void;
}) {
  return (
    <aside className={cn("fixed inset-y-0 left-0 z-40 hidden flex-col border-r bg-sidebar text-sidebar-foreground lg:flex", collapsed ? "w-16" : "w-64")}>
      <div className={cn("flex items-center gap-2.5 py-5", collapsed ? "justify-center px-3" : "px-5")}>
        <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground">
          <GitBranch aria-hidden className="size-5" />
        </span>
        {collapsed ? null : (
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold leading-tight">workagent</p>
            <p className="truncate text-xs text-muted-foreground">serve</p>
          </div>
        )}
      </div>
      <div className={cn("space-y-1.5 px-3 pb-2", collapsed && "flex flex-col items-center")}>
        <Button variant="ghost"
          type="button"
          onClick={onOpenPalette}
          aria-label="Search (⌘K)"
          title="Search (⌘K)"
          className={cn(
            "flex items-center gap-2 rounded-md border bg-background/60 text-xs text-muted-foreground transition-colors hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
            collapsed ? "size-9 justify-center" : "h-9 w-full px-2.5",
          )}
        >
          <Search aria-hidden className="size-3.5 shrink-0" />
          {collapsed ? null : (
            <>
              <span className="flex-1 text-left">Search…</span>
              <kbd className="rounded border bg-muted px-1.5 py-0.5 font-mono text-[10px]">
                ⌘K
              </kbd>
            </>
          )}
        </Button>
        <RepoScopeTrigger collapsed={collapsed} />
        <CacheStatusTrigger collapsed={collapsed} onOpen={onOpenCaches} />
        <ActivitySidebarTrigger collapsed={collapsed} />
        <ActivePtySidebarTrigger collapsed={collapsed} />
      </div>
      <nav className="flex-1 space-y-3 overflow-y-auto px-3 py-2" aria-label="Primary">
        {NAV_TOP_GROUPS.map((group, index) => (
          <SidebarGroup key={group[0].to} group={group} collapsed={collapsed} separated={index > 0} />
        ))}
      </nav>
      <nav className="space-y-3 px-3 pb-2" aria-label="Secondary">
        {NAV_BOTTOM_GROUPS.map((group, index) => (
          <SidebarGroup key={group[0].to} group={group} collapsed={collapsed} separated={index > 0} />
        ))}
      </nav>
      {collapsed ? null : <SidebarMeta />}
      <div className={cn("border-t p-3", collapsed && "flex justify-center")}>
        <Button variant="ghost"
          type="button"
          onClick={onToggle}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="flex size-9 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground"
        >
          {collapsed ? <ChevronsRight aria-hidden className="size-4" /> : <ChevronsLeft aria-hidden className="size-4" />}
        </Button>
      </div>
    </aside>
  )
}

function ActivePtySidebarTrigger({ collapsed }: { collapsed: boolean }) {
  const { data } = usePtySessions()
  const { openPty } = usePtyDrawer()
  const running = (data?.sessions ?? []).filter((s) => s.state === "running")
  if (running.length === 0) return null
  const first = running[0]
  if (!first) return null
  return (
    <Button
      variant="ghost"
      type="button"
      onClick={() => openPty(first.pty_id)}
      aria-label={`Open active terminal (${running.length})`}
      title={`Open active terminal (${running.length} running)`}
      className={cn(
        "flex items-center gap-2 rounded-md border border-emerald-500/40 bg-emerald-500/10 text-xs text-emerald-700 transition-colors hover:bg-emerald-500/20 dark:text-emerald-300",
        collapsed ? "size-9 justify-center px-0" : "h-9 w-full px-2.5",
      )}
    >
      <SquareTerminal aria-hidden className="size-3.5 shrink-0" />
      {collapsed ? null : (
        <span className="flex-1 truncate text-left">
          {running.length === 1 ? "Live terminal" : `${running.length} live terminals`}
        </span>
      )}
    </Button>
  )
}

function SidebarMeta() {
  const { data: info } = useInfo()
  const { data: auth } = useAuthStatus()
  const qc = useQueryClient()
  const navigate = useNavigate()

  async function handleLogout() {
    try {
      await api.logout()
    } finally {
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "auth" })
      qc.setQueryData(queryKeys.authStatus, {
        enabled: true,
        authenticated: false,
        username: null,
        expires_at: null,
      })
      navigate("/login", { replace: true })
    }
  }

  return (
    <div className="border-t px-5 py-4 text-xs text-muted-foreground">
      {info ? (
        <p className="font-mono">v{info.version}</p>
      ) : (
        <p className="font-mono">v—</p>
      )}
      {info?.network_exposed ? (
        <p className="mt-1 flex items-center gap-1.5 text-amber-600 dark:text-amber-400">
          <ShieldAlert aria-hidden className="size-3.5" /> network-exposed
        </p>
      ) : null}
      {auth?.enabled && auth?.authenticated ? (
        <div className="mt-2 flex items-center justify-between gap-2 border-t border-sidebar-border/60 pt-2">
          <span className="truncate text-xs text-muted-foreground" title={auth.username ?? undefined}>
            {auth.username}
          </span>
          <Button variant="ghost"
            type="button"
            onClick={handleLogout}
            className="shrink-0 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
          >
            Sign out
          </Button>
        </div>
      ) : null}
    </div>
  )
}
/** Mobile bottom bar: curated 5-item subset — one full grid row. */
const BOTTOM_NAV_ITEMS = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "/messages", label: "Messages", icon: MessageSquare },
  { to: "/prodtests", label: "Prodtests", icon: FlaskConical },
  { to: "/library", label: "Library", icon: Library },
  { to: "/repos", label: "Repos", icon: FolderGit2 },
] as const


function BottomNav() {
  return (
    <nav
      aria-label="Primary"
      className="fixed inset-x-0 bottom-0 z-40 border-t bg-background lg:hidden"
    >
      <div className="grid grid-cols-5 pb-[env(safe-area-inset-bottom)]">
        {BOTTOM_NAV_ITEMS.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={"end" in item ? item.end : false}
            className={({ isActive }) =>
              cn(
                "flex min-h-14 min-w-0 flex-col items-center justify-center gap-1 px-0.5 text-[10px] font-medium",
                isActive ? "text-primary" : "text-muted-foreground",
              )
            }
          >
            <item.icon aria-hidden className="size-5" />
            <span className="max-w-full truncate">{item.label}</span>
          </NavLink>
        ))}
      </div>
    </nav>
  )
}

function MobileHeader({
  onOpenPalette,
  onOpenCaches,
}: {
  onOpenPalette: () => void
  onOpenCaches: () => void
}) {
  return (
    <header className="sticky top-0 z-30 flex items-center justify-between gap-2.5 border-b bg-background px-4 py-3 lg:hidden">
      <div className="flex items-center gap-2.5">
        <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
          <GitBranch aria-hidden className="size-4" />
        </span>
        <span className="text-sm font-semibold">workagent serve</span>
      </div>
      <div className="flex items-center gap-1.5">
        <Button variant="ghost"
          type="button"
          onClick={onOpenPalette}
          aria-label="Search (⌘K)"
          className="flex h-8 items-center gap-1.5 rounded-md border bg-background px-2.5 text-xs text-muted-foreground hover:text-foreground"
        >
          <Search aria-hidden className="size-3.5" />
          <span>Search</span>
        </Button>
        <RepoScopeTrigger compact />
        <CacheStatusTrigger compact onOpen={onOpenCaches} />
        <ActivitySidebarTrigger compact />
        <NavLink
          to="/settings"
          aria-label="Settings"
          title="Settings"
          className={({ isActive }) =>
            cn(
              "flex size-9 items-center justify-center rounded-md transition-colors",
              isActive
                ? "bg-sidebar-accent text-sidebar-accent-foreground"
                : "text-muted-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
            )
          }
        >
          <Settings2 aria-hidden className="size-4" />
        </NavLink>
      </div>
    </header>
  )
}

function NetworkBanner() {
  const { data: info } = useInfo()
  if (!info?.network_exposed) return null
  return (
    <div
      role="alert"
      className="flex items-center gap-2 border-b border-amber-500/40 bg-amber-500/10 px-4 py-2 text-sm text-amber-800 dark:text-amber-200"
    >
      <ShieldAlert aria-hidden className="size-4 shrink-0" />
      <span>
        This server is exposed to the network ({info.host}:{info.port}) — anyone
        who can reach it can launch commands and read your worktrees.
      </span>
    </div>
  )
}

function Footer() {
  const { data: info } = useInfo()
  return (
    <footer className="border-t px-4 py-3 text-xs text-muted-foreground lg:px-8">
      workagent serve{info ? ` v${info.version}` : ""} · {info ? `${info.host}:${info.port}` : "connecting…"} ·
      web UI
    </footer>
  )
}

export function AppLayout() {
  useServerEvents()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [cachesOpen, setCachesOpen] = useState(false)
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem(SIDEBAR_KEY) === "1";
    } catch {
      return false;
    }
  });
  function toggle() {
    setCollapsed((cur) => {
      try {
        localStorage.setItem(SIDEBAR_KEY, cur ? "0" : "1");
      } catch {
        /* storage unavailable — state still applies for the session */
      }
      return !cur;
    });
  }
  return (
    <ActiveRepoProvider>
      <PtyDrawerProvider>
        <ActivityDrawerProvider>
          <div className="min-h-svh bg-background">
            <RunWatcher />
            <PtyTerminalDrawer />
            <ActivityDrawer />
            <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
            <CacheStatusDialog open={cachesOpen} onOpenChange={setCachesOpen} />
            <Sidebar
              collapsed={collapsed}
              onToggle={toggle}
              onOpenPalette={() => setPaletteOpen(true)}
              onOpenCaches={() => setCachesOpen(true)}
            />
            <div className={cn("flex min-h-svh flex-col", collapsed ? "lg:pl-16" : "lg:pl-64")}>
              <MobileHeader
                onOpenPalette={() => setPaletteOpen(true)}
                onOpenCaches={() => setCachesOpen(true)}
              />
              <NetworkBanner />
              <main className="w-full max-w-none flex-1 min-w-0 overflow-x-clip px-4 pt-6 pb-28 lg:px-8 lg:pb-8">
                <Outlet />
              </main>
              <Footer />
            </div>
            <BottomNav />
          </div>
        </ActivityDrawerProvider>
      </PtyDrawerProvider>
    </ActiveRepoProvider>
  )
}
