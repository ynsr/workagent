import { describe, expect, it } from "vitest"
import type { ConfigInfo } from "@/lib/api"
import { isAcpSupported, isBareTerminalSupported, resolveEffectiveHarness } from "@/lib/harness"
import { resumeCommand } from "@/lib/format"

const CFG: ConfigInfo = {
  default_harness: "agy",
  supported_harnesses: ["agy", "gmd", "omp"],
  harnesses: [
    { name: "agy", label: "Antigravity (agy-guard)", binary: "agy-guard", available: true, supports_acp: true, supports_bare_terminal: true },
    { name: "gmd", label: "Gemini Web", binary: "gmd", available: true, supports_acp: false, supports_bare_terminal: false },
    { name: "omp", label: "OMP (omp)", binary: "omp", available: true, supports_acp: true, supports_bare_terminal: true },
  ],
}

describe("harness capability helpers", () => {
  it("resolves effective harness and ACP/bare-terminal support", () => {
    expect(resolveEffectiveHarness(CFG, "")).toBe("agy")
    expect(resolveEffectiveHarness(CFG, "gmd")).toBe("gmd")
    expect(isAcpSupported(CFG, "gmd")).toBe(false)
    expect(isBareTerminalSupported(CFG, "gmd")).toBe(false)
    expect(isAcpSupported(CFG, "agy")).toBe(true)
    expect(isAcpSupported(undefined, "gmd")).toBe(true)

    const gmdDefault: ConfigInfo = { ...CFG, default_harness: "gmd" }
    expect(resolveEffectiveHarness(gmdDefault, "")).toBe("gmd")
    expect(isAcpSupported(gmdDefault, "")).toBe(false)
    expect(isBareTerminalSupported(gmdDefault, "")).toBe(false)
  })

  it("formats gmd resumeCommand", () => {
    expect(resumeCommand("/wt", "https://gemini.google.com/app/abc", "gmd"))
      .toBe("cd '/wt' && gmd ask --chat-url 'https://gemini.google.com/app/abc'")
    expect(resumeCommand("/wt", "/tmp/sess.jsonl", "gmd"))
      .toBe("cd '/wt' && gmd ask --continue")
  })
})
