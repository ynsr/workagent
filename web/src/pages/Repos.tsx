import { Fragment, useRef, useState } from "react"
import { useNavigate } from "react-router-dom"
import { toast } from "sonner"
import { ChevronDown, ChevronRight, FolderGit2, Plus, RotateCcw, Settings2, Trash2 } from "@/components/ui/icon"
import { ActivityList } from "@/components/ActivityList"
import { CopyCell } from "@/components/CopyCell"
import { OverlayButtonsDialog } from "@/components/OverlayButtonsDialog"
import { PageHeader } from "@/components/PageHeader"
import { InstallButton } from "@/components/InstallButton"
import { ReleaseButton } from "@/components/ReleaseButton"
import { RollbackDialog } from "@/components/RollbackDialog"
import { ReleasingDot } from "@/components/ReleaseCard"
import {
  EmptyState,
  ErrorState,
  RefreshOverlay,
  TableSkeleton,
  errorText,
} from "@/components/StatusFeedback"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { CheckRow } from "@/components/FieldHelp"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Badge } from "@/components/ui/badge"
import { useConfirm } from "@/lib/confirm"
import { getVerbose } from "@/lib/settings"
import { useActions, useCreateRun, useFlowTemplates, useRepos } from "@/lib/queries"
import type { Repo } from "@/lib/api"

