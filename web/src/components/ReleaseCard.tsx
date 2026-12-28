import { useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { AlertCircle, Download, RefreshCw, Rocket, RotateCcw, Wrench } from "@/components/ui/icon"
import { toast } from "sonner"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { CiBadge } from "@/components/StateBadge"
import { EmptyState, ErrorState, RefreshOverlay, errorText } from "@/components/StatusFeedback"
import { queryKeys, useCreateRun, useRepos, useReleaseStatus, useReleaseStatuses } from "@/lib/queries"
import { useConfirmedRun } from "@/components/RunActions"
import { ActionDialog } from "@/components/LinkDialogs"
import { HarnessPicker } from "@/components/HarnessPicker"
import { RunModeSelect } from "@/components/StartForm"
import type { RunMode } from "@/lib/launchConfig"
import { extraPromptArgs } from "@/lib/launchConfig"
import { modelEffortArgs } from "@/lib/harness"
import { api, type ReleaseStatus, type Repo } from "@/lib/api"
import { ReleaseButton } from "@/components/ReleaseButton"
import { RollbackDialog } from "@/components/RollbackDialog"
import { FieldHelp } from "@/components/FieldHelp"

/** Blinking green dot while a release holds the repo's lock. */
export function ReleasingDot({ repo }: { repo: string }) {
  const { data } = useReleaseStatus(repo)
  if (!data?.releasing) return null
  return (
    <span
      aria-label={`Release running for ${repo}`}
      title={`Release running for ${repo}`}
      className="size-2 shrink-0 animate-pulse rounded-full bg-emerald-500"
    />
  )
}

function relativeFetchMs(iso: string | null | undefined): string {
  if (!iso) return "—"
  const ms = Date.parse(iso)
  if (Number.isNaN(ms)) return "—"
  const diff = Date.now() - ms
  if (diff < 10_000) return "just now"
  const s = Math.floor(diff / 1000)
  if (s < 60) return `${s}s ago`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ago`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ago`
  const d = Math.floor(h / 24)
  if (d < 7) return `${d}d ago`
  return new Date(ms).toLocaleString()
}

export function ReleaseCard({ repoFilter = "" }: { repoFilter?: string } = {}) {
  const qc = useQueryClient()
  const { data: repos, isPending, isError } = useRepos()
  const [refreshing, setRefreshing] = useState(false)
  const allBranched = (repos ?? []).filter((r) => r.release_branch)
  const branched = repoFilter ? allBranched.filter((r) => r.name === repoFilter) : allBranched
  const branchedNames = branched.map((r) => r.name)
  const releaseQueries = useReleaseStatuses(branchedNames)
  const anyFetching = refreshing || (Array.isArray(releaseQueries) && releaseQueries.some((q) => q?.isFetching))

  async function handleRefresh() {
    if (!branchedNames.length) return
    setRefreshing(true)
    try {
      await Promise.all([
        api.refreshCache("release_diff_cache"),
        api.refreshCache("release_caps"),
      ])
      void qc.invalidateQueries({ queryKey: queryKeys.caches })
      toast.success("Release status refresh queued")
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setRefreshing(false)
    }
  }
  if (isPending && !repos) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Release</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground">Loading…</p>
        </CardContent>
      </Card>
    )
  }
  if (isError && !repos) {
    return <ErrorState error={isError} onRetry={() => window.location.reload()} />
  }
  if (!repos || repos.length === 0) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Release</CardTitle>
        </CardHeader>
        <CardContent>
          <EmptyState
            icon={<Rocket aria-hidden />}
            title="No repos registered"
            description="Register a repo with a release branch to enable releases."
          />
        </CardContent>
      </Card>
    )
  }
  if (branched.length === 0) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Ready to release</CardTitle>
          <CardDescription>
            {repoFilter
              ? `Release status for ${repoFilter}.`
              : "No registered repo has a release branch yet."}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <EmptyState
            icon={<Rocket aria-hidden />}
            title={repoFilter ? "No release branch" : "No release branches"}
            description={
              repoFilter
                ? `${repoFilter} has no release branch configured.`
                : "Set one via repo update NAME --release-branch X."
            }
          />
        </CardContent>
      </Card>
    )
  }
  return (
    <Card className="relative">
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle>
              Ready to release <ReleaseReadyCount names={branchedNames} />
            </CardTitle>
            <CardDescription>
              Repos with commits on the default branch ahead of the release branch.
            </CardDescription>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void handleRefresh()}
            disabled={anyFetching}
          >
            <RefreshCw className={anyFetching ? "animate-spin" : undefined} aria-hidden />
            Refresh
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {branched.map((r) => (
          <ReleaseRow key={r.name} repo={r} />
        ))}
      </CardContent>
      {anyFetching ? <RefreshOverlay label="Checking repos…" /> : null}
    </Card>
  )
}

