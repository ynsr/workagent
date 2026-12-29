import { afterEach, describe, expect, it, vi } from "vitest"
import { ApiError, api } from "./api"

describe("api error detail extraction", () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("surfaces FastAPI detail strings on non-OK responses", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "no plan file found for prodtest 'IPG-99'" }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      }),
    )

    await expect(api.prodtestPlan("IPG-99")).rejects.toMatchObject({
      name: "ApiError",
      status: 404,
      code: "http_error",
      message: "no plan file found for prodtest 'IPG-99'",
    })
  })

  it("falls back to HTTP status message when detail is empty or whitespace", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "   " }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      }),
    )

    await expect(api.prodtestPlan("IPG-99")).rejects.toEqual(
      new ApiError(404, "http_error", "Request failed with HTTP 404"),
    )
  })
})

describe("api Content-Type header handling", () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("sends Content-Type: application/json for attachOrchestrator", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ uri: "gmd://chat/https://gemini.google.com/app/1", owner_type: "run", owner_id: "db-5367", resolved_owner_type: "run", resolved_owner_id: "db-5367", already_existed: false, orchestrator: { uri: "gmd://chat/https://gemini.google.com/app/1", harness: "gmd", mode: "external_url", kind: "chat", target: "https://gemini.google.com/app/1", url: "https://gemini.google.com/app/1" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )

    await api.attachOrchestrator({ owner_type: "run", owner_id: "db-5367" })

    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/orchestrator/attach",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ owner_type: "run", owner_id: "db-5367" }),
      }),
    )
  })

  it("sends Content-Type: application/json for startOrchestrator", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ uri: "gmd://chat/https://gemini.google.com/app/2", orchestrator: { uri: "gmd://chat/https://gemini.google.com/app/2", harness: "gmd", mode: "external_url", kind: "chat", target: "https://gemini.google.com/app/2", url: "https://gemini.google.com/app/2" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )

    await api.startOrchestrator({ goal: "triage", repos: ["workagent"] })

    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/orchestrator/start",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ goal: "triage", repos: ["workagent"] }),
      }),
    )
  })

  it("does not attach Content-Type to bodyless POST requests", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ id: "db-1", state: "cancelled" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )

    await api.cancelRun("db-1")

    expect(fetchSpy).toHaveBeenCalledWith("/api/runs/db-1/cancel", { method: "POST" })
  })

  it("auto-fills Content-Type for string bodies without headers and preserves explicit ones", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ pipeline: { id: "p-1" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )

    // pausePipeline passes string body without explicit headers -> auto-filled
    await api.pausePipeline("p-1")
    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/pipelines/p-1/pause",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      }),
    )

    // login passes explicit Content-Type -> preserved without duplication
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ authenticated: true, username: "bs", expires_at: 1 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )
    await api.login("bs", "secret")
    expect(fetchSpy).toHaveBeenLastCalledWith(
      "/api/auth/login",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
      }),
    )
  })
})
