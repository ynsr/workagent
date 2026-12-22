import { useEffect, useState, type FormEvent } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { useNavigate } from "react-router-dom"
import { toast } from "sonner"
import { ChainEditor, nextStartConfigForRepo, startRepoState, validateChain } from "@/components/ChainEditor"
import { HarnessPicker } from "@/components/HarnessPicker"
import { modelEffortArgs } from "@/lib/harness"
import { buildFlowTemplateDefaultsArgs } from "@/lib/messageRunConfig"
import { chainRunsParallel, runChainOnWorktrees, summarizeExecution } from "@/lib/flowExecution"
import { ActionDialog } from "@/components/LinkDialogs"
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { QuietReveal } from "@/components/ui/motion"
import { errorText } from "@/components/StatusFeedback"
import { queryKeys, useActions, useConfig, useCreateRun, useRepos } from "@/lib/queries"
import { ClipboardPaste, Copy } from "@/components/ui/icon"
import { copyToClipboard, shellJoin } from "@/lib/format"
import { parseFlowRunArgs, parseWorkagentCommand } from "@/lib/runs"
import { api, type FlowStep, type FlowTemplateRow } from "@/lib/api"


function slugifyTemplateLabel(name: string, fallback: string): string {
  return (
    name
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .replace(/_{2,}/g, "_") || fallback
  )
}

/** Launch wizard modal: read-only chain + per-step override editors, confirm
 * fans out one `flow run` per ref (worktree key or issue ref). Shared by the
 * Dashboard FlowsMenu (selected worktrees) and the Launch template picker. */