function ReleaseReadyCount({ names }: { names: string[] }) {
  const statuses = useReleaseStatuses(names)
  const n = statuses.filter((s) => s.data?.releasable).length
  return n ? <span>({n})</span> : null
}

function ReleaseRow({ repo }: { repo: Repo }) {
  const name = repo.name
  const { data, isPending, isError } = useReleaseStatus(name)
  const createRun = useCreateRun()
  const qc = useQueryClient()
  const [fixOpen, setFixOpen] = useState(false)
  const [rollbackOpen, setRollbackOpen] = useState(false)
  const [pulling, setPulling] = useState(false)
  if (isPending && !data) {
    return (
      <div className="flex items-center justify-between rounded-lg border p-3">
        <span className="font-medium">{name}</span>
        <span className="text-sm text-muted-foreground">Checking…</span>
      </div>
    )
  }
  if (isError && !data) {
    return (
      <div className="flex items-center justify-between rounded-lg border p-3">
        <span className="font-medium">{name}</span>
        <span className="text-sm text-destructive">Failed to load</span>
      </div>
    )
  }
  if (!data?.releasable) {
    return (
      <div className="relative flex items-center justify-between gap-3 rounded-lg border p-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="font-medium">{name}</span>
            <ReleasingDot repo={name} />
          </div>
          <p className="mt-0.5 truncate font-mono text-xs text-muted-foreground">
            {data?.release_branch || repo.release_branch || "release"} · up to date
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          aria-label={`Rollback ${name}`}
          onClick={() => setRollbackOpen(true)}
        >
          <RotateCcw aria-hidden /> Rollback
        </Button>
        {rollbackOpen ? <RollbackDialog repo={repo} onClose={() => setRollbackOpen(false)} /> : null}
      </div>
    )
  }
  const dirtyFiles = data.dirty_files ?? []
  const isDirty = Boolean(data.dirty || dirtyFiles.length > 0)
  const isBehind = (data.behind ?? 0) > 0
  const defaultCiFailed = data.default_ci === "failure"
  const releaseCiFailed = data.release_ci === "failure"
  const ciFailed = defaultCiFailed || releaseCiFailed || data.ci === "failure"
  const ciFailDetail = defaultCiFailed && releaseCiFailed
    ? `${data.default_branch} and ${data.release_branch} CI are failing`
    : defaultCiFailed
      ? `${data.default_branch} CI is failing`
      : releaseCiFailed
        ? `${data.release_branch} CI is failing`
        : "branch CI is failing"
  const fixLabel = isBehind ? "Fix default" : "Fix CI"
  const fixTitle = isBehind && ciFailed
    ? `Default is ${data.behind} behind ${data.release_branch} and ${ciFailDetail}`
    : isBehind
      ? `Default is ${data.behind} behind ${data.release_branch}`
      : defaultCiFailed || releaseCiFailed
        ? ciFailDetail
        : "Branch CI is failing"
  const dirtyTooltip = dirtyFiles.length > 0
    ? `Cannot pull: uncommitted changes in ${data.repo} (${dirtyFiles.slice(0, 5).join(", ")}${dirtyFiles.length > 5 ? `, +${dirtyFiles.length - 5} more` : ""})`
    : `Cannot pull: local repo ${data.repo} has uncommitted changes`

  async function handlePull() {
    if (!data || isDirty || pulling) return
    setPulling(true)
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["pull", data.repo],
        confirm: false,
      })
      const deadline = Date.now() + 60_000
      let run = await api.run(run_id)
      while (run.state === "running" && Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 400))
        run = await api.run(run_id)
      }
      if (run.state === "succeeded") {
        const switched = run.lines
          ?.map((l) => l.text.match(/^switched_from:\s*(\S+)\s*$/)?.[1])
          .find(Boolean)
        toast.success(
          switched
            ? `Pulled ${data.repo} from remote (switched from ${switched} to ${data.default_branch})`
            : `Pulled ${data.repo} from remote`,
        )
        void qc.invalidateQueries({ queryKey: queryKeys.release(data.repo) })
        void qc.invalidateQueries({ queryKey: queryKeys.repos })
      } else if (run.state === "running") {
        toast.info(`Pull still running for ${data.repo}`)
      } else {
        const lastLine = run.lines?.map((l) => l.text).filter(Boolean).at(-1)
        toast.error(lastLine ? `Pull failed for ${data.repo}: ${lastLine}` : `Pull failed for ${data.repo}`)
      }
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setPulling(false)
    }
  }

  return (
    <div className="relative flex items-center justify-between gap-3 rounded-lg border p-3">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="font-medium">{data.repo}</span>
          <ReleasingDot repo={data.repo} />
          {data.ci && data.ci !== "not_started" ? (
            <CiBadge ci={data.ci} ciUrl={data.ci_url || undefined} />
          ) : null}
        </div>
        <p className="mt-0.5 truncate font-mono text-xs text-muted-foreground">
          {data.default_branch} → {data.release_branch} · {data.diff_count} commit
          {data.diff_count === 1 ? "" : "s"} ahead
          {data.stale ? " · stale" : ""}
        </p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {data.fetched_at ? `Checked ${relativeFetchMs(data.fetched_at)}` : ""}
        </p>
      </div>
      <span className="inline-flex items-center gap-1">
        {data.has_remote_diff !== false ? (
          <span title={isDirty ? dirtyTooltip : `Pull remote changes into local ${data.repo}`}>
            <Button
              variant="ghost"
              size="sm"
              aria-label={`Pull ${data.repo} from remote`}
              title={isDirty ? dirtyTooltip : `Pull remote changes into local ${data.repo}`}
              disabled={isDirty || pulling}
              onClick={() => void handlePull()}
              className="text-muted-foreground hover:bg-primary/10 hover:text-primary disabled:opacity-50"
            >
              <Download aria-hidden />
              {pulling ? "Pulling…" : "Pull"}
              {isDirty ? <AlertCircle aria-hidden className="text-amber-500" /> : null}
            </Button>
          </span>
        ) : null}
        {isBehind || ciFailed ? (
          <Button
            variant="ghost"
            size="sm"
            aria-label={isBehind ? `Fix default branch for ${data.repo}` : `Fix CI for ${data.repo}`}
            title={fixTitle}
            onClick={() => setFixOpen(true)}
            className="text-muted-foreground hover:bg-primary/10 hover:text-primary"
          >
            <Wrench aria-hidden /> {fixLabel}
          </Button>
        ) : null}
        <Button
          variant="outline"
          size="sm"
          aria-label={`Rollback ${data.repo}`}
          onClick={() => setRollbackOpen(true)}
        >
          <RotateCcw aria-hidden /> Rollback
        </Button>
        <ReleaseButton repo={data.repo} />
      </span>
      {fixOpen ? <FixDefaultDialog status={data} onClose={() => setFixOpen(false)} /> : null}
      {rollbackOpen ? <RollbackDialog repo={repo} onClose={() => setRollbackOpen(false)} /> : null}
    </div>
  )
}
type FixAction = "rebase" | "ci" | "both"

