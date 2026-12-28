export type Mode = "start" | "register" | "review" | "sync" | "adhoc" | "flow" | "orchestrate"

/** Issue #26: Launch never defaults to the serve CWD. The backend
 * `GET /api/default-repo?ref=` returns the linked-worktree repo for the
 * typed ref, else the single-linked repo — else no default. */

export const MODES: readonly Mode[] = ["start", "register", "review", "sync", "adhoc", "flow", "orchestrate"]

export const COPY: Record<
  Mode,
  {
    label: string
    title: string
    description: string
    refHint: string
    refPlaceholder: string
    /** Confirm-dialog description, kept per mode so label edits can never
     * silently change the confirm text (replaces title string matching). */
    confirmDesc: string
  }
> = {
  start: {
    label: "Start",
    title: "Start from an issue",
    description: "Issue key, OWNER/REPO#22, or a full issue URL.",
    refHint: "Issue key, OWNER/REPO#22, or a full issue URL.",
    refPlaceholder: "IPG-932, OWNER/REPO#22, or https://…/issues/22",
    confirmDesc: "Creates a worktree from the issue and launches the coding agent.",
  },
  register: {
    label: "Register",
    title: "Register a worktree",
    description: "Issue key/URL or PR/MR ref/URL — creates and registers the worktree without launching an AI harness.",
    refHint: "Issue key, OWNER/REPO#22, or PR/MR URL.",
    refPlaceholder: "IPG-932, OWNER/REPO#22, or https://…/pull/33",
    confirmDesc: "Checks preconditions and creates/registers the worktree without launching any AI harness.",
  },
  review: {
    label: "Review",
    title: "Review a PR/MR",
    description: "PR/MR URL, OWNER/REPO#33, or a worktree ref (key/branch/path).",
    refHint: "PR/MR URL, OWNER/REPO#33, or a worktree ref (key/branch/path).",
    refPlaceholder: "https://…/pull/33, OWNER/REPO#33, or jira:IPG-929",
    confirmDesc: "Creates a worktree from the PR/MR and launches a review agent.",
  },
  flow: {
    label: "Flow",
    title: "Run a flow template",
    description: "Flow templates starting with Start, scoped to an issue ref.",
    refHint: "Issue key, OWNER/REPO#22, or a full issue URL.",
    refPlaceholder: "IPG-932, OWNER/REPO#22, or https://…/issues/22",
    confirmDesc: "Runs the flow template scoped to the issue ref.",
  },
  sync: {
    label: "Sync",
    title: "Sync a worktree",
    description: "Worktree key, issue/PR ref, or branch — bring its branch up to date with the base.",
    refHint: "Worktree key, issue/PR ref, or branch.",
    refPlaceholder: "jira:IPG-1, github:OWNER/REPO#33, or feat/IPG-929--x",
    confirmDesc: "Brings the worktree's branch up to date with its base branch (remote rebase by default; --merge merges locally).",
  },
  adhoc: {
    label: "Adhoc Prompt",
    title: "Run an adhoc prompt",
    description: "One or more worktree refs — runs the prompt on each linked worktree, sequentially.",
    refHint: "Worktree key, branch, or path — one per line, or comma-separated.",
    refPlaceholder: "jira:IPG-932@proj",
    confirmDesc: "Runs the adhoc prompt on each linked worktree (non-TTY; deactivated/invalid rows are skipped).",
  },
  orchestrate: {
    label: "Orchestrate",
    title: "Start an orchestrator session",
    description: "Launch an interactive multi-worktree orchestrator session via Gemini Web or TUI PTY.",
    refHint: "Optional goal and target repositories — leave goal blank for a standby orchestrator session.",
    refPlaceholder: "",
    confirmDesc: "Starts a new orchestrator session and opens it automatically.",
  },
}

/** Start-tab action selector: Implement (normal start) vs Plan (plan mode). */
export type StartAction = "implement" | "plan"
export const START_ACTION_OPTIONS: readonly { value: StartAction; label: string; hint: string }[] = [
  { value: "implement", label: "Implement", hint: "start — work the issue normally" },
  { value: "plan", label: "Plan", hint: "start --plan — spec + plan only, no implementation" },
]

/** Sync-tab strategy selector: Rebase (default, remote rebase) vs Merge (local merge). */
export type SyncAction = "rebase" | "merge"
export const SYNC_ACTION_OPTIONS: readonly { value: SyncAction; label: string; hint: string }[] = [
  { value: "rebase", label: "Rebase", hint: "--rebase — rebase via remote host (default)" },
  { value: "merge", label: "Merge", hint: "--merge — merge locally in the worktree" },
]

/** Prodtest action selector (Prodtest Launch page): Plan (generate the plan
 * via the harness agent) vs Run (execute the stored plan at its release SHA). */