export function FlowWizard({
  template,
  refs,
  onClose,
  initialSteps,
  initialHarness,
  initialModel,
  initialEffort,
}: {
  template: FlowTemplateRow
  refs: string[]
  onClose: () => void
  initialSteps?: FlowStep[]
  initialHarness?: string
  initialModel?: string
  initialEffort?: string
}) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const createRun = useCreateRun()
  const { data: actionsData } = useActions()
  const { data: reposData } = useRepos()
  const [activeTemplate, setActiveTemplate] = useState<FlowTemplateRow>(template)
  const [targetRefs, setTargetRefs] = useState<string[]>(refs)
  const [working, setWorking] = useState<FlowStep[]>(() =>
    structuredClone(initialSteps ?? template.steps ?? []),
  )
  const [harness, setHarness] = useState(() => initialHarness ?? template.default_harness ?? "")
  const [model, setModel] = useState(() => initialModel ?? template.default_model ?? "")
  const [effort, setEffort] = useState(() => initialEffort ?? template.default_effort ?? "")
  const [saving, setSaving] = useState(false)
  const [saveAsOpen, setSaveAsOpen] = useState(false)
  const [saveAsName, setSaveAsName] = useState("")
  const [saveAsLabel, setSaveAsLabel] = useState("")
  const [saveAsLabelTouched, setSaveAsLabelTouched] = useState(false)
  const [importing, setImporting] = useState(false)
  const [repoTouched, setRepoTouched] = useState(() => Boolean(initialSteps))
  const [detectedRawRepo, setDetectedRawRepo] = useState<string | null>(null)
  const knownActions = (actionsData?.actions ?? []).map((a) => ({ label: a.label, name: a.name }))
  const { data: cfg } = useConfig()
  const sorted = [...targetRefs].sort()
  const singleRef = sorted.length === 1 ? (sorted[0] ?? "") : ""
  const hasStartStep = working.some((s) => s.kind === "start")

  // Auto-detect the repository for a single target ref (issue #312): fetch once
  // per ref and derive the effective repo against reposData without mutating
  // `working` (keeps template Save/Reset clean unless the user edits steps).
  useEffect(() => {
    if (!singleRef || !hasStartStep) {
      setDetectedRawRepo(null)
      return
    }
    let live = true
    api
      .defaultRepo(singleRef)
      .then((res) => {
        if (!live) return
        const raw = (res?.repo ?? "").trim()
        setDetectedRawRepo(raw || null)
      })
      .catch(() => {
        if (live) setDetectedRawRepo(null)
      })
    return () => {
      live = false
    }
  }, [singleRef, hasStartStep])

  const detectedRepo = detectedRawRepo
    ? ((reposData ?? []).find((r) => r.path === detectedRawRepo)?.name ?? detectedRawRepo)
    : ""
  const autoApplyRepo = Boolean(detectedRepo && !repoTouched)
  const effectiveWorking = autoApplyRepo
    ? working.map((step) => {
        if (step.kind !== "start") return step
        const stepCfg = step.config ?? {}
        const cur = typeof stepCfg.repo === "string" ? stepCfg.repo.trim() : ""
        if (cur === detectedRepo) return step
        const rel = Array.isArray(stepCfg.related_repo)
          ? stepCfg.related_repo.map(String)
          : typeof stepCfg.related_repo === "string" && stepCfg.related_repo.trim()
            ? stepCfg.related_repo.split(",").map((p) => p.trim()).filter(Boolean)
            : []
        return {
          ...step,
          config: nextStartConfigForRepo(stepCfg, detectedRepo, rel, []),
        }
      })
    : working

  const chainErrors = validateChain(effectiveWorking, { flowDefaults: { harness, model, effort }, cfg })
  const repoState = startRepoState(effectiveWorking)
  const repoMissing = repoState === "missing"
  const runDisabled = sorted.length === 0 || repoMissing || chainErrors.length > 0
  const stepsDirty = JSON.stringify(working) !== JSON.stringify(activeTemplate.steps ?? [])
  const launchStepsDirty = JSON.stringify(effectiveWorking) !== JSON.stringify(activeTemplate.steps ?? [])
  const harnessDirty =
    harness !== (activeTemplate.default_harness ?? "") ||
    model !== (activeTemplate.default_model ?? "") ||
    effort !== (activeTemplate.default_effort ?? "")
  const dirty = stepsDirty || harnessDirty
  const harnessArgs = [...(harness ? ["--harness", harness] : []), ...modelEffortArgs({ model, effort })]
  const stepArgs = launchStepsDirty ? ["--steps", JSON.stringify(effectiveWorking)] : []
  const flowRunArgs = (ref: string) => ["run", activeTemplate.label, ref, ...harnessArgs, ...stepArgs]
  const cliCommand = `workagent ${shellJoin(["flow", ...flowRunArgs(sorted[0] ?? "ref")])}`

  async function handleCopyCommand() {
    try {
      await copyToClipboard(cliCommand)
      toast.success("Flow command copied")
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleImportClipboard() {
    if (!navigator.clipboard?.readText) {
      toast.error("Clipboard read is not available")
      return
    }
    setImporting(true)
    try {
      const text = (await navigator.clipboard.readText()).trim()
      if (!text) {
        toast.error("Clipboard is empty")
        return
      }
      const parsedCmd = parseWorkagentCommand(text)
      if ("error" in parsedCmd) {
        toast.error(parsedCmd.error)
        return
      }
      if (parsedCmd.command !== "flow") {
        toast.error("Clipboard must contain a `workagent flow run ...` command")
        return
      }
      const parsed = parseFlowRunArgs(parsedCmd.args)
      if (parsed.error) {
        toast.error(parsed.error)
        return
      }
      let nextTemplate = activeTemplate
      if (parsed.templateLabel && parsed.templateLabel !== activeTemplate.label) {
        nextTemplate = await api.flowTemplateDetail(parsed.templateLabel)
        setActiveTemplate(nextTemplate)
      }
      if (parsed.targetRef) {
        setTargetRefs([parsed.targetRef])
      }
      if (parsed.steps) {
        setRepoTouched(true)
        setWorking(structuredClone(parsed.steps))
      } else {
        setRepoTouched(false)
        setWorking(structuredClone(nextTemplate.steps ?? []))
      }
      setHarness(parsed.harness ?? nextTemplate.default_harness ?? "")
      setModel(parsed.model ?? nextTemplate.default_model ?? "")
      setEffort(parsed.effort ?? nextTemplate.default_effort ?? "")
      toast.success(`Imported flow command (${nextTemplate.label})`)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setImporting(false)
    }
  }

  async function persistTemplateDefaults() {
    if (!harnessDirty) return
    try {
      await createRun.mutateAsync({
        command: "flow",
        args: buildFlowTemplateDefaultsArgs(activeTemplate.label, { harness, model, effort }),
        confirm: false,
      })
      if (queryKeys.flowTemplates) void qc.invalidateQueries({ queryKey: queryKeys.flowTemplates })
    } catch (err) {
      toast.error(errorText(err))
    }
  }
  function handleConfirm() {
    const parallel = chainRunsParallel(effectiveWorking)
    const label = activeTemplate.label
    onClose()
    void (async () => {
      await persistTemplateDefaults()
      await runChainOnWorktrees({
      keys: sorted,
      parallel,
      createRun: (key) => createRun.mutateAsync({
        command: "flow",
        args: flowRunArgs(key),
        confirm: true,
      }),
      hooks: {
        onStarted: (key, runId) => {
          toast.success(`Flow ${label} on ${key} started`, {
            action: { label: "View", onClick: () => navigate(`/runs/${runId}`) },
          })
        },
        onSettled: (key, runId) => {
          toast.success(`Flow ${label} on ${key} settled — next worktree starting`, {
            action: { label: "View", onClick: () => navigate(`/runs/${runId}`) },
          })
        },
        onTimeout: (key, runId) => {
          toast.warning(`Flow ${label} on ${key} still running after 60s — next worktree starting`, {
            action: { label: "View", onClick: () => navigate(`/runs/${runId}`) },
          })
        },
        onError: (key, reason) => {
          toast.error(parallel ? errorText(reason) : `${key}: ${errorText(reason)}`)
        },
      },
    })
    })()
  }
  const saveDisabled = saving || chainErrors.length > 0
  async function handleSave() {
    setSaving(true)
    try {
      await createRun.mutateAsync({
        command: "flow",
        args: buildFlowTemplateDefaultsArgs(activeTemplate.label, { steps: working, harness, model, effort }),
        confirm: false,
      })
      if (queryKeys.flowTemplates) void qc.invalidateQueries({ queryKey: queryKeys.flowTemplates })
      toast.success(`Template ${activeTemplate.label} updated`)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setSaving(false)
    }
  }
  function openSaveAs() {
    const defaultName = `${activeTemplate.name} (copy)`
    setSaveAsName(defaultName)
    setSaveAsLabel(slugifyTemplateLabel(defaultName, `${activeTemplate.label}_copy`))
    setSaveAsLabelTouched(false)
    setSaveAsOpen(true)
  }
  async function handleSaveAsSubmit(e: FormEvent) {
    e.preventDefault()
    const trimmedName = saveAsName.trim()
    const trimmedLabel = saveAsLabel.trim()
    if (!trimmedName || !trimmedLabel) return
    setSaving(true)
    try {
      await createRun.mutateAsync({
        command: "flow",
        args: ["template", "add", "--name", trimmedName, "--label", trimmedLabel,
               "--steps", JSON.stringify(working), ...harnessArgs, "--yes"],
        confirm: false,
      })
      if (queryKeys.flowTemplates) void qc.invalidateQueries({ queryKey: queryKeys.flowTemplates })
      toast.success(`Template ${trimmedLabel} created`)
      setSaveAsOpen(false)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setSaving(false)
    }
  }
  function handleWorkingChange(next: FlowStep[]) {
    const effRepos = effectiveWorking.filter((s) => s.kind === "start").map((s) => s.config?.repo)
    const nextRepos = next.filter((s) => s.kind === "start").map((s) => s.config?.repo)
    if (JSON.stringify(effRepos) !== JSON.stringify(nextRepos)) {
      setRepoTouched(true)
      setWorking(next)
      return
    }
    if (autoApplyRepo) {
      let startIdx = 0
      const origStarts = working.filter((s) => s.kind === "start")
      const restored = next.map((step) => {
        if (step.kind !== "start") return step
        const orig = origStarts[startIdx++]
        if (!orig) return step
        const origCfg = orig.config ?? {}
        const nextCfg = { ...(step.config ?? {}) }
        if ("repo" in origCfg) nextCfg.repo = origCfg.repo
        else delete nextCfg.repo
        return { ...step, config: nextCfg }
      })
      setWorking(restored)
      return
    }
    setWorking(next)
  }
  function handleReset() {
    setRepoTouched(true)
    setWorking(structuredClone(activeTemplate.steps ?? []))
    setHarness(activeTemplate.default_harness ?? "")
    setModel(activeTemplate.default_model ?? "")
    setEffort(activeTemplate.default_effort ?? "")
  }

  return (
    <>
    <ActionDialog
      title={`Run flow ${activeTemplate.name}`}
      onClose={onClose}
      description={sorted.length === 1 ? (sorted[0] ?? activeTemplate.label) : `${sorted.length} worktrees: ${sorted.slice(0, 3).join(", ")}${sorted.length > 3 ? ` +${sorted.length - 3} more` : ""}`}
      footer={
        <div className="flex w-full items-center justify-between">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => void handleSave()}
              disabled={saveDisabled || !dirty}
              title={dirty ? "Save edits back to this template" : "No unsaved edits"}
            >
              {saving ? "Saving…" : "Save"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={openSaveAs}
              disabled={saveDisabled}
              title="Save the working chain as a new template"
            >
              Save as
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={handleReset}
              disabled={!dirty}
              title="Discard edits and restore the template chain"
            >
              Reset
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void handleCopyCommand()}
              title={cliCommand}
            >
              <Copy className="size-3.5" aria-hidden /> Copy command
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void handleImportClipboard()}
              disabled={importing}
              title="Paste a `workagent flow run ...` command from clipboard"
            >
              <ClipboardPaste className="size-3.5" aria-hidden /> Paste command
            </Button>
          </div>
          <span className="mx-2 text-muted-foreground" aria-hidden>|</span>
          <Button
            size="sm"
            onClick={() => void handleConfirm()}
            disabled={runDisabled}
            title={repoMissing ? "Select a Repository on the Start step to run" : chainErrors.length > 0 ? chainErrors[0] : undefined}
          >
            {sorted.length > 1 ? `Run on ${sorted.length} worktrees` : "Run flow"}
          </Button>
        </div>
      }
    >
      {repoMissing ? (
        <p className="mb-2 text-[13px] text-destructive" role="alert">
          Repository is required on the Start step — select one below to enable Run flow.
        </p>
      ) : null}
      {sorted.length > 1 ? (
        <p className="mb-2 text-[13px] text-muted-foreground" role="status" data-component="WizardFanOutSummary">
          {(() => {
            const s = summarizeExecution(effectiveWorking)
            const parts: string[] = []
            if (s.parallel > 0) parts.push(`${s.parallel} parallel`)
            if (s.sequential > 0) parts.push(`${s.sequential} sequential`)
            if (s.forced > 0) parts.push(`${s.forced} always-sequential`)
            return s.runsParallel
              ? `Runs on ${sorted.length} worktrees fan out at once (${parts.join(" · ")}).`
              : `Runs on ${sorted.length} worktrees go one worktree at a time (${parts.join(" · ")}).`
          })()}
        </p>
      ) : null}
      <QuietReveal>
        <Accordion type="single" collapsible className="mb-3 rounded-md border border-border/70 px-3">
          <AccordionItem value="more-options">
            <AccordionTrigger
              summary={[harness, model, effort].filter(Boolean).join(" · ") || "Template default"}
            >
              More options
            </AccordionTrigger>
            <AccordionContent className="grid gap-2 pt-2">
              <HarnessPicker
                idPrefix="flow-wizard"
                harness={harness}
                model={model}
                effort={effort}
                onHarnessChange={(v) => { setHarness(v); setModel(""); setEffort("") }}
                onModelChange={setModel}
                onEffortChange={setEffort}
                allowDefault
                defaultLabel="Use template / default"
              />
              <p className="text-[13px] text-muted-foreground">
                Edits apply to this run unless saved.
              </p>
            </AccordionContent>
          </AccordionItem>
        </Accordion>
        <ChainEditor
          mode="edit"
          steps={effectiveWorking}
          onChange={handleWorkingChange}
          knownActions={knownActions}
          showExecutionMode={sorted.length > 1}
          flowDefaults={{ harness, model, effort }}
        />
      </QuietReveal>
    </ActionDialog>
    {saveAsOpen ? (
      <ActionDialog
        title="Save as template"
        description="Create a new flow template from this chain."
        busy={saving}
        onClose={() => setSaveAsOpen(false)}
        footer={
          <Button
            type="submit"
            form="flow-save-as-form"
            size="sm"
            disabled={saving || !saveAsName.trim() || !saveAsLabel.trim()}
          >
            {saving ? "Saving…" : "Save template"}
          </Button>
        }
      >
        <form id="flow-save-as-form" onSubmit={(e) => void handleSaveAsSubmit(e)} className="grid gap-3">
          <div className="grid gap-1.5">
            <Label htmlFor="save-as-name">Template name</Label>
            <Input
              id="save-as-name"
              autoFocus
              value={saveAsName}
              onChange={(e) => {
                const next = e.target.value
                setSaveAsName(next)
                if (!saveAsLabelTouched) {
                  setSaveAsLabel(slugifyTemplateLabel(next, `${activeTemplate.label}_copy`))
                }
              }}
              disabled={saving}
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="save-as-label">Template label</Label>
            <Input
              id="save-as-label"
              className="font-mono"
              value={saveAsLabel}
              onChange={(e) => {
                setSaveAsLabelTouched(true)
                setSaveAsLabel(e.target.value)
              }}
              disabled={saving}
            />
          </div>
        </form>
      </ActionDialog>
    ) : null}
    </>
  )
}