const FIX_ACTION_OPTIONS: readonly { value: FixAction; label: string; hint: string }[] = [
  { value: "both", label: "Both", hint: "--action both — rebase onto release, then fix CI" },
  { value: "rebase", label: "Rebase", hint: "--action rebase — rebase default onto release" },
  { value: "ci", label: "CI", hint: "--action ci — fix the failing branch CI (default and/or release)" },
]

/** Fix-default dialog: rebase default onto release and/or fix failing branch CI via the harness. */
export function FixDefaultDialog({ status, onClose }: { status: ReleaseStatus; onClose: () => void }) {
  const runConfirmed = useConfirmedRun()
  const [action, setAction] = useState<FixAction>((status.behind ?? 0) > 0 ? "both" : "ci")
  const [runMode, setRunMode] = useState<RunMode>("headless")
  const [harness, setHarness] = useState("")
  const [model, setModel] = useState("")
  const [effort, setEffort] = useState("")
  const [extra, setExtra] = useState("")
  const touchesRebase = action !== "ci"
  const actionLabel = touchesRebase ? "Fix default" : "Fix CI"
  async function handleFix() {
    // fix-default takes --run-mode (preview|headless|acp|terminal), not the
    // --launch/--terminal/--acp pair start/review use (all rejected here).
    const args = [
      "fix-default",
      status.repo,
      "--action",
      action,
      "--run-mode",
      runMode,
      ...(harness ? ["--harness", harness] : []),
      ...modelEffortArgs({ model, effort }),
    ]
    const trimmed = extra.trim()
    if (trimmed) args.push(...extraPromptArgs({ extraPrompt: trimmed }))
    onClose()
    await runConfirmed({
      action: "release",
      title: `${actionLabel} for ${status.repo}`,
      description: touchesRebase
        ? `Rebases ${status.default_branch} onto ${status.release_branch} (force-push — rewrites origin/${status.default_branch}) and/or fixes failing branch CI via the harness.`
        : `Fixes the failing branch CI (default and/or release) via the harness.`,
      warning: touchesRebase
        ? `Rebasing rewrites origin/${status.default_branch} and requires a force-push.`
        : undefined,
      confirmLabel: actionLabel,
      details: [
        { label: "Repo", value: status.repo, mono: true },
        { label: "Default", value: status.default_branch, mono: true },
        { label: "Release", value: status.release_branch, mono: true },
        { label: "Action", value: action, mono: true },
        { label: "Run mode", value: runMode, mono: true },
        ...(harness ? [{ label: "Harness", value: harness, mono: true }] : []),
        ...(model ? [{ label: "Model", value: model, mono: true }] : []),
        ...(effort ? [{ label: "Effort", value: effort, mono: true }] : []),
      ],
      command: "release",
      args,
      successLabel: "started",
    })
  }
  return (
    <ActionDialog
      title={`${actionLabel} for ${status.repo}`}
      description={
        touchesRebase
          ? `Rebase ${status.default_branch} onto ${status.release_branch} (force-push — rewrites the default branch) and/or fix failing branch CI.`
          : `Fix the failing branch CI (default and/or release).`
      }
      onClose={onClose}
      footer={
        <Button type="button" onClick={() => void handleFix()}>
          <Wrench aria-hidden /> {actionLabel}
        </Button>
      }
    >
      <div className="grid gap-1">
        <Label>
          <FieldHelp
            label="Action"
            flag="--action rebase|ci|both"
            description="Rebase default onto release, fix its failing CI, or both."
          />
        </Label>
        <div
          role="radiogroup"
          aria-label="Fix-default action"
          className="flex w-fit divide-x overflow-hidden rounded-md border text-sm"
        >
          {FIX_ACTION_OPTIONS.map((opt) => (
            <Button variant="ghost"
              key={opt.value}
              type="button"
              id={`fix-default-action-${opt.value}`}
              role="radio"
              aria-checked={action === opt.value}
              title={opt.hint}
              onClick={() => setAction(opt.value)}
              className={action === opt.value
                ? "bg-primary px-3 py-1.5 font-medium text-primary-foreground"
                : "bg-transparent px-3 py-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"}
            >
              {opt.label}
            </Button>
          ))}
        </div>
      </div>
      <RunModeSelect idPrefix="fix-default" value={runMode} onChange={setRunMode} harness={harness} />
      <HarnessPicker
        idPrefix="fix-default"
        harness={harness}
        model={model}
        effort={effort}
        onHarnessChange={(v) => { setHarness(v); setModel(""); setEffort("") }}
        onModelChange={setModel}
        onEffortChange={setEffort}
        allowDefault
      />
      <div className="grid gap-2">
        <Label htmlFor="fix-default-extra">
          <FieldHelp
            label="Extra prompt"
            flag="--extra-prompt"
            description="Extra instructions appended to the fix-default harness prompt."
          />
        </Label>
        <Input
          id="fix-default-extra"
          value={extra}
          onChange={(e) => setExtra(e.target.value)}
          placeholder="Optional extra instructions for the agent"
        />
      </div>
    </ActionDialog>
  )
}