export function Repos() {
  const navigate = useNavigate()
  const confirm = useConfirm()
  const createRun = useCreateRun()
  const { data: repos, isPending, isFetching, isError, error, refetch } = useRepos()

  const [name, setName] = useState("")
  const [path, setPath] = useState("")
  const [tracker, setTracker] = useState("")
  const [fetchEnabled, setFetchEnabled] = useState(true)
  const [releaseBranch, setReleaseBranch] = useState("")
  const [preRelease, setPreRelease] = useState("")
  const [preReleaseTouched, setPreReleaseTouched] = useState(false)
  const [installCmd, setInstallCmd] = useState("")
  const [installCmdTouched, setInstallCmdTouched] = useState(false)
  const [releaseCmd, setReleaseCmd] = useState("")
  const [releaseCmdTouched, setReleaseCmdTouched] = useState(false)
  const [detecting, setDetecting] = useState(false)
  const [removeForce, setRemoveForce] = useState(false)
  const [adding, setAdding] = useState(false)
  const [trackerError, setTrackerError] = useState("")
  const [overlayRepo, setOverlayRepo] = useState<Repo | null>(null)
  const [rollbackRepo, setRollbackRepo] = useState<Repo | null>(null)
  const [togglingWatcher, setTogglingWatcher] = useState<string | null>(null)
  const [expandedRepos, setExpandedRepos] = useState<Record<string, boolean>>({})
  function toggleRepoExpanded(repoName: string) {
    setExpandedRepos((prev) => ({ ...prev, [repoName]: !prev[repoName] }))
  }
  const { data: flowData } = useFlowTemplates()
  const { data: actionData } = useActions()
  const editDefaultRef = useRef("")
  const editReleaseRef = useRef("")
  const editPreReleaseRef = useRef("")
  const editInstallRef = useRef("")
  const editReleaseCmdRef = useRef("")
  const editCiIgnoreRef = useRef("")
  const editRollbackVarRef = useRef("")
  const editRollbackWorkflowRef = useRef("")
  const editRollbackKindRef = useRef("tags")

  async function handlePathBlur() {
    if (!path.trim()) return
    const wantPre = !preReleaseTouched && !preRelease
    const wantInstall = !installCmdTouched && !installCmd
    const wantRelease = !releaseCmdTouched && !releaseCmd
    if (!wantPre && !wantInstall && !wantRelease) return
    setDetecting(true)
    try {
      const res = await fetch(`/api/repos/detect?path=${encodeURIComponent(path.trim())}`)
      if (!res.ok) return
      const data = (await res.json()) as { "pre-release"?: string | null; install?: string | null; release?: string | null }
      if (wantPre && data["pre-release"]) setPreRelease(data["pre-release"])
      if (wantInstall && data.install) setInstallCmd(data.install)
      if (wantRelease && data.release) setReleaseCmd(data.release)
    } catch {
      /* detection is best-effort; the field stays user-editable */
    } finally {
      setDetecting(false)
    }
  }

  async function handleAdd() {
    if (!name.trim() || !path.trim()) return
    if (!tracker.trim()) {
      setTrackerError("Tracker is required (e.g. IPG or github:OWNER/REPO).")
      return
    }
    setTrackerError("")
    setAdding(true)
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["add", "--name", name.trim(), "--path", path.trim(), "--tracker", tracker.trim(),
          ...(fetchEnabled ? [] : ["--no-fetch"]),
          ...(releaseBranch.trim() ? ["--release-branch", releaseBranch.trim()] : []),
          ...(preRelease.trim() ? ["--pre-release", preRelease.trim()] : []),
          ...(installCmd.trim() ? ["--install-cmd", installCmd.trim()] : []),
          ...(releaseCmd.trim() ? ["--release-cmd", releaseCmd.trim()] : [])],
      })
      toast.success("Repo add started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
      setName("")
      setPath("")
      setTracker("")
      setFetchEnabled(true)
      setReleaseBranch("")
      setPreRelease("")
      setPreReleaseTouched(false)
      setInstallCmd("")
      setInstallCmdTouched(false)
      setReleaseCmd("")
      setReleaseCmdTouched(false)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setAdding(false)
    }
  }

  async function handleToggleWatcher(
    repo: Repo,
    field: "auto_fix_ci" | "auto_fix_reviews",
    next: boolean,
  ) {
    const toggleKey = `${repo.name}:${field}`
    if (togglingWatcher) return
    const flag = field === "auto_fix_ci"
      ? (next ? "--auto-fix-ci" : "--no-auto-fix-ci")
      : (next ? "--auto-fix-reviews" : "--no-auto-fix-reviews")
    setTogglingWatcher(toggleKey)
    try {
      await createRun.mutateAsync({
        command: "repo",
        args: ["update", repo.name, flag],
      })
      toast.success(`${repo.name}: ${field === "auto_fix_ci" ? "Auto-fix CI" : "Auto-fix reviews"} ${next ? "enabled" : "disabled"}`)
      void refetch()
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setTogglingWatcher(null)
    }
  }
  async function handleEditBranches(repo: Repo) {
    const ok = await confirm({
      title: `Edit branches for ${repo.name}`,
      description: "Updates the repo's default/release branches (empty release = no release support).",
      confirmLabel: "Update branches",
      details: [
        { label: "Default", value: repo.default_branch || "—", mono: true },
        { label: "Release", value: repo.release_branch || "—", mono: true },
      ],
      extras: (
        <BranchEditFields
          initialDefault={repo.default_branch || ""}
          initialRelease={repo.release_branch || ""}
          onChange={(d, r) => {
            editDefaultRef.current = d
            editReleaseRef.current = r
          }}
        />
      ),
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["update", repo.name,
          "--default-branch", editDefaultRef.current,
          "--release-branch", editReleaseRef.current],
        confirm: true,
      })
      toast.success("Repo update started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }
  async function handleEditPreRelease(repo: Repo) {
    editPreReleaseRef.current = repo.commands?.["pre-release"] || ""
    const ok = await confirm({
      title: `Edit pre-release gate for ${repo.name}`,
      description: "Runs before the release MR opens; a failing gate aborts the release (empty clears).",
      confirmLabel: "Update gate",
      details: [
        { label: "Pre-release", value: repo.commands?.["pre-release"] || "—", mono: true },
      ],
      extras: (
        <div className="grid gap-2">
          <Label htmlFor="repo-edit-prerelease">Pre-release gate (empty clears)</Label>
          <Input
            id="repo-edit-prerelease"
            defaultValue={repo.commands?.["pre-release"] || ""}
            onChange={(e) => { editPreReleaseRef.current = e.target.value }}
            placeholder="npm test — empty = no gate"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
      ),
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["update", repo.name, "--pre-release", editPreReleaseRef.current],
        confirm: true,
      })
      toast.success("Repo update started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleEditInstall(repo: Repo) {
    editInstallRef.current = repo.commands?.install ?? ""
    const ok = await confirm({
      title: `Edit install command for ${repo.name}`,
      description: "Runs in the repo root after pulling the default branch via `workagent install` (empty clears).",
      confirmLabel: "Update install command",
      details: [
        { label: "Install", value: (repo.commands?.install ?? "").trim() || "—", mono: true },
      ],
      extras: (
        <div className="grid gap-2">
          <Label htmlFor="repo-edit-install">Install command (empty clears)</Label>
          <Input
            id="repo-edit-install"
            defaultValue={repo.commands?.install ?? ""}
            onChange={(e) => { editInstallRef.current = e.target.value }}
            placeholder="./install.sh — empty = disabled"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
      ),
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["update", repo.name, "--install-cmd", editInstallRef.current],
        confirm: true,
      })
      toast.success("Repo update started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleEditReleaseCmd(repo: Repo) {
    editReleaseCmdRef.current = repo.commands?.release ?? ""
    const ok = await confirm({
      title: `Edit release script for ${repo.name}`,
      description: "Runs before install via `workagent install` (empty clears override and reverts to executable ./release.sh fallback; pass --no-release to skip).",
      confirmLabel: "Update release script",
      details: [
        { label: "Release", value: (repo.commands?.release ?? "").trim() || "—", mono: true },
      ],
      extras: (
        <div className="grid gap-2">
          <Label htmlFor="repo-edit-release-cmd">Release script (empty clears override)</Label>
          <Input
            id="repo-edit-release-cmd"
            defaultValue={repo.commands?.release ?? ""}
            onChange={(e) => { editReleaseCmdRef.current = e.target.value }}
            placeholder="./release.sh — empty = fallback to executable ./release.sh"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
      ),
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["update", repo.name, "--release-cmd", editReleaseCmdRef.current],
        confirm: true,
      })
      toast.success("Repo update started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleEditCiIgnore(repo: Repo) {
    editCiIgnoreRef.current = (repo.ci_ignore ?? []).join(", ")
    const ok = await confirm({
      title: `Edit CI ignore list for ${repo.name}`,
      description:
        "Glob patterns for side-CI pipelines/jobs/checks (e.g. trivy:*) excluded from the CI status; empty clears.",
      confirmLabel: "Update CI ignore",
      details: [
        { label: "Current", value: (repo.ci_ignore ?? []).join(", ") || "—", mono: true },
      ],
      extras: (
        <div className="grid gap-2">
          <Label htmlFor="repo-edit-ci-ignore">Patterns (comma-separated, empty clears)</Label>
          <Input
            id="repo-edit-ci-ignore"
            defaultValue={(repo.ci_ignore ?? []).join(", ")}
            onChange={(e) => { editCiIgnoreRef.current = e.target.value }}
            placeholder="trivy:*, security/*"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
      ),
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["update", repo.name, "--ci-ignore", editCiIgnoreRef.current],
        confirm: true,
      })
      toast.success("Repo CI ignore update started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleEditRollbackDefaults(repo: Repo) {
    editRollbackVarRef.current = repo.rollback_var || ""
    editRollbackWorkflowRef.current = repo.rollback_workflow || ""
    editRollbackKindRef.current = repo.rollback_ref_kind === "commits" ? "commits" : "tags"
    const ok = await confirm({
      title: `Edit rollback defaults for ${repo.name}`,
      description: "Sets default CI variable, workflow (GitHub), and ref kind used by rollback.",
      confirmLabel: "Save defaults",
      details: [
        { label: "Var", value: repo.rollback_var || "—", mono: true },
        { label: "Workflow", value: repo.rollback_workflow || "—", mono: true },
        { label: "Ref kind", value: repo.rollback_ref_kind || "tags", mono: true },
      ],
      extras: (
        <RollbackDefaultFields
          initialVar={editRollbackVarRef.current}
          initialWorkflow={editRollbackWorkflowRef.current}
          initialKind={editRollbackKindRef.current}
          onChange={(v, w, k) => {
            editRollbackVarRef.current = v
            editRollbackWorkflowRef.current = w
            editRollbackKindRef.current = k
          }}
        />
      ),
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: [
          "update",
          repo.name,
          "--rollback-var", editRollbackVarRef.current,
          "--rollback-workflow", editRollbackWorkflowRef.current,
          "--rollback-ref-kind", editRollbackKindRef.current,
        ],
        confirm: true,
      })
      toast.success("Repo rollback defaults update started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  function overlaySummary(repo: Repo): string {
    const map = repo.overlay_buttons ?? {}
    const hidden = Object.entries(map).filter(([, v]) => v === false).map(([k]) => k)
    if (hidden.length === 0) return "all visible"
    if (hidden.length <= 3) return `hidden: ${hidden.join(", ")}`
    return `${hidden.length} hidden`
  }

  async function handleOverlaySubmit(overlayArg: string) {
    const repo = overlayRepo
    if (!repo) return
    setOverlayRepo(null)
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["update", repo.name, `--overlay-buttons=${overlayArg}`],
        confirm: true,
      })
      toast.success("Repo overlay update started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleRemove(repo: Repo) {
    const ok = await confirm({
      action: "repo remove",
      title: `Remove repo ${repo.name}`,
      description: "Unregisters the repo from the workagent registry.",
      destructive: true,
      confirmLabel: "Remove repo",
      details: [
        { label: "Name", value: repo.name, mono: true },
        { label: "Path", value: repo.path, mono: true },
        ...(typeof repo.tracker === "string" && repo.tracker
          ? [{ label: "Tracker", value: repo.tracker, mono: true }]
          : []),
      ],
      extras: (
        <CheckRow
          id="repo-remove-force"
          checked={removeForce}
          onChange={setRemoveForce}
          label="Remove linked worktrees too"
          flag="--force"
          description="Remove linked worktrees (and their runs) too"
        />
      ),
    })
    if (!ok) return
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "repo",
        args: ["remove", repo.name],
        confirm: true,
        force: removeForce,
      })
      toast.success("Repo remove started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  return (
    <div>
      <PageHeader title="Repos" />

      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <Card className="order-2 lg:order-1">
          <CardHeader>
            <CardTitle>Registered repos</CardTitle>
            {getVerbose() ? <CardDescription>GET /api/repos</CardDescription> : null}
          </CardHeader>
          <CardContent>
            {(isPending && !repos) ? (
              <TableSkeleton rows={4} />
            ) : (isError && !repos) ? (
              <ErrorState error={error} onRetry={() => void refetch()} />
            ) : !repos || repos.length === 0 ? (
              <EmptyState
                icon={<FolderGit2 className="size-10" aria-hidden />}
                title="No repos registered"
                description="Add one with the form — name, local path, optional tracker mapping."
              />
            ) : (
              <div className="relative">
                {isFetching && !isPending ? <RefreshOverlay /> : null}
                {isError ? (
                  <p role="alert" className="mb-3 text-sm text-destructive">
                    {errorText(error)}{" "}
                    <Button variant="ghost" type="button" onClick={() => void refetch()} className="h-auto p-0 underline underline-offset-2">
                      Retry
                    </Button>
                  </p>
                ) : null}
                {/* Table ≥sm */}
                <div className="hidden sm:block">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Name</TableHead>
                        <TableHead>Path</TableHead>
                        <TableHead>Tracker</TableHead>
                        <TableHead>Branches</TableHead>
                        <TableHead>Pre-release</TableHead>
                        <TableHead>Install</TableHead>
                        <TableHead>Overlay</TableHead>
                        <TableHead>CI ignore</TableHead>
                        <TableHead>Watchers</TableHead>
                        <TableHead className="w-12" aria-label="Release" />
                        <TableHead className="w-12" aria-label="Remove" />
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {repos.map((r) => {
                        const isExpanded = Boolean(expandedRepos[r.name])
                        return (
                          <Fragment key={r.name}>
                            <TableRow>
                              <TableCell className="max-w-48 font-medium">
                                <span className="flex items-center gap-1.5">
                                  <Button
                                    variant="ghost"
                                    size="icon"
                                    type="button"
                                    aria-label={`Toggle activity for ${r.name}`}
                                    aria-expanded={isExpanded}
                                    onClick={() => toggleRepoExpanded(r.name)}
                                    className="size-6 shrink-0 text-muted-foreground hover:text-foreground"
                                  >
                                    {isExpanded ? (
                                      <ChevronDown aria-hidden className="size-3.5" />
                                    ) : (
                                      <ChevronRight aria-hidden className="size-3.5" />
                                    )}
                                  </Button>
                                  <span className="min-w-0 flex-1"><CopyCell text={r.name} /></span>
                                  <ReleasingDot repo={r.name} />
                                </span>
                              </TableCell>
                          <TableCell className="max-w-72 font-mono text-[13px]">
                            <CopyCell text={r.path} />
                          </TableCell>
                          <TableCell>
                            {typeof r.tracker === "string" && r.tracker ? (
                              <Badge variant="secondary" className="font-mono">
                                {r.tracker}
                              </Badge>
                            ) : (
                              <span className="text-muted-foreground">—</span>
                            )}
                          </TableCell>
                          <TableCell className="font-mono text-[13px]">
                            <Button variant="ghost"
                              type="button"
                              onClick={() => void handleEditBranches(r)}
                              title={`Edit branches for ${r.name}`}
                              className="rounded underline decoration-dotted underline-offset-4 hover:text-foreground"
                            >
                              {r.default_branch || r.release_branch ? (
                                <span>{r.default_branch || "—"} → {r.release_branch || "—"}</span>
                              ) : (
                                <span className="text-muted-foreground">set branches</span>
                              )}
                            </Button>
                          </TableCell>
                          <TableCell className="max-w-48 font-mono text-[13px]">
                            <Button variant="ghost"
                              type="button"
                              onClick={() => void handleEditPreRelease(r)}
                              title={`Edit pre-release gate for ${r.name}`}
                              className="rounded underline decoration-dotted underline-offset-4 hover:text-foreground"
                            >
                              {r.commands?.["pre-release"] ? (
                                <span>{r.commands["pre-release"]}</span>
                              ) : (
                                <span className="text-muted-foreground">set gate</span>
                              )}
                            </Button>
                          </TableCell>
                          <TableCell className="max-w-48 font-mono text-[13px]">
                            <div className="flex flex-col items-start gap-0.5">
                              <Button variant="ghost"
                                type="button"
                                onClick={() => void handleEditInstall(r)}
                                title={`Edit install command for ${r.name}`}
                                className="rounded underline decoration-dotted underline-offset-4 hover:text-foreground"
                              >
                                {r.commands?.install ? (
                                  <span>{r.commands.install}</span>
                                ) : (
                                  <span className="text-muted-foreground">set install</span>
                                )}
                              </Button>
                              <Button variant="ghost"
                                type="button"
                                onClick={() => void handleEditReleaseCmd(r)}
                                title={`Edit release script for ${r.name}`}
                                className="rounded text-xs underline decoration-dotted underline-offset-4 hover:text-foreground"
                              >
                                {r.commands?.release ? (
                                  <span>release: {r.commands.release}</span>
                                ) : (
                                  <span className="text-muted-foreground">set release</span>
                                )}
                              </Button>
                            </div>
                          </TableCell>
                          <TableCell className="max-w-48 font-mono text-[13px]">
                            <Button variant="ghost"
                              type="button"
                              onClick={() => setOverlayRepo(r)}
                              title={`Edit overlay buttons for ${r.name}`}
                              className="rounded underline decoration-dotted underline-offset-4 hover:text-foreground"
                            >
                              {overlaySummary(r)}
                            </Button>
                          </TableCell>
                          <TableCell className="max-w-48 font-mono text-[13px]">
                            <Button variant="ghost"
                              type="button"
                              onClick={() => void handleEditCiIgnore(r)}
                              title={`Edit CI ignore patterns for ${r.name}`}
                              className="rounded underline decoration-dotted underline-offset-4 hover:text-foreground"
                            >
                              {(r.ci_ignore ?? []).length ? (
                                <span>{(r.ci_ignore ?? []).join(", ")}</span>
                              ) : (
                                <span className="text-muted-foreground">set ignore</span>
                              )}
                            </Button>
                          </TableCell>
                          <TableCell>
                            <div className="flex flex-col gap-1 text-xs">
                              <label className="flex items-center gap-1.5 whitespace-nowrap">
                                <input
                                  type="checkbox"
                                  checked={Boolean(r.auto_fix_ci)}
                                  disabled={togglingWatcher !== null}
                                  onChange={(e) => void handleToggleWatcher(r, "auto_fix_ci", e.target.checked)}
                                  aria-label={`Auto-fix CI for ${r.name}`}
                                />
                                <span>Auto-fix CI</span>
                              </label>
                              <label className="flex items-center gap-1.5 whitespace-nowrap">
                                <input
                                  type="checkbox"
                                  checked={Boolean(r.auto_fix_reviews)}
                                  disabled={togglingWatcher !== null}
                                  onChange={(e) => void handleToggleWatcher(r, "auto_fix_reviews", e.target.checked)}
                                  aria-label={`Auto-fix reviews for ${r.name}`}
                                />
                                <span>Auto-fix reviews</span>
                              </label>
                            </div>
                          </TableCell>
                          <TableCell>
                            <span className="flex items-center gap-1">
                              <InstallButton repo={r} compact />
                              <ReleaseButton repo={r.name} compact />
                              {r.release_branch ? (
                                <>
                                  <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Rollback ${r.name}`}
                                    title={`Rollback ${r.name}`}
                                    onClick={() => setRollbackRepo(r)}
                                    className="size-9 text-muted-foreground hover:bg-primary/10 hover:text-primary"
                                  >
                                    <RotateCcw aria-hidden />
                                  </Button>
                                  <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label={`Rollback defaults for ${r.name}`}
                                    title={`Edit rollback defaults for ${r.name}`}
                                    onClick={() => void handleEditRollbackDefaults(r)}
                                    className="size-9 text-muted-foreground hover:bg-primary/10 hover:text-primary"
                                  >
                                    <Settings2 aria-hidden />
                                  </Button>
                                </>
                              ) : null}
                            </span>
                          </TableCell>
                              <TableCell>
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  aria-label={`Remove repo ${r.name}`}
                                  title={`Remove repo ${r.name}`}
                                  onClick={() => void handleRemove(r)}
                                  className="size-11 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                                >
                                  <Trash2 aria-hidden />
                                </Button>
                              </TableCell>
                            </TableRow>
                            {isExpanded ? (
                              <TableRow data-testid={`repo-activity-${r.name}`}>
                                <TableCell colSpan={11} className="bg-muted/20 p-3">
                                  <ActivityList
                                    repo={r.name}
                                    compact
                                    emptyText="No repo-scoped activity yet."
                                  />
                                </TableCell>
                              </TableRow>
                            ) : null}
                          </Fragment>
                        )
                      })}
                    </TableBody>
                  </Table>
                </div>
                {/* Cards <sm */}
                <div className="space-y-3 sm:hidden">
                  {repos.map((r) => {
                    const isExpanded = Boolean(expandedRepos[r.name])
                    return (
                      <div key={r.name} className="rounded-xl border bg-card p-4">
                        <div className="flex items-start justify-between gap-2">
                          <span className="flex items-center gap-1.5">
                            <Button
                              variant="ghost"
                              size="icon"
                              type="button"
                              aria-label={`Toggle activity for ${r.name}`}
                              aria-expanded={isExpanded}
                              onClick={() => toggleRepoExpanded(r.name)}
                              className="size-6 shrink-0 text-muted-foreground hover:text-foreground"
                            >
                              {isExpanded ? (
                                <ChevronDown aria-hidden className="size-3.5" />
                              ) : (
                                <ChevronRight aria-hidden className="size-3.5" />
                              )}
                            </Button>
                            <p className="font-medium">{r.name}</p>
                            <ReleasingDot repo={r.name} />
                          </span>
                        {typeof r.tracker === "string" && r.tracker ? (
                          <Badge variant="secondary" className="font-mono">
                            {r.tracker}
                          </Badge>
                        ) : null}
                      </div>
                      <p className="mt-1 break-all font-mono text-[13px] text-muted-foreground">
                        {r.path}
                      </p>
                      <Button variant="ghost"
                        type="button"
                        onClick={() => void handleEditPreRelease(r)}
                        className="mt-1 block max-w-full truncate text-left font-mono text-[13px] text-muted-foreground underline decoration-dotted underline-offset-4"
                      >
                        {r.commands?.["pre-release"] ? `gate: ${r.commands["pre-release"]}` : "set gate"}
                      </Button>
                      <Button variant="ghost"
                        type="button"
                        onClick={() => void handleEditInstall(r)}
                        className="mt-1 block max-w-full truncate text-left font-mono text-[13px] text-muted-foreground underline decoration-dotted underline-offset-4"
                      >
                        {r.commands?.install ? `install: ${r.commands.install}` : "set install"}
                      </Button>
                      <Button variant="ghost"
                        type="button"
                        onClick={() => void handleEditReleaseCmd(r)}
                        className="mt-1 block max-w-full truncate text-left font-mono text-[13px] text-muted-foreground underline decoration-dotted underline-offset-4"
                      >
                        {r.commands?.release ? `release: ${r.commands.release}` : "set release"}
                      </Button>
                      <Button variant="ghost"
                        type="button"
                        onClick={() => void handleEditCiIgnore(r)}
                        className="mt-1 block max-w-full truncate text-left font-mono text-[13px] text-muted-foreground underline decoration-dotted underline-offset-4"
                      >
                        {(r.ci_ignore ?? []).length ? `ci ignore: ${(r.ci_ignore ?? []).join(", ")}` : "set ci ignore"}
                      </Button>
                      <div className="mt-3 flex items-center justify-between gap-2 border-t pt-1">
                        <span className="font-mono text-xs text-muted-foreground">
                          {r.default_branch || r.release_branch
                            ? `${r.default_branch || "—"} → ${r.release_branch || "—"}`
                            : "no release branch"}
                        </span>
                        <span className="flex items-center gap-1">
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setOverlayRepo(r)}
                            title={`Edit overlay buttons for ${r.name}`}
                            className="min-h-11"
                          >
                            <Settings2 aria-hidden /> {overlaySummary(r)}
                          </Button>
                          <InstallButton repo={r} compact />
                          <ReleaseButton repo={r.name} compact />
                          {r.release_branch ? (
                            <>
                              <Button
                                variant="ghost"
                                size="sm"
                                aria-label={`Rollback ${r.name}`}
                                onClick={() => setRollbackRepo(r)}
                                className="min-h-11"
                              >
                                <RotateCcw aria-hidden /> Rollback
                              </Button>
                              <Button
                                variant="ghost"
                                size="sm"
                                aria-label={`Rollback defaults for ${r.name}`}
                                onClick={() => void handleEditRollbackDefaults(r)}
                                className="min-h-11"
                              >
                                <Settings2 aria-hidden /> Rollback defaults
                              </Button>
                            </>
                          ) : null}
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void handleRemove(r)}
                            className="min-h-11 text-destructive hover:bg-destructive/10"
                          >
                            <Trash2 aria-hidden /> Remove
                          </Button>
                        </span>
                      </div>
                      {isExpanded ? (
                        <div className="mt-3 border-t pt-3" data-testid={`repo-activity-card-${r.name}`}>
                          <ActivityList
                            repo={r.name}
                            compact
                            emptyText="No repo-scoped activity yet."
                          />
                        </div>
                      ) : null}
                    </div>
                    )
                  })}
                </div>
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="order-1 h-fit lg:order-2">
          <CardHeader>
            <CardTitle>Add a repo</CardTitle>
            <CardDescription>
              repo add --name --path [--tracker] — writes the registry config.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-4">
            <div className="grid gap-2">
              <Label htmlFor="repo-name">Name</Label>
              <Input
                id="repo-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="projectx"
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="repo-path">Path</Label>
              <Input
                id="repo-path"
                value={path}
                onChange={(e) => setPath(e.target.value)}
                onBlur={() => void handlePathBlur()}
                placeholder="/home/you/projects/projectx"
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="repo-tracker">Tracker project (required)</Label>
              <Input
                id="repo-tracker"
                value={tracker}
                onChange={(e) => { setTracker(e.target.value); if (trackerError) setTrackerError("") }}
                placeholder="IPG or github:OWNER/REPO"
                autoComplete="off"
                spellCheck={false}
                aria-invalid={trackerError ? true : undefined}
              />
              {trackerError ? <p className="text-xs text-destructive">{trackerError}</p> : null}
            </div>
            <CheckRow
              id="repo-fetch"
              checked={fetchEnabled}
              onChange={setFetchEnabled}
              label="Fetch MRs/PRs for Candidates"
              flag="--no-fetch"
              description="Uncheck to skip this repo's live host-CLI scan (GitHub repos default off)"
            />
            <div className="grid gap-2">
              <Label htmlFor="repo-release">Release branch (optional)</Label>
              <Input
                id="repo-release"
                value={releaseBranch}
                onChange={(e) => setReleaseBranch(e.target.value)}
                placeholder="master — empty = no release support"
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="repo-prerelease">Pre-release gate (optional)</Label>
              <Input
                id="repo-prerelease"
                value={preRelease}
                onChange={(e) => { setPreRelease(e.target.value); setPreReleaseTouched(true) }}
                placeholder={detecting ? "detecting…" : "auto-detected on path blur — empty = no gate"}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="repo-install-cmd">Install command (optional)</Label>
              <Input
                id="repo-install-cmd"
                value={installCmd}
                onChange={(e) => { setInstallCmd(e.target.value); setInstallCmdTouched(true) }}
                placeholder={detecting ? "detecting…" : "auto-detected ./install.sh on path blur — empty = none"}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="repo-release-cmd">Release script (optional)</Label>
              <Input
                id="repo-release-cmd"
                value={releaseCmd}
                onChange={(e) => { setReleaseCmd(e.target.value); setReleaseCmdTouched(true) }}
                placeholder={detecting ? "detecting…" : "auto-detected ./release.sh on path blur — empty = auto fallback"}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <Button onClick={() => void handleAdd()} disabled={!name.trim() || !path.trim() || !tracker.trim() || adding}>
              <Plus aria-hidden />
              {adding ? "Adding…" : "Add repo"}
            </Button>
          </CardContent>
        </Card>
      </div>
      {overlayRepo ? (
        <OverlayButtonsDialog
          key={overlayRepo.name}
          repoName={overlayRepo.name}
          initial={overlayRepo.overlay_buttons ?? {}}
          flowTemplates={flowData?.templates ?? []}
          actionRows={actionData?.actions ?? []}
          onClose={() => setOverlayRepo(null)}
          onSubmit={(arg) => void handleOverlaySubmit(arg)}
        />
      ) : null}
      {rollbackRepo ? (
        <RollbackDialog
          repo={rollbackRepo}
          onClose={() => setRollbackRepo(null)}
        />
      ) : null}
    </div>
  )
}
function RollbackDefaultFields({
  initialVar,
  initialWorkflow,
  initialKind,
  onChange,
}: {
  initialVar: string
  initialWorkflow: string
  initialKind: string
  onChange: (v: string, w: string, k: string) => void
}) {
  const [v, setV] = useState(initialVar)
  const [w, setW] = useState(initialWorkflow)
  const [k, setK] = useState(initialKind)
  return (
    <div className="grid gap-2">
      <Label htmlFor="repo-edit-rb-var">Rollback CI var (empty clears)</Label>
      <Input
        id="repo-edit-rb-var"
        value={v}
        onChange={(e) => { setV(e.target.value); onChange(e.target.value, w, k) }}
        placeholder="ROLLBACK_VERSION"
        autoComplete="off"
        spellCheck={false}
      />
      <Label htmlFor="repo-edit-rb-wf">Rollback workflow (GitHub, empty clears)</Label>
      <Input
        id="repo-edit-rb-wf"
        value={w}
        onChange={(e) => { setW(e.target.value); onChange(v, e.target.value, k) }}
        placeholder="rollback.yml"
        autoComplete="off"
        spellCheck={false}
      />
      <Label htmlFor="repo-edit-rb-kind">Default ref kind</Label>
      <select
        id="repo-edit-rb-kind"
        value={k}
        onChange={(e) => { setK(e.target.value); onChange(v, w, e.target.value) }}
        className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm shadow-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <option value="tags">tags</option>
        <option value="commits">commits</option>
      </select>
    </div>
  )
}
function BranchEditFields({
  initialDefault,
  initialRelease,
  onChange,
}: {
  initialDefault: string
  initialRelease: string
  onChange: (d: string, r: string) => void
}) {
  const [d, setD] = useState(initialDefault)
  const [r, setR] = useState(initialRelease)
  return (
    <div className="grid gap-2">
      <Label htmlFor="repo-edit-default">Default branch</Label>
      <Input
        id="repo-edit-default"
        value={d}
        onChange={(e) => { setD(e.target.value); onChange(e.target.value, r) }}
        placeholder="develop"
        autoComplete="off"
        spellCheck={false}
      />
      <Label htmlFor="repo-edit-release">Release branch (empty clears)</Label>
      <Input
        id="repo-edit-release"
        value={r}
        onChange={(e) => { setR(e.target.value); onChange(d, e.target.value) }}
        placeholder="master — empty = no release support"
        autoComplete="off"
        spellCheck={false}
      />
    </div>
  )
}
