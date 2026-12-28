import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query"
import type { QueryClient } from "@tanstack/react-query"
import {
  api,
  type ActivityQueryOpts,
  type ArtifactFilters,
  type CreatePipelineInput,
  type CreateRunInput,
  type OrchestratorOwnerType,
  type PipelineFilters,
  type StartOrchestratorRequest,
  type WorktreeEntry,
  type WorktreeMap,
} from "./api"
import { isPipelineActive } from "./pipelines"
import { getVerbose } from "./settings"
import { useServerEventsConnected } from "@/hooks/useServerEvents"

export const queryKeys = {
  authStatus: ["auth", "status"] as const,
  info: ["info"] as const,
  config: ["config"] as const,
  statusAll: ["status", "all"] as const,
  worktreeTimeline: (ref: string) => ["worktree", "timeline", ref] as const,
  worktreeWatcher: (ref: string) => ["worktree", "watcher", ref] as const,
  path: (ref: string) => ["path", ref] as const,
  repos: ["repos"] as const,
  trackers: ["trackers"] as const,
  trackerDomains: ["trackers", "domains"] as const,
  actions: ["actions"] as const,
  action: (label: string) => ["actions", "detail", label] as const,
  flowTemplates: ["flow-templates"] as const,
  flowTemplate: (label: string) => ["flow-templates", "detail", label] as const,
  flows: (worktree?: string, includeDeleted?: boolean) =>
    includeDeleted ? (["flows", worktree ?? "", true] as const) : (["flows", worktree ?? ""] as const),
  flowEvents: (flowId: number, flowOnly?: boolean) =>
    ["flows", "events", flowId, Boolean(flowOnly)] as const,
  activity: (opts?: ActivityQueryOpts) =>
    [
      "activity",
      opts?.worktree ?? "",
      opts?.message ?? "",
      opts?.repo ?? "",
      opts?.scope ?? "",
      Boolean(opts?.includeDeleted),
      opts?.limit ?? "",
    ] as const,
  schedules: ["schedules"] as const,
  links: ["links"] as const,
  doctor: ["doctor"] as const,
  messages: (thread?: string) => ["messages", thread ?? ""] as const,
  messageDetail: (ref: string) => ["messages", "detail", ref] as const,
  messageRuns: (ref: string) => ["messages", "runs", ref] as const,
  prodtests: ["prodtests"] as const,
  prodtestDetail: (ref: string) => ["prodtests", "detail", ref] as const,
  prodtestPlan: (issueKey: string) => ["prodtests", "plan", issueKey] as const,
  prodtestReleases: (repo?: string) => ["prodtests", "releases", repo ?? ""] as const,
  prodtestReleaseDetail: (runId: number) => ["prodtests", "release", runId] as const,
  runs: ["runs"] as const,
  run: (id: string) => ["runs", "detail", id] as const,
  candidates: (days?: number, mine?: boolean) => ["candidates", days ?? 90, mine ?? true] as const,
  candidatesPrs: ["candidates", "prs"] as const,
  issues: (days?: number, mine?: boolean) => ["issues", days ?? 90, mine ?? true] as const,
  candidatesIssues: (force?: boolean, days?: number, mine?: boolean) =>
    ["candidates", "issues", force ? "force" : "cached", days ?? 90, mine ?? true] as const,
  candidatesWorktrees: ["candidates", "worktrees"] as const,
  release: (name: string) => ["release", name] as const,
  rollbackRefs: (repo: string, kind: string) => ["rollback", "refs", repo, kind] as const,
  rollbackStatus: (repo: string) => ["rollback", "status", repo] as const,
  harnessOptions: (name: string) => ["harnesses", "options", name] as const,
  caches: ["caches"] as const,
  artifacts: (filters?: ArtifactFilters) =>
    ["artifacts", filters?.worktree_ref ?? "", filters?.prodtest_ref ?? "", filters?.kind ?? "", filters?.name ?? ""] as const,
  artifactDetail: (id: string) => ["artifacts", "detail", id] as const,
  pipelines: (filters?: PipelineFilters) =>
    ["pipelines", filters?.status ?? "", filters?.parent_run_id ?? "", filters?.limit ?? ""] as const,
  pipeline: (id: string) => ["pipelines", "detail", id] as const,
  pipelineLog: (id: string) => ["pipelines", "log", id] as const,
  pipelineTemplates: ["pipeline-templates"] as const,
  toolBugs: (filters?: { pipeline_id?: string; tool_name?: string; status?: string; limit?: number }) =>
    ["tool-bugs", filters?.pipeline_id ?? "", filters?.tool_name ?? "", filters?.status ?? "", filters?.limit ?? ""] as const,
  ptyList: ["pty", "list"] as const,
}

