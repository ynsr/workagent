import { useState } from "react"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { CheckRow } from "@/components/FieldHelp"
import { HarnessPicker } from "@/components/HarnessPicker"
import { Button } from "@/components/ui/button"

const LONG_LIVED_SOURCES = ["dev", "develop", "main", "master"] as const

function isLongLivedSource(branch: string): boolean {
  return (LONG_LIVED_SOURCES as readonly string[]).includes(
    (branch || "").trim().toLowerCase(),
  )
}

export type CleanupMode = "remove" | "mergeOnly" | "deactivate" | "deleteFromDb"

export interface CleanupRecoveryOptions {
  runTests?: boolean
  autoFixTests?: boolean
  autoSync?: boolean
  maxSyncRetries?: number
  maxFixRetries?: number
  testTimeout?: string
  ciTimeout?: string
  harness?: string
  model?: string
  effort?: string
  runMode?: "headless" | "acp"
}

export type CleanupDialogResult =
  | false
  | ({
      force: boolean
      hardDelete: boolean
      createProdtest: boolean
    } & CleanupRecoveryOptions)
  | ({
      action: "mergeOnly"
    } & CleanupRecoveryOptions)
  | { action: "deactivate" }
  | { action: "deleteFromDb"; hardDelete: boolean }

export function CleanupDialog({
  worktreeKey,
  invalid,
  sourceBranch,
  onClose,
}: {
  worktreeKey: string
  invalid: boolean
  sourceBranch?: string
  onClose: (res: CleanupDialogResult) => void
}): React.JSX.Element {
  const [mode, setMode] = useState<CleanupMode>("remove")
  const [force, setForce] = useState(invalid)
  const [hardDelete, setHardDelete] = useState(false)
  const [createProdtest, setCreateProdtest] = useState(false)
  const [runTests, setRunTests] = useState(true)
  const [autoFixTests, setAutoFixTests] = useState(true)
  const [autoSync, setAutoSync] = useState(true)
  const [harness, setHarness] = useState("")
  const [model, setModel] = useState("")
  const [effort, setEffort] = useState("")
  const [runMode, setRunMode] = useState<"headless" | "acp">("headless")
  const [maxSyncRetries, setMaxSyncRetries] = useState(2)
  const [maxFixRetries, setMaxFixRetries] = useState(2)
  const [testTimeout, setTestTimeout] = useState("10m")
  const [ciTimeout, setCiTimeout] = useState("15m")

  const effectiveForce = invalid || force
  const longLived = isLongLivedSource(sourceBranch ?? "")
  const recoveryEnabled = autoSync || autoFixTests

  function handleModeChange(nextMode: CleanupMode) {
    setMode(nextMode)
    setHardDelete(false)
  }

  function handleRunTestsChange(checked: boolean) {
    setRunTests(checked)
    if (!checked) setAutoFixTests(false)
  }

  function handleAutoFixChange(checked: boolean) {
    setAutoFixTests(checked)
    if (checked) setRunTests(true)
  }

  const recoveryPayload: CleanupRecoveryOptions = {
    runTests,
    autoFixTests,
    autoSync,
    ...(recoveryEnabled
      ? {
          maxSyncRetries,
          maxFixRetries,
          ciTimeout: ciTimeout.trim() || "15m",
          harness: harness || undefined,
          model: model || undefined,
          effort: effort || undefined,
          runMode,
        }
      : {}),
    ...(runTests ? { testTimeout: testTimeout.trim() || "10m" } : {}),
  }

  function handleSubmit() {
    if (invalid) {
      onClose({
        force: true,
        hardDelete,
        createProdtest: false,
        runTests: false,
        autoFixTests: false,
        autoSync: false,
      })
      return
    }
    if (mode === "mergeOnly") {
      onClose({ action: "mergeOnly", ...recoveryPayload })
      return
    }
    if (mode === "deactivate") {
      onClose({ action: "deactivate" })
      return
    }
    if (mode === "deleteFromDb") {
      onClose({ action: "deleteFromDb", hardDelete })
      return
    }
    onClose({
      force: effectiveForce,
      hardDelete,
      createProdtest,
      ...recoveryPayload,
    })
  }

  const outcomeRows: [string, string][] = invalid
    ? [["State check", "Skipped — invalid worktree entry is removed"]]
    : [
        ...(runTests
          ? ([
              [
                "Pre-cleanup tests",
                autoFixTests
                  ? `Runs pre-release tests; on failure, AI fixes & retries up to ${maxFixRetries}x`
                  : "Runs repo pre-release test command; aborts if tests fail",
              ],
            ] as [string, string][])
          : []),
        [
          "Mergeable PR",
          longLived
            ? "Merge commit (long-lived source keeps history), then delete remote branch"
            : "Squash-merge, then delete remote branch",
        ],
        [
          "Conflicted / behind PR",
          autoSync
            ? `Auto-syncs & retries up to ${maxSyncRetries}x${effectiveForce ? " (falls back to local cleanup)" : ""}`
            : effectiveForce
              ? "Merge attempted — left open, remote kept, rest cleaned"
              : "Aborts (exit 1) — nothing is torn down",
        ],
        ["PR missing on host (404)", "Aborts — link and remote branch kept"],
      ]

  const liveSummary = invalid
    ? "Deletes the invalid worktree record from the registry."
    : mode === "mergeOnly"
      ? `Merges the open PR${runTests ? " after running tests" : ""}${autoSync ? " with auto-sync retry" : ""}; keeps worktree, branch, and link.`
      : mode === "deactivate"
        ? "Hides this worktree from active views without touching git or the PR."
        : mode === "deleteFromDb"
          ? hardDelete
            ? "Permanently deletes the DB row and transcripts; leaves git worktree and PR untouched."
            : "Removes the DB row only; leaves git worktree, branch, and PR untouched."
          : `${hardDelete ? "Hard-deletes" : "Soft-deletes"} worktree${runTests ? " after tests" : ""}${autoSync ? " with auto-sync retry" : ""}.`

  const ctaLabel = invalid
    ? "Delete invalid worktree"
    : mode === "mergeOnly"
      ? "Merge PR"
      : mode === "deactivate"
        ? "Deactivate"
        : mode === "deleteFromDb"
          ? "Delete from DB"
          : hardDelete
            ? "Hard-delete worktree"
            : "Remove worktree"

  const ctaDestructive = invalid || mode === "deleteFromDb" || (mode === "remove" && hardDelete)

  return (
    <AlertDialog open onOpenChange={(open) => !open && onClose(false)}>
      <AlertDialogContent className="max-w-xl gap-4">
        <AlertDialogHeader className="space-y-1.5">
          <AlertDialogTitle className="flex flex-wrap items-center gap-2 text-base">
            <span>{invalid ? `Delete invalid worktree ${worktreeKey}` : `Cleanup ${worktreeKey}`}</span>
            {sourceBranch ? (
              <Badge variant="outline" className="font-mono text-xs font-normal">
                {sourceBranch}
              </Badge>
            ) : null}
          </AlertDialogTitle>
          <AlertDialogDescription className="text-xs">
            {invalid
              ? "Worktree directory is missing or broken on disk."
              : "Choose how to finish or remove this worktree."}
          </AlertDialogDescription>
        </AlertDialogHeader>

        {!invalid ? (
          <Tabs value={mode} onValueChange={(v) => handleModeChange(v as CleanupMode)}>
            <TabsList className="grid w-full grid-cols-4">
              <TabsTrigger value="remove">Remove</TabsTrigger>
              <TabsTrigger value="mergeOnly">Merge PR</TabsTrigger>
              <TabsTrigger value="deactivate">Deactivate</TabsTrigger>
              <TabsTrigger value="deleteFromDb">DB only</TabsTrigger>
            </TabsList>
          </Tabs>
        ) : null}

        <div className="space-y-3">
          {!invalid && (mode === "remove" || mode === "mergeOnly") ? (
            <section className="space-y-2 rounded-md border border-border/60 p-3">
              <div className="text-xs font-medium text-muted-foreground">
                Checks &amp; recovery
              </div>
              <CheckRow
                id="cleanup-run-tests"
                checked={runTests}
                onChange={handleRunTestsChange}
                label="Run whole repo tests"
                flag="--run-tests"
                description="Runs the repo's pre-release command in the worktree before merging or teardown."
              />
              <CheckRow
                id="cleanup-auto-fix-tests"
                checked={autoFixTests}
                onChange={handleAutoFixChange}
                label="Auto-fix test failures & retry"
                flag="--auto-fix-tests"
                description="Invokes an AI harness with failure diagnostics to fix, commit, push, and re-verify tests."
              />
              <CheckRow
                id="cleanup-auto-sync"
                checked={autoSync}
                onChange={setAutoSync}
                label="Auto-sync & retry"
                flag="--auto-sync"
                description="Reactively rebases/syncs on sync-fixable merge blockers, waits for CI, and retries merge."
              />

              {recoveryEnabled ? (
                <div className="mt-2 space-y-2.5 border-t border-border/50 pt-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <HarnessPicker
                      idPrefix="cleanup-recovery"
                      harness={harness}
                      model={model}
                      effort={effort}
                      onHarnessChange={setHarness}
                      onModelChange={setModel}
                      onEffortChange={setEffort}
                      allowDefault
                      compact
                    />
                    <div className="flex items-center gap-1 rounded-md border border-border/60 p-0.5 text-xs">
                      <Button variant="ghost"
                        type="button"
                        onClick={() => setRunMode("headless")}
                        className={`rounded px-2 py-1 ${runMode === "headless" ? "bg-muted font-medium text-foreground" : "text-muted-foreground"}`}
                      >
                        Headless
                      </Button>
                      <Button variant="ghost"
                        type="button"
                        onClick={() => setRunMode("acp")}
                        className={`rounded px-2 py-1 ${runMode === "acp" ? "bg-muted font-medium text-foreground" : "text-muted-foreground"}`}
                      >
                        ACP
                      </Button>
                    </div>
                  </div>

                  <Accordion type="single" collapsible>
                    <AccordionItem value="limits" className="border-none">
                      <AccordionTrigger className="py-1 text-xs text-muted-foreground hover:no-underline">
                        Limits &amp; timeouts
                      </AccordionTrigger>
                      <AccordionContent className="grid grid-cols-2 gap-2 pt-2">
                        <div className="grid gap-1">
                          <Label htmlFor="cleanup-max-sync" className="text-xs">Max sync retries</Label>
                          <Input
                            id="cleanup-max-sync"
                            type="number"
                            min={1}
                            value={maxSyncRetries}
                            onChange={(e) => setMaxSyncRetries(Math.max(1, Number(e.target.value) || 1))}
                            className="h-8 text-xs"
                          />
                        </div>
                        <div className="grid gap-1">
                          <Label htmlFor="cleanup-max-fix" className="text-xs">Max fix retries</Label>
                          <Input
                            id="cleanup-max-fix"
                            type="number"
                            min={1}
                            value={maxFixRetries}
                            onChange={(e) => setMaxFixRetries(Math.max(1, Number(e.target.value) || 1))}
                            className="h-8 text-xs"
                          />
                        </div>
                        <div className="grid gap-1">
                          <Label htmlFor="cleanup-test-timeout" className="text-xs">Test timeout</Label>
                          <Input
                            id="cleanup-test-timeout"
                            value={testTimeout}
                            onChange={(e) => setTestTimeout(e.target.value)}
                            className="h-8 text-xs"
                          />
                        </div>
                        <div className="grid gap-1">
                          <Label htmlFor="cleanup-ci-timeout" className="text-xs">CI timeout</Label>
                          <Input
                            id="cleanup-ci-timeout"
                            value={ciTimeout}
                            onChange={(e) => setCiTimeout(e.target.value)}
                            className="h-8 text-xs"
                          />
                        </div>
                      </AccordionContent>
                    </AccordionItem>
                  </Accordion>
                </div>
              ) : null}
            </section>
          ) : null}

          {!invalid && mode === "remove" ? (
            <section className="space-y-2 rounded-md border border-border/60 p-3">
              <div className="text-xs font-medium text-muted-foreground">
                Teardown
              </div>
              <CheckRow
                id="cleanup-create-prodtest"
                checked={createProdtest}
                onChange={setCreateProdtest}
                label="Create Prod Test"
                flag="--create-prodtest"
                description="Ensures a prodtest tracking row exists before teardown."
              />
              <CheckRow
                id="cleanup-hard-delete"
                checked={hardDelete}
                onChange={setHardDelete}
                label="Hard-delete (no 7-day recovery)"
                flag="--hard-delete"
                description="Immediately removes local worktree files, local branch, and transcripts."
              />
              <CheckRow
                id="cleanup-force"
                checked={force}
                onChange={setForce}
                label="Skip state validation"
                flag="--force"
                description="Falls back to local cleanup if PR merge cannot complete; never bypasses tests."
              />
            </section>
          ) : null}

          {!invalid && mode === "deleteFromDb" ? (
            <section className="space-y-2 rounded-md border border-border/60 p-3">
              <CheckRow
                id="cleanup-db-hard-delete"
                checked={hardDelete}
                onChange={setHardDelete}
                label="Hard-delete (also remove transcripts)"
                flag="--hard-delete"
                description="Permanently removes the DB row and associated harness transcripts."
              />
            </section>
          ) : null}

          {!invalid && mode === "deactivate" ? (
            <p className="rounded-md border border-border/60 p-3 text-xs text-muted-foreground">
              Marks this worktree inactive so it is hidden from active views without modifying git branches, worktree files, or PRs.
            </p>
          ) : null}

          <div className="rounded-md bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
            {liveSummary}
          </div>

          {mode === "remove" || mode === "mergeOnly" || invalid ? (
            <Accordion type="single" collapsible>
              <AccordionItem value="details" className="border-none">
                <AccordionTrigger className="py-1 text-xs text-muted-foreground hover:no-underline">
                  Details
                </AccordionTrigger>
                <AccordionContent className="pt-1">
                  <table className="w-full text-xs">
                    <tbody>
                      {outcomeRows.map(([situation, outcome]) => (
                        <tr key={situation} className="border-t border-border/40">
                          <td className="py-1.5 pr-3 font-medium text-foreground">{situation}</td>
                          <td className="py-1.5 text-muted-foreground">{outcome}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </AccordionContent>
              </AccordionItem>
            </Accordion>
          ) : null}
        </div>

        <AlertDialogFooter>
          <AlertDialogCancel onClick={() => onClose(false)}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            onClick={handleSubmit}
            className={ctaDestructive ? "bg-destructive text-destructive-foreground hover:bg-destructive/90" : undefined}
          >
            {ctaLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
