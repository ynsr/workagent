import { Fragment, useEffect, useRef, useState } from "react"
import { arrayMove } from "@dnd-kit/sortable"
import { ChevronDown, GripVertical, Plus, Trash2 } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { SortableDragHandle, SortableItem, SortableList } from "@/components/ui/sortable"
import { HarnessPicker } from "@/components/HarnessPicker"
import { RelatedReposSelect } from "@/components/RelatedReposSelect"
import { SearchableSelect } from "@/components/SearchableSelect"
import {
  defaultExecutionMode,
  effectiveExecutionMode,
  EXECUTION_MODES,
  SEQUENTIAL_ONLY_STEPS,
  summarizeExecution,
} from "@/lib/flowExecution"
import { cn } from "@/lib/utils"
import type { ConfigInfo, FlowStep } from "@/lib/api"
import { isBareTerminalSupported } from "@/lib/harness"
import { coerceRunMode } from "@/lib/launchConfig"
import { useConfig, useRepos } from "@/lib/queries"

export const STEP_KINDS = [
  "start",
  "review",
  "fix_comments",
  "sync",
  "action",
  "prodtest_plan",
  "fix_ci",
  "cleanup",
  "release",
  "prodtest_run",
  "rollback",
  "install",
] as const

export const STEP_ORDER = [
  "start",
  "sync",
  "review",
  "fix_comments",
  "cleanup",
  "release",
  "prodtest_run",
] as const

/** Pick the default step kind when inserting between `prevKind` and `nextKind`.
 * Order: start -> sync -> review -> fix_comments -> cleanup -> release -> prodtest_run.
 * Fallback: cleanup. */
export function defaultStepKindForInsert(prevKind?: string, nextKind?: string): string {
  const prevIdx = prevKind ? STEP_ORDER.indexOf(prevKind as (typeof STEP_ORDER)[number]) : -1
  const nextIdx = nextKind ? STEP_ORDER.indexOf(nextKind as (typeof STEP_ORDER)[number]) : -1
  if (prevIdx >= 0 && nextIdx >= 0) {
    if (prevIdx + 1 < nextIdx) return STEP_ORDER[prevIdx + 1] ?? "cleanup"
    return "cleanup"
  }
  if (prevIdx >= 0 && prevIdx + 1 < STEP_ORDER.length) {
    return STEP_ORDER[prevIdx + 1] ?? "cleanup"
  }
  if (nextIdx > 0) {
    return STEP_ORDER[nextIdx - 1] ?? "cleanup"
  }
  return "cleanup"
}

export interface FlowDefaults {
  harness?: string
  model?: string
  effort?: string
}

export interface ChainEditorProps {
  mode: "edit" | "launch"
  steps: FlowStep[]
  onChange?: (steps: FlowStep[]) => void
  overrides?: Record<number, Record<string, unknown>>
  onOverridesChange?: (o: Record<number, Record<string, unknown>>) => void
  knownActions: { label: string; name: string }[]
  /** Show the per-step Parallel/Sequential toggle (multi-worktree runs).
   * Hidden for single-worktree runs — the mode is not applicable there. */
  showExecutionMode?: boolean
  /** Active flow-level harness/model/effort shown as context on "Flow Default". */
  flowDefaults?: FlowDefaults
}

/** True when a step inherits harness, model, and effort from the flow level.
 * Explicit `use_flow_default` wins; otherwise a step with none of harness/model/effort
 * explicitly set defaults to Flow Default (matches backend `is_flow_default_step`). */
export function isStepFlowDefault(config?: Record<string, unknown>): boolean {
  if (!config) return true
  if ("use_flow_default" in config) return Boolean(config.use_flow_default)
  return !["harness", "model", "effort"].some(
    (k) => typeof config[k] === "string" && String(config[k]).trim().length > 0,
  )
}

function formatFlowDefaultHint(flowDefaults?: FlowDefaults): string | undefined {
  if (!flowDefaults) return undefined
  const parts = [flowDefaults.harness, flowDefaults.model, flowDefaults.effort].filter(
    (v): v is string => Boolean(v && v.trim()),
  )
  return parts.length > 0 ? parts.join(" · ") : undefined
}

/** Backend rule order (mirrors store_flows.validate_template):
 * Release-last, review→cleanup needs fix_comments, start/action/prodtest_plan
 * before the first cleanup. */