/** Stale-while-revalidate: cached rows render instantly; a background
 * refetch refreshes them (overlay badge) — max(cache max-age * 10, 1 day). */
const SWR_STATUS_MS = 30 * 24 * 3600 * 1000   // PR cache: 3d * 10
const SWR_DAY_MS = 24 * 3600 * 1000           // issue/CI cache: 1h/10min * 10 → floor 1d
const RELEASE_SWR_MS = 3600 * 1000            // release diff: 1h fresh
/** Safety-fallback poll interval when the global SSE stream is connected. */
const SSE_FALLBACK_POLL_MS = 60_000
const STATUS_ACTIVE_POLL_MS = 15_000
const RELEASE_POLL_MS = 30_000

/** True when any active, non-deleted worktree currently has an in-progress CI pipeline. */
export function hasRunningCi(data: WorktreeMap | undefined): boolean {
  if (!data) return false
  for (const entry of Object.values(data)) {
    if (entry && entry.active !== 0 && !entry.deleted_at && entry.ci === "running") {
      return true
    }
  }
  return false
}

/** Poll /api/status every 15 s when SSE is disconnected or any active CI is running, else 60 s. */
export function statusRefetchInterval(sseConnected: boolean, data: WorktreeMap | undefined): number {
  return sseConnected && !hasRunningCi(data) ? SSE_FALLBACK_POLL_MS : STATUS_ACTIVE_POLL_MS
}

/** Poll /api/release every 30 s when SSE is disconnected or release CI is running, else 60 s. */
export function releaseRefetchInterval(
  sseConnected: boolean,
  data: { ci?: string | null } | undefined,
): number {
  return sseConnected && data?.ci !== "running" ? SSE_FALLBACK_POLL_MS : RELEASE_POLL_MS
}

function filterStatusMap(
  data: WorktreeMap,
  predicate: (entry: WorktreeEntry) => boolean,
): WorktreeMap {
  const out: WorktreeMap = {}
  for (const [k, v] of Object.entries(data)) {
    if (predicate(v)) out[k] = v
  }
  return out
}

function useSharedStatusBase(refresh?: boolean) {
  const sseConnected = useServerEventsConnected()
  const doRefresh = Boolean(refresh)
  return {
    queryKey: [...queryKeys.statusAll, doRefresh] as const,
    queryFn: () =>
      api.statusAll({
        includeInactive: true,
        includeDeleted: true,
        ...(doRefresh ? { refresh: true } : {}),
      }),
    refetchInterval: (query: { state: { data: WorktreeMap | undefined } }) =>
      statusRefetchInterval(sseConnected, query.state.data),
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
    staleTime: SWR_STATUS_MS,
    gcTime: SWR_STATUS_MS,
  }
}

export function useStatusAll(refresh?: boolean) {
  return useQuery({
    ...useSharedStatusBase(refresh),
    select: (data) => filterStatusMap(data, (e) => e.active !== 0 && !e.deleted_at),
  })
}

/** Deactivated + active worktrees (non-deleted projection over shared status query). */
export function useStatusInactive() {
  return useQuery({
    ...useSharedStatusBase(false),
    select: (data) => filterStatusMap(data, (e) => !e.deleted_at),
  })
}

/** All worktrees including soft-deleted (shared status query, zero extra HTTP request). */
export function useStatusDeleted() {
  return useQuery({
    ...useSharedStatusBase(false),
  })
}

export function useAuthStatus() {
  return useQuery({
    queryKey: queryKeys.authStatus,
    queryFn: api.authStatus,
    staleTime: 60_000,
    retry: false,
  })
}

export function useInfo() {
  return useQuery({ queryKey: queryKeys.info, queryFn: api.info, staleTime: 60_000 })
}

