import { useEffect, useMemo, useState } from "react"
import { useNavigate, useSearchParams } from "react-router-dom"
import { toast } from "sonner"
import { PageHeader } from "@/components/PageHeader"
import { HarnessPicker } from "@/components/HarnessPicker"
import { ProdtestActionSelect, RunModeSelect } from "@/components/StartForm"
import { SearchableSelect } from "@/components/SearchableSelect"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { FieldHelp } from "@/components/FieldHelp"
import { Label } from "@/components/ui/label"
import { Input } from "@/components/ui/input"
import { useConfirm } from "@/lib/confirm"
import { errorText } from "@/components/StatusFeedback"
import { useActiveRepo } from "@/lib/activeRepo"
import { useCreateRun, useLinks, useRepos } from "@/lib/queries"
import { api } from "@/lib/api"
import type { LaunchForm, ProdtestAction, RunMode } from "@/lib/launchConfig"
import { extraPromptArgs, runModeArgs } from "@/lib/launchConfig"
import { modelEffortArgs } from "@/lib/harness"
import { loadLaunchPrefs, saveLaunchPrefs } from "@/lib/launchPrefs"


/** Standalone Prod Test launch (moved off the Launch page's Prodtest tab, issue #50). */
export function ProdtestLaunch({ embedded = false }: { embedded?: boolean } = {}) {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const confirm = useConfirm()
  const createRun = useCreateRun()
  const { data: links } = useLinks()
  const { data: repos } = useRepos()
  const { activeRepo } = useActiveRepo()
  const refParam = params.get("ref") ?? ""
  const actionParam = params.get("prodtestAction")

  const [form, setForm] = useState<Pick<LaunchForm, "ref" | "repo" | "runMode" | "prodtestAction" | "extraPrompt" | "harness" | "model" | "effort">>(() => {
    const stored = loadLaunchPrefs()
    return {
      ref: refParam,
      repo: params.get("repo") ?? (activeRepo && activeRepo !== "(other)" ? activeRepo : ""),
      runMode: stored.prodtest.runMode as RunMode,
      prodtestAction: (actionParam === "plan" ? "plan" : stored.prodtest.prodtestAction) as ProdtestAction,
      extraPrompt: "",
      harness: stored.prodtest.harness,
      model: stored.prodtest.model,
      effort: stored.prodtest.effort,
    }
  })
  const [submitting, setSubmitting] = useState(false)
  const [prefillChecked, setPrefillChecked] = useState(false)
  const [runScope, setRunScope] = useState<"issue" | "release">(() => (params.get("repo") ? "release" : "issue"))
  const [deployTimeout, setDeployTimeout] = useState("20m")
  const [skipVersionGate, setSkipVersionGate] = useState(false)
  const [skipPlanBinding, setSkipPlanBinding] = useState(false)

  function update<K extends keyof typeof form>(key: K, value: (typeof form)[K]) {
    setForm((f) => ({ ...f, [key]: value }))
  }

  useEffect(() => {
    saveLaunchPrefs({ ...loadLaunchPrefs(), prodtest: { runMode: form.runMode, prodtestAction: form.prodtestAction, harness: form.harness, model: form.model, effort: form.effort } })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form.runMode, form.prodtestAction, form.harness])

  useEffect(() => {
    if (prefillChecked || !refParam || !links) return
    setPrefillChecked(true)
    const entry = links.worktrees[refParam]
    if (entry?.repo) {
      setForm((f) => (f.repo ? f : { ...f, repo: entry.repo as string }))
    } else {
      api.defaultRepo(refParam).then(
        (r) => {
          if (r.repo) setForm((f) => (f.repo ? f : { ...f, repo: r.repo }))
        },
        () => {},
      )
    }
  }, [prefillChecked, refParam, links])

  const refValue = form.ref.trim()
  const repoValue = form.repo.trim()
  const isReleaseRun = form.prodtestAction === "run" && runScope === "release"
  const canSubmit = isReleaseRun ? Boolean(repoValue) : Boolean(refValue)
  const repoNames = useMemo(() => (repos ?? []).map((r) => r.name), [repos])
  const worktreeKeys = useMemo(() => {
    const keys = Object.keys(links?.worktrees ?? {})
    keys.sort()
    return keys
  }, [links])

  function buildArgs(): string[] {
    const args = isReleaseRun
      ? ["run", "--repo", repoValue]
      : [form.prodtestAction, refValue]
    if (isReleaseRun && deployTimeout.trim() && deployTimeout.trim() !== "20m") {
      args.push("--deploy-timeout", deployTimeout.trim())
    }
    if (form.prodtestAction === "run" && skipVersionGate) {
      args.push("--skip-version-gate")
    }
    if (form.prodtestAction === "run" && skipPlanBinding) {
      args.push("--skip-plan-binding")
    }
    if (form.harness.trim()) args.push("--harness", form.harness.trim())
    args.push(...runModeArgs(form.runMode))
    if (form.runMode === "headless") args.push("--no-tty")
    args.push(...modelEffortArgs(form))
    if (form.extraPrompt.trim()) args.push(...extraPromptArgs(form))
    return args
  }

  async function handleSubmit() {
    if (!canSubmit) return
    const ok = await confirm({
      action: "prodtest",
      title: isReleaseRun
        ? `Validate release prodtests for ${repoValue}`
        : `Launch prodtest ${form.prodtestAction}`,
      description:
        form.prodtestAction === "plan"
          ? "Generates the prodtest plan for the issue."
          : isReleaseRun
            ? "Verifies the release pipeline and deployed version, then runs all matching feature prodtest plans sequentially."
            : "Runs the stored prodtest plan in an ephemeral read-only checkout at its release SHA (non-TTY).",
      confirmLabel: "Launch",
      details: [
        isReleaseRun
          ? { label: "Repo", value: repoValue, mono: true }
          : { label: "Ref", value: refValue, mono: true },
        { label: "Flags", value: buildArgs().join(" ") },
      ],
    })
    if (!ok) return
    setSubmitting(true)
    try {
      const { run_id } = await createRun.mutateAsync({ command: "prodtest", args: buildArgs(), confirm: true })
      toast.success("Prodtest launched", { action: { label: "View", onClick: () => navigate(`/runs/${run_id}`) } })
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
          title="Prodtest Launch"
          description="Plan or run a post-release production test."
          actions={null}
        />
      )}
      <Card className={embedded ? "border-0 shadow-none" : "mx-auto max-w-2xl"}>
        <CardHeader>
          <CardTitle>Plan or run the prodtest</CardTitle>
          <CardDescription>Issue key, OWNER/REPO#22, or a worktree ref — generate the plan or run it at its release SHA.</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-5">
          {form.prodtestAction === "run" ? (
            <div className="flex items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant={runScope === "issue" ? "default" : "outline"}
                onClick={() => setRunScope("issue")}
              >
                Single issue
              </Button>
              <Button
                type="button"
                size="sm"
                variant={runScope === "release" ? "default" : "outline"}
                onClick={() => setRunScope("release")}
              >
                Release (all plans for repo)
              </Button>
            </div>
          ) : null}
          {!isReleaseRun ? (
            <div className="grid gap-2">
              <Label htmlFor="ptl-ref">Issue ref</Label>
              <SearchableSelect
                id="ptl-ref"
                value={form.ref}
                options={worktreeKeys}
                onChange={(v) => update("ref", v.trim())}
                placeholder="Pick a linked worktree, or type IPG-932 / OWNER/REPO#22…"
                allowCustom
              />
              <p className="text-xs text-muted-foreground">
                Pick a current worktree or type any ref; free text is kept.
              </p>
            </div>
          ) : null}
          <div className="grid gap-2">
            <Label htmlFor="ptl-repo">
              <FieldHelp
                label={isReleaseRun ? "Repository (required)" : "Repository"}
                flag="--repo"
                description={
                  isReleaseRun
                    ? "Server-deployed repository with a configured release branch."
                    : "Registered name, local path, or clone URL. Optional — the CLI resolves from the linked worktree or tracker."
                }
              />
            </Label>
            <SearchableSelect
              value={form.repo}
              options={repoNames}
              onChange={(v) => update("repo", v)}
              placeholder={isReleaseRun ? "Select a repo…" : "Select a repo… (optional)"}
              allowCustom
            />
          </div>
          {form.prodtestAction === "run" ? (
            <div className="grid gap-3">
              {isReleaseRun ? (
                <div className="grid gap-1.5 sm:max-w-xs">
                  <Label htmlFor="ptl-deploy-timeout">Deploy timeout</Label>
                  <Input
                    id="ptl-deploy-timeout"
                    value={deployTimeout}
                    onChange={(e) => setDeployTimeout(e.target.value)}
                    placeholder="20m"
                  />
                </div>
              ) : null}
              <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={skipVersionGate}
                    onChange={(e) => setSkipVersionGate(e.target.checked)}
                    className="size-4 accent-current"
                  />
                  Skip deployed version gate
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={skipPlanBinding}
                    onChange={(e) => setSkipPlanBinding(e.target.checked)}
                    className="size-4 accent-current"
                  />
                  Skip plan/release binding check
                </label>
              </div>
            </div>
          ) : null}
          <div className="flex flex-wrap gap-x-6 gap-y-3">
            <RunModeSelect idPrefix="ptl" value={form.runMode} onChange={(v) => update("runMode", v)} harness={form.harness} />
            <ProdtestActionSelect idPrefix="ptl" value={form.prodtestAction} onChange={(v) => update("prodtestAction", v)} />
            <HarnessPicker
              idPrefix="ptl"
              harness={form.harness}
              model={form.model}
              effort={form.effort}
              onHarnessChange={(v) => { update("harness", v); update("model", ""); update("effort", "") }}
              onModelChange={(v) => update("model", v)}
              onEffortChange={(v) => update("effort", v)}
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="ptl-extra-prompt">
              <FieldHelp label="Extra prompt" flag="--extra-prompt" description="Appended to the agent prompt (free text)." />
            </Label>
            <Input
              id="ptl-extra-prompt"
              value={form.extraPrompt}
              onChange={(e) => update("extraPrompt", e.target.value)}
              placeholder="optional extra instructions"
              autoComplete="off"
              spellCheck={false}
            />
          </div>
          <div className="flex gap-2">
            <Button
              onClick={() => void handleSubmit()}
              disabled={submitting || !canSubmit}
              title={
                form.prodtestAction === "plan"
                  ? "Generates the prodtest plan for this ref via the harness agent (prodtest plan REF)"
                  : isReleaseRun
                    ? "Verifies release deployment and runs all matching prodtest plans (prodtest run --repo REPO)"
                    : "Runs the stored prodtest plan for this ref at its release SHA (prodtest run REF)"
              }
            >
              {submitting ? "Launching…" : isReleaseRun ? "Run release prodtests" : `${form.prodtestAction === "plan" ? "Plan" : "Run"} prodtest`}
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