export type ProdtestAction = "plan" | "run"
export const PRODTEST_ACTION_OPTIONS: readonly { value: ProdtestAction; label: string; hint: string }[] = [
  { value: "plan", label: "Plan", hint: "prodtest plan — generate the plan for this ref via the harness agent" },
  { value: "run", label: "Run", hint: "prodtest run — run this ref at its release SHA" },
]
export interface LaunchForm {
  ref: string
  repo: string
  depth: string
  base: string
  runMode: RunMode
  startAction: StartAction
  reviewAction: ReviewAction
  fixComments: boolean
  thenFixComments: boolean
  useReviewSession: boolean
  merge: boolean
  noStatus: boolean
  extraPrompt: string
  relatedRepos: string[]
  prodtestAction: ProdtestAction
  adhocPrompt: string
  orchestrateGoal: string
  orchestrateRepos: string[]
  harness: string
  /** Harness model override (empty = default); all 4 modes (issue #112). */
  model: string
  /** Reasoning effort override (empty = default); all 4 modes (issue #112). */
  effort: string
}
export const INITIAL: LaunchForm = {
  ref: "",
  repo: "",
  depth: "7",
  base: "",
  // Issue #412: Web UI hides Preview and ACP and defaults to Headless.
  runMode: "headless",
  startAction: "implement",
  reviewAction: "review",
  fixComments: false,
  thenFixComments: true,
  useReviewSession: false,
  merge: false,
  noStatus: false,
  extraPrompt: "",
  relatedRepos: [],
  prodtestAction: "run",
  adhocPrompt: "",
  orchestrateGoal: "",
  orchestrateRepos: [],
  harness: "",
  model: "",
  effort: "",
}


/** Extra user instructions appended via --extra-prompt (all modes). */
export function extraPromptArgs(form: Pick<LaunchForm, "extraPrompt">): string[] {
  const extra = form.extraPrompt.trim()
  return extra ? [`--extra-prompt=${extra}`] : []
}

/**
 * Split the adhoc ref box into positional refs. The Launch adhoc field
 * takes one ref per line (or comma-separated); blank entries are dropped
 * so `adhoc REF… --prompt` always receives ≥1 ref from the form.
 */
export function splitAdhocRefs(ref: string): string[] {
  return ref
    .split(/[\n,]+/)
    .map((r) => r.trim())
    .filter((r) => r.length > 0)
}

/** CLI args for `adhoc REF… --prompt TEXT` (+ --model/--effort when set; Preview emits neither --launch nor --terminal: no -p flag). */
export function adhocArgs(form: Pick<LaunchForm, "adhocPrompt" | "extraPrompt"> & Partial<Pick<LaunchForm, "model" | "effort">>): string[] {
  const prompt = form.adhocPrompt.trim()
  const m = (form.model ?? "").trim()
  const e = (form.effort ?? "").trim()
  return [`--prompt=${prompt}`, ...(m ? ["--model", m] : []), ...(e ? ["--effort", e] : []), ...extraPromptArgs(form)]
}
/** Coerce any legacy/unknown run mode (including "preview" or "acp") to "headless". */
export function coerceRunMode(raw: unknown): RunMode {
  return raw === "terminal" ? "terminal" : "headless"
}

/** CLI args for the selected run mode. */
export function runModeArgs(mode: RunMode): string[] {
  if (mode === "terminal") return ["--terminal"]
  return ["--launch"]
}

/** Options for the run-mode segmented control (Launch + StartDialog). */
export const RUN_MODE_OPTIONS: readonly { value: RunMode; label: string; hint: string }[] = [
  { value: "headless", label: "Headless", hint: "--launch — run now with auto-approve (--no-tty)" },
  { value: "terminal", label: "In terminal", hint: "--terminal — open the command in the OS terminal" },
]

/** Review-tab action selector: Review vs Fix comments. Fix maps to the
 * existing standalone `review --fix-comments` action (same-session reuse);
 * Review optionally appends it via --then-fix-comments. */
export type ReviewAction = "review" | "fix"
export const REVIEW_ACTION_OPTIONS: readonly { value: ReviewAction; label: string; hint: string }[] = [
  { value: "review", label: "Review", hint: "review the PR/MR" },
  { value: "fix", label: "Fix comments", hint: "--fix-comments — fix open review comments" },
]
/** True when the ref looks like a PR/MR (mirrors refs.py URL shapes). */
export function isPrShaped(ref: string): boolean {
  const t = ref.trim()
  return /\/pull\/\d+\/*$/.test(t) || /\/-\/merge_requests\/\d+\/*$/.test(t) || /^[^/\s]+\/[^/\s#]+#\d+$/.test(t)
}

export type RunMode = "headless" | "terminal"

