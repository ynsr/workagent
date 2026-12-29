import { useId, useState } from "react"
import { useNavigate } from "react-router-dom"
import { Download, Package } from "@/components/ui/icon"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ActionDialog } from "@/components/LinkDialogs"
import { errorText } from "@/components/StatusFeedback"
import type { Repo } from "@/lib/api"
import { useCreateRun, useRepos } from "@/lib/queries"

export interface InstallButtonProps {
  repo: Repo
  compact?: boolean
}

/** Per-repo Install trigger with dry-run preview, --no-pull, and --timeout options. */
export function InstallButton({ repo, compact }: InstallButtonProps) {
  const installCmd = (repo.commands?.install ?? "").trim()
  const releaseCmd = (repo.commands?.release ?? "").trim()
  const [open, setOpen] = useState(false)
  const [noPull, setNoPull] = useState(false)
  const [noRelease, setNoRelease] = useState(false)
  const [timeout, setTimeoutVal] = useState("10m")
  const [busy, setBusy] = useState<"dry-run" | "install" | null>(null)
  const noPullId = useId()
  const noReleaseId = useId()
  const timeoutId = useId()
  const createRun = useCreateRun()
  const navigate = useNavigate()

  if (!installCmd) return null

  function buildArgs(dryRun: boolean): string[] {
    const args = [repo.name]
    if (noPull) args.push("--no-pull")
    if (noRelease) args.push("--no-release")
    if (timeout.trim() && timeout.trim() !== "10m") {
      args.push("--timeout", timeout.trim())
    }
    if (dryRun) {
      args.push("--dry-run", "--json")
    } else {
      args.push("--yes")
    }
    return args
  }

  async function runInstall(dryRun: boolean) {
    setBusy(dryRun ? "dry-run" : "install")
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "install",
        args: buildArgs(dryRun),
        confirm: !dryRun,
      })
      setOpen(false)
      toast.success(
        dryRun ? `Install preview started for ${repo.name}` : `Install started for ${repo.name}`,
        { action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) } },
      )
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <Button
        variant="ghost"
        size={compact ? "icon" : "sm"}
        aria-label={`Install ${repo.name}`}
        title={`Install ${repo.name} (${installCmd})`}
        onClick={() => setOpen(true)}
        className="text-muted-foreground hover:bg-primary/10 hover:text-primary"
      >
        <Download aria-hidden />
        {compact ? null : "Install"}
      </Button>
      {open ? (
        <ActionDialog
          title={`Install ${repo.name}`}
          description={`Fast-forward pull ${repo.default_branch && repo.default_branch.length > 0 ? repo.default_branch : "default branch"} and run the repo's local install command.`}
          onClose={() => setOpen(false)}
          busy={busy !== null}
          footer={
            <>
              <Button
                type="button"
                variant="outline"
                disabled={busy !== null}
                onClick={() => void runInstall(true)}
              >
                {busy === "dry-run" ? "Previewing…" : "Dry-run preview"}
              </Button>
              <Button
                type="button"
                disabled={busy !== null}
                onClick={() => void runInstall(false)}
              >
                {busy === "install" ? "Starting…" : "Install"}
              </Button>
            </>
          }
        >
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 rounded-md border bg-muted/40 px-3 py-2 text-xs">
            <dt className="text-muted-foreground">Repo</dt>
            <dd className="font-mono">{repo.name}</dd>
            <dt className="text-muted-foreground">Branch</dt>
            <dd className="font-mono">{repo.default_branch && repo.default_branch.length > 0 ? repo.default_branch : "—"}</dd>
            {releaseCmd ? (
              <>
                <dt className="text-muted-foreground">Release</dt>
                <dd className="truncate font-mono">{releaseCmd}</dd>
              </>
            ) : null}
            <dt className="text-muted-foreground">Command</dt>
            <dd className="truncate font-mono">{installCmd}</dd>
          </dl>
          <div className="grid gap-3">
            <label htmlFor={noPullId} className="flex cursor-pointer items-center gap-2 text-sm">
              <Checkbox
                id={noPullId}
                checked={noPull}
                onCheckedChange={(v) => setNoPull(v === true)}
              />
              Skip git pull (--no-pull)
            </label>
            <label htmlFor={noReleaseId} className="flex cursor-pointer items-center gap-2 text-sm">
              <Checkbox
                id={noReleaseId}
                checked={noRelease}
                onCheckedChange={(v) => setNoRelease(v === true)}
              />
              Skip release.sh (--no-release)
            </label>
            <div className="grid gap-1.5">
              <Label htmlFor={timeoutId}>Timeout (--timeout)</Label>
              <Input
                id={timeoutId}
                value={timeout}
                onChange={(e) => setTimeoutVal(e.target.value)}
                placeholder="10m"
                autoComplete="off"
                spellCheck={false}
                className="font-mono text-[13px]"
              />
            </div>
          </div>
        </ActionDialog>
      ) : null}
    </>
  )
}

/** Dashboard card listing repos with a configured local install command. */
export function InstallCard({ repoFilter = "" }: { repoFilter?: string } = {}) {
  const { data: repos } = useRepos()
  const installable = (repos ?? []).filter((r) => Boolean((r.commands?.install ?? "").trim()))
  const scoped = repoFilter ? installable.filter((r) => r.name === repoFilter) : installable

  if (scoped.length === 0) return null

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center gap-2">
          <Package aria-hidden className="size-4 text-muted-foreground" />
          <CardTitle>Local install</CardTitle>
        </div>
        <CardDescription>
          Pull default branch and reinstall local CLI/tool repos.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="divide-y divide-border/60">
          {scoped.map((repo) => (
            <div
              key={repo.name}
              className="flex flex-wrap items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{repo.name}</span>
                  {repo.default_branch ? (
                    <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                      {repo.default_branch}
                    </span>
                  ) : null}
                </div>
                <p className="truncate font-mono text-xs text-muted-foreground">
                  {repo.commands?.install}
                </p>
              </div>
              <InstallButton repo={repo} />
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  )
}
