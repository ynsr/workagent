import { describe, expect, it } from "vitest"
import { resumeCommand, shellJoin, shellQuote } from "@/lib/format"

describe("resumeCommand", () => {
  it("formats omp resume command when harnessName is omp", () => {
    expect(resumeCommand("/home/x/wt", "/home/x/runs/omp/s.jsonl", "omp")).toBe(
      "cd '/home/x/wt' && omp --resume '/home/x/runs/omp/s.jsonl'",
    )
  })

  it("formats agy-guard conversation command when harnessName is agy", () => {
    expect(resumeCommand("/home/x/wt", "conv-1", "agy")).toBe(
      "cd '/home/x/wt' && agy-guard --conversation 'conv-1'",
    )
  })

  it("defaults to agy-guard when harnessName is empty or omitted", () => {
    expect(resumeCommand("/home/x/wt", "conv-2")).toBe(
      "cd '/home/x/wt' && agy-guard --conversation 'conv-2'",
    )
    expect(resumeCommand("/home/x/wt", "conv-2", "")).toBe(
      "cd '/home/x/wt' && agy-guard --conversation 'conv-2'",
    )
    expect(resumeCommand("/home/x/wt", "")).toBe("")
    expect(resumeCommand("", "conv-2")).toBe("")
  })

  it("never passes filesystem paths or .jsonl files to --conversation", () => {
    expect(resumeCommand("/home/x/wt", "/home/x/runs/agy/IPG-5/s.jsonl", "agy")).toBe(
      "cd '/home/x/wt' && agy-guard",
    )
    expect(resumeCommand("/home/x/wt", "s.jsonl", "agy")).toBe(
      "cd '/home/x/wt' && agy-guard",
    )
    expect(resumeCommand("/home/x/wt", "C:\\runs\\s.jsonl")).toBe(
      "cd '/home/x/wt' && agy-guard",
    )
  })

  it("escapes single quotes for POSIX shells", () => {
    expect(resumeCommand("/home/o'malley/wt", "conv'1", "agy")).toBe(
      "cd '/home/o'\\''malley/wt' && agy-guard --conversation 'conv'\\''1'",
    )
    expect(resumeCommand("/home/o'malley/wt", "/tmp/a'b.jsonl", "omp")).toBe(
      "cd '/home/o'\\''malley/wt' && omp --resume '/tmp/a'\\''b.jsonl'",
    )
  })
})

describe("shellQuote / shellJoin (issue #197)", () => {
  it("leaves safe tokens unquoted and quotes whitespace/metacharacters", () => {
    expect(shellQuote("review_fix")).toBe("review_fix")
    expect(shellQuote("--harness")).toBe("--harness")
    expect(shellQuote("")).toBe("''")
    expect(shellQuote('[{"kind":"action"}]')).toBe(`'[{"kind":"action"}]'`)
    expect(shellQuote("it's\nmultiline")).toBe(`'it'\\''s\nmultiline'`)
  })

  it("joins argv arrays with shell-safe quoting for copy-paste", () => {
    expect(
      shellJoin([
        "flow",
        "run",
        "review_fix",
        "feat-x",
        "--steps",
        '[{"kind":"action","config":{"extra_prompt":"Print \\"Hey.\\""}}]',
        "--yes",
      ]),
    ).toBe(
      `flow run review_fix feat-x --steps '[{"kind":"action","config":{"extra_prompt":"Print \\"Hey.\\""}}]' --yes`,
    )
    expect(shellJoin([])).toBe("")
    expect(shellJoin(undefined)).toBe("")
  })
})
