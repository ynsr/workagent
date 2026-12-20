import type { RunLine } from "./api"
import type { OptOutAction } from "./settings"

/** Mirror of backend `_needs_confirm` (web_args.py) minus the
 * server-only guards: destructive whole commands (start/review/sync/
 * release/cleanup/adhoc) plus subcommand-gated ones (action/flow
 * run+delete, backup import, message remove/adhoc/validate/action+flow
 * run, link destroy-deleted). `--dry-run` previews never need confirm. */
export function needsConfirm(command: string, args: readonly string[]): boolean {
  const rest = args[0] === "-v" || args[0] === "--verbose" ? args.slice(1) : [...args]
  if (rest.includes("--dry-run")) return false
  switch (command) {
    case "start":
    case "review":
    case "sync":
    case "release":
    case "cleanup":
    case "adhoc":
      return true
    case "prodtest":
      return rest[0] === "plan" || rest[0] === "run"
    case "action":
    case "flow":
      if (rest[0] === "template") return rest[1] === "delete" || rest[1] === "run"
      return rest[0] === "run" || rest[0] === "delete"
    case "message":
      if (rest[0] === "action" || rest[0] === "flow") return rest[1] === "run"
      return rest[0] === "remove" || rest[0] === "custom-prompt" || rest[0] === "verify-jira" || rest[0] === "draft-reply"
    case "backup":
      return rest[0] === "import"
    case "link":
      return rest[0] === "destroy-deleted" || rest[0] === "prune-worktrees"
    default:
      return false
  }
}

/** Which confirmation opt-out bucket a (command, subcommand) pair belongs to. */
export function commandAction(
  command: string,
  args: readonly string[],
): OptOutAction | null {
  const rest = args[0] === "-v" || args[0] === "--verbose" ? args.slice(1) : args
  switch (command) {
    case "cleanup":
      return "cleanup"
    case "sync":
      return "sync"
    case "start":
      return "start"
    case "review":
      return "review"
    case "prodtest":
      return "prodtest"
    case "flow":
      return rest[0] === "template" && rest[1] === "delete" ? "flow template delete" : "flow"
    case "repo":
      return rest[0] === "remove" ? "repo remove" : null
    case "link":
      if (rest[0] === "remove") return "link remove"
      if (rest[0] === "destroy-deleted" || rest[0] === "prune-worktrees") return "link destroy"
      return null
    default:
      return null
  }
}

export function commandLabel(command: string): string {
  switch (command) {
    case "start":
      return "Start"
    case "review":
      return "Review"
    case "cleanup":
      return "Cleanup"
    case "release":
      return "Release"
    case "sync":
      return "Sync"
    case "prodtest":
      return "Prodtest"
    case "fix-ci":
      return "Fix CI"
    case "flow":
      return "Flow"
    case "register":
      return "Register"
    case "repo":
      return "Repo"
    case "link":
      return "Link"
    default:
      return command
  }
}

/** session_type → the label shown for a run's transcript. */
const SESSION_TYPE_LABELS: Record<string, string> = {
  start: "Start (task)",
  review: "Review",
  sync: "Sync",
  fix_comments: "Fix comments",
  custom_action: "Custom action",
  flow: "Flow",
  prodtest_plan: "Prodtest plan",
  prodtest_run: "Prodtest run",
  fix_ci: "Fix CI",
  cleanup: "Cleanup",
  release: "Release",
}

/** Kind label for a run's transcript. The stored `session_type` wins: a
 * fix-comments launch stores `command='review'` with the flags dropped, so it
 * is only distinguishable there. Pre-migration rows (null) fall back to the
 * initiator command + args, mirroring the backend derivation. Unknown → the
 * command itself. */
export function runKind(
  command: string,
  args: readonly string[] = [],
  sessionType?: string | null,
): string {
  const key = (sessionType ?? "").trim().toLowerCase()
  const stored = Object.hasOwn(SESSION_TYPE_LABELS, key)
    ? SESSION_TYPE_LABELS[key]
    : undefined
  if (stored) return stored
  const c = command.trim().toLowerCase()
  if (c === "prodtest") {
    // The web launches prodtest split: command="prodtest", args[0]=plan|run.
    const sub = (args[0] ?? "").trim().toLowerCase()
    if (sub === "plan") return "Prodtest plan"
    if (sub === "run") return "Prodtest run"
  }
  if (c === "review" && args.includes("--fix-comments")) return "Fix comments"
  switch (c) {
    case "start":
      return "Start (task)"
    case "review":
      return "Review"
    case "sync":
      return "Sync"
    case "flow":
      return "Flow"
    case "action":
    case "adhoc":
      return "Custom action"
  }
  const joined = c.split(/\s+/).slice(0, 2).join(" ")
  if (joined === "prodtest plan") return "Prodtest plan"
  if (joined === "prodtest run") return "Prodtest run"
  return command || "—"
}

