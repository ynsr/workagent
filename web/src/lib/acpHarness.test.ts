import { describe, expect, it } from "vitest"
import { modelEffortArgs, modelEffortFlags, parseAcpBlocks } from "@/lib/harness"
import { RUN_MODE_OPTIONS, coerceRunMode, runModeArgs } from "@/lib/launchConfig"
import { loadLaunchPrefs } from "@/lib/launchPrefs"
import { actionRunModeOf, buildImmediateActionArgs } from "@/lib/messageRunConfig"
import { messageRunModeArgs } from "@/lib/messageLaunchConfig"
import { specToBuilder } from "@/lib/pipelineBuilderSpec"

describe("Run mode data layer (issue #412)", () => {
  it("exposes only headless and terminal in RUN_MODE_OPTIONS and coerces legacy modes", () => {
    expect(RUN_MODE_OPTIONS.map((o) => o.value)).toEqual(["headless", "terminal"])
    expect(runModeArgs("headless")).toEqual(["--launch"])
    expect(runModeArgs("terminal")).toEqual(["--terminal"])
    expect(coerceRunMode("acp")).toBe("headless")
    expect(coerceRunMode("preview")).toBe("headless")
    expect(coerceRunMode("terminal")).toBe("terminal")
  })

  it("message run modes map headless and terminal", () => {
    expect(messageRunModeArgs("headless")).toEqual(["--launch"])
    expect(messageRunModeArgs("terminal")).toEqual(["--terminal"])
  })

  it("actionRunModeOf coerces legacy preview/acp and bogus values to headless", () => {
    expect(actionRunModeOf({ default_options: { run_mode: "acp" } })).toBe("headless")
    expect(actionRunModeOf({ default_options: { run_mode: "preview" } })).toBe("headless")
    expect(actionRunModeOf({ default_options: { run_mode: "bogus" } })).toBe("headless")
    expect(actionRunModeOf({ default_options: { run_mode: "terminal" } })).toBe("terminal")
  })

  it("buildImmediateActionArgs maps legacy acp/preview to --launch", () => {
    expect(buildImmediateActionArgs("audit", "jira:IPG-1", "acp", "")).toEqual(
      ["run", "audit", "jira:IPG-1", "--launch", "--yes"],
    )
    expect(buildImmediateActionArgs("audit", "jira:IPG-1", "preview", "")).toEqual(
      ["run", "audit", "jira:IPG-1", "--launch", "--yes"],
    )
  })

  it("modelEffortArgs emits flags only when non-empty", () => {
    expect(modelEffortArgs({ model: "", effort: "" })).toEqual([])
    expect(modelEffortArgs({ model: "m1", effort: "" })).toEqual(["--model", "m1"])
    expect(modelEffortArgs({ model: "", effort: "high" })).toEqual(["--effort", "high"])
    expect(modelEffortArgs({ model: "m1", effort: "high" })).toEqual(["--model", "m1", "--effort", "high"])
    expect(modelEffortFlags("", "x")).toEqual(["--effort", "x"])
  })

  it("loadLaunchPrefs and specToBuilder coerce legacy preview/acp to headless", () => {
    localStorage.setItem(
      "launch.prefs.v1",
      JSON.stringify({
        start: { runMode: "preview", startAction: "implement", base: "", harness: "", model: "", effort: "" },
        review: { runMode: "acp", thenFix: true, fixAction: "review", useReviewSession: false, harness: "", model: "", effort: "" },
        prodtest: { runMode: "preview", prodtestAction: "run", harness: "", model: "", effort: "" },
        sync: { merge: false, harness: "", model: "", effort: "" },
        adhoc: { runMode: "acp", harness: "", model: "", effort: "" },
      }),
    )
    const prefs = loadLaunchPrefs()
    expect(prefs.start.runMode).toBe("headless")
    expect(prefs.review.runMode).toBe("headless")
    expect(prefs.prodtest.runMode).toBe("headless")
    expect(prefs.adhoc.runMode).toBe("headless")

    const builder = specToBuilder({
      name: "legacy",
      waves: [
        {
          name: "w1",
          items: [
            { id: "a", kind: "action", action: "review", ref: "r1", run_mode: "acp" },
            { id: "b", kind: "action", action: "review", ref: "r2", run_mode: "preview" },
            { id: "c", kind: "action", action: "review", ref: "r3", run_mode: "terminal" },
          ],
        },
      ],
    })
    expect(builder.waves[0]?.items.map((i) => i.run_mode)).toEqual(["headless", "headless", "terminal"])
  })

  it("parseAcpBlocks skips a malformed head-truncated first line", () => {
    const blocks = parseAcpBlocks([
      { seq: 0, text: 'ACP:{"t":"message","text":"trunca' },
      { seq: 1, text: 'ACP:{"t":"message","text":"hello"}' },
      { seq: 2, text: "plain raw line" },
    ])
    expect(blocks.map((b) => b.kind)).toEqual(["message", "raw"])
  })
})
