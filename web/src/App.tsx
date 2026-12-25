import { useEffect } from "react"
import { Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom"
import { useQueryClient } from "@tanstack/react-query"
import { AppLayout } from "@/components/layout/AppLayout"
import { AutomationLibrary } from "@/pages/AutomationLibrary"
import { Dashboard } from "@/pages/Dashboard"
import { Login } from "@/pages/Login"
import { Messages } from "@/pages/Messages"
import { NotFound } from "@/pages/NotFound"
import { PipelineBuilder } from "@/pages/PipelineBuilder"
import { PipelineDetail } from "@/pages/PipelineDetail"
import { Pipelines } from "@/pages/Pipelines"
import { Prodtests } from "@/pages/Prodtests"
import { ReposAndTrackers } from "@/pages/ReposAndTrackers"
import { RunDetail } from "@/pages/RunDetail"
import { RunsAndFlows } from "@/pages/RunsAndFlows"
import { SettingsHub } from "@/pages/SettingsHub"
import { WorktreeWorkspace } from "@/pages/WorktreeWorkspace"
import { onUnauthorized } from "@/lib/api"
import { queryKeys, useAuthStatus } from "@/lib/queries"

function AuthGate() {
  const auth = useAuthStatus()
  const location = useLocation()
  const qc = useQueryClient()

  useEffect(() => {
    return onUnauthorized(() => {
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "auth" })
      qc.setQueryData(queryKeys.authStatus, {
        enabled: true,
        authenticated: false,
        username: null,
        expires_at: null,
      })
    })
  }, [qc])

  if (auth.isPending) {
    return null
  }
  if (auth.data?.enabled && !auth.data.authenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />
  }
  return <Outlet />
}

function LegacyTabRedirect({ to, tab }: { to: string; tab: string }) {
  const { search } = useLocation()
  const next = new URLSearchParams(search)
  if (!next.has("tab")) next.set("tab", tab)
  return <Navigate to={{ pathname: to, search: `?${next.toString()}` }} replace />
}

export default function App() {
  return (
    <Routes>
      <Route path="login" element={<Login />} />
      <Route element={<AuthGate />}>
        <Route element={<AppLayout />}>
        <Route index element={<Dashboard />} />
        <Route path="launch" element={<Dashboard initialLaunchOpen />} />
        <Route path="messages" element={<Messages />} />
        <Route path="message-launch" element={<Messages initialLaunchOpen />} />
        <Route path="prodtests" element={<Prodtests />} />
        <Route path="prodtest-launch" element={<Prodtests initialLaunchOpen />} />
        <Route path="pipelines" element={<Pipelines />} />
        <Route path="pipelines/new" element={<PipelineBuilder />} />
        <Route path="pipelines/:pipelineId" element={<PipelineDetail />} />
        <Route path="pipeline-templates" element={<LegacyTabRedirect to="/library" tab="pipeline-templates" />} />
        <Route path="runs" element={<RunsAndFlows />} />
        <Route path="runs/:runId" element={<RunDetail />} />
        <Route path="worktrees/:ref" element={<WorktreeWorkspace />} />
        <Route path="flows" element={<LegacyTabRedirect to="/runs" tab="flows" />} />
        <Route path="library" element={<AutomationLibrary />} />
        <Route path="flow-templates" element={<LegacyTabRedirect to="/library" tab="templates" />} />
        <Route path="actions" element={<LegacyTabRedirect to="/library" tab="actions" />} />
        <Route path="schedules" element={<LegacyTabRedirect to="/library" tab="schedules" />} />
        <Route path="repos" element={<ReposAndTrackers />} />
        <Route path="trackers" element={<LegacyTabRedirect to="/repos" tab="trackers" />} />
        <Route path="links" element={<LegacyTabRedirect to="/repos" tab="mappings" />} />
        <Route path="settings" element={<SettingsHub />} />
        <Route path="doctor" element={<LegacyTabRedirect to="/settings" tab="doctor" />} />
        {/* Runs own the transcripts; the removed Sessions paths keep working
            as in-app redirects (no server shim). */}
        <Route path="sessions" element={<Navigate to="/runs?tab=runs" replace />} />
        <Route path="sessions/:sessionId" element={<Navigate to="/runs?tab=runs" replace />} />
        <Route path="*" element={<NotFound />} />
        </Route>
      </Route>
    </Routes>
  )
}
