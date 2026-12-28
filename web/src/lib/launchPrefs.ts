import { PRODTEST_ACTION_OPTIONS, REVIEW_ACTION_OPTIONS, RUN_MODE_OPTIONS, START_ACTION_OPTIONS } from "@/lib/launchConfig"
import type { ProdtestAction, ReviewAction, RunMode, StartAction } from "@/lib/launchConfig"

/** Persisted Launch tab prefs (`launch.prefs.v1`). Deep-link URL params
 * override stored values at load time; the active tab's slice is saved
 * back on every change (mirrors `releasePrefs.ts`).
 *
 * Start-tab base/action/run-mode additionally stick per repo under
 * `launch.startByRepo.v1`: picking a repo reloads that repo's last Start
 * values; legacy `start.*` fields stay the fallback for repos never saved. */
export interface LaunchStartPrefs {
  runMode: RunMode
  startAction: StartAction
  base: string
  harness: string
  model: string
  effort: string
}

/** Per-repo Start slice (issue #114): base branch, Implement/Plan action,
 * and run mode stick to the repo chosen in the Start form. */
export interface LaunchStartRepoPrefs {
  runMode: RunMode
  startAction: StartAction
  base: string
}

export interface LaunchReviewPrefs {
  runMode: RunMode
  thenFix: boolean
  fixAction: ReviewAction
  useReviewSession: boolean
  harness: string
  model: string
  effort: string
}

export interface LaunchProdtestPrefs {
  runMode: RunMode
  prodtestAction: ProdtestAction
  harness: string
  model: string
  effort: string
}

export interface LaunchSyncPrefs {
  merge: boolean
  harness: string
  model: string
  effort: string
}

export interface LaunchAdhocPrefs {
  runMode: RunMode
  harness: string
  model: string
  effort: string
}

export interface LaunchOrchestratePrefs {
  harness: string
  model: string
  effort: string
}

export interface LaunchPrefs {
  start: LaunchStartPrefs
  review: LaunchReviewPrefs
  prodtest: LaunchProdtestPrefs
  sync: LaunchSyncPrefs
  adhoc: LaunchAdhocPrefs
  orchestrate: LaunchOrchestratePrefs
}
const KEY = "launch.prefs.v1"
const START_BY_REPO_KEY = "launch.startByRepo.v1"

const RUN_MODES: readonly string[] = RUN_MODE_OPTIONS.map((o) => o.value)
const LEGACY_RUN_MODES: readonly string[] = ["preview", "acp"]
const FIX_ACTIONS: readonly string[] = REVIEW_ACTION_OPTIONS.map((o) => o.value)
const PRODTEST_ACTIONS: readonly string[] = PRODTEST_ACTION_OPTIONS.map((o) => o.value)
const START_ACTIONS: readonly string[] = START_ACTION_OPTIONS.map((o) => o.value)

function coerceStoredRunMode(raw: unknown): RunMode | null {
  if (typeof raw !== "string") return null
  if (RUN_MODES.includes(raw)) return raw as RunMode
  if (LEGACY_RUN_MODES.includes(raw)) return "headless"
  return null
}

function cleanStartRepoEntry(raw: unknown): LaunchStartRepoPrefs | null {
  if (typeof raw !== "object" || raw === null) return null
  const r = raw as { runMode?: unknown; startAction?: unknown; base?: unknown }
  const runMode = coerceStoredRunMode(r.runMode)
  if (!runMode) return null
  if (typeof r.startAction !== "string" || !START_ACTIONS.includes(r.startAction)) return null
  if (typeof r.base !== "string") return null
  return { runMode, startAction: r.startAction as StartAction, base: r.base }
}

