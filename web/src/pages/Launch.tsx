import { useEffect, useMemo, useRef, useState } from "react"
import { useNavigate, useSearchParams } from "react-router-dom"
import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { Loader2, RefreshCw, Rocket, ShieldAlert, Workflow } from "@/components/ui/icon"
import { PageHeader } from "@/components/PageHeader"
import { FlowWizard } from "@/components/FlowWizard"
import { ActionDialog } from "@/components/LinkDialogs"
import { SearchableSelect } from "@/components/SearchableSelect"
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useConfirm } from "@/lib/confirm"
import { errorText } from "@/components/StatusFeedback"
import { useActiveRepo } from "@/lib/activeRepo"
import { queryKeys, useConfig, useCreateRun, useFlowTemplates, useLinks, useRepos, useResumeOrchestratorPty, useStartOrchestrator } from "@/lib/queries"
import { api, type FlowTemplateRow } from "@/lib/api"
import { resolveOrchestratorTarget } from "@/lib/orchestratorUri"
import { usePtyDrawer } from "@/lib/ptyDrawer"

import { CheckRow, FieldHelp } from "@/components/FieldHelp"
import { HarnessPicker, NO_EFFORT_ID, NO_MODEL_ID } from "@/components/HarnessPicker"
import { ReviewActionSelect, RunModeSelect, StartFormFields, SyncActionSelect, buildRegisterArgs, buildReviewArgs, buildStartArgs, registerFlagList } from "@/components/StartForm"
import { COPY, INITIAL, MODES, adhocArgs, extraPromptArgs, isPrShaped, runModeArgs, splitAdhocRefs } from "@/lib/launchConfig"
import type { LaunchForm, Mode } from "@/lib/launchConfig"
import { loadLaunchPrefs, lookupStartPrefsByRepo, saveLaunchPrefs, saveStartPrefsForRepo } from "@/lib/launchPrefs"
import type { LaunchPrefs } from "@/lib/launchPrefs"
import { modelEffortArgs } from "@/lib/harness"

/** Template picker for the Launch page: picks a flow template, then the
 * shared FlowWizard scopes it to the issue ref input. */
function TemplatePickerDialog({
  onClose,
  onPick,
}: {
  onClose: () => void
  onPick: (t: FlowTemplateRow) => void
}) {
  const { data } = useFlowTemplates()
  const templates = data?.templates ?? []
  return (
    <ActionDialog
      title="Run a flow template"
      description="Pick a template — the wizard scopes it to the issue ref above."
      onClose={onClose}
      footer={<></>}
    >
      {templates.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No flow templates yet.{" "}
          <a href="/flow-templates" className="underline underline-offset-2">Add one</a>.
        </p>
      ) : (
        <div className="grid gap-1">
          {templates.map((t) => (
            <Button variant="ghost"
              key={t.label}
              type="button"
              onClick={() => onPick(t)}
              className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-sm hover:bg-accent"
            >
              <Workflow aria-hidden className="size-4 shrink-0" />
              <span className="min-w-0 flex-1 truncate">{t.name}</span>
              <span className="shrink-0 font-mono text-xs text-muted-foreground">
                {t.steps?.length ?? 0} steps
              </span>
            </Button>
          ))}
        </div>
      )}
    </ActionDialog>
  )
}
/** Launch prefs slice for the current mode: hydrates run-mode toggles, the
 * start base, and the review fix flags. `ref`/`repo`/free text are never
 * persisted, and deep-link URL params win over stored values on mount. */
function prefsForMode(p: LaunchPrefs, mode: Mode): Partial<LaunchForm> {
  if (mode === "sync") return { merge: p.sync.merge, harness: p.sync.harness, model: p.sync.model, effort: p.sync.effort }
  if (mode === "review") {
    return {
      runMode: p.review.runMode as LaunchForm["runMode"],
      reviewAction: p.review.fixAction as LaunchForm["reviewAction"],
      fixComments: p.review.fixAction === "fix",
      thenFixComments: p.review.thenFix,
      useReviewSession: p.review.useReviewSession,
      harness: p.review.harness,
      model: p.review.model,
      effort: p.review.effort,
    }
  }
  if (mode === "adhoc") {
    return { runMode: p.adhoc.runMode as LaunchForm["runMode"], harness: p.adhoc.harness, model: p.adhoc.model, effort: p.adhoc.effort }
  }
  if (mode === "orchestrate") {
    return { harness: p.orchestrate.harness, model: p.orchestrate.model, effort: p.orchestrate.effort }
  }
  return {
    runMode: p.start.runMode as LaunchForm["runMode"],
    startAction: p.start.startAction as LaunchForm["startAction"],
    base: p.start.base,
    harness: p.start.harness,
    model: p.start.model,
    effort: p.start.effort,
  }
}

