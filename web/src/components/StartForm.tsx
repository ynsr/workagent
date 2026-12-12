import { useEffect, useMemo, useRef, useState } from "react"
import { toast } from "sonner"
import { SearchableSelect } from "@/components/SearchableSelect"
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { errorText } from "@/components/StatusFeedback"
import { useConfig, useRepos } from "@/lib/queries"
import { api } from "@/lib/api"
import { RUN_MODE_OPTIONS, REVIEW_ACTION_OPTIONS, PRODTEST_ACTION_OPTIONS, START_ACTION_OPTIONS, SYNC_ACTION_OPTIONS, INITIAL, extraPromptArgs, runModeArgs } from "@/lib/launchConfig"
import { getHarnessInfo, isAcpSupported, modelEffortArgs, resolveEffectiveHarness } from "@/lib/harness"
import type { LaunchForm, RunMode, ReviewAction, ProdtestAction, StartAction, SyncAction } from "@/lib/launchConfig"
import { RelatedReposSelect } from "@/components/RelatedReposSelect"
import { HarnessPicker } from "@/components/HarnessPicker"
import { loadLaunchPrefs, lookupStartPrefsByRepo, saveStartPrefsForRepo } from "@/lib/launchPrefs"
import { FieldHelp } from "@/components/FieldHelp"
export interface StartFormValue extends LaunchForm {}

/** Four-option segmented run-mode control: Preview prints the command,
 * Headless launches it now, ACP streams structured events to the Run page,
 * Terminal opens it in the OS terminal (workagent --terminal). */
export function RunModeSelect({ idPrefix, value, onChange, hidePreview = false, harness = "" }: {
  idPrefix: string
  value: RunMode
  onChange: (v: RunMode) => void
  /** Hide the Preview option (adhoc has no meaningful preview-per-row). */
  hidePreview?: boolean
  /** Effective harness override (empty string = global default_harness). */
  harness?: string
}) {
  const { data: cfg } = useConfig()
  const acpSupported = isAcpSupported(cfg, harness)
  const harnessLabel = getHarnessInfo(cfg, harness)?.label || resolveEffectiveHarness(cfg, harness)

  useEffect(() => {
    if (!acpSupported && value === "acp") {
      onChange("headless")
    }
  }, [acpSupported, value, onChange])

  return (
    <div className="grid gap-1">
      <Label>
        <FieldHelp
          label="Run mode"
          flag="--acp | --launch | --terminal"
          description="Preview prints the harness command; Headless launches it now (auto-approve); ACP streams structured events to the Run page; In terminal opens it in the OS terminal."
        />
      </Label>
      <div
        role="radiogroup"
        aria-label="Run mode"
        className="flex w-fit divide-x overflow-hidden rounded-md border text-sm"
      >
        {(hidePreview ? RUN_MODE_OPTIONS.filter((o) => o.value !== "preview") : RUN_MODE_OPTIONS).map((opt) => {
          const disabled = opt.value === "acp" && !acpSupported
          return (
            <button
              key={opt.value}
              type="button"
              id={`${idPrefix}-runmode-${opt.value}`}
              role="radio"
              aria-checked={value === opt.value}
              disabled={disabled}
              title={disabled ? `ACP is not supported by ${harnessLabel}` : opt.hint}
              onClick={() => { if (!disabled) onChange(opt.value) }}
              className={
                disabled
                  ? "cursor-not-allowed bg-transparent px-3 py-1.5 text-muted-foreground opacity-40"
                  : value === opt.value
                    ? "bg-primary px-3 py-1.5 font-medium text-primary-foreground"
                    : "bg-transparent px-3 py-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
              }
            >
              {opt.label}
            </button>
          )
        })}
      </div>
    </div>
  )
}


/** Two-option Review/Fix segmented control for the Review tab. Review
 * runs the normal review (optionally chaining the fix via the checkrow
 * below); Fix runs the standalone `review --fix-comments` fix action in
 * the same review session. */