/** Short human summary of a run for toasts: "Sync jira:IPG-932". */
export function runLabel(command: string, args: readonly string[]): string {
  const refs = args.filter((a) => !a.startsWith("-"))
  return `${commandLabel(command)}${refs.length > 0 ? ` ${refs.join(" ")}` : ""}`
}

const CHAIN_CHANGE_ERROR_RE = /--steps (?:config )?differs from the resumable run\b/

/** True when a run's captured output contains the flow `--steps` chain-change
 * error that instructs the user to re-run with `--fresh`. */
export function hasChainChangeError(
  lines: readonly (string | RunLine)[],
): boolean {
  return lines.some((line) =>
    CHAIN_CHANGE_ERROR_RE.test(typeof line === "string" ? line : line.text),
  )
}

/** Build the args array for Re-running a `needs_input` run.
 * Strips the leading `-v`/`--verbose` (re-added per current Settings) and any
 * appended `--yes`, and appends `--fresh` for `flow run` when the captured
 * output failed with a `--steps` chain-change error. */
export function buildRerunArgs(
  command: string,
  rawArgs: readonly string[],
  lines: readonly (string | RunLine)[],
): string[] {
  const stripped =
    rawArgs[0] === "-v" || rawArgs[0] === "--verbose"
      ? rawArgs.slice(1)
      : [...rawArgs]
  const args = stripped.filter((a) => a !== "--yes")
  if (
    command === "flow" &&
    args[0] === "run" &&
    hasChainChangeError(lines) &&
    !args.includes("--fresh")
  ) {
    args.push("--fresh")
  }
  return args
}

export interface AnnotatedRunLine {
  line: RunLine
  inValidation: boolean
}

/** Mark lines belonging to a `--- validation: ... ---` ... `--- end validation: ... ---`
 * judge block (or standalone `validation:` lines) so log viewers can render
 * `validated_headless` judgments in a visually distinct callout block. */
export function annotateValidationLines(lines: readonly RunLine[]): AnnotatedRunLine[] {
  const activeJudges = new Set<number | null>()
  return lines.map((line) => {
    const stepKey = line.step_run_id ?? null
    const text = line.text ?? ""
    if (text.startsWith("### step ")) {
      activeJudges.delete(stepKey)
    }
    if (text.startsWith("--- validation:")) {
      activeJudges.add(stepKey)
      return { line, inValidation: true }
    }
    if (text.startsWith("--- end validation:")) {
      activeJudges.delete(stepKey)
      return { line, inValidation: true }
    }
    if (activeJudges.has(stepKey) || line.kind === "validation" || text.startsWith("validation:")) {
      return { line, inValidation: true }
    }
    return { line, inValidation: false }
  })
}

/** Consistent log-line CSS classes inside `.log-shell` for both parent and
 * child runs, regardless of whether the line came from `run_events` (with
 * explicit `kind`) or legacy `runs.output` fallback (text-only). */
export function logLineClassName(
  line: Pick<RunLine, "text" | "kind">,
  opts?: { inValidation?: boolean },
): string {
  const base = "whitespace-pre-wrap break-words"
  const kind = line.kind
  const text = line.text ?? ""
  if (
    kind === "validation" ||
    text.startsWith("validation:") ||
    text.startsWith("--- validation:") ||
    text.startsWith("--- end validation:")
  ) {
    return `${base} my-1.5 rounded border border-amber-400/35 border-l-2 border-l-amber-400 bg-amber-500/10 px-2.5 py-1 font-semibold text-amber-300`
  }
  if (opts?.inValidation) {
    return `${base} border-l-2 border-amber-400/40 bg-amber-500/[0.06] pl-2.5 text-amber-100/80`
  }
  if (
    kind === "command" ||
    text.startsWith("$ ") ||
    text.startsWith("harness command:")
  ) {
    return `${base} font-semibold text-sky-300`
  }
  if (
    kind === "step" ||
    text.startsWith("### step ") ||
    text.startsWith("### pre-execution") ||
    text.startsWith("### post-execution") ||
    text.startsWith("########") ||
    text.startsWith("--- pre-execution") ||
    text.startsWith("--- post-execution")
  ) {
    if (text.startsWith("--- ") && text.includes(" ok")) {
      return `${base} font-semibold text-emerald-300`
    }
    return `${base} font-semibold text-indigo-300`
  }
  if (text.startsWith("warning:") || text.startsWith("paused after ")) {
    return `${base} text-amber-300`
  }
  if (text.startsWith("error:") || text.includes("step failed:")) {
    return `${base} text-rose-300`
  }
  return base
}
