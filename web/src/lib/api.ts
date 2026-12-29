/**
 * Typed client for the `workagent serve` API.
 * Contract: web/API_CONTRACT.md (authoritative).
 */

export interface Info {
  version: string
  host: string
  port: number
  network_exposed: boolean
}

export interface AuthStatus {
  enabled: boolean
  authenticated: boolean
  username: string | null
  expires_at: number | null
}

export interface PrDetail {
  number: number
  state: string
  title?: string
  author?: string
  url: string
  tool?: string
}

export interface CommitsDetail {
  behind: number
  ahead: number
}

export type KanbanColumn = "working" | "needs_you" | "in_review" | "ready_to_merge"

/** One worktree entry, as in `workagent status --json`. */
export interface WorktreeEntry {
  issue?: string
  worktree?: string
  branch?: string
  /** Live AI harness on the worktree, e.g. "omp 4242"; absent when none. */
  harness?: string
  repo?: string
  issue_url?: string
  commits?: string
  pr?: string
  /** CI pipeline status: success | failure | running | cancelled | not_started; absent when unknown. */
  ci?: string
  /** Latest CI job page (e.g. GitLab `.../-/jobs/194493`, GitHub check details URL); absent when unknown. */
  ci_url?: string
  /** Review stats display "R|U|R" (done|unresolved|resolved); "-" when no PR/lookup failed. */
  reviews?: string
  /** First-seen stamp (ISO-8601); older entries may lack it. */
  added_at?: string
  /** False when the recorded path is missing or not a live git worktree. */
  wt_valid?: boolean
  /** 0 = deactivated (`link deactivate`); absent/1 = active. */
  active?: number
  /** Soft-delete stamp (`link remove`); absent/"" = live. */
  deleted_at?: string
  /** Related-repo keys for a parent worktree (start --related-repo); absent/[] = none. */
  related_repos?: string[]
  /** Parent link key for a child worktree; absent/"" = top-level. */
  parent_key_ref?: string
  commits_detail?: CommitsDetail | null
  pr_detail?: PrDetail | null
  reviews_detail?: ReviewsDetail | null
  /** Lowercased tracker status of the linked issue (jira/gh); absent when no linked issue or unknown. */
  issue_status?: string | null
  /** Prodtest display status ("pending" | "pending_prodtest" | "running" | "passed" | "failed" | "blocked"); "-" when no plan. */
  prodtest?: string
  /** Stored prodtest item (status/risk/revision/last_run); null when no plan exists. */
  prodtest_detail?: ProdtestDetail | null
  /** Derived delivery stage lane: working | needs_you | in_review | ready_to_merge. */
  kanban_column?: KanbanColumn
  /** Human-readable derived delivery status phrase. */
  display_status?: string
  /** Machine-readable attention reason when kanban_column === "needs_you", else null. */
  attention_reason?: string | null
  /** Names of currently failing normalized PR checks. */
  failing_checks?: string[]
  /** Count of unresolved review threads. */
  unresolved_threads?: number
}

/** One normalized PR check row (GET /api/worktrees/{ref}/timeline). */
export interface PrCheckRow {
  id: number
  worktree_ref: string
  name: string
  commit_sha: string
  status: string
  conclusion: string
  url: string
  log_tail: string
  updated_at: string
}

/** One normalized PR review thread row (GET /api/worktrees/{ref}/timeline). */
export interface PrReviewThreadRow {
  id: number
  worktree_ref: string
  thread_id: string
  author: string
  file: string
  line: number | null
  body: string
  resolved: boolean
  is_bot: boolean
  updated_at: string
}

/** One chronological feedback event (GET /api/worktrees/{ref}/timeline). */
export interface WorktreeEventRow {
  id: number
  worktree_ref: string
  event_type: string
  summary: string
  details: Record<string, unknown>
  created_at: string
}

/** GET /api/worktrees/{ref}/timeline response payload. */
export interface WorktreeTimeline {
  ref: string
  checks: PrCheckRow[]
  threads: PrReviewThreadRow[]
  events: WorktreeEventRow[]
  summary: {
    failing_checks: string[]
    unresolved_threads: number
  }
}

/** Prodtest row cell: stored plan/run state for one issue. */
export interface ProdtestDetail {
  issue_key: string
  plan_path?: string
  plan_revision?: number
  plan_risk?: string
  plan_diff_hash?: string
  release_sha?: string
  released_at?: string
  status?: string
  last_run?: string
  last_run_id?: string
  updated_at?: string
}
export interface ProdtestReleaseFeatureResult {
  issue_key: string
  plan_path?: string
  plan_revision?: number
  plan_risk?: string
  status: string
  report_file?: string
  gaps_file?: string
  run_dir?: string
  error?: string
}
export interface ProdtestReleaseRunRow {
  id: number
  repo_key: string
  release_branch: string
  release_sha: string
  old_tip: string
  mr_url: string
  status: string
  pipeline_status: string
  pipeline_url: string
  version_gate: Record<string, unknown>
  run_dir: string
  report_file: string
  feature_results: ProdtestReleaseFeatureResult[]
  uncovered_subjects: string[]
  started_at: string
  finished_at: string
  overall_report_md?: string
}
/** One prodtest item row (GET /api/prodtests). Worktree decoupled from dev flow. */
export interface ProdtestRow {
  issue_key: string
  status: string
  plan_path?: string
  plan_source?: string
  plan_ref?: string
  repo_key?: string
  plan_revision?: number
  plan_risk?: string
  plan_diff_hash?: string
  release_sha?: string
  released_at?: string
  last_run_id?: string
  worktree_ref?: string
  run_results?: string
  updated_at?: string
}

export interface ProdtestPlanCase {
  id?: string
  title?: string
  kind?: string
  priority?: string
  safety?: string
  severity?: string
  tool?: string
  description?: string
  steps?: unknown[]
  expect?: unknown[]
  [key: string]: unknown
}

export interface ProdtestPlanPrecondition {
  id?: string
  title?: string
  description?: string
  [key: string]: unknown
}

export interface ProdtestPlanResponse {
  issue_key: string
  status: string
  plan_path: string
  plan_source?: string
  plan_ref?: string
  repo_key?: string
  plan_revision?: number | null
  plan_risk: string
  plan_diff_hash: string
  release_sha: string
  last_run_id: string
  updated_at: string
  truncated: boolean
  yaml: string
  parse_error: string | null
  summary: string
  preconditions: ProdtestPlanPrecondition[]
  cases: ProdtestPlanCase[]
  metadata: Record<string, unknown>
}

/** Review-comment stats: done reviews + thread resolution. */
export interface ReviewsDetail {
  reviews: number
  unresolved: number
  resolved: number
}

/** GET /api/status — map of worktree key → entry. */
export type WorktreeMap = Record<string, WorktreeEntry>

/** GET /api/status?ref=… — single-worktree detail (entry fields plus key/base_branch/create_hint). */
export interface WorktreeDetail extends WorktreeEntry {
  key: string
  commits: string
  pr: string
  base_branch?: string
  create_hint?: string
  prodtest?: string
  prodtest_detail?: ProdtestDetail | null
}

export interface PathInfo {
  key: string
  worktree: string
}