export function useWorktreeTimeline(ref: string | undefined, limit = 100) {
  return useQuery({
    queryKey: queryKeys.worktreeTimeline(ref ?? ""),
    queryFn: () => api.worktreeTimeline(ref ?? "", limit),
    enabled: !!ref,
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
  })
}

export function useWorktreeWatcher(ref: string | undefined) {
  return useQuery({
    queryKey: queryKeys.worktreeWatcher(ref ?? ""),
    queryFn: () => api.worktreeWatcher(ref ?? ""),
    enabled: Boolean(ref),
    retry: false,
  })
}
export function useConfig() {
  return useQuery({ queryKey: queryKeys.config, queryFn: api.config, staleTime: 60_000 })
}
export function useRepos() {
  return useQuery({ queryKey: queryKeys.repos, queryFn: api.repos })
}

export function useTrackers() {
  return useQuery({ queryKey: queryKeys.trackers, queryFn: api.trackers })
}
export function useActions() {
  return useQuery({ queryKey: queryKeys.actions, queryFn: api.actions })
}

export function useAction(label: string | null) {
  return useQuery({
    queryKey: queryKeys.action(label ?? ""),
    queryFn: () => api.actionDetail(label ?? ""),
    enabled: !!label,
  })
}

export function useFlowTemplates() {
  return useQuery({ queryKey: queryKeys.flowTemplates, queryFn: api.flowTemplates })
}

export function useMessages(thread?: string) {
  return useQuery({
    queryKey: queryKeys.messages(thread),
    queryFn: () => api.messages(thread || undefined),
  })
}

export function useMessage(ref: string | null) {
  return useQuery({
    queryKey: queryKeys.messageDetail(ref ?? ""),
    queryFn: () => api.messageDetail(ref ?? ""),
    enabled: !!ref,
  })
}

export function useMessageRuns(ref: string | null) {
  return useQuery({
    queryKey: queryKeys.messageRuns(ref ?? ""),
    queryFn: () => api.messageRuns(ref ?? ""),
    enabled: !!ref,
  })
}

export function useProdtests() {
  return useQuery({ queryKey: queryKeys.prodtests, queryFn: api.prodtests })
}

export function useProdtest(ref: string | null) {
  return useQuery({
    queryKey: queryKeys.prodtestDetail(ref ?? ""),
    queryFn: () => api.prodtestDetail(ref ?? ""),
    enabled: !!ref,
  })
}

export function useProdtestPlan(issueKey: string | null) {
  return useQuery({
    queryKey: queryKeys.prodtestPlan(issueKey ?? ""),
    queryFn: () => api.prodtestPlan(issueKey ?? ""),
    enabled: !!issueKey,
  })
}

export function useProdtestReleases(repo?: string) {
  return useQuery({
    queryKey: queryKeys.prodtestReleases(repo),
    queryFn: () => api.prodtestReleases(repo),
  })
}

export function useProdtestReleaseDetail(runId: number | null) {
  return useQuery({
    queryKey: queryKeys.prodtestReleaseDetail(runId ?? 0),
    queryFn: () => api.prodtestReleaseDetail(runId ?? 0),
    enabled: runId !== null && runId > 0,
  })
}

export function useArtifacts(filters?: ArtifactFilters, enabled = true) {
  return useQuery({
    queryKey: queryKeys.artifacts(filters),
    queryFn: () => api.artifacts(filters),
    enabled,
  })
}

export function useArtifactDetail(id: string | null) {
  return useQuery({
    queryKey: queryKeys.artifactDetail(id ?? ""),
    queryFn: () => api.artifactDetail(id ?? ""),
    enabled: Boolean(id),
  })
}

export function useFlowTemplate(label: string | null) {
  return useQuery({
    queryKey: queryKeys.flowTemplate(label ?? ""),
    queryFn: () => api.flowTemplateDetail(label ?? ""),
    enabled: !!label,
  })
}

/** Flow runs, optionally scoped to one worktree (SWR: cached rows render
 * instantly, background refetch only swaps in fresh data — never blank). */
