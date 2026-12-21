import { describe, expect, it } from "vitest"
import { buildReviewArgs, buildStartArgs } from "@/components/StartForm"
import { INITIAL, adhocArgs, splitAdhocRefs } from "@/lib/launchConfig"
describe("splitAdhocRefs", () => {
  it("splits one-per-line refs", () => {
    expect(splitAdhocRefs("jira:A\njira:B\n")).toEqual(["jira:A", "jira:B"])
  })
  it("splits comma-separated refs and drops blanks", () => {
    expect(splitAdhocRefs(" jira:A, ,jira:B ,, ")).toEqual(["jira:A", "jira:B"])
  })
})

describe("adhocArgs", () => {
  it("emits --prompt plus --extra-prompt", () => {
    expect(adhocArgs({ adhocPrompt: " summarize ", extraPrompt: " be brief " })).toEqual([
      "--prompt=summarize",
      "--extra-prompt=be brief",
    ])
  })
  it("omits --extra-prompt when empty", () => {
    expect(adhocArgs({ adhocPrompt: "hi", extraPrompt: "  " })).toEqual(["--prompt=hi"])
  })
})

describe("buildStartArgs", () => {
  it("emits --plan in plan mode only", () => {
    const plan = buildStartArgs({ ...INITIAL, ref: "IPG-88", repo: "r", startAction: "plan" })
    expect(plan).toContain("--plan")
    const impl = buildStartArgs({ ...INITIAL, ref: "IPG-88", repo: "r", startAction: "implement" })
    expect(impl).not.toContain("--plan")
  })
})
describe("buildReviewArgs", () => {
  it("headless review sends --no-tty and --then-fix-comments when enabled", () => {
    const args = buildReviewArgs({ ...INITIAL, ref: "https://github.com/o/r/pull/1", repo: "r", runMode: "headless", thenFixComments: true })
    expect(args).toContain("--no-tty")
    expect(args).toContain("--launch")
    expect(args).toContain("--then-fix-comments")
  })
  it("sends --use-review-session only with standalone fix action", () => {
    expect(INITIAL.thenFixComments).toBe(true)
    const plain = buildReviewArgs({ ...INITIAL, ref: "u", repo: "r", thenFixComments: false, useReviewSession: true })
    expect(plain).not.toContain("--use-review-session")
    const thenFix = buildReviewArgs({ ...INITIAL, ref: "u", repo: "r", thenFixComments: true, useReviewSession: true })
    expect(thenFix).toContain("--then-fix-comments")
    expect(thenFix).not.toContain("--use-review-session")
    const fixOnly = buildReviewArgs({ ...INITIAL, ref: "u", repo: "r", fixComments: true, useReviewSession: true })
    expect(fixOnly).toContain("--fix-comments")
    expect(fixOnly).toContain("--use-review-session")
  })
  it("fix action sends --fix-comments without --then-fix-comments", () => {
    const args = buildReviewArgs({ ...INITIAL, ref: "u", repo: "r", fixComments: true, thenFixComments: true })
    expect(args).toContain("--fix-comments")
    expect(args).not.toContain("--then-fix-comments")
  })
})

describe("harness args", () => {
  it("emits --harness in buildStartArgs and buildReviewArgs when selected", () => {
    expect(buildStartArgs({ ...INITIAL, ref: "IPG-1", repo: "r", harness: "omp" })).toEqual(
      expect.arrayContaining(["--harness", "omp"]),
    )
    expect(buildStartArgs({ ...INITIAL, ref: "IPG-1", repo: "r", harness: "" })).not.toContain("--harness")
    expect(buildReviewArgs({ ...INITIAL, ref: "u", repo: "r", harness: "agy" })).toEqual(
      expect.arrayContaining(["--harness", "agy"]),
    )
    expect(buildReviewArgs({ ...INITIAL, ref: "u", repo: "r", harness: "" })).not.toContain("--harness")
  })
})