/** Review/Sync fields (kept on the Launch page; Start lives in StartForm). */
function ExtraPromptField({ form, onChange, id = "launch-extra-prompt" }: {
  form: LaunchForm
  onChange: <K extends keyof LaunchForm>(key: K, value: LaunchForm[K]) => void
  id?: string
}) {
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>
        <FieldHelp label="Extra prompt" flag="--extra-prompt" description="Extra instructions appended to the agent prompt." />
      </Label>
      <Input
        id={id}
        value={form.extraPrompt}
        onChange={(e) => onChange("extraPrompt", e.target.value)}
        placeholder="e.g. keep the diff minimal"
        autoComplete="off"
        spellCheck={false}
      />
    </div>
  )
}

/** Review/Sync fields (kept on the Launch page; Start lives in StartForm). */
function LaunchOtherFields({ mode, form, onChange, copy, repoNames }: {
  mode: Exclude<Mode, "flow">
  form: LaunchForm
  onChange: <K extends keyof LaunchForm>(key: K, value: LaunchForm[K]) => void
  refParam: string
  issuesNonce: number
  copy: (typeof COPY)[Mode]
  repoNames: string[]
}) {
  if (mode === "sync") {
    return (
      <SyncActionSelect
        idPrefix="launch"
        value={form.merge ? "merge" : "rebase"}
        onChange={(v) => onChange("merge", v === "merge")}
      />
    )
  }
  if (mode === "orchestrate") {
    const sortedRepos = [...repoNames].sort((a, b) => a.localeCompare(b))
    const selected = form.orchestrateRepos ?? []
    const toggleRepo = (name: string) => {
      onChange(
        "orchestrateRepos",
        selected.includes(name) ? selected.filter((r) => r !== name) : [...selected, name],
      )
    }
    return (
      <>
        <div className="grid gap-2">
          <Label htmlFor="launch-orchestrate-goal">Goal / Prompt (optional)</Label>
          <textarea
            id="launch-orchestrate-goal"
            value={form.orchestrateGoal}
            onChange={(e) => onChange("orchestrateGoal", e.target.value)}
            placeholder="Describe a multi-part goal, paste a thread, or leave blank for a standby orchestrator session…"
            autoComplete="off"
            spellCheck={false}
            rows={4}
            className="min-h-24 w-full rounded-md border border-input bg-background px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
          />
        </div>
        <div className="grid gap-2">
          <Label id="launch-orchestrate-repos">Target repos (optional)</Label>
          {sortedRepos.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              No registered repositories yet. Leave blank to orchestrate generally.
            </p>
          ) : (
            <>
              <div
                role="group"
                aria-labelledby="launch-orchestrate-repos"
                className="flex flex-wrap gap-2"
              >
                {sortedRepos.map((name) => {
                  const checked = selected.includes(name)
                  return (
                    <Button
                      variant="ghost"
                      key={name}
                      type="button"
                      role="checkbox"
                      aria-checked={checked}
                      title={checked ? `Remove ${name}` : `Include ${name}`}
                      onClick={() => toggleRepo(name)}
                      className={checked
                        ? "rounded-md border border-primary bg-primary/10 px-2.5 py-1 text-sm font-medium"
                        : "rounded-md border px-2.5 py-1 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"}
                    >
                      {checked ? `✓ ${name}` : name}
                    </Button>
                  )
                })}
              </div>
              <p className="text-xs text-muted-foreground">
                Leave unselected to orchestrate across any repository.
              </p>
            </>
          )}
        </div>
      </>
    )
  }
  if (mode === "adhoc") {
    return (
      <>
        <div className="grid gap-2">
          <Label htmlFor="launch-ref">Worktree refs (one per line)</Label>
          <textarea
            id="launch-ref"
            value={form.ref}
            onChange={(e) => onChange("ref", e.target.value)}
            placeholder={copy.refPlaceholder}
            autoComplete="off"
            spellCheck={false}
            rows={3}
            className="min-h-20 w-full rounded-md border border-input bg-background px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
          />
        </div>
        <div className="grid gap-2">
          <Label htmlFor="launch-adhoc-prompt">
            <FieldHelp label="Prompt" flag="--prompt" description="Instructions for the agent on each worktree (required)." />
          </Label>
          <textarea
            id="launch-adhoc-prompt"
            value={form.adhocPrompt}
            onChange={(e) => onChange("adhocPrompt", e.target.value)}
            placeholder="e.g. summarize the uncommitted changes"
            autoComplete="off"
            spellCheck={false}
            rows={4}
            className="min-h-24 w-full rounded-md border border-input bg-background px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
          />
        </div>
        <ExtraPromptField form={form} onChange={onChange} id="launch-extra-prompt-adhoc" />
      </>
    )
  }
  return (
    <>
      <div className="grid gap-2">
        <Label htmlFor="launch-ref">PR/MR ref</Label>
        <Input
          id="launch-ref"
          value={form.ref}
          onChange={(e) => onChange("ref", e.target.value)}
          placeholder={copy.refPlaceholder}
          autoComplete="off"
          spellCheck={false}
        />
      </div>
      <div className="grid gap-2">
        <Label htmlFor="launch-repo">
          <FieldHelp label="Repository" flag="--repo" description="Registered name, local path, or clone URL. Required — prefilled from the ref when the backend knows it." />
        </Label>
        <SearchableSelect
          value={form.repo}
          options={repoNames}
          onChange={(v) => onChange("repo", v)}
          placeholder="Select a repo…"
          allowCustom
        />
      </div>
      <ExtraPromptField form={form} onChange={onChange} />
    </>
  )
}