export function validateChain(
  steps: FlowStep[],
  _opts?: { flowDefaults?: FlowDefaults; cfg?: ConfigInfo },
): string[] {
  const errors: string[] = []
  if (steps.length === 0) {
    errors.push("The chain needs at least one step.")
    return errors
  }
  const kinds = steps.map((s) => s.kind)
  for (const k of kinds) {
    if (!(STEP_KINDS as readonly string[]).includes(k)) {
      errors.push(`Unknown step kind ${JSON.stringify(k)}.`)
    }
  }
  const releases = kinds.map((k, i) => (k === "release" ? i : -1)).filter((i) => i >= 0)
  const prodtestRuns = kinds.map((k, i) => (k === "prodtest_run" ? i : -1)).filter((i) => i >= 0)
  const rollbacks = kinds.map((k, i) => (k === "rollback" ? i : -1)).filter((i) => i >= 0)
  const installs = kinds.map((k, i) => (k === "install" ? i : -1)).filter((i) => i >= 0)
  if (releases.length > 1) errors.push("At most one 'release' step is allowed.")
  if (prodtestRuns.length > 1) errors.push("At most one 'prodtest_run' step is allowed.")
  if (rollbacks.length > 1) errors.push("At most one 'rollback' step is allowed.")
  if (installs.length > 1) errors.push("At most one 'install' step is allowed.")
  if (installs.length === 1 && installs[0] !== kinds.length - 1) {
    errors.push("'install' must be the last step.")
  }
  let trailingOnFailRb = false
  if (rollbacks.length === 1) {
    const rbIdx = rollbacks[0] ?? -1
    const rbCfg = steps[rbIdx]?.config ?? {}
    const trigger = typeof rbCfg.trigger === "string" && rbCfg.trigger ? rbCfg.trigger : "on_failure"
    if (trigger !== "on_failure" && trigger !== "always") {
      errors.push(`'rollback' trigger must be 'on_failure' or 'always' (got ${JSON.stringify(trigger)}).`)
    }
    if (trigger === "on_failure") {
      trailingOnFailRb = true
      if (rbIdx !== kinds.length - 1) {
        errors.push("'rollback' with trigger 'on_failure' must be the last step.")
      }
      const prev = rbIdx > 0 ? kinds[rbIdx - 1] : undefined
      if (prev !== "release" && prev !== "prodtest_run") {
        errors.push("'rollback' with trigger='on_failure' must immediately follow 'release' or 'prodtest_run'.")
      }
    }
  }
  if (prodtestRuns.length === 1) {
    const pIdx = prodtestRuns[0] ?? -1
    const allowedLast = trailingOnFailRb ? kinds.length - 2 : kinds.length - 1
    if (pIdx !== allowedLast) {
      errors.push("'prodtest_run' must be the last step (or followed only by 'rollback').")
    }
    if (releases.length !== 1 || pIdx !== (releases[0] ?? -1) + 1) {
      errors.push("'prodtest_run' must immediately follow a 'release' step.")
    }
  }
  if (releases.length === 1) {
    const rIdx = releases[0] ?? -1
    const trailing = (prodtestRuns.length === 1 ? 1 : 0) + (trailingOnFailRb ? 1 : 0)
    const allowedLast = kinds.length - 1 - trailing
    if (rIdx !== allowedLast) {
      errors.push("'release' must be the last step (or followed only by 'prodtest_run' / 'rollback').")
    }
  }
  const cleanups = kinds.map((k, i) => (k === "cleanup" ? i : -1)).filter((i) => i >= 0)
  if (releases.length === 1 && cleanups.length === 0) {
    errors.push("'release' requires a prior 'cleanup' step.")
  }
  if (releases.length === 1 && cleanups.length > 0 && Math.max(...cleanups) > (releases[0] ?? -1)) {
    errors.push("'release' requires a prior 'cleanup' step.")
  }
  for (let i = 0; i < kinds.length; i++) {
    if (kinds[i] !== "review") continue
    const rest = kinds.slice(i + 1)
    if (!rest.includes("cleanup")) continue
    const span = kinds.slice(i + 1, i + 1 + rest.indexOf("cleanup"))
    const stepCfg = steps[i]?.config ?? {}
    const thenFix = stepCfg.then_fix_comments !== false
    if (!thenFix && !span.includes("fix_comments")) {
      errors.push(`Step ${i + 1}: review…cleanup requires 'fix_comments' between them (or enable 'Then fix comments' on the review step).`)
    }
  }
  steps.forEach((step, i) => {
    if (step.kind !== "fix_ci") return
    if (cleanups.length > 0 && i >= Math.min(...cleanups)) {
      errors.push(`Step ${i + 1}: 'fix_ci' steps must come before 'cleanup'.`)
    }
  })
  steps.forEach((step, i) => {
    if (step.kind !== "prodtest_plan") return
    if (cleanups.length > 0 && i >= Math.min(...cleanups)) {
      errors.push(`Step ${i + 1}: 'prodtest_plan' steps must come before 'cleanup'.`)
    }
  })
  steps.forEach((step, i) => {
    if (step.kind !== "start") return
    if (cleanups.length > 0 && i >= Math.min(...cleanups)) {
      errors.push(`Step ${i + 1}: 'start' steps must come before 'cleanup'.`)
    }
  })
  steps.forEach((step, i) => {
    if (step.kind !== "action") return
    if (cleanups.length > 0 && i >= Math.min(...cleanups)) {
      errors.push(`Step ${i + 1}: 'action' steps must come before 'cleanup'.`)
    }
    if (!step.action_label?.trim()) errors.push(`Step ${i + 1}: 'action' step needs an action label.`)
  })
  steps.forEach((step, i) => {
    const cfgObj = { ...(step.config ?? {}) }
    // merge_only selects merge-PR-only mode — not a banned override.
    delete (cfgObj as Record<string, unknown>).merge_only
    const cfg = JSON.stringify(cfgObj)
    if (step.kind === "cleanup" && /hard_delete|hard-delete|no_squash|no-squash/.test(cfg)) {
      errors.push(`Step ${i + 1}: cleanup is fixed to squash + soft-delete — hard-delete/no-squash overrides are rejected.`)
    }
    const mode = effectiveExecutionMode(step)
    if (!(EXECUTION_MODES as readonly string[]).includes(mode)) {
      errors.push(`Step ${i + 1}: invalid execution mode ${JSON.stringify(mode)} (expected sequential | parallel).`)
    } else if (mode === "parallel" && (SEQUENTIAL_ONLY_STEPS as readonly string[]).includes(step.kind)) {
      errors.push(`Step ${i + 1}: ${step.kind} steps always run sequentially across worktrees.`)
    }
  })
  return errors
}

/** Effective repo for the chain's start step (wizard passes merged config).
 * Returns "ok" when no start step exists or a repo is set, else "missing". */
export function startRepoState(
  steps: FlowStep[],
  _overrides?: Record<number, Record<string, unknown>>,
): "ok" | "missing" {
  // Late starts are legal: the wizard's repo requirement follows the
  // chain's start step wherever it sits, not step 1.
  const start = steps.find((s) => s.kind === "start")
  if (!start) return "ok"
  const eff = (start.config ?? {}).repo
  return typeof eff === "string" && eff.trim() ? "ok" : "missing"
}

/** Next start-step config for a repo pick: repo change + stale related prune
 * in one object so sequential onChange writes can't clobber each other
 * (empty/hint deletion semantics preserved). Pure for testability. */
export function nextStartConfigForRepo(
  config: Record<string, unknown>,
  repo: string,
  related: string[],
  hintRelated: string[],
  hints?: Record<string, unknown>,
): Record<string, unknown> {
  const next = { ...config }
  const repoHint = hints?.repo
  if (repo === "" || repo === undefined || (hints && repo === repoHint)) delete next.repo
  else next.repo = repo
  const pruned = related.filter(
    (n) => n.trim() && n.trim().toLowerCase() !== repo.trim().toLowerCase(),
  )
  const hinted = hints && JSON.stringify(pruned) === JSON.stringify(hintRelated)
  if (pruned.length === 0 || hinted) delete next.related_repo
  else next.related_repo = pruned
  return next
}