export interface Repo {
  name: string
  path: string
  tracker?: string
  trackers?: string[]
  default_branch?: string
  release_branch?: string
  commands?: { "pre-release"?: string | null; install?: string | null; release?: string | null }
  /** Per-repo StatusTable overlay visibility: {button_id: bool} (missing = all visible). */
  overlay_buttons?: Record<string, boolean>
  /** Opt-in background watcher: auto-fix failing PR CI checks. */
  auto_fix_ci?: boolean
  /** Opt-in background watcher: auto-fix unresolved PR review comments. */
  auto_fix_reviews?: boolean
  /** Glob patterns for side-CI pipelines/jobs/checks excluded from CI status. */
  ci_ignore?: string[]
  /** Per-repo rollback defaults. */
  rollback_var?: string
  rollback_workflow?: string
  rollback_ref_kind?: string
}

export interface RollbackRef {
  kind: string
  ref: string
  sha: string
  date: string
  subject: string
}

export interface RollbackStatusEntry {
  pipeline_id: number | string
  status: string
  branch: string
  rollback_version: string
  web_url: string
  created_at?: string
}

/** GET/POST /api/worktrees/{ref}/watcher response payload. */
export interface WorktreeWatcherSettings {
  key: string
  auto_fix_ci: boolean | null
  auto_fix_reviews: boolean | null
  effective_auto_fix_ci: boolean
  effective_auto_fix_reviews: boolean
  last_nudge_signature: string
}

export interface TrackerRow {
  key: string
  vendor: string
  remote_url: string
  repos: number
  /** 1/0 from the DB; absent on old payloads (treat as enabled). */
  fetch_enabled?: number | boolean
  is_enabled?: number | boolean
}

export interface ActionRow {
  id: number
  label: string
  name: string
  icon: string
  prompt: string
  pre_execution: string
  post_execution: string
  default_options: Record<string, unknown>
  protected?: boolean
  sort_order?: number
  dedicated_top_bar?: boolean
  dedicated_overlay?: boolean
  category?: string
  run_immediately?: boolean
  created_at: string
  modified_at: string
}
export interface Links {
  trackers: Record<string, { repos: string[] }>
  worktrees: WorktreeMap
}

/** One row of GET /api/issues. */
export interface IssueRow {
  key: string
  title: string
  url: string
  status: string
  created: string
  /** Launch default repo for this ref (candidates endpoint only). */
  repo_hint?: string
  /** Reporter login (jira) / author login (github); absent on old caches. */
  reporter?: string
  author?: string
  /** Assignee login (jira) / assignee logins (github); absent on old caches. */
  assignee?: string
  assignees?: string[]
  /** Query origin: True when the row matched the assignee-me / reporter-me
   * search. Absent on old caches (treated as me-scoped either way). */
  assigned_to_me?: boolean
  created_by_me?: boolean
  /** Issue body/description for client-side search; absent on old caches. */
  description?: string
}
export interface IssuesResponse {
  issues: IssueRow[]
  warning?: string | null
}

/** Releasability of GET /api/release/status. */
export interface ReleaseStatus {
  repo: string
  path: string
  default_branch: string
  release_branch: string
  diff_count: number
  behind?: number
  releasable: boolean
  reason: string
  stale?: boolean
  releasing?: boolean
  ci?: string
  ci_url?: string
  default_ci?: string
  default_ci_url?: string
  release_ci?: string
  release_ci_url?: string
  fetched_at?: string | null
  dirty?: boolean
  dirty_files?: string[]
  has_remote_diff?: boolean
}
/** One unlinked open PR/MR of GET /api/candidates. */
export interface CandidatePr {
  key: string
  number: number
  title: string
  url: string
  branch: string
  updated: string
  state: string
  repo: string
  /** Registered repo display name (backend WS2 Task 5); absent until then. */
  repo_name?: string
  /** PR/MR author login; "" or absent when unknown (old glab). */
  author?: string
}

export interface CandidateWorktree {
  path: string
  repo: string
  branch: string
  key_guess: string
  /** Newest mtime under the worktree dir (ISO-8601); "" when unknown. */
  mtime?: string
}

export interface CandidatesPrsResponse {
  prs: CandidatePr[]
  warnings: string[]
  /** True when rows came from the expired cache while a background
   * refresh runs — the tab keeps showing them with the overlay badge,
   * then re-fetches once for the fresh rows. */
  stale?: boolean
}

export interface CandidatesIssuesResponse {
  issues: IssueRow[]
  warnings: string[]
}

export interface CandidatesWorktreesResponse {
  worktrees: CandidateWorktree[]
  warnings: string[]
}

export interface CandidatesResponse {
  prs: CandidatePr[]
  issues: IssueRow[]
  worktrees: CandidateWorktree[]
  warnings: string[]
}

export interface DoctorInfo {
  status: string
  live_hash?: string
  recorded_hash?: string
  tools: Record<string, boolean>
  receipt?: string
}

export interface HarnessInfo {
  name: string
  label: string
  binary: string
  available: boolean
  supports_acp?: boolean
  supports_bare_terminal?: boolean
}

export interface ConfigInfo {
  default_harness: string
  default_model?: string
  default_effort?: string
  auto_orchestrator_harness?: string
  supported_harnesses: string[]
  harnesses: HarnessInfo[]
}
/** One model/effort option from GET /api/harnesses/{name}/options. */
export interface HarnessOption {
  id: string
  name: string
}

/** GET /api/harnesses/{name}/options (issue #112): ACP-discovered model/effort
 * options. `supported` false (or empty lists) ⇒ the UI disables that input. */
export interface HarnessOptions {
  harness: string
  supported: boolean
  models: HarnessOption[]
  efforts: HarnessOption[]
  model_efforts?: Record<string, HarnessOption[]>
  current_model: string
  current_effort: string
  warning?: string
  cached?: boolean
  fallback?: boolean
}

/** Pending ACP question on a run (from ACP:{"t":"question",...} in the log). */
export interface PendingQuestion {
  qid: string
  text: string
  options: string[]
  multi: boolean
}

export type RunState =
  | "running"
  | "succeeded"
  | "failed"
  | "needs_input"
  | "cancelled"
  | "unknown"