/** Flow tab: template picker (start-first templates only) + issue ref.
 * Submit opens the shared FlowWizard scoped to the ref. */
function FlowTabFields({
  issuesNonce,
  initialTemplate,
}: {
  issuesNonce?: number
  initialTemplate?: string
}) {
  const { data } = useFlowTemplates()
  const templates = (data?.templates ?? []).filter(
    (t) => (t.steps ?? [])[0]?.kind === "start",
  )
  const [templateLabel, setTemplateLabel] = useState(initialTemplate ?? "")
  const [ref, setRef] = useState("")
  const [wizard, setWizard] = useState<FlowTemplateRow | null>(null)
  const template = templates.find((t) => t.label === templateLabel) ?? null
  const refValue = ref.trim()
  return (
    <>
      <div className="grid gap-2">
        <Label htmlFor="launch-flow-template">Flow template</Label>
        {templates.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No start-first flow templates yet.{" "}
            <a href="/flow-templates" className="underline underline-offset-2">Add one</a>.
          </p>
        ) : (
          <SearchableSelect
            id="launch-flow-template"
            value={template ? `${template.name} (${template.label})` : ""}
            options={templates.map((t) => `${t.name} (${t.label})`)}
            onChange={(v) => {
              const m = v.match(/\(([^)]+)\)\s*$/)
              setTemplateLabel(m?.[1] ?? "")
            }}
            placeholder="Select a flow template…"
          />
        )}
      </div>
      <div className="grid gap-2">
        <Label htmlFor="launch-flow-ref">Issue ref</Label>
        {issuesNonce !== undefined ? (
          <>
            <SearchableSelect
              key={issuesNonce}
              id="launch-flow-ref"
              value={ref}
              options={[]}
              onChange={(v) => setRef(v.trim())}
              allowCustom
              mapOption={(o) => (o.split(" — ")[0] ?? o).trim()}
              fetchOptions={async () => {
                const res = await api.issues()
                return {
                  options: res.issues.map((i) =>
                    i.title ? `${i.key} — ${i.title}` : i.key,
                  ),
                  warning: res.warning ?? undefined,
                }
              }}
            />
            <p className="text-xs text-muted-foreground">
              Pick a recent issue or type any ref; free text is kept.
            </p>
          </>
        ) : (
          <Input
            id="launch-flow-ref"
            value={ref}
            onChange={(e) => setRef(e.target.value)}
            placeholder="IPG-932, OWNER/REPO#22, or https://…/issues/22"
            autoComplete="off"
            spellCheck={false}
          />
        )}
      </div>
      <div>
        <Button
          type="button"
          disabled={!template || !refValue}
          onClick={() => template && setWizard(template)}
        >
          <Workflow aria-hidden />
          {`Run ${template ? template.name : "flow"}…`}
        </Button>
      </div>
      {wizard && refValue ? (
        <FlowWizard
          template={wizard}
          refs={[refValue]}
          onClose={() => setWizard(null)}
        />
      ) : null}
    </>
  )
}