/** Per-step config editor: run_mode select + extra-flags text (+ raw JSON add-on).
 * In launch mode pass `hints` (template defaults): the form edits DELTAS —
 * empty config shows template values as placeholder hints, and re-selecting
 * the template value removes the key so only user-set keys are stored. */
function StepConfigForm({
  kind,
  config,
  onChange,
  idPrefix,
  hints,
  requiredRepo,
  flowDefaults,
}: {
  kind: string
  config: Record<string, unknown>
  onChange: (next: Record<string, unknown>) => void
  idPrefix: string
  hints?: Record<string, unknown>
  requiredRepo?: boolean
  flowDefaults?: FlowDefaults
}) {
  const [advanced, setAdvanced] = useState(false)
  const hintRunMode = coerceRunMode(hints?.run_mode)
  const runMode = typeof config.run_mode === "string" ? config.run_mode : hintRunMode
  const flags = typeof config["extra-flags"] === "string" ? String(config["extra-flags"]) : ""
  const hintFlags = typeof hints?.["extra-flags"] === "string" ? String(hints["extra-flags"]) : ""
  const strList = (v: unknown): string[] => {
    if (Array.isArray(v)) return v.map(String)
    if (typeof v === "string" && v.trim()) return v.split(",").map((p) => p.trim()).filter(Boolean)
    return []
  }
  const { data: repos } = useRepos()
  const { data: cfg } = useConfig()
  const repoNames = (repos ?? []).map((r) => r.name)
  const repo = typeof config.repo === "string" ? config.repo : ""
  const hintRepo = typeof hints?.repo === "string" ? hints.repo : ""
  const related = strList(config.related_repo)
  const hintRelated = strList(hints?.related_repo)
  const extraPrompt = typeof config.extra_prompt === "string" ? String(config.extra_prompt) : ""
  const hintExtraPrompt = typeof hints?.extra_prompt === "string" ? String(hints.extra_prompt) : ""
  const useReviewSession = config.use_review_session === true
  const hintUseReviewSession = hints?.use_review_session === true
  // Chevron badge: how many advanced (collapsed) fields carry a value.
  const advancedCount = (flags ? 1 : 0) + (extraPrompt ? 1 : 0)
  // Per-kind named fields (mirrors the cli_flow _pick allowlists):
  // start → related_repo + extra_prompt; review/fix_comments/action → extra_prompt;
  // fix_comments → use_review_session checkbox (default off: fresh fix session).
  // cleanup → merge_only checkbox (merge-PR-only: keep worktree/branch/link).
  // prodtest_plan → update checkbox (regenerate an existing plan).
  const showRelated = kind === "start"
  const showRepo = kind === "start"
  const showPlan = kind === "start"
  const showExtraPrompt = kind === "start" || kind === "review" || kind === "fix_comments" || kind === "action" || kind === "prodtest_plan" || kind === "prodtest_run" || kind === "fix_ci"
  const showNewFixSession = kind === "fix_comments"
  const showThenFixComments = kind === "review"
  const thenFixComments = config.then_fix_comments !== false
  const hintThenFixComments = hints?.then_fix_comments !== false
  const showMergeOnly = kind === "cleanup"
  const showUpdate = kind === "prodtest_plan"
  const showProdtestRun = kind === "prodtest_run"
  const showRollback = kind === "rollback"
  const showRelease = kind === "release"
  const showInstall = kind === "install"
  const showSyncStrategy = kind === "sync"
  const showHarness =
    kind === "start" ||
    kind === "review" ||
    kind === "fix_comments" ||
    kind === "sync" ||
    kind === "action" ||
    kind === "prodtest_plan" ||
    kind === "prodtest_run" ||
    kind === "fix_ci"
  const harness = typeof config.harness === "string" ? config.harness : ""
  const hintHarness = typeof hints?.harness === "string" ? hints.harness : ""
  const rawRunMode = typeof config.run_mode === "string" ? config.run_mode.trim().toLowerCase() : ""
  const effHarnessForRunMode = isStepFlowDefault(config) ? (flowDefaults?.harness ?? "") : (harness || hintHarness)
  const bareTerminalSupported = isBareTerminalSupported(cfg, effHarnessForRunMode)
  useEffect(() => {
    if (!rawRunMode) return
    if (rawRunMode === "acp" || rawRunMode === "preview" || (rawRunMode === "terminal" && !bareTerminalSupported)) {
      const next = { ...config }
      if (hints && hintRunMode === "headless") delete next.run_mode
      else next.run_mode = "headless"
      onChange(next)
    }
  }, [rawRunMode, bareTerminalSupported, config, hints, hintRunMode, onChange])
  const releaseChecks = typeof config.checks === "string"
    ? config.checks
    : (typeof hints?.checks === "string" ? hints.checks : "local")
  const releaseDiff = typeof config.diff === "string" ? config.diff : "remote"
  const hintAutoFixTests = hints?.auto_fix_tests !== false && hints?.run_tests !== false
  const hintRunTests = hints?.run_tests !== false || hintAutoFixTests
  const hintAutoSync = hints?.auto_sync !== false
  const cleanupAutoFixTests = config.auto_fix_tests !== undefined
    ? config.auto_fix_tests === true
    : (config.run_tests === false ? false : hintAutoFixTests)
  const cleanupRunTests = config.run_tests !== undefined
    ? (config.run_tests === true || cleanupAutoFixTests)
    : (cleanupAutoFixTests || hintRunTests)
  const cleanupAutoSync = config.auto_sync !== undefined
    ? config.auto_sync === true
    : hintAutoSync
  function patch(key: string, value: unknown) {
    const next = { ...config }
    const hint = key === "run_mode" ? hintRunMode : hints?.[key]
    if (value === "" || value === undefined || (hints && value === hint)) delete next[key]
    else next[key] = value
    onChange(next)
  }
  function patchList(next: string[]) {
    const hinted = hints && JSON.stringify(next) === JSON.stringify(hintRelated)
    if (next.length === 0 || hinted) {
      const rest = { ...config }
      delete rest.related_repo
      onChange(rest)
      return
    }
    onChange({ ...config, related_repo: next })
  }
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {showRepo ? (
        <div className="grid gap-1.5 sm:col-span-2">
          <Label htmlFor={`${idPrefix}-repo`}>
            Repository
            {requiredRepo
              ? <span className="text-destructive"> *</span>
              : hints ? (hintRepo ? ` (template: ${hintRepo})` : "") : " (optional)"}
          </Label>
          <SearchableSelect
            id={`${idPrefix}-repo`}
            value={repo || hintRepo}
            options={repoNames}
            onChange={(v) => {
              // Single onChange: repo + related prune off the same snapshot
              // so the second write can't clobber the first.
              onChange(nextStartConfigForRepo(config, String(v), related, hintRelated, hints))
            }}
            placeholder={hintRepo || (requiredRepo ? "Select a repo… (required)" : "Select a repo… (optional)")}
            allowCustom
          />
          {!repo && !hintRepo ? (
            requiredRepo ? (
              <p className="text-[13px] text-destructive" role="alert">
                Repository is required to run this flow.
              </p>
            ) : (
              <p className="text-xs text-muted-foreground">
                Optional — when empty, the issue's linked repo is used (you may be asked to pick one).
              </p>
            )
          ) : null}
        </div>
      ) : null}
      {showRelated ? (
        <div className="grid gap-1.5 sm:col-span-2">
          <Label htmlFor={`${idPrefix}-related-repos`}>
            Related repos{hintRelated.length > 0 ? ` (template: ${hintRelated.join(", ")})` : ""}
          </Label>
          <RelatedReposSelect
            idPrefix={idPrefix}
            mainRepo={repo || hintRepo}
            value={related}
            onChange={patchList}
            variant="dropdown"
          />
        </div>
      ) : null}
      {showThenFixComments ? (
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input
            id={`${idPrefix}-then-fix-comments`}
            type="checkbox"
            checked={thenFixComments}
            onChange={(e) => {
              const next = { ...config }
              next.then_fix_comments = e.target.checked
              onChange(next)
            }}
            className="size-4 accent-current"
          />
          Then fix comments{hintThenFixComments ? " (default: on)" : " (template: off)"}
        </label>
      ) : null}
      {showNewFixSession ? (
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input
            id={`${idPrefix}-new-session`}
            type="checkbox"
            checked={useReviewSession}
            onChange={(e) => patch("use_review_session", e.target.checked || undefined)}
            className="size-4 accent-current"
          />
          Use review session{hintUseReviewSession ? " (template: on)" : " (default: fresh fix session)"}
        </label>
      ) : null}
      {showPlan ? (
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input
            id={`${idPrefix}-plan`}
            type="checkbox"
            checked={config.plan === true}
            onChange={(e) => patch("plan", e.target.checked || undefined)}
            className="size-4 accent-current"
          />
          Plan mode (spec + plan only, no implementation)
        </label>
      ) : null}
      {showMergeOnly ? (
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input
            id={`${idPrefix}-merge-only`}
            type="checkbox"
            checked={config.merge_only === true}
            onChange={(e) => patch("merge_only", e.target.checked || undefined)}
            className="size-4 accent-current"
          />
          Merge PR only (keep worktree, branch, and link)
        </label>
      ) : null}
      {kind === "cleanup" ? (
        <>
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input
              id={`${idPrefix}-run-tests`}
              type="checkbox"
              checked={cleanupRunTests}
              onChange={(e) => {
                const next = { ...config }
                if (e.target.checked) {
                  if (!hints || hintRunTests) delete next.run_tests
                  else next.run_tests = true
                } else {
                  if (hints && !hintRunTests) delete next.run_tests
                  else next.run_tests = false
                  if (hints && !hintAutoFixTests) delete next.auto_fix_tests
                  else next.auto_fix_tests = false
                }
                onChange(next)
              }}
              className="size-4 accent-current"
            />
            Run whole repo tests (--run-tests){hints ? (hintRunTests ? " (default: on)" : " (template: off)") : ""}
          </label>
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input
              id={`${idPrefix}-auto-fix-tests`}
              type="checkbox"
              checked={cleanupAutoFixTests}
              onChange={(e) => {
                const next = { ...config }
                if (e.target.checked) {
                  if (!hints || hintAutoFixTests) delete next.auto_fix_tests
                  else next.auto_fix_tests = true
                  if (!hints || hintRunTests) delete next.run_tests
                  else next.run_tests = true
                } else {
                  if (hints && !hintAutoFixTests) delete next.auto_fix_tests
                  else next.auto_fix_tests = false
                }
                onChange(next)
              }}
              className="size-4 accent-current"
            />
            Auto-fix test failures &amp; retry (--auto-fix-tests)
          </label>
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input
              id={`${idPrefix}-auto-sync`}
              type="checkbox"
              checked={cleanupAutoSync}
              onChange={(e) => {
                const next = { ...config }
                if ((!hints && e.target.checked) || (hints && e.target.checked === hintAutoSync)) {
                  delete next.auto_sync
                } else {
                  next.auto_sync = e.target.checked
                }
                onChange(next)
              }}
              className="size-4 accent-current"
            />
            Auto-sync &amp; retry (--auto-sync)
          </label>
        </>
      ) : null}
      {kind === "cleanup" && cleanupRunTests ? (
        <div className="grid gap-1.5">
          <Label htmlFor={`${idPrefix}-test-timeout`}>Test timeout</Label>
          <Input
            id={`${idPrefix}-test-timeout`}
            value={typeof config.test_timeout === "string" ? config.test_timeout : ""}
            placeholder={typeof hints?.test_timeout === "string" && hints.test_timeout ? hints.test_timeout : "10m"}
            onChange={(e) => patch("test_timeout", e.target.value.trim())}
          />
        </div>
      ) : null}
      {kind === "cleanup" && (cleanupAutoSync || cleanupAutoFixTests) ? (
        <>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-ci-timeout`}>CI timeout</Label>
            <Input
              id={`${idPrefix}-ci-timeout`}
              value={typeof config.ci_timeout === "string" ? config.ci_timeout : ""}
              placeholder="15m"
              onChange={(e) => patch("ci_timeout", e.target.value.trim())}
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-max-sync-retries`}>Max sync retries</Label>
            <Input
              id={`${idPrefix}-max-sync-retries`}
              type="number"
              min={1}
              value={typeof config.max_sync_retries === "number" ? String(config.max_sync_retries) : ""}
              placeholder="2"
              onChange={(e) => patch("max_sync_retries", e.target.value ? Math.max(1, Number(e.target.value)) : undefined)}
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-max-fix-retries`}>Max fix retries</Label>
            <Input
              id={`${idPrefix}-max-fix-retries`}
              type="number"
              min={1}
              value={typeof config.max_fix_retries === "number" ? String(config.max_fix_retries) : ""}
              placeholder="2"
              onChange={(e) => patch("max_fix_retries", e.target.value ? Math.max(1, Number(e.target.value)) : undefined)}
            />
          </div>
        </>
      ) : null}
      {kind === "fix_ci" ? (
        <div className="grid gap-1.5">
          <Label htmlFor={`${idPrefix}-ci-timeout`}>CI timeout</Label>
          <Input
            id={`${idPrefix}-ci-timeout`}
            value={typeof config.ci_timeout === "string" ? config.ci_timeout : ""}
            placeholder={typeof hints?.ci_timeout === "string" && hints.ci_timeout ? hints.ci_timeout : "15m"}
            onChange={(e) => patch("ci_timeout", e.target.value.trim())}
          />
        </div>
      ) : null}
      {showUpdate ? (
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input
            id={`${idPrefix}-update`}
            type="checkbox"
            checked={config.update === true}
            onChange={(e) => patch("update", e.target.checked || undefined)}
            className="size-4 accent-current"
          />
          Update existing plan (regenerate)
        </label>
      ) : null}
      {showRollback ? (
        <>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-rb-trigger`}>Trigger</Label>
            <select
              id={`${idPrefix}-rb-trigger`}
              value={typeof config.trigger === "string" && config.trigger ? config.trigger : "on_failure"}
              onChange={(e) => patch("trigger", e.target.value)}
              className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring"
            >
              <option value="on_failure">on_failure</option>
              <option value="always">always</option>
            </select>
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-rb-ref`}>Target ref (optional)</Label>
            <Input
              id={`${idPrefix}-rb-ref`}
              value={typeof config.ref === "string" ? config.ref : ""}
              placeholder="Defaults to last_release.old_tip"
              onChange={(e) => patch("ref", e.target.value.trim())}
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-rb-var`}>CI variable (--var)</Label>
            <Input
              id={`${idPrefix}-rb-var`}
              value={typeof config.var === "string" ? config.var : ""}
              placeholder="Repo default / ROLLBACK_VERSION"
              onChange={(e) => patch("var", e.target.value.trim())}
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-rb-workflow`}>Workflow (--workflow)</Label>
            <Input
              id={`${idPrefix}-rb-workflow`}
              value={typeof config.workflow === "string" ? config.workflow : ""}
              placeholder="GitHub workflow file/id"
              onChange={(e) => patch("workflow", e.target.value.trim())}
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-rb-timeout`}>Timeout</Label>
            <Input
              id={`${idPrefix}-rb-timeout`}
              value={typeof config.timeout === "string" ? config.timeout : ""}
              placeholder="15m"
              onChange={(e) => patch("timeout", e.target.value.trim())}
            />
          </div>
          <div className="flex flex-wrap items-center gap-4 sm:col-span-2">
            <label className="flex items-center gap-2 text-sm">
              <input
                id={`${idPrefix}-rb-raw`}
                type="checkbox"
                checked={Boolean(config.raw)}
                onChange={(e) => patch("raw", e.target.checked || undefined)}
              />
              <span>Raw (--raw)</span>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                id={`${idPrefix}-rb-wait`}
                type="checkbox"
                checked={config.wait !== false}
                onChange={(e) => patch("wait", e.target.checked)}
              />
              <span>Wait for pipeline (--wait)</span>
            </label>
          </div>
        </>
      ) : null}
      {showProdtestRun ? (
        <>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-fix-mode`}>Fix mode</Label>
            <select
              id={`${idPrefix}-fix-mode`}
              value={typeof config.fix_mode === "string" && config.fix_mode ? config.fix_mode : "report-only"}
              onChange={(e) => patch("fix_mode", e.target.value)}
              className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring"
            >
              <option value="report-only">report-only</option>
              <option value="issue">issue</option>
              <option value="issue+mr">issue+mr</option>
            </select>
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-deploy-timeout`}>Deploy timeout</Label>
            <Input
              id={`${idPrefix}-deploy-timeout`}
              value={typeof config.deploy_timeout === "string" ? config.deploy_timeout : ""}
              placeholder={typeof hints?.deploy_timeout === "string" && hints.deploy_timeout ? hints.deploy_timeout : "20m"}
              onChange={(e) => patch("deploy_timeout", e.target.value.trim())}
            />
          </div>
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input
              id={`${idPrefix}-skip-version-gate`}
              type="checkbox"
              checked={config.skip_version_gate === true}
              onChange={(e) => patch("skip_version_gate", e.target.checked || undefined)}
              className="size-4 accent-current"
            />
            Skip deployed version gate
          </label>
        </>
      ) : null}
      {showRelease ? (
        <>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-checks`}>Checks</Label>
            <select
              id={`${idPrefix}-checks`}
              value={releaseChecks}
              onChange={(e) => patch("checks", e.target.value)}
              className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring"
            >
              <option value="ci">ci</option>
              <option value="local">local</option>
              <option value="both">both</option>
              <option value="none">none</option>
            </select>
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-diff`}>Diff</Label>
            <select
              id={`${idPrefix}-diff`}
              value={releaseDiff}
              onChange={(e) => patch("diff", e.target.value)}
              className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring"
            >
              <option value="remote">remote</option>
              <option value="local">local</option>
            </select>
          </div>
        </>
      ) : null}
      {showInstall ? (
        <>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-install-timeout`}>Timeout</Label>
            <Input
              id={`${idPrefix}-install-timeout`}
              value={typeof config.timeout === "string" ? config.timeout : ""}
              placeholder={typeof hints?.timeout === "string" && hints.timeout ? hints.timeout : "10m"}
              onChange={(e) => patch("timeout", e.target.value.trim() || undefined)}
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor={`${idPrefix}-install-env-file`}>Env file</Label>
            <Input
              id={`${idPrefix}-install-env-file`}
              value={typeof config.env_file === "string" ? config.env_file : ""}
              placeholder="Optional shell script (--env-file)"
              onChange={(e) => patch("env_file", e.target.value.trim() || undefined)}
            />
          </div>
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input
              id={`${idPrefix}-install-no-pull`}
              type="checkbox"
              checked={config.no_pull === true}
              onChange={(e) => patch("no_pull", e.target.checked || undefined)}
              className="size-4 accent-current"
            />
            Skip git pull (--no-pull)
          </label>
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input
              id={`${idPrefix}-install-skip-release`}
              type="checkbox"
              checked={config.skip_release === true}
              onChange={(e) => patch("skip_release", e.target.checked || undefined)}
              className="size-4 accent-current"
            />
            Skip release.sh (--no-release)
          </label>
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input
              id={`${idPrefix}-install-skip-unconfigured`}
              type="checkbox"
              checked={config.skip_if_unconfigured === true}
              onChange={(e) => patch("skip_if_unconfigured", e.target.checked || undefined)}
              className="size-4 accent-current"
            />
            Skip cleanly when repo has no install command
          </label>
        </>
      ) : null}
      {showSyncStrategy ? (
        <div className="grid gap-1.5 sm:col-span-2">
          <Label htmlFor={`${idPrefix}-sync-strategy`}>Sync method</Label>
          <select
            id={`${idPrefix}-sync-strategy`}
            value={config.merge === true ? "merge" : "rebase"}
            onChange={(e) => {
              const next = { ...config }
              if (e.target.value === "merge") {
                next.merge = true
                delete next.rebase
              } else {
                delete next.merge
                delete next.rebase
              }
              onChange(next)
            }}
            className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring"
          >
            <option value="rebase">Rebase (default)</option>
            <option value="merge">Merge locally (--merge)</option>
          </select>
        </div>
      ) : null}
      {showHarness ? (() => {
        const useFlowDefault = isStepFlowDefault(config)
        return (
          <div className="sm:col-span-2">
            <HarnessPicker
              idPrefix={idPrefix}
              allowDefault
              allowFlowDefault
              useFlowDefault={useFlowDefault}
              flowDefaultHint={formatFlowDefaultHint(flowDefaults)}
              onFlowDefaultChange={(enabled) => {
                if (!enabled) return
                const next: Record<string, unknown> = { ...config, use_flow_default: true }
                delete next.harness
                delete next.model
                delete next.effort
                if (typeof next.run_mode === "string") {
                  const rm = next.run_mode.trim().toLowerCase()
                  if (rm === "acp" || rm === "preview" || (rm === "terminal" && !isBareTerminalSupported(cfg, flowDefaults?.harness ?? ""))) {
                    next.run_mode = "headless"
                  }
                }
                onChange(next)
              }}
              harness={useFlowDefault ? "" : (harness || hintHarness)}
              model={useFlowDefault ? "" : String(config.model ?? "")}
              effort={useFlowDefault ? "" : String(config.effort ?? "")}
              onHarnessChange={(v) => {
                const next = { ...config }
                if (v) {
                  next.harness = v
                  delete next.use_flow_default
                } else {
                  delete next.harness
                  next.use_flow_default = false
                }
                delete next.model
                delete next.effort
                if (typeof next.run_mode === "string") {
                  const rm = next.run_mode.trim().toLowerCase()
                  if (rm === "acp" || rm === "preview" || (rm === "terminal" && !isBareTerminalSupported(cfg, v))) {
                    next.run_mode = "headless"
                  }
                }
                onChange(next)
              }}
              onModelChange={(v) => {
                const next = { ...config }
                if (v) {
                  next.model = v
                  delete next.use_flow_default
                } else {
                  delete next.model
                  if (next.harness || next.effort) delete next.use_flow_default
                  else next.use_flow_default = false
                }
                onChange(next)
              }}
              onEffortChange={(v) => {
                const next = { ...config }
                if (v) {
                  next.effort = v
                  delete next.use_flow_default
                } else {
                  delete next.effort
                  if (next.harness || next.model) delete next.use_flow_default
                  else next.use_flow_default = false
                }
                onChange(next)
              }}
            />
          </div>
        )
      })() : null}
      <div className="sm:col-span-2">
        <Button variant="ghost"
          type="button"
          onClick={() => setAdvanced((v) => !v)}
          aria-expanded={advanced}
          className="flex items-center gap-1.5 text-[13px] text-muted-foreground hover:text-foreground"
        >
          <ChevronDown aria-hidden className={cn("size-4 transition-transform", advanced && "rotate-180")} />
          Advanced
          {advancedCount > 0 ? (
            <span className="rounded-full bg-muted px-1.5 py-0.5 font-mono text-[11px]">{advancedCount} set</span>
          ) : null}
        </Button>
        {advanced ? (
          <div className="mt-2 grid gap-2">
            <div className="grid gap-1.5">
              <Label htmlFor={`${idPrefix}-flags`}>Extra flags{hintFlags ? ` (template: ${hintFlags})` : ""}</Label>
              <Input
                id={`${idPrefix}-flags`}
                value={flags}
                onChange={(e) => patch("extra-flags", e.target.value)}
                placeholder={hintFlags || "--depth 7"}
                autoComplete="off"
                spellCheck={false}
                className="font-mono text-[13px]"
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor={`${idPrefix}-run-mode`}>Run mode{hints ? ` (template: ${hintRunMode})` : ""}</Label>
              {(() => {
                const effectiveRunMode = runMode === "terminal" && bareTerminalSupported ? "terminal" : "headless"
                return (
                  <select
                    id={`${idPrefix}-run-mode`}
                    value={effectiveRunMode}
                    onChange={(e) => patch("run_mode", e.target.value)}
                    className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring"
                  >
                    <option value="headless">headless</option>
                    <option value="terminal" disabled={!bareTerminalSupported}>
                      {bareTerminalSupported ? "terminal" : "terminal (unsupported)"}
                    </option>
                  </select>
                )
              })()}
            </div>
            {showExtraPrompt ? (
              <div className="grid gap-1.5">
                <Label htmlFor={`${idPrefix}-prompt`}>Extra prompt{hintExtraPrompt ? " (template set)" : ""}</Label>
                <textarea
                  id={`${idPrefix}-prompt`}
                  value={extraPrompt}
                  onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) => patch("extra_prompt", e.target.value)}
                  placeholder={hintExtraPrompt || "Extra instructions appended to the harness prompt…"}
                  rows={2}
                  className="flex min-h-16 w-full rounded-md border border-input bg-transparent px-3 py-2 text-[13px] shadow-xs outline-none placeholder:text-muted-foreground/60 focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
                />
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  )
}

/** Bulk execution-mode buttons: set every parallelizable step at once.
 * cleanup/release are untouched (always sequential across worktrees). */
export function ExecutionBulkBar({ steps, onChange }: {
  steps: FlowStep[]
  onChange?: (steps: FlowStep[]) => void
}) {
  const summary = summarizeExecution(steps)
  function setAll(mode: "sequential" | "parallel") {
    if (!onChange) return
    onChange(steps.map((s) => {
      if ((SEQUENTIAL_ONLY_STEPS as readonly string[]).includes(s.kind)) return s
      const def = defaultExecutionMode(s.kind)
      if (mode === def) {
        if (!s.execution_mode) return s
        const next = { ...s }
        delete next.execution_mode
        return next
      }
      if (s.execution_mode === mode) return s
      return { ...s, execution_mode: mode }
    }))
  }
  return (
    <div className="flex flex-wrap items-center gap-2" aria-label="Set all steps execution mode">
      <span className="text-xs text-muted-foreground">All steps:</span>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setAll("parallel")}
        disabled={summary.sequential === 0}
        title="Mark every parallelizable step Parallel (multi-worktree runs fan out at once)"
      >
        All parallel
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setAll("sequential")}
        disabled={summary.parallel === 0}
        title="Mark every step Sequential (multi-worktree runs go one worktree at a time)"
      >
        All sequential
      </Button>
    </div>
  )
}

/** Chain-level execution summary: how a multi-worktree run fans out. */
export function ExecutionSummary({ steps }: { steps: FlowStep[] }) {
  const summary = summarizeExecution(steps)
  const parts: string[] = []
  if (summary.parallel > 0) parts.push(`${summary.parallel} parallel`)
  if (summary.sequential > 0) parts.push(`${summary.sequential} sequential`)
  if (summary.forced > 0) parts.push(`${summary.forced} always-sequential`)
  return (
    <p className="text-xs text-muted-foreground" role="status" data-component="ExecutionSummary">
      {summary.runsParallel
        ? `Multi-worktree runs fan out at once (${parts.join(" · ")}).`
        : `Multi-worktree runs go one worktree at a time (${parts.join(" · ")}).`}
    </p>
  )
}

export function ChainEditor({
  mode,
  steps,
  onChange,
  overrides = {},
  onOverridesChange,
  knownActions,
  showExecutionMode = true,
  flowDefaults,
}: ChainEditorProps) {
  const stepIdsRef = useRef(new WeakMap<FlowStep, string>())
  const nextStepIdRef = useRef(1)
  const { data: cfg } = useConfig()
  const errors = mode === "edit" ? validateChain(steps, { flowDefaults, cfg }) : []

  function getStepId(step: FlowStep): string {
    let id = stepIdsRef.current.get(step)
    if (!id) {
      id = `flow-step-${nextStepIdRef.current++}`
      stepIdsRef.current.set(step, id)
    }
    return id
  }

  function setStep(i: number, next: FlowStep) {
    if (!onChange) return
    const prev = steps[i]
    const prevId = prev ? stepIdsRef.current.get(prev) : undefined
    if (prevId) stepIdsRef.current.set(next, prevId)
    onChange(steps.map((s, j) => (j === i ? next : s)))
  }
  function addStepAt(insertIndex: number) {
    if (!onChange) return
    const prevKind = insertIndex > 0 ? steps[insertIndex - 1]?.kind : undefined
    const nextKind = insertIndex < steps.length ? steps[insertIndex]?.kind : undefined
    const kind = defaultStepKindForInsert(prevKind, nextKind)
    const config: Record<string, unknown> = { use_flow_default: true }
    if (kind === "review") config.then_fix_comments = true
    const next = [...steps]
    next.splice(insertIndex, 0, { kind, config })
    onChange(next)
  }
  function addStep() {
    addStepAt(steps.length)
  }
  function removeStep(i: number) {
    if (!onChange) return
    onChange(steps.filter((_, j) => j !== i))
  }
  function handleReorder(oldIndex: number, newIndex: number) {
    if (!onChange || oldIndex === newIndex) return
    onChange(arrayMove(steps, oldIndex, newIndex))
  }
  function setOverride(i: number, next: Record<string, unknown>) {
    if (!onOverridesChange) return
    if (Object.keys(next).length === 0) {
      const { [i]: _dropped, ...rest } = overrides
      onOverridesChange(rest)
      return
    }
    onOverridesChange({ ...overrides, [i]: next })
  }

  return (
    <div className="grid gap-3">
      {mode === "edit" && showExecutionMode && steps.length > 1 ? (
        <ExecutionBulkBar steps={steps} onChange={onChange} />
      ) : null}
      {mode === "edit" && showExecutionMode && steps.length > 0 ? (
        <ExecutionSummary steps={steps} />
      ) : null}
      {steps.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {mode === "edit" ? "No steps yet — add the first step below." : "This template has no steps."}
        </p>
      ) : (() => {
        const renderStepBody = (step: FlowStep, i: number) => (
          <>
            <div className="mb-2 flex items-center gap-2">
              {mode === "edit" ? (
                <SortableDragHandle label={`Reorder step ${i + 1}`}>
                  <GripVertical aria-hidden className="size-4" />
                </SortableDragHandle>
              ) : null}
              <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-muted font-mono text-xs">
                {i + 1}
              </span>
              {mode === "edit" ? (
                <select
                  value={step.kind}
                  onChange={(e) => setStep(i, { ...step, kind: e.target.value })}
                  aria-label={`Step ${i + 1} kind`}
                  className="flex h-9 min-w-0 flex-1 rounded-md border border-input bg-transparent px-2 font-mono text-[13px] shadow-xs outline-none focus-visible:border-ring"
                >
                  {STEP_KINDS.map((k) => (
                    <option key={k} value={k}>{k}</option>
                  ))}
                </select>
              ) : (
                <span className="min-w-0 flex-1 font-mono text-[13px] font-medium">
                  {step.kind}
                  {step.action_label ? (
                    <span className="text-muted-foreground"> · {step.action_label}</span>
                  ) : null}
                </span>
              )}
              {mode === "launch" && showExecutionMode ? (() => {
                const eff = effectiveExecutionMode(step)
                return (
                  <span
                    title={eff === "parallel" ? "Runs concurrently across worktrees" : (SEQUENTIAL_ONLY_STEPS as readonly string[]).includes(step.kind) ? `${step.kind} steps always run sequentially across worktrees` : "Runs one worktree at a time"}
                    className={eff === "parallel"
                      ? "shrink-0 rounded-full bg-primary px-2 py-0.5 font-mono text-[11px] font-medium text-primary-foreground"
                      : "shrink-0 rounded-full border px-2 py-0.5 font-mono text-[11px] text-muted-foreground"}
                  >
                    {eff === "parallel" ? "∥ parallel" : "→ sequential"}
                  </span>
                )
              })() : null}
              {mode === "edit" ? (
                <Button
                  variant="ghost"
                  size="sm"
                  title={`Remove step ${i + 1}`}
                  onClick={() => removeStep(i)}
                >
                  <Trash2 aria-hidden />
                </Button>
              ) : null}
            </div>
            {mode === "edit" && step.kind === "action" ? (
              <div className="mb-2 grid gap-1.5">
                <Label htmlFor={`chain-step-${i}-action`}>Action</Label>
                <select
                  id={`chain-step-${i}-action`}
                  value={step.action_label ?? ""}
                  onChange={(e) => setStep(i, { ...step, action_label: e.target.value })}
                  className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring"
                >
                  <option value="">Select an action…</option>
                  {knownActions.map((a) => (
                    <option key={a.label} value={a.label}>{a.name} ({a.label})</option>
                  ))}
                </select>
              </div>
            ) : null}
            {mode === "edit" && showExecutionMode ? (
              <div className="mb-2 flex items-center gap-2" role="radiogroup" aria-label={`Step ${i + 1} execution mode`}>
                <span className="text-xs text-muted-foreground">Runs</span>
                {EXECUTION_MODES.map((m) => {
                  const active = effectiveExecutionMode(step) === m
                  const forced = (SEQUENTIAL_ONLY_STEPS as readonly string[]).includes(step.kind)
                  return (
                    <Button variant="ghost"
                      key={m}
                      type="button"
                      role="radio"
                      aria-checked={active}
                      aria-label={`Step ${i + 1} ${m}`}
                      disabled={forced && m === "parallel"}
                      title={forced && m === "parallel" ? `${step.kind} steps always run sequentially across worktrees` : m === "parallel" ? "Run concurrently across worktrees" : "Run one worktree at a time"}
                      onClick={() => {
                        if (m === defaultExecutionMode(step.kind)) {
                          const next = { ...step }
                          delete next.execution_mode
                          setStep(i, next)
                        } else {
                          setStep(i, { ...step, execution_mode: m })
                        }
                      }}
                      className={active
                        ? "rounded-full bg-primary px-2.5 py-0.5 text-xs font-medium text-primary-foreground"
                        : "rounded-full border px-2.5 py-0.5 text-xs text-muted-foreground hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"}
                    >
                      {m === "parallel" ? "Parallel" : "Sequential"}
                    </Button>
                  )
                })}
              </div>
            ) : null}
            <StepConfigForm
              kind={step.kind}
              config={mode === "edit" && onOverridesChange ? { ...(step.config ?? {}), ...(overrides[i] ?? {}) } : (step.config ?? {})}
              onChange={(config) => mode === "edit" && onOverridesChange ? setOverride(i, config) : setStep(i, { ...step, config })}
              idPrefix={`chain-step-${i}`}
              requiredRepo={mode === "edit" && onOverridesChange ? step.kind === "start" : undefined}
              flowDefaults={flowDefaults}
            />
          </>
        )

        if (mode === "edit") {
          return (
            <SortableList items={steps} getId={getStepId} onReorder={handleReorder}>
              <ol className="grid gap-1">
                {steps.map((step, i) => {
                  const id = getStepId(step)
                  return (
                    <Fragment key={id}>
                      {i === 0 ? (
                        <li className="flex list-none justify-center">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="h-6 px-2 text-xs text-muted-foreground hover:text-foreground"
                            aria-label="Add step before step 1"
                            title={`Add ${defaultStepKindForInsert(undefined, step.kind)} step`}
                            onClick={() => addStepAt(0)}
                          >
                            <Plus aria-hidden className="size-3.5" />
                          </Button>
                        </li>
                      ) : null}
                      <SortableItem id={id} className="rounded-md border p-3">
                        {renderStepBody(step, i)}
                      </SortableItem>
                      {i < steps.length - 1 ? (
                        <li className="flex list-none justify-center">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="h-6 px-2 text-xs text-muted-foreground hover:text-foreground"
                            aria-label={`Add step between ${i + 1} and ${i + 2}`}
                            title={`Add ${defaultStepKindForInsert(step.kind, steps[i + 1]?.kind)} step`}
                            onClick={() => addStepAt(i + 1)}
                          >
                            <Plus aria-hidden className="size-3.5" />
                          </Button>
                        </li>
                      ) : null}
                    </Fragment>
                  )
                })}
              </ol>
            </SortableList>
          )
        }

        return (
          <ol className="grid gap-3">
            {steps.map((step, i) => (
              <li key={i} className="rounded-md border p-3">
                {renderStepBody(step, i)}
              </li>
            ))}
          </ol>
        )
      })()}
      {mode === "edit" ? (
        <div>
          <Button variant="outline" size="sm" onClick={addStep}>
            <Plus aria-hidden /> Add step
          </Button>
          {errors.length > 0 ? (
            <ul className="mt-2 space-y-1" role="alert">
              {errors.map((e) => (
                <li key={e} className="text-[13px] text-destructive">{e}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