export interface Run {
  id: string
  command: string
  args: string[]
  state: RunState
  exit_code: number | null
  truncated: boolean
  created: number
  target: string
  /** Stored transcript path (`--session-file`); may be a scope hint only —
   * see `transcript_ready`. */
  session_file: string
  /** Backend readiness: `session_file` names a non-empty .jsonl on disk, so
   * `omp --resume` on it works. Copy is gated on this (preview rows store a
   * `--session-dir` hint that never existed). */
  transcript_ready: boolean
  /** Stored transcript kind (start/review/sync/fix_comments/custom_action/
   * flow/prodtest_plan/prodtest_run); null for rows recorded before the type
   * existed. The Runs label prefers it over the command. */
  session_type: string | null
  worktree: string
  /** Resolved working directory (worktree or repo path for message runs). */
  workdir?: string
  /** Linked worktree key (`worktrees.ref_key`), or null when unlinked/multi-worktree. */
  worktree_ref?: string | null
  /** Linked registered message id when run is message-scoped. */
  message_id?: string | null
  /** AI harness name that produced this run (e.g. "agy" | "omp"). */
  harness_name?: string
  /** Shell resume command computed by the server when transcript is ready. */
  resume_command?: string
  /** Gemini chat URL for `gmd` runs, when captured. */
  chat_url?: string | null
  last_seq: number
  /** Parent run ID (`db-<id>` or live run id) when spawned by a parent run (flow / review --all). */
  parent_run_id?: string | null
  /** 0-based step index within the parent run (null when unindexed). */
  step_index?: number | null
  /** Previous attempt run ID when this run is a GitLab-style retry (#364). */
  retry_of_run_id?: string | null
  /** 1-based attempt number for this flow step or hook (#364). */
  attempt_number?: number
  /** Failure phase attribution ('', 'pre_execution', 'harness', 'post_execution', 'deterministic'). */
  failure_phase?: string
  /** Latest child retry run ID when this run was retried (#364). */
  retried_by_run_id?: string | null
  /** Newest unanswered ACP question (null when none) — drives QuestionCard. */
  pending_question?: PendingQuestion | null
  /** Epoch seconds when the run finished (null while running). */
  finished?: number | null
  /** Elapsed run duration in milliseconds (null while running). */
  duration_ms?: number | null
  /** Model identifier used for the run ("" when unset). */
  model_id?: string
  /** Reasoning effort level used for the run ("" when unset). */
  effort?: string
  /** Aggregated input tokens across turns (null when unreported). */
  input_tokens?: number | null
  /** Aggregated output tokens across turns (null when unreported). */
  output_tokens?: number | null
  /** Aggregated cached/read tokens across turns (null when unreported). */
  cached_tokens?: number | null
  /** Aggregated USD cost across turns (null when unreported). */
  cost_usd?: number | null
  /** Parent flow ID when this run is a flow step. */
  flow_id?: number | null
  /** Parent pipeline ID when this run (or its parent flow) belongs to a pipeline. */
  pipeline_id?: string | null
  /** Effective orchestrator URI (own or inherited from parent flow/pipeline). */
  notify_orchestrator_uri?: string
  /** Resolved orchestrator metadata for `notify_orchestrator_uri`. */
  orchestrator?: OrchestratorMetadata | null
}

export interface RunLine {
  seq: number
  text: string
  kind?: "command" | "log" | "acp" | "action" | "response" | "validation" | "state" | "step"
  stream?: "stdout" | "stderr" | "acp" | "action" | "system"
  step_run_id?: number | null
}

export interface SpawnedRunSummary {
  id: string
  command: string
  state: RunState
  exit_code: number | null
  created: number
  target: string
  harness_name?: string
  worktree?: string
  worktree_ref?: string
  branch?: string
  step_index?: number | null
  label?: string
}

export interface GmdResult {
  outcome: string
  status: string
  summary: string
  changed_files: string[]
  commands_run: string[]
  task_id: string
}

export interface RunDetail extends Run {
  lines: RunLine[]
  /** Child worker run summaries spawned by this run (e.g. orchestrator runs). */
  spawned_runs?: SpawnedRunSummary[]
  /** Gemini Web chat URL (when harness_name === "gmd"). */
  chat_url?: string | null
  /** Structured Gemini Web completion report (when harness_name === "gmd"). */
  gmd_result?: GmdResult | null
}

export type RunCommand =
  | "start"
  | "review"
  | "cleanup"
  | "release"
  | "install"
  | "rollback"
  | "sync"
  | "open"
  | "register"
  | "repo"
  | "link"
  | "tracker"
  | "action"
  | "message"
  | "orchestrate"
  | "flow"
  | "prodtest"
  | "backup"
  | "adhoc"
  | "config"
export interface MessageLatestRun {
  id: string
  db_id?: number
  command?: string
  action?: string
  harness_name: string
  model_id: string
  state: RunState
  session_file: string
  transcript_ready: boolean
  resume_command: string
  chat_url?: string | null
  workdir: string
  worktree_ref?: string | null
  created_at: string
  created?: number
}
export interface MessageRow {
  id: number
  message_id: string
  thread_id: string
  app_name: string
  sender_username: string
  content: string
  ts: string
  repos: string[]
  related_repos?: string[]
  worktrees?: string[]
  added_at: string
  run_count?: number
  latest_run?: MessageLatestRun | null
}
export type FlowExecutionMode = "sequential" | "parallel"
export interface FlowStep { kind: string; action_label?: string; execution_mode?: FlowExecutionMode; config?: Record<string, unknown> }
export interface FlowTemplateRow { id: number; label: string; name: string; icon?: string; steps: FlowStep[]; pre_execution: string; post_execution: string; parent_labels?: string[]; protected?: boolean; sort_order?: number; dedicated_top_bar?: boolean; dedicated_overlay?: boolean; category?: string; run_immediately?: boolean; default_harness?: string; default_model?: string; default_effort?: string; created_at: string; modified_at: string }
export interface FlowStepResult { kind: string; status: string; detail?: string; run_id?: string | null }
export interface FlowStepAttempt {
  run_id: string
  state: string
  exit_code: number | null
  attempt_number: number
  retry_of_run_id: string | null
  continued_from_run_id: string | null
  failure_phase: string
  created_at: string
  finished_at: string
  resumable: boolean
}
export interface FlowRecovery {
  mode: "resume_session" | "retry_step"
  step_index: number | null
  phase: string
  failed_run_id: string | null
  can_fresh_retry: boolean
}
export type OrchestratorOwnerType = "pipeline" | "flow" | "run"

export interface OrchestratorMetadata {
  uri: string
  harness: string
  kind: string
  mode: "web" | "pty"
  url: string
  resume_command: string
}

export interface AttachOrchestratorResponse {
  uri: string
  orchestrator: OrchestratorMetadata | null
  resolved_owner_type: OrchestratorOwnerType
  resolved_owner_id: string
  already_existed: boolean
}

export interface FlowRow { id: number; template_label: string; worktree_ref: string; repo_snapshot: { repo?: string; launch_ref?: string; default_branch?: string; release_branch?: string; notify_orchestrator_uri?: string }; pipeline_id?: string | null; notify_orchestrator_uri?: string; orchestrator?: OrchestratorMetadata | null; status: string; current_step: number; step_results: FlowStepResult[]; effective_steps?: FlowStep[] | null; step_run_ids?: Record<string, string>; step_attempts?: Record<string, FlowStepAttempt[]>; recovery?: FlowRecovery | null; latest_run_id?: string | null; latest_run_at?: string | null; created_at: string; modified_at: string }

export interface ActivityFlowItem {
  kind: "flow"
  id: string
  flow_id: number
  status: string
  created_at: string
  updated_at: string
  sort_at: string
  worktree_ref: string
  repo: string
  title: string
  flow: FlowRow
}

export interface ActivityRunItem {
  kind: "run"
  id: string
  run_id: string
  status: string
  created_at: string
  updated_at: string
  sort_at: string
  worktree_ref: string
  repo: string
  title: string
  run: Run
}

export type ActivityItem = ActivityFlowItem | ActivityRunItem

export interface ActivityResponse {
  items: ActivityItem[]
  total: number
  active_count: number
}

export interface ActivityQueryOpts {
  worktree?: string
  message?: string
  repo?: string
  scope?: "active" | "global" | "sidebar" | "all"
  includeDeleted?: boolean
  limit?: number
}

export interface FlowEventRow {
  id: number
  run_id: number | null
  flow_id: number | null
  step_run_id: number | null
  seq: number
  stream: string
  kind: string
  payload: string
  created_at: number
}

