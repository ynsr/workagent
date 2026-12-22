import { useId, useState } from "react"
import { ChevronDown, Rocket } from "@/components/ui/icon"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Pressable } from "@/components/ui/pressable"
import { RefreshOverlay } from "@/components/StatusFeedback"
import { useConfirmedRun } from "@/components/RunActions"
import { useReleaseStatus } from "@/lib/queries"
import {
  CHECK_OPTIONS,
  DIFF_OPTIONS,
  loadPrefs,
  savePrefs,
  type Checks,
  type DiffMode,
} from "@/lib/releasePrefs"

/** Release split button: main runs with last-used prefs; chevron picks checks+diff. */
export function ReleaseButton({ repo, compact }: { repo: string; compact?: boolean }) {
  const { data, isPending, isFetching } = useReleaseStatus(repo)
  const runConfirmed = useConfirmedRun()
  const [menuOpen, setMenuOpen] = useState(false)
  const [prefs, setPrefs] = useState(loadPrefs)
  const [noStatus, setNoStatus] = useState(false)
  const prodtestId = useId()
  const noStatusId = useId()
  function pick(checks: Checks, diff: DiffMode, runProdtest = prefs.runProdtest) {
    setPrefs({ checks, diff, runProdtest })
    savePrefs(checks, diff, runProdtest)
    setMenuOpen(false)
  }
  function toggleRunProdtest(next: boolean) {
    setPrefs((p) => {
      savePrefs(p.checks, p.diff, next)
      return { ...p, runProdtest: next }
    })
  }
  const releasable = data?.releasable === true
  const releasing = data?.releasing === true
  const reason = releasing
    ? `release already running for ${repo}`
    : data?.reason || (isPending ? "loading…" : "not releasable")
  const title = releasing
    ? reason
    : releasable && data
      ? `Release ${data.default_branch} → ${data.release_branch} (${data.diff_count} commits)`
      : reason
  async function handleRelease() {
    if (!data || !releasable) return
    const { checks, diff, runProdtest } = prefs
    await runConfirmed({
      action: "release",
      title: `Release ${data.default_branch} → ${data.release_branch}`,
      description: `Merge the pinned default-branch SHA via MR (checks=${checks}, diff=${diff}${runProdtest ? ", then run prodtests" : ""}; strategy chosen at run time).`,
      confirmLabel: "Release",
      details: [
        { label: "Repo", value: repo, mono: true },
        { label: "Default", value: data.default_branch, mono: true },
        { label: "Release", value: data.release_branch, mono: true },
        { label: "Commits", value: String(data.diff_count), mono: true },
        { label: "Checks", value: checks, mono: true },
        { label: "Diff", value: diff, mono: true },
        ...(runProdtest ? [{ label: "Prodtest", value: "run after release (report-only)", mono: true }] : []),
      ],
      command: "release",
      args: [
        repo, "--checks", checks, "--diff", diff, "--yes",
        ...(runProdtest ? ["--run-prodtest"] : []),
        ...(noStatus ? ["--no-status"] : []),
      ],
      successLabel: "started",
    })
  }

  return (
    <span className="relative inline-flex">
      {isFetching && !isPending ? <RefreshOverlay /> : null}
      <Button
        variant="ghost"
        size={compact ? "icon" : "sm"}
        aria-label={`Release ${repo}`}
        title={title}
        disabled={!releasable || releasing}
        onClick={() => void handleRelease()}
        className="rounded-r-none text-muted-foreground hover:bg-primary/10 hover:text-primary disabled:opacity-40"
      >
        <Rocket aria-hidden />
        {compact ? null : "Release"}
      </Button>
      <Popover open={menuOpen && releasable} onOpenChange={setMenuOpen}>
        <PopoverTrigger asChild>
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Release options for ${repo}`}
            title={releasing ? reason : `Checks: ${prefs.checks}, diff: ${prefs.diff}${prefs.runProdtest ? ", prodtest: on" : ""}`}
            disabled={!releasable || releasing}
            className="rounded-l-none border-l border-border/50 px-1 text-muted-foreground hover:bg-primary/10 hover:text-primary disabled:opacity-40"
          >
            <ChevronDown aria-hidden />
          </Button>
        </PopoverTrigger>
        <PopoverContent
          align="end"
          role="menu"
          aria-label="Release options"
          className="w-56 p-1"
        >
          <span className="block px-2 py-1 text-xs font-medium text-muted-foreground">Checks</span>
          {CHECK_OPTIONS.map((c) => (
            <Pressable
              key={c}
              role="menuitemradio"
              aria-checked={prefs.checks === c}
              data-active={prefs.checks === c ? "true" : undefined}
              onClick={() => pick(c, prefs.diff)}
              className={`rounded-sm px-2 py-1 ${prefs.checks === c ? "font-semibold" : ""}`}
            >
              {c}
            </Pressable>
          ))}
          <span className="block px-2 py-1 text-xs font-medium text-muted-foreground">Diff</span>
          {DIFF_OPTIONS.map((d) => (
            <Pressable
              key={d}
              role="menuitemradio"
              aria-checked={prefs.diff === d}
              data-active={prefs.diff === d ? "true" : undefined}
              onClick={() => pick(prefs.checks, d)}
              className={`rounded-sm px-2 py-1 ${prefs.diff === d ? "font-semibold" : ""}`}
            >
              {d}
            </Pressable>
          ))}
          <div className="mt-1 flex flex-col gap-1 border-t border-border px-2 pb-1 pt-2">
            <label htmlFor={prodtestId} className="flex cursor-pointer items-center gap-2 text-sm">
              <Checkbox
                id={prodtestId}
                checked={prefs.runProdtest}
                onCheckedChange={(v) => toggleRunProdtest(v === true)}
              />
              Run prodtests after release
            </label>
            <label htmlFor={noStatusId} className="flex cursor-pointer items-center gap-2 text-sm">
              <Checkbox
                id={noStatusId}
                checked={noStatus}
                onCheckedChange={(v) => setNoStatus(v === true)}
              />
              Skip status updates
            </label>
          </div>
        </PopoverContent>
      </Popover>
    </span>
  )
}
