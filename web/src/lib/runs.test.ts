import { describe, expect, it } from "vitest"
import { queryKeys } from "./queries"
import { annotateValidationLines, buildRerunArgs, commandAction, commandLabel, extractHarnessCommand, logLineClassName, needsConfirm, parseFlowRunArgs, parseWorkagentCommand, runKind } from "./runs"

describe("needsConfirm (backend _needs_confirm mirror)", () => {
  it("gates flow run / template delete, not template add", () => {
    expect(needsConfirm("flow", ["run", "full", "jira:X"])).toBe(true)
    expect(needsConfirm("flow", ["template", "delete", "full"])).toBe(true)
    expect(needsConfirm("flow", ["template", "add", "--name", "X"])).toBe(false)
    expect(needsConfirm("flow", ["run", "full", "jira:X", "--dry-run"])).toBe(false)
  })

  it("gates whole destructive commands and action/message runs", () => {
    for (const cmd of ["start", "review", "sync", "release", "cleanup", "adhoc"]) {
      expect(needsConfirm(cmd, ["whatever"])).toBe(true)
    }
    expect(needsConfirm("action", ["run", "lbl", "jira:X"])).toBe(true)
    expect(needsConfirm("action", ["add", "--name", "X"])).toBe(false)
    expect(needsConfirm("message", ["flow", "run", "lbl", "p1"])).toBe(true)
    expect(needsConfirm("message", ["custom-prompt", "p1"])).toBe(true)
    expect(needsConfirm("message", ["verify-jira", "p1"])).toBe(true)
    expect(needsConfirm("message", ["draft-reply", "p1"])).toBe(true)
    expect(needsConfirm("message", ["add", "--message-id", "p1"])).toBe(false)
    expect(needsConfirm("register", ["/tmp/wt"])).toBe(false)
    // Issue #99: the exact Re-run payload from the report.
    expect(needsConfirm("flow", ["run", "workagent_review_fix_cleanup", "github:ynsr/workagent#95"])).toBe(true)
  })

  it("maps flow runs to the flow opt-out bucket", () => {
    expect(commandAction("flow", ["run", "full", "jira:X"])).toBe("flow")
    expect(commandAction("flow", ["template", "delete", "full"])).toBe("flow template delete")
    expect(commandAction("flow", ["template", "add", "--name", "X"])).toBe("flow")
  })

  it("gates link prune-worktrees unless --dry-run and maps to link destroy", () => {
    expect(needsConfirm("link", ["prune-worktrees"])).toBe(true)
    expect(needsConfirm("link", ["prune-worktrees", "--json"])).toBe(true)
    expect(needsConfirm("link", ["prune-worktrees", "--dry-run"])).toBe(false)
    expect(commandAction("link", ["prune-worktrees"])).toBe("link destroy")
  })

  it("gates rollback apply unless --dry-run", () => {
    expect(needsConfirm("rollback", ["apply", "svc", "v1.0.0"])).toBe(true)
    expect(needsConfirm("rollback", ["apply", "svc", "v1.0.0", "--dry-run"])).toBe(false)
    expect(needsConfirm("rollback", ["refs", "svc"])).toBe(false)
    expect(needsConfirm("rollback", ["status", "svc"])).toBe(false)
  })
})