export interface FlowEventsResponse {
  flow_id: number
  status: string
  events: FlowEventRow[]
  last_id: number
}

/** Display label for a PR/MR URL: "PR #33" (GitHub) or "MR #42" (GitLab);
 * falls back to the raw URL when the kind cannot be determined. */
export function prLabel(prUrl: string | undefined): string {
  if (!prUrl) return ""
  const m = /\/(pull|merge_requests)\/(\d+)/.exec(prUrl)
  return m ? `${m[1] === "pull" ? "PR" : "MR"} #${m[2]}` : prUrl
}

/** Absolute PR/MR URL for an entry: pr_detail.url first (backend `pr` is a
 * display label like "MR #1695 (open)", not a URL). Recorded-URL entries
 * carry the raw URL in pr_detail.url too. */
export function prUrl(entry: Pick<WorktreeEntry, "pr" | "pr_detail">): string {
  const u = entry.pr_detail?.url ?? ""
  if (u.startsWith("http")) return u
  const raw = entry.pr ?? ""
  return raw.startsWith("http") ? raw : ""
}

export interface CreateRunInput {
  command: RunCommand
  args: string[]
  confirm?: boolean
  force?: boolean
}

/** Error shape: `{"error": {"code": string, "message": string}}`. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.code = code
  }
}

interface ErrorBody {
  error?: { code?: string; message?: string }
}

const unauthorizedListeners = new Set<() => void>()

export function onUnauthorized(listener: () => void): () => void {
  unauthorizedListeners.add(listener)
  return () => {
    unauthorizedListeners.delete(listener)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let reqInit = init
  if (init && typeof init.body === "string") {
    const rawHeaders = init.headers
    if (rawHeaders instanceof Headers || Array.isArray(rawHeaders)) {
      const headers = new Headers(rawHeaders)
      if (!headers.has("Content-Type")) {
        headers.set("Content-Type", "application/json")
      }
      reqInit = { ...init, headers }
    } else {
      const existing = rawHeaders
      const hasContentType = existing
        ? Object.keys(existing).some((k) => k.toLowerCase() === "content-type")
        : false
      if (!hasContentType) {
        reqInit = {
          ...init,
          headers: { ...existing, "Content-Type": "application/json" },
        }
      }
    }
  }
  let res: Response
  try {
    res = await fetch(path, reqInit)
  } catch (cause) {
    throw new ApiError(
      0,
      "network_error",
      `Cannot reach the workagent server (${String(cause)})`,
    )
  }
  const text = await res.text()
  let body: unknown = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = null
    }
  }
  if (!res.ok) {
    const err = (body as ErrorBody | null)?.error
    const rawDetail = (body as { detail?: unknown } | null)?.detail
    const detail =
      typeof rawDetail === "string" && rawDetail.trim()
        ? rawDetail.trim()
        : undefined
    const code = err?.code ?? "http_error"
    if (res.status === 401 && code === "unauthorized" && !path.startsWith("/api/auth/")) {
      for (const listener of unauthorizedListeners) {
        listener()
      }
    }
    throw new ApiError(
      res.status,
      code,
      err?.message ?? detail ?? `Request failed with HTTP ${res.status}`,
    )
  }
  return body as T
}

function qs(params: Record<string, string | undefined>): string {
  const sp = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value) sp.set(key, value)
  }
  const s = sp.toString()
  return s ? `?${s}` : ""
}

export const api = {
  authStatus: () => request<AuthStatus>("/api/auth/status"),
  login: (username: string, password: string) =>
    request<{ authenticated: boolean; username: string; expires_at: number }>(
      "/api/auth/login",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      },
    ),
  logout: () =>
    request<{ ok: boolean }>("/api/auth/logout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    }),
  info: () => request<Info>("/api/info"),
  config: () => request<ConfigInfo>("/api/config"),

  /** GET /api/status — all worktrees. `refresh` re-queries PR status (slow). */
  statusAll: (opts?: { refresh?: boolean; includeInactive?: boolean; includeDeleted?: boolean }) =>
    request<WorktreeMap>(
      `/api/status${qs({ refresh: opts?.refresh ? "true" : undefined, include_inactive: opts?.includeInactive ? "true" : undefined, include_deleted: opts?.includeDeleted ? "true" : undefined })}`,
    ),

  /** GET /api/status?ref=… — single worktree detail. `refresh` re-queries PR/CI/issue status. */
  statusDetail: (
    ref: string,
    opts?: { refresh?: boolean; includeInactive?: boolean; includeDeleted?: boolean },
  ) =>
    request<WorktreeDetail>(
      `/api/status${qs({
        ref,
        refresh: opts?.refresh ? "true" : undefined,
        include_inactive: opts?.includeInactive ? "true" : undefined,
        include_deleted: opts?.includeDeleted ? "true" : undefined,
      })}`,
    ),

  /** GET /api/worktrees/{ref}/timeline — normalized PR checks, review threads, and events. */
  worktreeTimeline: (ref: string, limit?: number, opts?: { fetchLogs?: boolean }) =>
    request<WorktreeTimeline>(
      `/api/worktrees/${encodeURIComponent(ref)}/timeline${qs({
        limit: limit != null ? String(limit) : undefined,
        fetch_logs: opts?.fetchLogs ? "true" : undefined,
      })}`,
    ),

  /** GET /api/worktrees/{ref}/watcher — per-worktree watcher overrides & effective state. */
  worktreeWatcher: (ref: string) =>
    request<WorktreeWatcherSettings>(
      `/api/worktrees/${encodeURIComponent(ref)}/watcher`,
    ),

  /** POST /api/worktrees/{ref}/watcher — set/clear per-worktree watcher overrides. */
  setWorktreeWatcher: (
    ref: string,
    body: { auto_fix_ci?: boolean | null; auto_fix_reviews?: boolean | null },
  ) =>
    request<WorktreeWatcherSettings>(
      `/api/worktrees/${encodeURIComponent(ref)}/watcher`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  /** GET /api/path?ref=… — resolved worktree path. */
  path: (ref: string) => request<PathInfo>(`/api/path${qs({ ref })}`),

  repos: () => request<Repo[]>("/api/repos"),
  trackers: () => request<{ trackers: TrackerRow[] }>("/api/trackers"),
  /** GET /api/actions — custom actions (Actions page source). */
  actions: () => request<{ actions: ActionRow[] }>("/api/actions"),
  /** GET /api/actions/{label} — one custom action; rejects on 404. */
  actionDetail: (label: string) =>
    request<ActionRow>(`/api/actions/${encodeURIComponent(label)}`),
  /** GET /api/flow-templates — flow template definitions (Flow Templates page source). */
  flowTemplates: () => request<{ templates: FlowTemplateRow[] }>("/api/flow-templates"),
  /** GET /api/flow-templates/{label} — one flow template; rejects on 404. */
  flowTemplateDetail: (label: string) =>
    request<FlowTemplateRow>(`/api/flow-templates/${encodeURIComponent(label)}`),
  /** GET /api/flows?worktree= — flow runs, optionally scoped to one worktree. */
  flows: (worktree?: string, opts?: { includeDeleted?: boolean }) =>
    request<{ flows: FlowRow[] }>(
      `/api/flows${qs({
        worktree,
        include_deleted: opts?.includeDeleted ? "true" : undefined,
      })}`,
    ),
  /** GET /api/flows/{id}/events — persisted flow-level and step run_events. */
  flowEvents: (flowId: number, opts?: { afterId?: number; limit?: number; flowOnly?: boolean }) =>
    request<FlowEventsResponse>(
      `/api/flows/${flowId}/events${qs({
        after_id: opts?.afterId ? String(opts.afterId) : undefined,
        limit: opts?.limit ? String(opts.limit) : undefined,
        flow_only: opts?.flowOnly ? "true" : undefined,
      })}`,
    ),
  /** POST /api/flows/{id}/cancel — cancel a running flow. */
  cancelFlow: (flowId: number) =>
    request<{ flow_id: number; state: string }>(`/api/flows/${flowId}/cancel`, {
      method: "POST",
    }),
  /** GET /api/activity — unified 2-level projection of flows + standalone runs. */
  activity: (opts?: ActivityQueryOpts) =>
    request<ActivityResponse>(
      `/api/activity${qs({
        worktree: opts?.worktree,
        message: opts?.message,
        repo: opts?.repo,
        scope: opts?.scope,
        include_deleted: opts?.includeDeleted ? "true" : undefined,
        limit: opts?.limit !== undefined ? String(opts.limit) : undefined,
      })}`,
    ),
  /** GET /api/messages — registered chat messages (Messages page source). */
  messages: (thread?: string) =>
    request<{ messages: MessageRow[] }>(`/api/messages${qs({ thread })}`),
  /** GET /api/prodtests — all prodtest items, newest first (Prodtests page source). */
  prodtests: () =>
    request<{ prodtests: ProdtestRow[] }>("/api/prodtests"),
  /** GET /api/prodtests/{ref} — one prodtest item; rejects on 404. */
  prodtestDetail: (ref: string) =>
    request<ProdtestRow>(`/api/prodtests/${encodeURIComponent(ref)}`),
  /** GET /api/prodtest-releases — recent release-scoped prodtest runs. */
  prodtestReleases: (repo?: string, limit = 20) => {
    const qs = new URLSearchParams()
    if (repo) qs.set("repo", repo)
    if (limit !== 20) qs.set("limit", String(limit))
    const suffix = qs.toString() ? `?${qs.toString()}` : ""
    return request<{ releases: ProdtestReleaseRunRow[] }>(`/api/prodtest-releases${suffix}`)
  },
  /** GET /api/prodtest-releases/{id} — one release-scoped prodtest run + overall report. */
  prodtestReleaseDetail: (runId: number) =>
    request<ProdtestReleaseRunRow>(`/api/prodtest-releases/${runId}`),
  /** GET /api/messages/{ref} — one registered message; rejects on 404. */
  messageDetail: (ref: string) =>
    request<MessageRow>(`/api/messages/${encodeURIComponent(ref)}`),
  /** GET /api/messages/{ref}/runs — runs linked to a message, newest first. */
  messageRuns: (ref: string, limit?: number) =>
    request<{ message_id: string; runs: Run[] }>(
      `/api/messages/${encodeURIComponent(ref)}/runs${qs({ limit: limit !== undefined ? String(limit) : undefined })}`,
    ),
  trackerDomains: () => request<{ disabled_domains: string[] }>("/api/tracker-domains"),
  setTrackerDomains: (domains: string[]) =>
    request<{ disabled_domains: string[] }>("/api/tracker-domains", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domains }),
    }),
  links: () => request<Links>("/api/links"),
  doctor: () => request<DoctorInfo>("/api/doctor"),

  /** GET /api/issues — issues for the user's (window, scope) selection;
   * always 200 with an optional warning. `force` bypasses the variant
   * server cache and re-queries the tracker CLIs live. */
  issues: (opts?: { force?: boolean; days?: number; mine?: boolean }) =>
    request<IssuesResponse>(
      `/api/issues${qs({ force: opts?.force ? "true" : undefined, days: opts?.days === undefined ? undefined : String(opts.days), mine: opts?.mine === false ? "false" : undefined })}`,
    ),
  /** GET /api/candidates — unlinked PR/MRs + issues for the selection.
   * `force` re-queries the tracker CLIs live instead of the variant cache. */
  candidates: (opts?: { force?: boolean; days?: number; mine?: boolean }) =>
    request<CandidatesResponse>(
      `/api/candidates${qs({ force: opts?.force ? "true" : undefined, days: opts?.days === undefined ? undefined : String(opts.days), mine: opts?.mine === false ? "false" : undefined })}`,
    ),
  /** GET /api/candidates/prs — unlinked PR/MRs only (slowest source; loads independently). */
  candidatesPrs: (opts?: { force?: boolean }) =>
    request<CandidatesPrsResponse>(
      `/api/candidates/prs${qs({ force: opts?.force ? "true" : undefined })}`,
    ),
  /** GET /api/release/status?name= — releasability for one repo (SWR). */
  releaseStatus: (name: string, opts?: { force?: boolean }) =>
    request<ReleaseStatus>(
      `/api/release/status${qs({ name, force: opts?.force ? "true" : undefined })}`,
    ),
  /** GET /api/repos/{repo}/rollback/refs — available rollback target tags or commits. */
  rollbackRefs: (repo: string, kind: "tags" | "commits" = "tags") =>
    request<{ repo: string; kind: string; refs: RollbackRef[] }>(
      `/api/repos/${encodeURIComponent(repo)}/rollback/refs${qs({ kind })}`,
    ),
  /** GET /api/repos/{repo}/rollback/status — recent rollback pipeline history. */
  rollbackStatus: (repo: string, limit = 10) =>
    request<{ repo: string; release_branch: string; statuses: RollbackStatusEntry[] }>(
      `/api/repos/${encodeURIComponent(repo)}/rollback/status${qs({ limit: String(limit) })}`,
    ),
  /** GET /api/candidates/issues — issues only (`force` bypasses the variant cache). */
  candidatesIssues: (opts?: { force?: boolean; days?: number; mine?: boolean }) =>
    request<CandidatesIssuesResponse>(
      `/api/candidates/issues${qs({ force: opts?.force ? "true" : undefined, days: opts?.days === undefined ? undefined : String(opts.days), mine: opts?.mine === false ? "false" : undefined })}`,
    ),
  /** GET /api/candidates/worktrees — unregistered on-disk worktrees only. */
  candidatesWorktrees: () => request<CandidatesWorktreesResponse>("/api/candidates/worktrees"),
  /** GET /api/default-repo?ref=… — linked-worktree repo else single-linked (issue #26). `repos` lists every linked repo of the ref's tracker for the picker. */
  defaultRepo: (ref: string) =>
    request<{ ref: string; repo: string; repos: string[] }>(`/api/default-repo${qs({ ref })}`),

  /** GET /api/review-session?ref=... - latest non-running review run (fix-continue target). */
  reviewSession: (ref: string) =>
    request<{ ref: string; run_id: number | null; file_path: string | null }>(`/api/review-session${qs({ ref })}`),

  runs: (opts?: { worktree?: string; message?: string; includeDeleted?: boolean }) =>
    request<Run[]>(
      `/api/runs${qs({
        worktree: opts?.worktree,
        message: opts?.message,
        include_deleted: opts?.includeDeleted ? "true" : undefined,
      })}`,
    ),
  run: (id: string) => request<RunDetail>(`/api/runs/${encodeURIComponent(id)}`),

  /** POST /api/runs — 202 `{run_id}`; 409 `{code:"conflict"}` on target collision. */
  createRun: (input: CreateRunInput) =>
    request<{ run_id: string }>("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    }),

  /** POST /api/runs/{id}/cancel — no body (no Content-Type). */
  cancelRun: (id: string) =>
    request<{ id: string; state: string }>(
      `/api/runs/${encodeURIComponent(id)}/cancel`,
      { method: "POST" },
    ),
  /** GET /api/harnesses/{name}/options — ACP-discovered model/effort options. */
  harnessOptions: (name: string) =>
    request<HarnessOptions>(`/api/harnesses/${encodeURIComponent(name)}/options`),

  /** POST /api/runs/{id}/input — answer a pending ACP question. */
  submitRunInput: (id: string, body: { text: string; qid?: string }) =>
    request<{ id: string; ok: boolean }>(
      `/api/runs/${encodeURIComponent(id)}/input`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
    ),

  /** POST /api/runs/{id}/follow-up — spawn a linked continuation run on the same worktree/session. */
  followUpRun: (
    id: string,
    body: { prompt: string; harness?: string; run_mode?: string; model?: string; effort?: string },
  ) =>
    request<{ run_id: string; continued_from_run_id: number | null; worktree_ref: string }>(
      `/api/runs/${encodeURIComponent(id)}/follow-up`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
    ),

  /** POST /api/runs/{id}/resume — open OS terminal resumed on the run's transcript. */
  resumeRun: (id: string) =>
    request<{ id: string; session_file: string; worktree: string }>(
      `/api/runs/${encodeURIComponent(id)}/resume`,
      { method: "POST" },
    ),

  /** POST /api/runs/{id}/start-terminal — open OS terminal running the run's harness command. */
  startTerminal: (id: string) =>
    request<{ id: string }>(
      `/api/runs/${encodeURIComponent(id)}/start-terminal`,
      { method: "POST" },
    ),

  /** POST /api/terminal/stop — SIGTERM→SIGKILL the terminal agent on a worktree. */
  stopTerminal: (worktreeRef: string) =>
    request<{ worktree_ref: string; stopped: boolean }>(
      "/api/terminal/stop",
      { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ worktree_ref: worktreeRef }) },
    ),

  /** GET /api/prodtests/{issue_key}/plan — validated YAML plan content + metadata. */
  prodtestPlan: (issueKey: string) =>
    request<ProdtestPlanResponse>(
      `/api/prodtests/${encodeURIComponent(issueKey)}/plan`,
    ),

  /** GET /api/schedules — all schedules plus built-in starter templates. */
  schedules: () => request<SchedulesResponse>("/api/schedules"),

  /** POST /api/schedules/preview — preview next N run timestamps. */
  previewSchedule: (cron_expr: string, timezone = "UTC", count = 5) =>
    request<SchedulePreviewResponse>("/api/schedules/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cron_expr, timezone, count }),
    }),

  /** POST /api/schedules — create a new schedule. */
  createSchedule: (body: CreateScheduleInput) =>
    request<ScheduleRecord>("/api/schedules", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  /** PATCH /api/schedules/{id} — update an existing schedule. */
  updateSchedule: (id: number | string, body: UpdateScheduleInput) =>
    request<ScheduleRecord>(`/api/schedules/${encodeURIComponent(String(id))}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  /** DELETE /api/schedules/{id} — delete a schedule. */
  deleteSchedule: (id: number | string) =>
    request<{ removed: boolean; id: string }>(`/api/schedules/${encodeURIComponent(String(id))}`, {
      method: "DELETE",
    }),

  /** POST /api/schedules/{id}/run — trigger a schedule immediately. */
  runScheduleNow: (id: number | string, body?: { confirm?: boolean }) =>
    request<{ schedule: ScheduleRecord; argv: string[]; run_id: number | null }>(
      `/api/schedules/${encodeURIComponent(String(id))}/run`,
      body === undefined
        ? { method: "POST" }
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
    ),

  /** GET /api/caches — freshness, row counts, and scheduler status for all managed DB caches. */
  caches: () => request<CachesResponse>("/api/caches"),

  /** POST /api/caches/{name}/refresh — soft-invalidate and enqueue background refresh (202). */
  refreshCache: (name: string) =>
    request<CacheActionResponse>(`/api/caches/${encodeURIComponent(name)}/refresh`, {
      method: "POST",
    }),

  /** POST /api/caches/{name}/clear — delete rows and enqueue background rebuild (202). */
  clearCache: (name: string) =>
    request<CacheActionResponse>(`/api/caches/${encodeURIComponent(name)}/clear`, {
      method: "POST",
    }),

  /** GET /api/artifacts — list persistent versioned artifacts. */
  artifacts: (filters?: ArtifactFilters) =>
    request<{ artifacts: Artifact[] }>(
      `/api/artifacts${qs({
        worktree_ref: filters?.worktree_ref || undefined,
        prodtest_ref: filters?.prodtest_ref || undefined,
        kind: filters?.kind || undefined,
        name: filters?.name || undefined,
      })}`,
    ),

  /** GET /api/artifacts/{id} — artifact summary + version history. */
  artifactDetail: (id: string) =>
    request<{ artifact: Artifact; versions: ArtifactVersion[] }>(
      `/api/artifacts/${encodeURIComponent(id)}`,
    ),

  /** DELETE /api/artifacts/{id} — delete artifact and all snapshot versions. */
  deleteArtifact: (id: string) =>
    request<{ deleted: string }>(`/api/artifacts/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),

  /** GET /api/pipelines — list pipelines with optional status & parent_run_id filters. */
  pipelines: (filters?: PipelineFilters) =>
    request<{ pipelines: PipelineSummary[] }>(
      `/api/pipelines${qs({
        status: filters?.status || undefined,
        parent_run_id: filters?.parent_run_id !== undefined ? String(filters.parent_run_id) : undefined,
        limit: filters?.limit !== undefined ? String(filters.limit) : undefined,
      })}`,
    ),

  /** GET /api/pipelines/{id} — enriched pipeline detail. */
  pipeline: (id: string) =>
    request<{ pipeline: PipelineDetail }>(`/api/pipelines/${encodeURIComponent(id)}`),

  /** GET /api/pipelines/{id}/log — tail of coordinator log. */
  pipelineLog: (id: string, tail = 200) =>
    request<PipelineLogResponse>(
      `/api/pipelines/${encodeURIComponent(id)}/log${qs({ tail: String(tail) })}`,
    ),

  /** POST /api/pipelines/parse-spec — read-only JSON/YAML parser and validator. */
  parsePipelineSpec: (text: string) =>
    request<PipelineParseSpecResponse>("/api/pipelines/parse-spec", {
      method: "POST",
      body: JSON.stringify({ text }),
    }),

  /** POST /api/pipelines — dry-run preflight preview or create + launch pipeline. */
  createPipeline: (input: CreatePipelineInput) =>
    request<PipelineCreateResponse>("/api/pipelines", {
      method: "POST",
      body: JSON.stringify(input),
    }),

  /** POST /api/pipelines/{id}/pause */
  pausePipeline: (id: string) =>
    request<{ pipeline: PipelineDetail }>(`/api/pipelines/${encodeURIComponent(id)}/pause`, {
      method: "POST",
      body: JSON.stringify({}),
    }),

  /** POST /api/pipelines/{id}/resume */
  resumePipeline: (id: string) =>
    request<{ pipeline: PipelineDetail }>(`/api/pipelines/${encodeURIComponent(id)}/resume`, {
      method: "POST",
      body: JSON.stringify({}),
    }),

  /** POST /api/pipelines/{id}/retry */
  retryPipeline: (
    id: string,
    opts?: { item_id?: string; fresh_retry?: boolean; prompt?: string },
  ) =>
    request<{ pipeline: PipelineDetail }>(`/api/pipelines/${encodeURIComponent(id)}/retry`, {
      method: "POST",
      body: JSON.stringify(opts ?? {}),
    }),

  /** POST /api/pipelines/{id}/skip */
  skipPipelineItem: (id: string, itemId: string, reason = "") =>
    request<{ pipeline: PipelineDetail }>(`/api/pipelines/${encodeURIComponent(id)}/skip`, {
      method: "POST",
      body: JSON.stringify({ item_id: itemId, reason }),
    }),

  /** POST /api/pipelines/{id}/cancel */
  cancelPipeline: (id: string) =>
    request<{ pipeline: PipelineDetail }>(`/api/pipelines/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
      body: JSON.stringify({}),
    }),

  /** POST /api/pipelines/{id}/approve-gate */
  approvePipelineGate: (id: string) =>
    request<{ pipeline: PipelineDetail }>(`/api/pipelines/${encodeURIComponent(id)}/approve-gate`, {
      method: "POST",
      body: JSON.stringify({}),
    }),

  /** DELETE /api/pipelines/{id} */
  deletePipeline: (id: string) =>
    request<{ deleted: string }>(`/api/pipelines/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),

  /** GET /api/pipeline-templates */
  pipelineTemplates: () =>
    request<{ templates: PipelineTemplate[] }>("/api/pipeline-templates"),

  /** GET /api/pipeline-templates/{label} */
  pipelineTemplate: (label: string) =>
    request<{ template: PipelineTemplate }>(`/api/pipeline-templates/${encodeURIComponent(label)}`),

  /** POST /api/pipeline-templates */
  createPipelineTemplate: (input: {
    name: string
    spec: Record<string, unknown>
    label?: string
    description?: string
  }) =>
    request<{ template: PipelineTemplate }>("/api/pipeline-templates", {
      method: "POST",
      body: JSON.stringify(input),
    }),

  /** PUT /api/pipeline-templates/{label} */
  updatePipelineTemplate: (
    label: string,
    input: {
      name?: string
      description?: string
      spec?: Record<string, unknown>
      new_label?: string
    },
  ) =>
    request<{ template: PipelineTemplate }>(`/api/pipeline-templates/${encodeURIComponent(label)}`, {
      method: "PUT",
      body: JSON.stringify(input),
    }),

  /** DELETE /api/pipeline-templates/{label} */
  deletePipelineTemplate: (label: string) =>
    request<{ deleted: string }>(`/api/pipeline-templates/${encodeURIComponent(label)}`, {
      method: "DELETE",
    }),

  /** GET /api/tool-bugs */
  toolBugs: (filters?: { pipeline_id?: string; tool_name?: string; status?: string; limit?: number }) => {
    const qs = new URLSearchParams()
    if (filters?.pipeline_id) qs.set("pipeline_id", filters.pipeline_id)
    if (filters?.tool_name) qs.set("tool_name", filters.tool_name)
    if (filters?.status) qs.set("status", filters.status)
    if (filters?.limit) qs.set("limit", String(filters.limit))
    const q = qs.toString()
    return request<{ tool_bugs: ToolBugSummary[]; count: number }>(`/api/tool-bugs${q ? `?${q}` : ""}`)
  },

  /** POST /api/tool-bugs/{bugId}/auto-fix */
  triggerToolBugAutoFix: (bugId: string, body?: { template?: string }) =>
    request<{ tool_bug: ToolBugSummary; flow_id: number; status: string }>(
      `/api/tool-bugs/${encodeURIComponent(bugId)}/auto-fix`,
      {
        method: "POST",
        body: JSON.stringify(body ?? {}),
      },
    ),

  /** GET /api/pty/sessions */
  listPtySessions: () =>
    request<{ sessions: PtySession[] }>("/api/pty/sessions"),

  /** GET /api/pty/sessions/{ptyId} */
  getPtySession: (ptyId: string) =>
    request<PtySession>(`/api/pty/sessions/${encodeURIComponent(ptyId)}`),

  /** POST /api/pty/sessions/{ptyId}/finish */
  finishPtySession: (ptyId: string) =>
    request<{ ok: boolean; pty_id: string; state: string }>(
      `/api/pty/sessions/${encodeURIComponent(ptyId)}/finish`,
      { method: "POST" },
    ),

  /** POST /api/pty/sessions/{ptyId}/stop */
  stopPtySession: (ptyId: string) =>
    request<{ ok: boolean; pty_id: string; state: string }>(
      `/api/pty/sessions/${encodeURIComponent(ptyId)}/stop`,
      { method: "POST" },
    ),

  /** POST /api/pty/orchestrator-resume */
  resumeOrchestratorPty: (body: {
    uri: string
    cwd?: string
    cols?: number
    rows?: number
    flow_id?: number
    worktree_ref?: string
  }) =>
    request<PtySession & { reused?: boolean }>("/api/pty/orchestrator-resume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  /** POST /api/orchestrator/start */
  startOrchestrator: (body: StartOrchestratorRequest) =>
    request<StartOrchestratorResponse>("/api/orchestrator/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  /** POST /api/orchestrator/attach */
  attachOrchestrator: (body: {
    owner_type: OrchestratorOwnerType
    owner_id: string
    harness?: string
  }) =>
    request<AttachOrchestratorResponse>("/api/orchestrator/attach", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
}

export interface StartOrchestratorRequest {
  goal?: string
  repos?: string[]
  harness?: string
  model?: string
  effort?: string
  cols?: number
  rows?: number
}

export interface StartOrchestratorResponse {
  uri: string
  orchestrator: OrchestratorMetadata
  run_id?: string
  pty_id?: string | null
}

export interface PtySession {
  pty_id: string
  state: "running" | "exited" | string
  pid: number | null
  exit_code: number | null
  cols: number
  rows: number
  cwd: string
  flow_id: number | null
  step_index: number | null
  run_id: number | null
  worktree_ref: string
  harness: string
  orchestrator_uri?: string
  created_at: string
  finished_at: string | null
  subscriber_count: number
}

export function ptyWebSocketUrl(ptyId: string): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:"
  return `${proto}//${window.location.host}/api/pty/sessions/${encodeURIComponent(ptyId)}/ws`
}

export type CacheStatus = "fresh" | "stale" | "refreshing" | "error" | "empty"

export interface CacheEntry {
  name: string
  label: string
  row_count: number
  updated_at: string | null
  freshness_threshold_s: number
  poll_interval_s: number
  remaining_seconds: number
  next_refresh_at: string | null
  status: CacheStatus
  last_error: string | null
}

export interface CachesResponse {
  caches: CacheEntry[]
}

export interface CacheActionResponse {
  name: string
  action: "refresh" | "clear"
  accepted: boolean
  deleted?: number
}

export type ScheduleTargetKind = "flow" | "action" | "command"

export interface ScheduleRecord {
  id: number
  name: string
  cron_expr: string
  timezone: string
  target_kind: ScheduleTargetKind
  target_label: string
  args_json: string
  args: Record<string, unknown> | unknown[]
  enabled: boolean
  last_run_at: string
  next_run_at: string
  last_run_id: number | null
  lease_until: string
  created_at: string
  modified_at: string
}

export interface ScheduleStarterTemplate {
  id: string
  name: string
  description: string
  cron_expr: string
  timezone: string
  target_kind: ScheduleTargetKind
  target_label: string
  args_json: string
}

export interface SchedulesResponse {
  schedules: ScheduleRecord[]
  starters: ScheduleStarterTemplate[]
}

export interface SchedulePreviewResponse {
  cron_expr: string
  timezone: string
  next_runs: string[]
}

export interface CreateScheduleInput {
  name: string
  cron_expr: string
  timezone: string
  target_kind: ScheduleTargetKind
  target_label: string
  args_json?: string
  enabled?: boolean
}

export type UpdateScheduleInput = Partial<CreateScheduleInput>

export type ArtifactKind = "spec" | "plan" | "prodtest" | "doc" | "other"

export interface Artifact {
  id: string
  filename: string
  worktree_ref: string
  prodtest_ref: string
  kind: ArtifactKind
  mime_type: string
  size_bytes: number
  current_version: number
  sha256: string
  created_at: string
  updated_at: string
}

export interface ArtifactVersion {
  artifact_id: string
  version: number
  filename: string
  mime_type: string
  size_bytes: number
  sha256: string
  rel_path: string
  note: string
  created_at: string
}

export interface ArtifactFilters {
  worktree_ref?: string
  prodtest_ref?: string
  kind?: string
  name?: string
}

export function artifactContentUrl(
  id: string,
  opts?: { version?: number; download?: boolean },
): string {
  const params = new URLSearchParams()
  if (opts?.version !== undefined) params.set("version", String(opts.version))
  if (opts?.download) params.set("download", "1")
  const suffix = params.toString() ? `?${params.toString()}` : ""
  return `/api/artifacts/${encodeURIComponent(id)}/content${suffix}`
}

export async function fetchArtifactText(id: string, version?: number): Promise<string> {
  const res = await fetch(artifactContentUrl(id, { version }))
  if (!res.ok) {
    throw new Error(`Failed to load artifact content (${res.status})`)
  }
  return res.text()
}

export type PipelineStatus =
  | "pending"
  | "running"
  | "pausing"
  | "paused"
  | "waiting_approval"
  | "done"
  | "failed"
  | "cancelled"

export type PipelineWaveStatus =
  | "pending"
  | "running"
  | "waiting_approval"
  | "done"
  | "failed"
  | "cancelled"

export type PipelineItemStatus =
  | "pending"
  | "running"
  | "done"
  | "failed"
  | "paused"
  | "skipped"
  | "cancelled"

export interface PipelineHook {
  cmd: string
  repo?: string
}

export interface PipelineApprovalGate {
  message?: string
}

export interface PipelineRunRef {
  id: number
  state: string
  command: string
  worktree_ref: string
  harness_name: string
  session_type: string
  created_at: string
  finished_at: string
  exit_code: number | null
  conversation_id: string
}

export interface PipelineParentRunRef {
  id: number
  command: string
  state: string
  worktree_ref: string
  harness_name: string
  created_at: string
  finished_at: string
}

export interface PipelineSummary {
  id: string
  name: string
  template_label: string
  spec: Record<string, unknown>
  status: PipelineStatus
  control_state: string
  on_failure: string
  max_concurrency: number
  max_per_repo: number
  coordinator_pid: number | null
  heartbeat_at: string
  parent_run_id: number | null
  waiting_gate_wave: number | null
  summary_artifact_id: string
  notify_orchestrator_uri?: string
  error: string
  created_at: string
  started_at: string
  finished_at: string
  updated_at: string
  wave_count?: number
  completed_waves?: number
  item_count?: number
  done_items?: number
  failed_items?: number
  running_items?: number
  repos?: string[]
}

export interface PipelineWave {
  id: number
  pipeline_id: string
  wave_index: number
  name: string
  status: PipelineWaveStatus
  on_failure: string
  approval_gate: PipelineApprovalGate | null
  approval_gate_json: string
  approved_at: string
  pre_wave: PipelineHook[]
  post_wave: PipelineHook[]
  hook_status: string
  hook_phase: string
  hook_error: string
  started_at: string
  finished_at: string
  updated_at: string
}

export interface PipelineItem {
  id: number
  pipeline_id: string
  item_id: string
  wave_index: number
  kind: "flow" | "action"
  ref: string
  canonical_target: string
  repo_key: string
  spec: Record<string, unknown>
  spec_json: string
  status: PipelineItemStatus
  attempt_number: number
  child_pid: number | null
  flow_id: number | null
  run_id: number | null
  retry_fresh: boolean
  retry_prompt: string
  outputs: Record<string, unknown>
  outputs_json: string
  error: string
  skip_reason: string
  started_at: string
  finished_at: string
  updated_at: string
  flow?: FlowRow | null
  run?: PipelineRunRef | null
  tool_bugs?: ToolBugSummary[]
}

export interface ToolBugSummary {
  id: string
  tool_name: string
  target_repo: string
  title: string
  status: string
  issue_url: string
  issue_number: number | null
  issue_ref: string
  pipeline_item_id: string
  auto_fix_status: string
  auto_fix_flow_id: number | null
}

export interface PipelineEdge {
  from: string
  to: string
}

export interface PipelineDetail extends PipelineSummary {
  waves: PipelineWave[]
  items: PipelineItem[]
  edges: PipelineEdge[]
  outputs: Record<string, Record<string, unknown>>
  parent_run?: PipelineParentRunRef | null
  orchestrator?: OrchestratorMetadata | null
  auto_fix_tool_bugs?: boolean
  tool_bugs?: ToolBugSummary[]
}

export interface PipelineTemplate {
  id: number
  label: string
  name: string
  description: string
  spec: Record<string, unknown>
  created_at: string
  modified_at: string
}

export interface PipelineFilters {
  status?: string
  parent_run_id?: number
  limit?: number
}

export interface PipelinePreflightWave {
  wave_index: number
  name: string
  items: {
    item_id: string
    kind: string
    ref: string
    canonical_target?: string
    repo_key?: string
    template?: string
    action?: string
  }[]
}

export interface PipelinePreflightResult {
  ok: true
  dry_run: true
  warnings: string[]
  waves: PipelinePreflightWave[]
}

export type PipelineCreateResponse =
  | PipelinePreflightResult
  | { pipeline: PipelineDetail }

export interface CreatePipelineInput {
  spec?: Record<string, unknown>
  template_label?: string
  name?: string
  on_failure?: string
  max_concurrency?: number
  max_per_repo?: number
  dry_run?: boolean
  force?: boolean
  skip_remote_check?: boolean
  parent_run_id?: number
}

export interface PipelineLogResponse {
  pipeline_id: string
  lines: string[]
  truncated: boolean
  exists: boolean
}

export interface PipelineParseSpecResponse {
  spec: Record<string, unknown>
  normalized: {
    name: string
    on_failure: string
    max_concurrency: number
    max_per_repo: number
    waves: Array<Record<string, unknown>>
    edges: PipelineEdge[]
  }
}