export function useFlows(worktree?: string, opts?: { includeDeleted?: boolean }) {
  const sseConnected = useServerEventsConnected()
  const includeDeleted = Boolean(opts?.includeDeleted)
  return useQuery({
    queryKey: queryKeys.flows(worktree, includeDeleted),
    queryFn: () =>
      api.flows(worktree || undefined, includeDeleted ? { includeDeleted: true } : undefined),
    staleTime: SWR_DAY_MS,
    gcTime: SWR_DAY_MS,
    refetchInterval: sseConnected ? SSE_FALLBACK_POLL_MS : 15_000,
    refetchIntervalInBackground: false,
  })
}

export function useTrackerDomains() {
  return useQuery({ queryKey: queryKeys.trackerDomains, queryFn: api.trackerDomains })
}

export function useLinks() {
  return useQuery({ queryKey: queryKeys.links, queryFn: api.links })
}

export function useDoctor() {
  return useQuery({ queryKey: queryKeys.doctor, queryFn: api.doctor })
}

export function useIssues(days?: number, mine?: boolean) {
  return useQuery({ queryKey: queryKeys.issues(days, mine), queryFn: () => api.issues({ days, mine }), staleTime: SWR_DAY_MS, gcTime: SWR_DAY_MS })
}

export function useCandidates(days?: number, mine?: boolean) {
  return useQuery({ queryKey: queryKeys.candidates(days, mine), queryFn: () => api.candidates({ days, mine }), staleTime: SWR_DAY_MS, gcTime: SWR_DAY_MS })
}

/** Per-tab candidates queries: each tab loads independently so the slow
 * PR fetch never blocks issues/worktrees (incremental tab rendering).
 * gcTime matches the SWR window: without it the default 5min gc drops
 * rows after an idle tab, and the Unlinked PR/MRs tab blocks on skeleton
 * instead of showing stale rows + overlay. */
export function useCandidatesPrs() {
  return useQuery({ queryKey: queryKeys.candidatesPrs, queryFn: () => api.candidatesPrs(), staleTime: SWR_DAY_MS, gcTime: SWR_DAY_MS })
}

export function useCandidatesIssues(
  force?: boolean,
  days: number = 90,
  mine: boolean = true,
  enabled: boolean = true,
) {
  return useQuery({
    queryKey: queryKeys.candidatesIssues(force, days, mine),
    queryFn: () => api.candidatesIssues({ force, days, mine }),
    staleTime: SWR_DAY_MS,
    // Same retention as useCandidatesPrs: stale issue rows render with the
    // overlay instead of blocking on skeleton after an idle tab.
    gcTime: SWR_DAY_MS,
    enabled,
  })
}

export function useCandidatesWorktrees() {
  return useQuery({ queryKey: queryKeys.candidatesWorktrees, queryFn: () => api.candidatesWorktrees(), staleTime: SWR_DAY_MS, gcTime: SWR_DAY_MS })
}

/** Release releasability for one repo (1h SWR; retention matches).
 * Polls every 30 s like StatusTable: cached rows render instantly, the
 * background refetch only swaps in fresh data (no skeleton/block). */
export function useReleaseStatus(name: string) {
  const sseConnected = useServerEventsConnected()
  return useQuery({
    queryKey: queryKeys.release(name),
    queryFn: () => api.releaseStatus(name),
    staleTime: RELEASE_SWR_MS,
    gcTime: RELEASE_SWR_MS,
    enabled: !!name,
    refetchInterval: (query) => releaseRefetchInterval(sseConnected, query.state.data),
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
  })
}

/** Release releasability for several repos (one query each; same poll policy). */
export function useReleaseStatuses(names: string[]) {
  const sseConnected = useServerEventsConnected()
  return useQueries({
    queries: names.map((name) => ({
      queryKey: queryKeys.release(name),
      queryFn: () => api.releaseStatus(name),
      staleTime: RELEASE_SWR_MS,
      gcTime: RELEASE_SWR_MS,
      refetchInterval: (query: { state: { data: { ci?: string | null } | undefined } }) =>
        releaseRefetchInterval(sseConnected, query.state.data),
      refetchIntervalInBackground: false,
      refetchOnWindowFocus: false,
    })),
  })
}

export function useRollbackRefs(repo: string, kind: "tags" | "commits", enabled = true) {
  return useQuery({
    queryKey: queryKeys.rollbackRefs(repo, kind),
    queryFn: () => api.rollbackRefs(repo, kind),
    enabled: enabled && Boolean(repo),
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  })
}

