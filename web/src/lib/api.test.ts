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