describe("runKind (runs own transcripts)", () => {
  it("labels from the stored session_type", () => {
    expect(runKind("review", ["jira:X"], "fix_comments")).toBe("Fix comments")
    expect(runKind("review", ["jira:X"], "review")).toBe("Review")
    expect(runKind("prodtest", ["run", "jira:X"], "prodtest_run")).toBe("Prodtest run")
    expect(runKind("action", ["run", "lint", "jira:X"], "custom_action")).toBe("Custom action")
    expect(runKind("flow", ["run", "ship", "jira:X"], "flow")).toBe("Flow")
    expect(runKind("cleanup", ["jira:X"], "cleanup")).toBe("Cleanup")
    expect(runKind("release", ["jira:X"], "release")).toBe("Release")
    expect(runKind("rollback", ["apply", "svc", "v1.0.0"], "rollback")).toBe("Rollback")
    expect(runKind("rollback", ["apply", "svc", "v1.0.0"], null)).toBe("Rollback")
  })

  it("falls back to the command for pre-migration rows (null session_type)", () => {
    expect(runKind("start", ["jira:X"], null)).toBe("Start (task)")
    expect(runKind("review", ["jira:X"], null)).toBe("Review")
    expect(runKind("review", ["--fix-comments", "jira:X"], null)).toBe("Fix comments")
    expect(runKind("sync", ["jira:X"], null)).toBe("Sync")
    expect(runKind("flow", ["run", "ship", "jira:X"], null)).toBe("Flow")
    expect(runKind("action", ["run", "lint", "jira:X"], null)).toBe("Custom action")
    // The web launches prodtest split (command="prodtest", args[0]=plan|run)
    // and two-word legacy rows store the joined command.
    expect(runKind("prodtest", ["plan", "jira:X"], null)).toBe("Prodtest plan")
    expect(runKind("prodtest", ["run", "jira:X"], null)).toBe("Prodtest run")
    expect(runKind("prodtest plan", ["jira:X"], null)).toBe("Prodtest plan")
    expect(runKind("prodtest run", ["jira:X"], null)).toBe("Prodtest run")
  })

  it("falls back to the raw command for runs without a transcript kind", () => {
    expect(runKind("cleanup", ["jira:X"], null)).toBe("cleanup")
    expect(runKind("harness", [], null)).toBe("harness")
  })

  it("ignores prototype-named stored types", () => {
    // A plain-object index resolves 'constructor'/'toString' to
    // Object.prototype functions; only own keys may label a run.
    expect(runKind("cleanup", ["jira:X"], "constructor")).toBe("cleanup")
    expect(runKind("cleanup", ["jira:X"], "toString")).toBe("cleanup")
    expect(runKind("cleanup", ["jira:X"], "__proto__")).toBe("cleanup")
  })
})

describe("commandLabel", () => {
  it("capitalizes cleanup, release, and rollback", () => {
    expect(commandLabel("cleanup")).toBe("Cleanup")
    expect(commandLabel("release")).toBe("Release")
    expect(commandLabel("rollback")).toBe("Rollback")
  })
})

describe("query keys", () => {
  it("expose no sessions surface", () => {
    expect(Object.keys(queryKeys)).not.toContain("session")
    expect(JSON.stringify(queryKeys)).not.toContain("sessions")
  })
})

describe("buildRerunArgs (issue #183)", () => {
  const STEP_DIFF_LINE =
    "error: --steps differs from the resumable run 155 (current step 0) — re-run with --fresh for a new run on the new chain, or without --steps to resume"
  const CONFIG_DIFF_LINE =
    "error: --steps config differs from the resumable run 155 — re-run with --fresh for a new run on the new chain, without --steps to resume, or pass config edits via --step-config"

  it("strips leading verbose flag and --yes without appending --fresh", () => {
    expect(
      buildRerunArgs(
        "flow",
        ["-v", "run", "review_fix", "ao/wave2-iban/root", "--steps", "[]", "--yes"],
        [{ seq: 1, text: STEP_DIFF_LINE }],
      ),
    ).toEqual(["run", "review_fix", "ao/wave2-iban/root", "--steps", "[]"])
    expect(
      buildRerunArgs(
        "flow",
        ["--verbose", "run", "review_fix", "ao/wave2-iban/root", "--steps", "[]", "--yes"],
        [CONFIG_DIFF_LINE],
      ),
    ).toEqual(["run", "review_fix", "ao/wave2-iban/root", "--steps", "[]"])
  })

  it("does not duplicate --fresh if already present", () => {
    expect(
      buildRerunArgs(
        "flow",
        ["run", "review_fix", "ao/wave2-iban/root", "--fresh", "--yes"],
        [STEP_DIFF_LINE],
      ),
    ).toEqual(["run", "review_fix", "ao/wave2-iban/root", "--fresh"])
  })

  it("does not add --fresh for other errors or non-flow-run commands", () => {
    expect(
      buildRerunArgs("flow", ["run", "review_fix", "jira:X", "--yes"], ["error: no linked state"]),
    ).toEqual(["run", "review_fix", "jira:X"])
    expect(
      buildRerunArgs("review", ["jira:X", "--yes"], [STEP_DIFF_LINE]),
    ).toEqual(["jira:X"])
  })
})