export function useRollbackStatus(repo: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.rollbackStatus(repo),
    queryFn: () => api.rollbackStatus(repo),
    enabled: enabled && Boolean(repo),
    staleTime: 15_000,
    refetchOnWindowFocus: false,
  })
}

export function useRuns(opts?: { worktree?: string; message?: string; includeDeleted?: boolean }) {
  const sseConnected = useServerEventsConnected()
  const worktree = opts?.worktree?.trim() || undefined
  const message = opts?.message?.trim() || undefined
  const includeDeleted = Boolean(opts?.includeDeleted)
  return useQuery({
    queryKey:
      worktree || message || includeDeleted
        ? ([...queryKeys.runs, worktree ?? "", message ?? "", includeDeleted] as const)
        : queryKeys.runs,
    queryFn: () =>
      api.runs(worktree || message || includeDeleted ? { worktree, message, includeDeleted } : undefined),
    refetchInterval: sseConnected ? SSE_FALLBACK_POLL_MS : 10_000,
    refetchIntervalInBackground: false,
  })
}

export function useActivity(opts?: ActivityQueryOpts & { enabled?: boolean }) {
  const sseConnected = useServerEventsConnected()
  const queryOpts: ActivityQueryOpts = {
    worktree: opts?.worktree?.trim() || undefined,
    message: opts?.message?.trim() || undefined,
    repo: opts?.repo?.trim() || undefined,
    scope: opts?.scope,
    includeDeleted: opts?.includeDeleted,
    limit: opts?.limit,
  }
  return useQuery({
    queryKey: queryKeys.activity(queryOpts),
    queryFn: () => api.activity(queryOpts),
    enabled: opts?.enabled ?? true,
    refetchInterval: (query) => {
      const hasRunning = (query.state.data?.active_count ?? 0) > 0
      if (hasRunning) return sseConnected ? 10_000 : 3_000
      return sseConnected ? SSE_FALLBACK_POLL_MS : 10_000
    },
    refetchIntervalInBackground: false,
  })
}

export function useFlowEvents(flowId: number | null, opts?: { flowOnly?: boolean; enabled?: boolean; isRunning?: boolean }) {
  return useQuery({
    queryKey: queryKeys.flowEvents(flowId ?? 0, opts?.flowOnly),
    queryFn: () => api.flowEvents(flowId!, { flowOnly: opts?.flowOnly }),
    enabled: Boolean(flowId) && (opts?.enabled ?? true),
    refetchInterval: opts?.isRunning ? 2_000 : false,
    refetchIntervalInBackground: false,
  })
}

export function useCancelFlow() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (flowId: number) => api.cancelFlow(flowId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["flows"] })
      void qc.invalidateQueries({ queryKey: ["activity"] })
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
    },
  })
}

export function useRun(id: string) {
  return useQuery({
    queryKey: queryKeys.run(id),
    queryFn: () => api.run(id),
    enabled: Boolean(id),
  })
}

export function usePath(ref: string) {
  return useQuery({
    queryKey: queryKeys.path(ref),
    queryFn: () => api.path(ref),
    enabled: ref.length > 0,
    staleTime: 30_000,
    retry: false,
  })
}

/** Poll one run until it leaves `running`, then refresh shared reads.
 * Config commands (action/flow-template/repo/tracker) finish in seconds but
 * `useRuns` polls every 10 s, so tables looked stale until the next poll.
 * Polling the just-created run directly (~750 ms) updates its table within
 * a second of completion. Bounded (~30 s): long harness runs time out and
 * rely on RunWatcher. Never throws — failures stay silent. */
function awaitRunThenInvalidate(qc: QueryClient, runId: string): void {
  const deadline = Date.now() + 30_000
  const tick = async (): Promise<void> => {
    try {
      const run = await api.run(runId)
      if (run.state === "running" && Date.now() < deadline) {
        setTimeout(() => void tick(), 750)
        return
      }
    } catch {
      if (Date.now() < deadline) {
        setTimeout(() => void tick(), 750)
        return
      }
    }
    invalidateAfterRun(qc)
  }
  setTimeout(() => void tick(), 750)
}

/**
 * Create a run. `-v` is passed as args[0] when the Settings toggle is on
 * (before the subcommand args, which start at index 0 here).
 */