export function Launch({ embedded = false }: { embedded?: boolean } = {}) {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const confirm = useConfirm()
  const createRun = useCreateRun()
  const startOrchestrator = useStartOrchestrator()
  const resumeOrchestratorPty = useResumeOrchestratorPty()
  const { openPty } = usePtyDrawer()
  const qc = useQueryClient()
  const { data: links } = useLinks()
  const { data: repos } = useRepos()
  const { data: cfg } = useConfig()
  const { activeRepo } = useActiveRepo()
  const modeParam = params.get("mode")
  const refParam = params.get("ref") ?? ""
  const templateParam = params.get("template") ?? ""
  const modeKnown = modeParam === null || MODES.includes(modeParam as Mode)

  const [mode, setMode] = useState<Mode>(
    modeKnown && modeParam !== null ? (modeParam as Mode) : "start",
  )
  // Stored prefs seed run-mode toggles, the start base, and the review fix
  // flags; deep-link URL params (`fixComments=1`, future run-mode params)
  // win over stored values on this mount.
  const [form, setForm] = useState<LaunchForm>(() => {
    const initialMode: Mode = modeKnown && modeParam !== null ? (modeParam as Mode) : "start"
    const stored = loadLaunchPrefs()
    const base: LaunchForm = { ...INITIAL, ...prefsForMode(stored, initialMode) }
    base.ref = modeKnown ? refParam : ""
    if (!refParam && activeRepo && activeRepo !== "(other)") {
      base.repo = activeRepo
    }
    if (modeParam === "review") {
      const urlFix = params.get("fixComments") === "1"
      base.fixComments = urlFix || base.fixComments
      if (urlFix) base.reviewAction = "fix"
    }
    return base
  })
  const [submitting, setSubmitting] = useState(false)
  const [templatePicker, setTemplatePicker] = useState(false)
  const [wizardTemplate, setWizardTemplate] = useState<FlowTemplateRow | null>(null)
  const [refreshingIssues, setRefreshingIssues] = useState(false)
  const [issuesNonce, setIssuesNonce] = useState(0)
  const [prefillChecked, setPrefillChecked] = useState(false)
  async function handleRefreshIssues() {
    setRefreshingIssues(true)
    try {
      const fresh = await qc.fetchQuery({
        queryKey: [...queryKeys.issues(), true],
        queryFn: () => api.issues({ force: true }),
        staleTime: 0,
      })
      qc.setQueryData(queryKeys.issues(), fresh)
      void qc.invalidateQueries({ queryKey: queryKeys.candidatesIssues(false, 90, true) })
      void qc.invalidateQueries({ queryKey: ["issues"] })
      // Remount the Issue ref dropdown so its first-open fetch reloads
      // the now-fresh server cache immediately.
      setIssuesNonce((n) => n + 1)
      toast.success("Issues re-fetched live")
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setRefreshingIssues(false)
    }
  }
  // Unknown prefill → blank form + warning, never a crash: an unrecognized
  // mode, or a sync key matching no linked worktree (stale Dashboard link).
  useEffect(() => {
    if (prefillChecked) return
    if (modeParam !== null && !MODES.includes(modeParam as Mode)) {
      setPrefillChecked(true)
      setForm((f) => ({ ...f, ref: "" }))
      toast.warning(`Unknown launch mode "${modeParam}" — form left blank`)
      return
    }
    if ((modeParam === "sync" || modeParam === "review") && refParam && links) {
      setPrefillChecked(true)
      const entry = links.worktrees[refParam]
      if (modeParam === "sync" && !entry) {
        setForm((f) => (f.ref === refParam ? { ...f, ref: "" } : f))
        toast.warning(`No linked worktree for "${refParam}" — form left blank`)
      } else if (entry?.repo) {
        // Review/Sync arrive from a worktree row: the worktree's repo wins.
        const repo: string = entry.repo
        setForm((f) => (f.repo ? f : { ...f, repo }))
      } else {
        // Review of a ref (no linked worktree): ask the backend, which
        // resolves linked-worktree → single-linked-tracker repo.
        api.defaultRepo(refParam).then(
          (r) => {
            if (r.repo) setForm((f) => (f.repo ? f : { ...f, repo: r.repo }))
          },
          () => {},
        )
      }
    }
  }, [prefillChecked, modeParam, refParam, links])
  // Transient URL-forced fix (`?mode=review&fixComments=1`) stays
  // live-session-only: it wins over stored prefs on mount but is never
  // written back until the user explicitly picks a review action.
  const urlForcedFix = useRef(modeParam === "review" && params.get("fixComments") === "1")
  /** Restore the incoming tab's stored slice so the shared `runMode` (and
   * the start base) never smear one tab's values into another tab's stored
   * slice. `ref`/`repo`/free text are untouched; the URL-forced fix action
   * is preserved live while transient. */
  function applyModeSlice(next: Mode) {
    const stored = loadLaunchPrefs()
    setForm((f) => {
      const merged: LaunchForm = { ...f, ...prefsForMode(stored, next) }
      if (next === "review" && urlForcedFix.current) {
        merged.reviewAction = f.reviewAction
        merged.fixComments = f.fixComments
      }
      if (next === "start") {
        // Issue #114: a selected repo's saved base/action/run-mode win over
        // the legacy slice; repos never saved fall back to it.
        const saved = lookupStartPrefsByRepo(f.repo)[1]
        if (saved) {
          merged.runMode = saved.runMode
          merged.startAction = saved.startAction
          merged.base = saved.base
        } else {
          merged.base = stored.start.base
        }
      } else {
        merged.base = ""
      }
      return merged
    })
  }
  function update<K extends keyof LaunchForm>(key: K, value: LaunchForm[K]) {
    if (key === "reviewAction" || key === "fixComments") urlForcedFix.current = false
    // PR/MR-shaped ref typed into the Start tab: switch to Review (toast +
    // keep the text; the user can tab back — never auto-switched back).
    if (mode === "start" && key === "ref" && typeof value === "string" && isPrShaped(value)) {
      setMode("review")
      applyModeSlice("review")
      setForm((f) => ({ ...f, [key]: value }))
      toast.info("PR/MR ref detected — switched to Review")
      return
    }
    // Issue #114: picking a repo reloads that repo's saved Start
    // base/action/run-mode (when present) and prunes a stale related
    // selection in the same state update so the writes can't diverge.
    if (mode === "start" && key === "repo" && typeof value === "string") {
      const saved = lookupStartPrefsByRepo(value)[1]
      const repo = value
      setForm((f) => ({
        ...f,
        [key]: repo,
        relatedRepos: (f.relatedRepos ?? []).filter(
          (n) => n.trim() && n.trim().toLowerCase() !== repo.trim().toLowerCase(),
        ),
        ...(saved ? { runMode: saved.runMode, startAction: saved.startAction, base: saved.base } : {}),
      }))
      return
    }
    setForm((f) => ({ ...f, [key]: value }))
  }


  // Persist only the active tab's stored slice on user edits; the incoming
  // tab's slice is rehydrated on switch so the shared `runMode` never
  // smears across tabs. The URL-forced fix action stays live-session-only:
  // sibling review edits still persist, but the stored fix action is kept
  // until the user explicitly picks one. URL params still win for the live
  // session.
  useEffect(() => {
    const prev = loadLaunchPrefs()
    if (mode === "start") {
      saveLaunchPrefs({ ...prev, start: { runMode: form.runMode, startAction: form.startAction, base: form.base, harness: form.harness, model: form.model, effort: form.effort } })
      // Issue #114: Start base/action/run-mode stick to the chosen repo.
      if (form.repo.trim()) {
        saveStartPrefsForRepo(form.repo, { runMode: form.runMode, startAction: form.startAction, base: form.base })
      }
    } else if (mode === "review") {
      saveLaunchPrefs({
        ...prev,
        review: {
          runMode: form.runMode,
          thenFix: form.thenFixComments,
          fixAction: urlForcedFix.current ? prev.review.fixAction : form.reviewAction,
          useReviewSession: form.useReviewSession,
          harness: form.harness,
          model: form.model,
          effort: form.effort,
        },
      })
    } else if (mode === "adhoc") {
      saveLaunchPrefs({ ...prev, adhoc: { runMode: form.runMode, harness: form.harness, model: form.model, effort: form.effort } })
    } else if (mode === "sync") {
      saveLaunchPrefs({ ...prev, sync: { merge: form.merge, harness: form.harness, model: form.model, effort: form.effort } })
    } else if (mode === "orchestrate") {
      saveLaunchPrefs({ ...prev, orchestrate: { harness: form.harness, model: form.model, effort: form.effort } })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, form.runMode, form.startAction, form.base, form.reviewAction, form.thenFixComments, form.useReviewSession, form.merge, form.harness, form.model, form.effort])

  function switchMode(next: Mode) {
    setMode(next)
    applyModeSlice(next)
  }

  // Repo is mandatory: prefill from /api/default-repo (linked-worktree repo
  // wins, else the single linked repo) whenever it returns one; the user can
  // always override. No "auto" pseudo-option — the dropdown holds a real repo.
  const refValue = form.ref.trim()
  const repoValue = form.repo.trim() || undefined
  const copy = COPY[mode]
  const repoNames = useMemo(() => (repos ?? []).map((r) => r.name), [repos])
  function buildArgs(): string[] {
    const harness = form.harness.trim()
    if (mode === "sync") {
      return [
        refValue,
        ...(form.merge ? ["--merge"] : []),
        ...(harness ? ["--harness", harness] : []),
        ...modelEffortArgs(form),
        ...extraPromptArgs(form),
      ]
    }
    if (mode === "start") return buildStartArgs(form)
    if (mode === "register") return buildRegisterArgs(form)
    if (mode === "adhoc") {
      return [
        ...splitAdhocRefs(form.ref),
        ...adhocArgs(form),
        ...(harness ? ["--harness", harness] : []),
        ...runModeArgs(form.runMode),
        ...modelEffortArgs(form),
      ]
    }
    return buildReviewArgs(form)
  }
  const extra = form.extraPrompt.trim()
  const harnessFlag = form.harness.trim()
  const effectiveHarness = harnessFlag || cfg?.default_harness || "agy"
  const defaultOrchestrateHarness = (cfg?.auto_orchestrator_harness ?? "").trim() || "gmd"
  const effectiveOrchestrateHarness = harnessFlag || defaultOrchestrateHarness
  const adhocRefs = splitAdhocRefs(form.ref)
  const flagList = mode === "sync"
    ? [form.merge ? "--merge (local merge)" : "remote rebase (default)", harnessFlag ? `--harness ${harnessFlag}` : null, form.model.trim() ? `--model ${form.model.trim()}` : null, form.effort.trim() ? `--effort ${form.effort.trim()}` : null, extra ? `--extra-prompt ${extra}` : null].filter((v): v is string => v !== null)
    : mode === "adhoc"
      ? [
          form.adhocPrompt.trim() ? `--prompt ${form.adhocPrompt.trim().slice(0, 80)}` : "prompt: required",
          harnessFlag ? `--harness ${harnessFlag}` : null,
          form.model.trim() ? `--model ${form.model.trim()}` : null,
          form.effort.trim() ? `--effort ${form.effort.trim()}` : null,
          form.runMode === "terminal" ? "--terminal (open the agent in the OS terminal)"
            : "--launch (run the agent now)",
          extra ? `--extra-prompt ${extra}` : null,
        ].filter((v): v is string => v !== null)
    : [
        form.runMode === "terminal" ? "terminal (--terminal)" : "headless (--no-tty)",
        mode === "start" ? (form.startAction === "plan" ? "--plan (plan only, no implementation)" : "implement") : null,
        mode === "review" && form.reviewAction === "fix" ? "--fix-comments (fix open review comments)" : null,
        mode === "review" && form.reviewAction === "review" && form.thenFixComments ? "--then-fix-comments (append fix prompt after review)" : null,
        repoValue ? `--repo ${repoValue}` : "repo: pick a repo",
        `--depth ${form.depth.trim() || "7"}`,
        mode === "start" && form.base.trim() ? `--base ${form.base.trim()}` : "base: repo default",
        harnessFlag ? `--harness ${harnessFlag}` : null,
        form.model.trim() ? `--model ${form.model.trim()}` : null,
        form.effort.trim() ? `--effort ${form.effort.trim()}` : null,
        form.runMode === "terminal" ? "--terminal (open the agent in the OS terminal)"
          : "--launch (run the agent now)",
        extra ? `--extra-prompt ${extra}` : null,
      ].filter((v): v is string => v !== null)
  async function handleStartOrchestrator() {
    setSubmitting(true)
    try {
      const goal = form.orchestrateGoal.trim()
      const selectedRepos = (form.orchestrateRepos ?? []).filter((r) => r.trim().length > 0)
      const model = form.model.trim() && form.model !== NO_MODEL_ID ? form.model.trim() : ""
      const effort = form.effort.trim() && form.effort !== NO_EFFORT_ID ? form.effort.trim() : ""
      const res = await startOrchestrator.mutateAsync({
        ...(goal ? { goal } : {}),
        ...(selectedRepos.length > 0 ? { repos: selectedRepos } : {}),
        ...(harnessFlag ? { harness: harnessFlag } : {}),
        ...(model ? { model } : {}),
        ...(effort ? { effort } : {}),
      })
      const resolved = resolveOrchestratorTarget(res.uri, res.orchestrator)
      if (resolved?.mode === "web") {
        window.open(resolved.url, "_blank", "noopener,noreferrer")
        toast.success("Orchestrator session started", {
          action: {
            label: "Open Orchestrator",
            onClick: () => {
              window.open(resolved.url, "_blank", "noopener,noreferrer")
            },
          },
        })
      } else if (resolved?.mode === "pty") {
        if (res.pty_id) {
          openPty(res.pty_id)
        } else {
          const session = await resumeOrchestratorPty.mutateAsync({ uri: resolved.uri })
          openPty(session.pty_id)
        }
        toast.success("Orchestrator session started")
      } else {
        toast.success("Orchestrator session started")
      }
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setSubmitting(false)
    }
  }
  async function handleSubmit() {
    if (mode === "orchestrate") {
      await handleStartOrchestrator()
      return
    }
    if (!refValue && adhocRefs.length === 0) return
    if (mode === "adhoc") {
      if (adhocRefs.length === 0) {
        toast.error("Add at least one worktree ref — one per line.")
        return
      }
      if (!form.adhocPrompt.trim()) {
        toast.error("Adhoc prompt is required (--prompt).")
        return
      }
    }
    if (mode !== "sync" && mode !== "adhoc" && !repoValue) {
      toast.error("Pick a repo — none matches this ref (the server CWD is never used).")
      return
    }
    const ok = await confirm({
      action: mode === "adhoc" ? null : mode === "register" ? "start" : mode,
      title: `Launch ${copy.label}`,
      description: copy.confirmDesc,
      warning:
        mode === "register"
          ? "Creates and registers the worktree without launching any AI harness. The server appends --yes."
          : mode === "adhoc"
          ? "The agent runs now with auto-approve: headless (--launch) or in an OS terminal (--terminal). The server appends --yes."
          : mode === "sync"
            ? "The server appends --yes: sync runs without prompts (AI-assisted conflict resolution if the rebase/merge conflicts)."
            : form.runMode === "headless"
              ? "The agent runs headless with auto-approve (--no-tty): it can commit, push and open MRs/PRs without further prompts. The server appends --yes."
              : form.runMode === "terminal"
                ? "The agent runs in an OS terminal opened on your desktop (workagent --terminal). The server appends --yes."
                : "Preview only: prints the TTY harness command (no -p flag) without running the agent. The server appends --yes.",
      confirmLabel: mode === "register" ? "Register" : "Launch",
      details: [
        { label: mode === "adhoc" ? "Refs" : "Ref", value: mode === "adhoc" ? adhocRefs.join(", ") : refValue, mono: true },
        ...(mode === "adhoc" && form.adhocPrompt.trim() ? [{ label: "Prompt", value: form.adhocPrompt.trim().slice(0, 200) }] : []),
        ...(repoValue ? [{ label: "Repo", value: repoValue, mono: true }] : []),
        { label: "Flags", value: mode === "register" ? registerFlagList(form) : flagList.join(", ") },
      ],
    })
    if (!ok) return
    setSubmitting(true)
    try {
      const { run_id } = await createRun.mutateAsync({
        command: mode === "register" ? "start" : mode,
        args: buildArgs(),
        confirm: true,
      })
      toast.success(`${copy.label} launched`, {
        action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) },
      })
      navigate(`/runs/${run_id}`)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div>
      {embedded ? null : (
        <PageHeader
          title="Launch"
          actions={null}
        />
      )}
      <Card className={embedded ? "border-0 shadow-none" : "mx-auto max-w-2xl"}>
        <CardHeader>
          <div>
            <CardTitle>{copy.title}</CardTitle>
            <CardDescription>{copy.refHint}</CardDescription>
          </div>
          <Tabs value={mode} onValueChange={(v) => switchMode(v as Mode)} className="mt-3">
            <TabsList variant="segmented" aria-label="Launch mode" className="max-w-full flex-wrap">
              {MODES.map((m) => (
                <TabsTrigger key={m} variant="segmented" value={m}>
                  {COPY[m].label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        </CardHeader>
        <CardContent className="grid min-h-[420px] content-start gap-5">
          {mode === "start" || mode === "register" ? (
            <StartFormFields
              form={form}
              onChange={update}
              idPrefix="launch"
              issuesNonce={!refParam ? issuesNonce : undefined}
              registerOnly={mode === "register"}
            />
          ) : mode === "flow" ? (
            <FlowTabFields
              key={templateParam}
              issuesNonce={!refParam ? issuesNonce : undefined}
              initialTemplate={templateParam || undefined}
            />
          ) : (
            <LaunchOtherFields mode={mode} form={form} onChange={update} refParam={refParam} issuesNonce={issuesNonce} copy={copy} repoNames={repoNames} />
          )}

          {mode === "flow" ? null : (
          <>
          <div className="flex flex-wrap gap-x-6 gap-y-3">
            {(mode === "review" || mode === "adhoc") ? (
              <RunModeSelect
                idPrefix="launch"
                value={form.runMode}
                onChange={(v) => update("runMode", v)}
                harness={form.harness}
              />
            ) : null}
            {mode === "review" ? (
              <ReviewActionSelect
                idPrefix="launch"
                value={form.reviewAction}
                onChange={(v) => {
                  update("reviewAction", v)
                  update("fixComments", v === "fix")
                  if (v === "review") update("thenFixComments", true)
                }}
              />
            ) : null}
            {mode === "review" && form.reviewAction === "review" ? (
              <CheckRow
                id="launch-then-fix-comments"
                checked={form.thenFixComments}
                onChange={(v) => update("thenFixComments", v)}
                label="Then fix comments"
                flag="--then-fix-comments"
                description="Append the fix-comments prompt after the review prompt so the agent fixes comments once the review is done."
              />
            ) : null}
            {mode === "review" && form.fixComments ? (
              <CheckRow
                id="launch-use-review-session"
                checked={form.useReviewSession}
                onChange={(v) => update("useReviewSession", v)}
                label="Use review session"
                flag="--use-review-session"
                description="Continue the latest review session instead of starting a fresh fix session."
              />
            ) : null}
            {mode !== "start" && mode !== "register" ? (
              <HarnessPicker
                idPrefix="launch"
                harness={form.harness}
                defaultHarness={mode === "orchestrate" ? defaultOrchestrateHarness : undefined}
                model={form.model}
                effort={form.effort}
                onHarnessChange={(v) => { update("harness", v); update("model", ""); update("effort", "") }}
                onModelChange={(v) => update("model", v)}
                onEffortChange={(v) => update("effort", v)}
              />
            ) : null}
          </div>
          {mode === "review" ? (
            <Accordion type="single" collapsible className="rounded-md border border-border/70 px-3">
              <AccordionItem value="more-options">
                <AccordionTrigger summary={form.noStatus ? "skip status" : "Defaults"}>
                  More options
                </AccordionTrigger>
                <AccordionContent className="pt-2">
                  <CheckRow
                    id="launch-no-status"
                    checked={form.noStatus}
                    onChange={(v) => update("noStatus", v)}
                    label="Skip status updates"
                    flag="--no-status"
                    description="Skip automatic tracker issue status transitions."
                  />
                </AccordionContent>
              </AccordionItem>
            </Accordion>
          ) : null}
          {mode === "sync" ? (
            <Accordion type="single" collapsible className="rounded-md border border-border/70 px-3">
              <AccordionItem value="more-options">
                <AccordionTrigger summary={form.extraPrompt.trim() ? "extra prompt" : "Defaults"}>
                  More options
                </AccordionTrigger>
                <AccordionContent className="pt-2">
                  <ExtraPromptField form={form} onChange={update} />
                </AccordionContent>
              </AccordionItem>
            </Accordion>
          ) : null}
          <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2.5 text-sm text-amber-800 dark:text-amber-200">
            <p className="flex items-start gap-2">
              <ShieldAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
              <span>
                {mode === "orchestrate" ? (
                  effectiveOrchestrateHarness === "gmd" ? (
                    <>
                      Starts a new <span className="font-mono text-[13px]">gmd</span> orchestrator session
                      and opens it in a new browser tab (with a toast link if popups are blocked).
                    </>
                  ) : (
                    <>
                      Starts a new <span className="font-mono text-[13px]">{effectiveOrchestrateHarness}</span>{" "}
                      orchestrator session and opens it in the Web PTY terminal drawer.
                    </>
                  )
                ) : mode === "register" ? (
                  <>
                    Register only: checks preconditions and creates/registers the worktree without
                    launching any AI harness (<span className="font-mono text-[13px]">--register-only</span>).
                  </>
                ) : mode === "adhoc" ? (
                  <>
                    The web server appends <span className="font-mono text-[13px]">--yes</span>, so the agent runs
                    now with auto-approve — headless (<span className="font-mono text-[13px]">--launch</span>) or in an OS
                    terminal (<span className="font-mono text-[13px]">--terminal</span>).
                  </>
                ) : mode === "sync" ? (
                  <>
                    The web server appends <span className="font-mono text-[13px]">--yes</span>, so sync runs
                    without prompts (AI-assisted conflict resolution if the rebase/merge conflicts).
                  </>
                ) : form.runMode === "headless" ? (
                  <>
                    Headless auto-approve: the web server runs{" "}
                    <span className="font-mono text-[13px]">--no-tty</span> (
                    <span className="font-mono text-[13px]">
                      {effectiveHarness === "omp"
                        ? "omp -p --auto-approve"
                        : "agy-guard --dangerously-skip-permissions -p=…"}
                    </span>
                    ), so the agent can commit, push and open MRs/PRs on its own.
                  </>
                ) : (
                  <>
                    The web server opens an OS terminal running the agent command
                    (<span className="font-mono text-[13px]">--terminal</span>); the
                    agent runs with your desktop's environment.
                  </>
                )}
              </span>
            </p>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {mode === "orchestrate" ? null : (
                <>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void handleRefreshIssues()}
                    disabled={refreshingIssues}
                  >
                    <RefreshCw className={refreshingIssues ? "animate-spin" : undefined} aria-hidden />
                    Refresh issues
                  </Button>
                  {refValue ? (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setTemplatePicker(true)}
                    >
                      <Workflow aria-hidden />
                      Run a flow…
                    </Button>
                  ) : null}
                </>
              )}
            </div>
            <Button
              type="button"
              onClick={() => void handleSubmit()}
              disabled={
                mode === "orchestrate"
                  ? submitting
                  : mode === "adhoc"
                    ? adhocRefs.length === 0 || !form.adhocPrompt.trim() || submitting
                    : !refValue || submitting || (mode !== "sync" && !repoValue)
              }
              title={
                mode !== "sync" && mode !== "adhoc" && mode !== "orchestrate" && refValue && !repoValue
                  ? "Pick a repo — none matches this ref"
                  : undefined
              }
            >
              {mode === "orchestrate" && submitting ? (
                <Loader2 className="animate-spin" aria-hidden />
              ) : (
                <Rocket aria-hidden />
              )}
              {mode === "orchestrate"
                ? (submitting ? "Starting orchestrator…" : "Start Orchestrator")
                : (submitting ? "Launching…" : mode === "register" ? "Register" : `Launch ${copy.label}`)}
            </Button>
          </div>
          </>
          )}
        </CardContent>
      </Card>
      {templatePicker ? (
        <TemplatePickerDialog
          onClose={() => setTemplatePicker(false)}
          onPick={(t) => {
            setTemplatePicker(false)
            setWizardTemplate(t)
          }}
        />
      ) : null}
      {wizardTemplate && refValue ? (
        <FlowWizard
          template={wizardTemplate}
          refs={[refValue]}
          onClose={() => setWizardTemplate(null)}
        />
      ) : null}
    </div>
  )
}