describe("logLineClassName (issue #197)", () => {
  it("styles command, validation, step, warning, and error lines consistently", () => {
    expect(logLineClassName({ text: "harness command: agy -p hi", kind: "command" })).toContain("text-sky-300")
    expect(logLineClassName({ text: "$ agy-guard --model foo" })).toContain("text-sky-300")
    expect(logLineClassName({ text: "validation: JOB_DONE (attempts=1)", kind: "validation" })).toContain("text-amber-300")
    expect(logLineClassName({ text: "validation: JOB_DONE (attempts=1)" })).toContain("text-amber-300")
    expect(logLineClassName({ text: "### step 0 (action adhoc_prompt)", kind: "step" })).toContain("text-indigo-300")
    expect(logLineClassName({ text: "--- pre-execution ok (exit 0)" })).toContain("text-emerald-300")
    expect(logLineClassName({ text: "error: something broke" })).toContain("text-rose-300")
  })

  it("separates validation judge blocks from main output", () => {
    const annotated = annotateValidationLines([
      { seq: 1, text: "Main output" },
      { seq: 2, text: "--- validation: judge ---", kind: "validation" },
      { seq: 3, text: "Judge reasoning line" },
      { seq: 4, text: "--- end validation: judge ---", kind: "validation" },
      { seq: 5, text: "After judge" },
    ])
    expect(annotated.map((a) => a.inValidation)).toEqual([false, true, true, true, false])
    expect(logLineClassName(annotated[1]!.line, { inValidation: true })).toContain("border-amber-400")
    expect(logLineClassName(annotated[2]!.line, { inValidation: true })).toContain("bg-amber-500/[0.06]")
    expect(logLineClassName(annotated[0]!.line, { inValidation: false })).not.toContain("amber")
  })
})

describe("extractHarnessCommand", () => {
  it("extracts the last harness command including multiline quoted continuations", () => {
    const cmd = extractHarnessCommand([
      { seq: 1, text: "harness command: omp -p 'old'" },
      { seq: 2, text: "working..." },
      { seq: 3, text: "harness command: cd '/tmp/wt' && omp -p 'line 1" },
      { seq: 4, text: "line 2'" },
      { seq: 5, text: "done" },
    ])
    expect(cmd).toBe("cd '/tmp/wt' && omp -p 'line 1\nline 2'")
  })

  it("returns empty string when no harness command line exists", () => {
    expect(extractHarnessCommand([{ seq: 1, text: "hello" }])).toBe("")
  })
})

describe("parseWorkagentCommand", () => {
  it("parses workagent-prefixed and bare commands with quotes", () => {
    expect(
      parseWorkagentCommand(`workagent flow run ship_it 'github:ynsr/workagent#314' --steps '[{"kind":"review"}]'`),
    ).toEqual({
      command: "flow",
      args: ["run", "ship_it", "github:ynsr/workagent#314", "--steps", '[{"kind":"review"}]'],
    })
    expect(parseWorkagentCommand(`-v start "jira:IPG-1" --yes`)).toEqual({
      command: "start",
      args: ["jira:IPG-1", "--yes"],
    })
  })

  it("rejects empty, unknown, and unterminated-quote commands", () => {
    expect(parseWorkagentCommand("   ")).toEqual({ error: "Command cannot be empty" })
    expect(parseWorkagentCommand("workagent nope foo")).toEqual({ error: 'Unknown command "nope"' })
    expect(parseWorkagentCommand(`workagent start 'unclosed`)).toEqual({
      error: "Unterminated quote in command",
    })
  })
})

describe("parseFlowRunArgs", () => {
  it("extracts template, target, steps, harness, model, and effort", () => {
    const parsed = parseFlowRunArgs([
      "run",
      "ship_it",
      "github:ynsr/workagent#314",
      "--harness",
      "omp",
      "--model=claude-sonnet",
      "--effort",
      "high",
      "--steps",
      '[{"kind":"review"}]',
      "--yes",
    ])
    expect(parsed).toEqual({
      templateLabel: "ship_it",
      targetRef: "github:ynsr/workagent#314",
      harness: "omp",
      model: "claude-sonnet",
      effort: "high",
      steps: [{ kind: "review" }],
    })
  })

  it("handles --run-mode before positional template and target", () => {
    const parsed = parseFlowRunArgs([
      "run",
      "--run-mode",
      "acp",
      "ship",
      "jira:IPG-1",
    ])
    expect(parsed).toEqual({
      templateLabel: "ship",
      targetRef: "jira:IPG-1",
    })
  })

  it("reports invalid --steps JSON cleanly", () => {
    const parsed = parseFlowRunArgs(["run", "ship_it", "wt-1", "--steps", "{bad"])
    expect(parsed.error).toMatch(/Invalid --steps JSON/i)
  })
})