export function useCreateRun() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: CreateRunInput) => {
      const args = getVerbose() ? ["-v", ...input.args] : [...input.args]
      return api.createRun({ ...input, args })
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
      void qc.invalidateQueries({ queryKey: ["activity"] })
      if (data?.run_id) awaitRunThenInvalidate(qc, data.run_id)
    },
  })
}

/** Cancel a run and refresh run lists. */
export function useCancelRun() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.cancelRun(id),
    onSuccess: (_data, id) => {
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
      void qc.invalidateQueries({ queryKey: ["activity"] })
      void qc.invalidateQueries({ queryKey: queryKeys.run(id) })
    },
  })
}

/** Resume a run's transcript in the OS terminal (fire-and-forget). */
export function useResumeRun() {
  return useMutation({
    mutationFn: (id: string) => api.resumeRun(id),
  })
}

/** Stop a terminal-origin agent on a worktree (SIGTERM→SIGKILL). */
export function useStopTerminal() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (worktreeRef: string) => api.stopTerminal(worktreeRef),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.statusAll })
    },
  })
}

/** Invalidate shared queries after any run finishes (config-changing commands). */
export function invalidateAfterRun(qc: QueryClient): void {
  void qc.invalidateQueries({ queryKey: queryKeys.runs })
  void qc.invalidateQueries({ queryKey: queryKeys.config })
  void qc.invalidateQueries({ queryKey: queryKeys.statusAll })
  void qc.invalidateQueries({ queryKey: queryKeys.repos })
  void qc.invalidateQueries({ queryKey: queryKeys.trackers })
  void qc.invalidateQueries({ queryKey: queryKeys.links })
  void qc.invalidateQueries({ queryKey: queryKeys.doctor })
  void qc.invalidateQueries({ queryKey: queryKeys.actions })
  void qc.invalidateQueries({ queryKey: queryKeys.flowTemplates })
  void qc.invalidateQueries({ queryKey: ["flows"] })
  void qc.invalidateQueries({ queryKey: ["messages"] })
  void qc.invalidateQueries({ queryKey: queryKeys.candidatesPrs })
  void qc.invalidateQueries({ queryKey: queryKeys.candidatesWorktrees })
  void qc.invalidateQueries({ queryKey: ["candidates", "issues"] })
  void qc.invalidateQueries({ queryKey: queryKeys.prodtests })
  void qc.invalidateQueries({ queryKey: ["prodtests", "releases"] })
  void qc.invalidateQueries({ queryKey: ["release"] })
  void qc.invalidateQueries({ queryKey: ["worktree", "timeline"] })
  void qc.invalidateQueries({ queryKey: queryKeys.caches })
}

export function useCaches(enabled = true) {
  return useQuery({
    queryKey: queryKeys.caches,
    queryFn: api.caches,
    enabled,
    staleTime: 5_000,
    refetchInterval: (query) => {
      const list = query.state.data?.caches ?? []
      return list.some((c) => c.status === "refreshing") ? 5_000 : 30_000
    },
    refetchIntervalInBackground: false,
  })
}

export function useRefreshCache() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (name: string) => api.refreshCache(name),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.caches })
    },
  })
}

export function useClearCache() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (name: string) => api.clearCache(name),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.caches })
    },
  })
}

export function usePipelines(filters?: PipelineFilters, enabled = true) {
  const sseConnected = useServerEventsConnected()
  return useQuery({
    queryKey: queryKeys.pipelines(filters),
    queryFn: () => api.pipelines(filters),
    enabled,
    staleTime: 5_000,
    refetchInterval: (query) => {
      const list = query.state.data?.pipelines ?? []
      const anyActive = list.some((p) => isPipelineActive(p.status))
      return sseConnected && !anyActive ? SSE_FALLBACK_POLL_MS : STATUS_ACTIVE_POLL_MS
    },
    refetchIntervalInBackground: false,
  })
}

export function usePipeline(id: string | undefined) {
  const sseConnected = useServerEventsConnected()
  return useQuery({
    queryKey: queryKeys.pipeline(id ?? ""),
    queryFn: () => api.pipeline(id!),
    enabled: Boolean(id),
    staleTime: 2_000,
    refetchInterval: (query) => {
      const st = query.state.data?.pipeline?.status
      return sseConnected && !isPipelineActive(st) ? SSE_FALLBACK_POLL_MS : STATUS_ACTIVE_POLL_MS
    },
    refetchIntervalInBackground: false,
  })
}

