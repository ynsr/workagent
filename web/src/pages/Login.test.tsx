import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"
import { ApiError, api, type AuthStatus } from "@/lib/api"
import { Login } from "./Login"

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function renderLogin(authStatus: AuthStatus, initialPath = "/login") {
  vi.spyOn(api, "authStatus").mockResolvedValue(authStatus)
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialPath]}>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/" element={<div>Dashboard Home</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe("Login page", () => {
  it("shows validation error when submitted empty", async () => {
    const user = userEvent.setup()
    renderLogin({ enabled: true, authenticated: false, username: null, expires_at: null })

    await user.click(screen.getByRole("button", { name: "Sign in" }))
    expect(screen.getByRole("alert")).toHaveTextContent("Enter both username and password.")
  })

  it("shows server error on invalid credentials", async () => {
    const user = userEvent.setup()
    vi.spyOn(api, "login").mockRejectedValue(
      new ApiError(401, "invalid_credentials", "Invalid username or password"),
    )
    renderLogin({ enabled: true, authenticated: false, username: null, expires_at: null })

    await user.type(screen.getByLabelText("Username"), "test-user")
    await user.type(screen.getByLabelText("Password"), "wrong-password")
    await user.click(screen.getByRole("button", { name: "Sign in" }))

    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid username or password")
  })

  it("signs in and redirects to home on valid credentials", async () => {
    const user = userEvent.setup()
    const loginSpy = vi.spyOn(api, "login").mockResolvedValue({
      authenticated: true,
      username: "test-user",
      expires_at: Math.floor(Date.now() / 1000) + 60 * 86400,
    })
    renderLogin({ enabled: true, authenticated: false, username: null, expires_at: null })

    await user.type(screen.getByLabelText("Username"), "test-user")
    await user.type(screen.getByLabelText("Password"), "test-password-placeholder")
    await user.click(screen.getByRole("button", { name: "Sign in" }))

    await waitFor(() => {
      expect(loginSpy).toHaveBeenCalledWith("test-user", "test-password-placeholder")
      expect(screen.getByText("Dashboard Home")).toBeInTheDocument()
    })
    expect(api.authStatus).toHaveBeenCalledTimes(1)
  })

  it("redirects immediately when auth is disabled", async () => {
    renderLogin({ enabled: false, authenticated: true, username: null, expires_at: null })
    expect(await screen.findByText("Dashboard Home")).toBeInTheDocument()
  })

  it("shows concise generic error copy without 'Please' on unexpected failure", async () => {
    const user = userEvent.setup()
    vi.spyOn(api, "login").mockRejectedValue(new Error("network error"))
    renderLogin({ enabled: true, authenticated: false, username: null, expires_at: null })

    await user.type(screen.getByLabelText("Username"), "test-user")
    await user.type(screen.getByLabelText("Password"), "test-password-placeholder")
    await user.click(screen.getByRole("button", { name: "Sign in" }))

    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("Sign in failed. Try again.")
    expect(alert.textContent).not.toMatch(/please/i)
  })
})