export function ReviewActionSelect({ idPrefix, value, onChange }: {
  idPrefix: string
  value: ReviewAction
  onChange: (v: ReviewAction) => void
}) {
  return (
    <div className="grid gap-1">
      <Label>
        <FieldHelp
          label="Action"
          flag="review | --fix-comments"
          description="Review the PR/MR, or fix its open review comments in the same session."
        />
      </Label>
      <div
        role="radiogroup"
        aria-label="Review action"
        className="flex w-fit divide-x overflow-hidden rounded-md border text-sm"
      >
        {REVIEW_ACTION_OPTIONS.map((opt) => (
          <button
            key={opt.value}
            type="button"
            id={`${idPrefix}-action-${opt.value}`}
            role="radio"
            aria-checked={value === opt.value}
            title={opt.hint}
            onClick={() => onChange(opt.value)}
            className={value === opt.value
              ? "bg-primary px-3 py-1.5 font-medium text-primary-foreground"
              : "bg-transparent px-3 py-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  )
}

/** Two-option Implement/Plan segmented control for the Start tab. Implement
 * runs the normal start; Plan runs `start --plan` (spec + plan only, no
 * implementation). */
export function StartActionSelect({ idPrefix, value, onChange }: {
  idPrefix: string
  value: StartAction
  onChange: (v: StartAction) => void
}) {
  return (
    <div className="grid gap-1">
      <Label>
        Action
      </Label>
      <div
        role="radiogroup"
        aria-label="Start action"
        className="flex w-fit divide-x overflow-hidden rounded-md border text-sm"
      >
        {START_ACTION_OPTIONS.map((opt) => (
          <button
            key={opt.value}
            type="button"
            id={`${idPrefix}-start-${opt.value}`}
            role="radio"
            aria-checked={value === opt.value}
            title={opt.hint}
            onClick={() => onChange(opt.value)}
            className={value === opt.value
              ? "bg-primary px-3 py-1.5 font-medium text-primary-foreground"
              : "bg-transparent px-3 py-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  )
}

/** Two-option Rebase/Merge segmented control for the Sync tab. Rebase
 * runs remote rebase (default); Merge runs `sync --merge` locally. */
export function SyncActionSelect({ idPrefix, value, onChange }: {
  idPrefix: string
  value: SyncAction
  onChange: (v: SyncAction) => void
}) {
  return (
    <div className="grid gap-1">
      <Label>
        Sync method
      </Label>
      <div
        role="radiogroup"
        aria-label="Sync method"
        className="flex w-fit divide-x overflow-hidden rounded-md border text-sm"
      >
        {SYNC_ACTION_OPTIONS.map((opt) => (
          <button
            key={opt.value}
            type="button"
            id={`${idPrefix}-sync-${opt.value}`}
            role="radio"
            aria-checked={value === opt.value}
            title={opt.hint}
            onClick={() => onChange(opt.value)}
            className={value === opt.value
              ? "bg-primary px-3 py-1.5 font-medium text-primary-foreground"
              : "bg-transparent px-3 py-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  )
}


/** Two-option Plan/Run segmented control for the Prodtest tab. Plan
 * generates the prod test plan; Run executes the stored plan at its
 * release SHA. */
export function ProdtestActionSelect({ idPrefix, value, onChange }: {
  idPrefix: string
  value: ProdtestAction
  onChange: (v: ProdtestAction) => void
}) {
  return (
    <div className="grid gap-1">
      <Label>
        Action
      </Label>
      <div
        role="radiogroup"
        aria-label="Prodtest action"
        className="flex w-fit divide-x overflow-hidden rounded-md border text-sm"
      >
        {PRODTEST_ACTION_OPTIONS.map((opt) => (
          <button
            key={opt.value}
            type="button"
            id={`${idPrefix}-prodtest-${opt.value}`}
            role="radio"
            aria-checked={value === opt.value}
            title={opt.hint}
            onClick={() => onChange(opt.value)}
            className={value === opt.value
              ? "bg-primary px-3 py-1.5 font-medium text-primary-foreground"
              : "bg-transparent px-3 py-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  )
}


/** Shared Start-form fields (Launch page + candidate Start dialog). */
export function StartFormFields({
  form,
  onChange,
  idPrefix,
  issuesNonce,
  registerOnly = false,
}: {
  form: StartFormValue
  onChange: <K extends keyof LaunchForm>(key: K, value: LaunchForm[K]) => void
  idPrefix: string
  /** Remount key for the issue dropdown (Launch refresh button). */
  issuesNonce?: number
  /** Omit AI harness/run-mode/prompt controls (Register mode). */
  registerOnly?: boolean
}) {
  const { data: repos } = useRepos()
  const repoNames = useMemo(() => (repos ?? []).map((r) => r.name), [repos])
  const [candidates, setCandidates] = useState<string[]>([])
  const refValue = form.ref.trim()
  // Latest repo value for the timeout below (avoids an effect dep loop).
  const repoRef = useRef(form.repo)
  repoRef.current = form.repo

  // Repo is mandatory: the debounced lookup fills the field whenever the
  // backend returns a repo (linked worktree wins, else single linked repo);
  // the user can always override. Never blank a manual pick.
  useEffect(() => {
    const ref = refValue
    if (!ref) {
      setCandidates([])
      return
    }
    let live = true
    const t = setTimeout(() => {
      api
        .defaultRepo(ref)
        .then((r) => {
          if (!live) return
          setCandidates(r.repos ?? [])
          if (r.repo && !repoRef.current.trim()) onChange("repo", r.repo as StartFormValue["repo"])
        })
        .catch(() => {
          if (!live) return
        })
    }, 250)
    return () => {
      live = false
      clearTimeout(t)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refValue])

  const options = useMemo(() => {
    const out: string[] = []
    for (const n of [...candidates, ...repoNames]) {
      if (!out.includes(n)) out.push(n)
    }
    return out
  }, [candidates, repoNames])

  return (
    <>
      <div className="grid gap-2">
        <Label htmlFor={`${idPrefix}-ref`}>Issue ref</Label>
        {issuesNonce !== undefined ? (
          <>
            <SearchableSelect
              key={issuesNonce}
              id={`${idPrefix}-ref`}
              value={form.ref}
              options={[]}
              onChange={(v) => onChange("ref", v.trim())}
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
          </>
        ) : (
          <Input
            id={`${idPrefix}-ref`}
            value={form.ref}
            onChange={(e) => onChange("ref", e.target.value)}
            placeholder="IPG-932, OWNER/REPO#22, or https://…/issues/22"
            autoComplete="off"
            spellCheck={false}
          />
        )}
      </div>

      <div className="grid gap-2">
        <Label htmlFor={`${idPrefix}-repo`}>
          <FieldHelp label="Repository" flag="--repo" description="Registered name, local path, or clone URL. Required — prefilled from the ref when the backend knows it." />
        </Label>
        <SearchableSelect
          value={form.repo}
          options={options}
          // Single update: repo-change reload + related prune both live in
          // `update("repo", …)`; a second onChange from this stale `form`
          // snapshot would overwrite the first.
          onChange={(v) => onChange("repo", v)}
          placeholder="Select a repo…"
          allowCustom
        />
        {candidates.length > 1 ? (
          <p className="text-xs text-muted-foreground">
            {candidates.length} repos linked to this tracker — pick one.
          </p>
        ) : null}
      </div>

      {registerOnly ? null : (
        <div className="flex flex-wrap gap-x-6 gap-y-3">
          <StartActionSelect
            idPrefix={idPrefix}
            value={form.startAction}
            onChange={(v) => onChange("startAction", v)}
          />
          <RunModeSelect
            idPrefix={idPrefix}
            value={form.runMode}
            onChange={(v) => onChange("runMode", v)}
            harness={form.harness}
          />
          <HarnessPicker
            idPrefix={idPrefix}
            harness={form.harness}
            model={form.model}
            effort={form.effort}
            onHarnessChange={(v) => { onChange("harness", v); onChange("model", ""); onChange("effort", "") }}
            onModelChange={(v) => onChange("model", v)}
            onEffortChange={(v) => onChange("effort", v)}
          />
        </div>
      )}
      <Accordion type="single" collapsible className="rounded-md border border-border/70 px-3">
        <AccordionItem value="more-options">
          <AccordionTrigger
            summary={
              [
                form.base.trim() ? `base: ${form.base.trim()}` : "",
                form.relatedRepos.length > 0 ? `+${form.relatedRepos.length} related` : "",
                form.noStatus ? "skip status" : "",
                !registerOnly && form.extraPrompt.trim() ? "extra prompt" : "",
              ]
                .filter(Boolean)
                .join(" · ") || "Defaults"
            }
          >
            More options
          </AccordionTrigger>
          <AccordionContent className="grid gap-4 pt-2">
            <RelatedReposSelect
              idPrefix={idPrefix}
              mainRepo={form.repo}
              value={form.relatedRepos}
              onChange={(v) => onChange("relatedRepos", v)}
            />
            <div className="grid gap-2">
              <Label htmlFor={`${idPrefix}-base`}>
                <FieldHelp label="Base branch" flag="--base" description="Base branch for the new worktree (default: repo default)." />
              </Label>
              <Input
                id={`${idPrefix}-base`}
                value={form.base}
                onChange={(e) => onChange("base", e.target.value)}
                placeholder="repo default"
                spellCheck={false}
              />
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input
                id={`${idPrefix}-no-status`}
                type="checkbox"
                checked={form.noStatus}
                onChange={(e) => onChange("noStatus", e.target.checked)}
                className="size-4 accent-current"
              />
              Skip status updates
            </label>
            {registerOnly ? null : (
              <div className="grid gap-2">
                <Label htmlFor={`${idPrefix}-extra-prompt`}>
                  <FieldHelp label="Extra prompt" flag="--extra-prompt" description="Extra instructions appended to the agent prompt." />
                </Label>
                <Input
                  id={`${idPrefix}-extra-prompt`}
                  value={form.extraPrompt}
                  onChange={(e) => onChange("extraPrompt", e.target.value)}
                  placeholder="e.g. keep the diff minimal"
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>
            )}
          </AccordionContent>
        </AccordionItem>
      </Accordion>
    </>
  )
}
/** Build `review` args from the shared form (Launch page uses this — single
 * source of truth for --then-fix-comments / --use-review-session / --no-tty).
 */
export function buildReviewArgs(form: StartFormValue): string[] {
  const ref = form.ref.trim()
  const repo = form.repo.trim()
  const args = [ref]
  if (form.fixComments) args.push("--fix-comments")
  // Review-with-then-fix: the checkbox drives --then-fix-comments, and
  // --use-review-session applies to both the fix action and the chain.
  if (!form.fixComments && form.thenFixComments) args.push("--then-fix-comments")
  if ((form.fixComments || (!form.fixComments && form.thenFixComments)) && form.useReviewSession)
    args.push("--use-review-session")
  // Headless review runs the harness detached (execvp, never returns),
  // so the CLI can't gate the chain on the exit code. Send --no-tty —
  // no_tty + launch is the only headless combo that returns and chains.
  if (form.runMode === "headless") args.push("--no-tty")
  if (repo) args.push("--repo", repo)
  if (form.depth.trim()) args.push("--depth", form.depth.trim())
  if (form.noStatus) args.push("--no-status")
  if (form.harness.trim()) args.push("--harness", form.harness.trim())
  args.push(...runModeArgs(form.runMode))
  args.push(...modelEffortArgs(form))
  args.push(...extraPromptArgs(form))
  return args
}
/** Build `start` args from the shared form (Launch page + dialog agree). */
export function buildStartArgs(form: StartFormValue): string[] {
  const ref = form.ref.trim()
  const repo = form.repo.trim()
  const args = [ref]
  // Preview/terminal are TTY copy-paste: no -p flag. Headless
  // (--no-tty, auto-approve) only when actually running now.
  if (form.runMode === "headless") args.push("--no-tty")
  if (form.startAction === "plan") args.push("--plan")
  if (repo) args.push("--repo", repo)
  for (const n of form.relatedRepos ?? []) {
    if (n.trim()) args.push("--related-repo", n.trim())
  }
  if (form.depth.trim()) args.push("--depth", form.depth.trim())
  if (form.base.trim()) args.push("--base", form.base.trim())
  if (form.noStatus) args.push("--no-status")
  if (form.harness.trim()) args.push("--harness", form.harness.trim())
  args.push(...runModeArgs(form.runMode))
  args.push(...modelEffortArgs(form))
  args.push(...extraPromptArgs(form))
  return args
}
/** Build `start --register-only` args from the shared form (no AI harness). */
export function buildRegisterArgs(form: StartFormValue): string[] {
  const ref = form.ref.trim()
  const repo = form.repo.trim()
  const args = [ref, "--register-only"]
  if (repo) args.push("--repo", repo)
  for (const n of form.relatedRepos ?? []) {
    if (n.trim()) args.push("--related-repo", n.trim())
  }
  if (form.depth.trim()) args.push("--depth", form.depth.trim())
  if (form.base.trim()) args.push("--base", form.base.trim())
  if (form.noStatus) args.push("--no-status")
  return args
}
/** Confirm-dialog detail rows for a register-only run. */
export function registerFlagList(form: StartFormValue): string {
  const repo = form.repo.trim()
  const related = (form.relatedRepos ?? []).filter((n) => n.trim())
  return [
    "--register-only (no AI harness)",
    repo ? `--repo ${repo}` : "repo: pick a repo",
    related.length ? `--related-repo ${related.join(", ")}` : null,
    `--depth ${form.depth.trim() || "7"}`,
    form.base.trim() ? `--base ${form.base.trim()}` : "base: repo default",
    form.noStatus ? "--no-status" : null,
  ].filter((v): v is string => v !== null).join(", ")
}
 /** Confirm-dialog detail rows for a start run. */
export function startFlagList(form: StartFormValue): string {
  const repo = form.repo.trim()
  const extra = form.extraPrompt.trim()
  const harness = form.harness.trim()
  const related = (form.relatedRepos ?? []).filter((n) => n.trim())
  return [
    form.runMode === "headless" ? "headless (--no-tty)" : form.runMode === "terminal" ? "terminal (--terminal)" : form.runMode === "acp" ? "acp (--acp)" : "tty preview (no --no-tty)",
    form.startAction === "plan" ? "plan (--plan)" : "implement",
    repo ? `--repo ${repo}` : "repo: pick a repo",
    related.length ? `--related-repo ${related.join(", ")}` : null,
    `--depth ${form.depth.trim() || "7"}`,
    form.base.trim() ? `--base ${form.base.trim()}` : "base: repo default",
    harness ? `--harness ${harness}` : null,
    form.model.trim() ? `--model ${form.model.trim()}` : null,
    form.effort.trim() ? `--effort ${form.effort.trim()}` : null,
    form.runMode === "headless" ? "--launch (run the agent now)"
      : form.runMode === "terminal" ? "--terminal (open the agent in the OS terminal)"
      : form.runMode === "acp" ? "--acp (stream structured events to the Run page)"
      : "preview (print command, no run)",
    extra ? `--extra-prompt ${extra}` : null,
  ].filter((v): v is string => v !== null).join(", ")
}

export function useStartForm(initial?: Partial<StartFormValue>) {
  const [form, setForm] = useState<StartFormValue>(() => {
    // Candidate Start dialog mirrors the Launch Start tab's stored prefs
    // (run mode + base + harness); the clicked row's ref still wins via `initial`.
    const stored = loadLaunchPrefs().start
    const seeded: StartFormValue = { ...INITIAL, runMode: stored.runMode, startAction: stored.startAction, base: stored.base, harness: stored.harness, model: stored.model, effort: stored.effort, ...initial }
    // Issue #114: when launched with a repo already known, that repo's saved
    // Start base/action/run-mode win over the legacy slice (case-insensitive,
    // like the prune/filter paths).
    const repoName = (initial?.repo ?? "").trim()
    const saved = repoName ? lookupStartPrefsByRepo(repoName)[1] : undefined
    if (saved) {
      seeded.runMode = saved.runMode
      seeded.startAction = saved.startAction
      seeded.base = saved.base
    }
    return seeded
  })
  function update<K extends keyof StartFormValue>(key: K, value: StartFormValue[K]) {
    if (key === "repo" && typeof value === "string") {
      // Issue #114: picking a repo reloads that repo's saved Start
      // base/action/run-mode (when present) and prunes a stale related
      // selection in the same state update so the writes can't diverge.
      const saved = lookupStartPrefsByRepo(value)[1]
      setForm((f) => ({
        ...f,
        [key]: value,
        relatedRepos: (f.relatedRepos ?? []).filter(
          (n) => n.trim() && n.trim().toLowerCase() !== value.trim().toLowerCase(),
        ),
        ...(saved ? { runMode: saved.runMode, startAction: saved.startAction, base: saved.base } : {}),
      }))
      return
    }
    setForm((f) => ({ ...f, [key]: value }))
  }
  // Issue #114: Start base/action/run-mode stick to the chosen repo.
  useEffect(() => {
    if (form.repo.trim()) {
      saveStartPrefsForRepo(form.repo, { runMode: form.runMode, startAction: form.startAction, base: form.base })
    }
  }, [form.repo, form.runMode, form.startAction, form.base])
  async function prefillRepo(ref: string, field: keyof StartFormValue = "repo") {
    if (!ref.trim()) return
    try {
      const r = await api.defaultRepo(ref.trim())
      if (r.repo) setForm((f) => (f[field] ? f : { ...f, [field]: r.repo }))
    } catch (err) {
      toast.error(errorText(err))
    }
  }
  return { form, setForm, update, prefillRepo }
}
