import { describe, expect, it } from "vitest"
import { builderToSpec, specToBuilder } from "./pipelineBuilderSpec"

describe("pipelineBuilderSpec round-trip", () => {
  it("preserves explicit empty depends_on, omitted depends_on, advanced fields, structured hooks, and 0 concurrency", () => {
    const original = {
      name: "Advanced",
      on_failure: "fail-fast",
      max_concurrency: 0,
      max_per_repo: 0,
      waves: [
        {
          name: "w0",
          pre_wave: [{ cmd: "pytest -q", repo: "workagent" }],
          items: [
            {
              id: "a",
              kind: "flow",
              steps: [{ kind: "start" }],
              ref: "org/repo#1",
              repo: "workagent",
              harness: "omp",
              depends_on: [],
            },
            {
              id: "b",
              kind: "action",
              action: "review",
              ref: "org/repo#2",
            },
          ],
        },
      ],
    }

    const roundTripped = builderToSpec(specToBuilder(original))
    expect(roundTripped.max_concurrency).toBe(0)
    expect(roundTripped.max_per_repo).toBe(0)

    const waves = roundTripped.waves as Record<string, unknown>[]
    expect(waves[0]?.pre_wave).toEqual([{ cmd: "pytest -q", repo: "workagent" }])

    const items = waves[0]?.items as Record<string, unknown>[]
    expect(items[0]).toMatchObject({
      id: "a",
      kind: "flow",
      steps: [{ kind: "start" }],
      repo: "workagent",
      harness: "omp",
      depends_on: [],
    })
    expect(items[0]).not.toHaveProperty("template")
    expect(items[1]).not.toHaveProperty("depends_on")
  })
})