/** Last-used Start base/action/run-mode per repo name. */
export function loadStartPrefsByRepo(): Record<string, LaunchStartRepoPrefs> {
  try {
    const raw = localStorage.getItem(START_BY_REPO_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as Record<string, unknown>
    if (typeof parsed !== "object" || parsed === null) return {}
    const out: Record<string, LaunchStartRepoPrefs> = {}
    for (const [repo, entry] of Object.entries(parsed)) {
      const clean = cleanStartRepoEntry(entry)
      if (repo.trim() && clean) out[repo] = clean
    }
    return out
  } catch {
    return {}
  }
}

/** Case-insensitive lookup into the per-repo map: custom-typed names that
 * differ only by case from a saved entry still reload its Start prefs.
 * Returns the stored key (canonical casing for future saves) + the entry. */
export function lookupStartPrefsByRepo(repo: string): [string, LaunchStartRepoPrefs] | [] {
  const name = repo.trim()
  if (!name) return []
  const all = loadStartPrefsByRepo()
  if (all[name]) return [name, all[name]]
  const lower = name.toLowerCase()
  for (const [key, entry] of Object.entries(all)) {
    if (key.toLowerCase() === lower) return [key, entry]
  }
  return []
}

export function saveStartPrefsForRepo(repo: string, prefs: LaunchStartRepoPrefs): void {
  const name = repo.trim()
  if (!name) return
  try {
    const all = loadStartPrefsByRepo()
    const existing = lookupStartPrefsByRepo(name)[0]
    all[existing ?? name] = prefs
    localStorage.setItem(START_BY_REPO_KEY, JSON.stringify(all))
  } catch {
    /* storage unavailable */
  }
}

export function loadLaunchPrefs(): LaunchPrefs {
  const fallback: LaunchPrefs = {
    start: { runMode: "headless", startAction: "implement", base: "", harness: "", model: "", effort: "" },
    review: { runMode: "headless", thenFix: true, fixAction: "review", useReviewSession: false, harness: "", model: "", effort: "" },
    prodtest: { runMode: "headless", prodtestAction: "run", harness: "", model: "", effort: "" },
    sync: { merge: false, harness: "", model: "", effort: "" },
    adhoc: { runMode: "headless", harness: "", model: "", effort: "" },
    orchestrate: { harness: "", model: "", effort: "" },
  }
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return fallback
    const p = JSON.parse(raw) as {
      start?: { runMode?: unknown; startAction?: unknown; base?: unknown; harness?: unknown; model?: unknown; effort?: unknown }
      review?: { runMode?: unknown; thenFix?: unknown; fixAction?: unknown; useReviewSession?: unknown; harness?: unknown; model?: unknown; effort?: unknown }
      prodtest?: { runMode?: unknown; prodtestAction?: unknown; harness?: unknown; model?: unknown; effort?: unknown }
      sync?: { merge?: unknown; harness?: unknown; model?: unknown; effort?: unknown }
      adhoc?: { runMode?: unknown; harness?: unknown; model?: unknown; effort?: unknown }
      orchestrate?: { harness?: unknown; model?: unknown; effort?: unknown }
    }
    return {
      start: {
        runMode: coerceStoredRunMode(p.start?.runMode) ?? "headless",
        startAction: typeof p.start?.startAction === "string" && START_ACTIONS.includes(p.start.startAction)
          ? (p.start.startAction as StartAction)
          : "implement",
        base: typeof p.start?.base === "string" ? p.start.base : "",
        harness: typeof p.start?.harness === "string" ? p.start.harness : "",
        model: typeof p.start?.model === "string" ? p.start.model : "",
        effort: typeof p.start?.effort === "string" ? p.start.effort : "",
      },
      review: {
        runMode: coerceStoredRunMode(p.review?.runMode) ?? "headless",
        thenFix: p.review?.thenFix === undefined ? true : p.review.thenFix === true,
        fixAction: typeof p.review?.fixAction === "string" && FIX_ACTIONS.includes(p.review.fixAction)
          ? (p.review.fixAction as ReviewAction)
          : "review",
        useReviewSession: p.review?.useReviewSession === true,
        harness: typeof p.review?.harness === "string" ? p.review.harness : "",
        model: typeof p.review?.model === "string" ? p.review.model : "",
        effort: typeof p.review?.effort === "string" ? p.review.effort : "",
      },
      prodtest: {
        runMode: coerceStoredRunMode(p.prodtest?.runMode) ?? "headless",
        prodtestAction: typeof p.prodtest?.prodtestAction === "string" && PRODTEST_ACTIONS.includes(p.prodtest.prodtestAction)
          ? (p.prodtest.prodtestAction as ProdtestAction)
          : "run",
        harness: typeof p.prodtest?.harness === "string" ? p.prodtest.harness : "",
        model: typeof p.prodtest?.model === "string" ? p.prodtest.model : "",
        effort: typeof p.prodtest?.effort === "string" ? p.prodtest.effort : "",
      },
      sync: {
        merge: p.sync?.merge === true,
        harness: typeof p.sync?.harness === "string" ? p.sync.harness : "",
        model: typeof p.sync?.model === "string" ? p.sync.model : "",
        effort: typeof p.sync?.effort === "string" ? p.sync.effort : "",
      },
      adhoc: {
        runMode: coerceStoredRunMode(p.adhoc?.runMode) ?? "headless",
        harness: typeof p.adhoc?.harness === "string" ? p.adhoc.harness : "",
        model: typeof p.adhoc?.model === "string" ? p.adhoc.model : "",
        effort: typeof p.adhoc?.effort === "string" ? p.adhoc.effort : "",
      },
      orchestrate: {
        harness: typeof p.orchestrate?.harness === "string" ? p.orchestrate.harness : "",
        model: typeof p.orchestrate?.model === "string" ? p.orchestrate.model : "",
        effort: typeof p.orchestrate?.effort === "string" ? p.orchestrate.effort : "",
      },
    }
  } catch {
    return fallback
  }
}

export function saveLaunchPrefs(p: LaunchPrefs): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(p))
  } catch {
    /* storage unavailable */
  }
}