export function usePipelineLog(id: string | undefined, enabled = false, tail = 200) {
  return useQuery({
    queryKey: queryKeys.pipelineLog(id ?? ""),
    queryFn: () => api.pipelineLog(id!, tail),
    enabled: Boolean(id) && enabled,
    staleTime: 0,
  })
}

export function usePipelineTemplates() {
  return useQuery({
    queryKey: queryKeys.pipelineTemplates,
    queryFn: api.pipelineTemplates,
    staleTime: 30_000,
  })
}

export function useCreatePipeline() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: CreatePipelineInput) => api.createPipeline(input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function usePausePipeline() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.pausePipeline(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function useResumePipeline() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.resumePipeline(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function useRetryPipeline() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      id,
      item_id,
      fresh_retry,
      prompt,
    }: {
      id: string
      item_id?: string
      fresh_retry?: boolean
      prompt?: string
    }) => api.retryPipeline(id, { item_id, fresh_retry, prompt }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function useSkipPipelineItem() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, item_id, reason }: { id: string; item_id: string; reason?: string }) =>
      api.skipPipelineItem(id, item_id, reason ?? ""),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function useCancelPipeline() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.cancelPipeline(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function useApprovePipelineGate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.approvePipelineGate(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function useDeletePipeline() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.deletePipeline(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function useCreatePipelineTemplate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: {
      name: string
      spec: Record<string, unknown>
      label?: string
      description?: string
    }) => api.createPipelineTemplate(input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.pipelineTemplates })
    },
  })
}

export function useUpdatePipelineTemplate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({
      label,
      ...input
    }: {
      label: string
      name?: string
      description?: string
      spec?: Record<string, unknown>
      new_label?: string
    }) => api.updatePipelineTemplate(label, input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.pipelineTemplates })
    },
  })
}

export function useDeletePipelineTemplate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (label: string) => api.deletePipelineTemplate(label),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.pipelineTemplates })
    },
  })
}

export function useToolBugs(filters?: {
  pipeline_id?: string
  tool_name?: string
  status?: string
  limit?: number
}) {
  return useQuery({
    queryKey: queryKeys.toolBugs(filters),
    queryFn: () => api.toolBugs(filters),
  })
}

export function useTriggerToolBugAutoFix() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ bugId, template }: { bugId: string; template?: string }) =>
      api.triggerToolBugAutoFix(bugId, template ? { template } : undefined),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tool-bugs"] })
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
}

export function usePtySessions() {
  return useQuery({
    queryKey: queryKeys.ptyList,
    queryFn: () => api.listPtySessions(),
    refetchInterval: (query) => {
      const sessions = query.state.data?.sessions ?? []
      return sessions.some((s) => s.state === "running") ? 3000 : 10000
    },
  })
}

export function useFinishPtySession() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (ptyId: string) => api.finishPtySession(ptyId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.ptyList })
      void qc.invalidateQueries({ queryKey: ["flows"] })
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
    },
  })
}

export function useStopPtySession() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (ptyId: string) => api.stopPtySession(ptyId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.ptyList })
      void qc.invalidateQueries({ queryKey: ["flows"] })
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
    },
  })
}

export function useResumeOrchestratorPty() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: {
      uri: string
      cwd?: string
      cols?: number
      rows?: number
      flow_id?: number
      worktree_ref?: string
    }) => api.resumeOrchestratorPty(body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.ptyList })
    },
  })
}

export function useStartOrchestrator() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: StartOrchestratorRequest) => api.startOrchestrator(body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
      void qc.invalidateQueries({ queryKey: ["activity"] })
      void qc.invalidateQueries({ queryKey: queryKeys.ptyList })
    },
  })
}

export function useAttachOrchestrator() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: {
      owner_type: OrchestratorOwnerType
      owner_id: string
      harness?: string
    }) => api.attachOrchestrator(body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["pipelines"] })
      void qc.invalidateQueries({ queryKey: ["flows"] })
      void qc.invalidateQueries({ queryKey: ["activity"] })
      void qc.invalidateQueries({ queryKey: queryKeys.runs })
    },
  })
}
