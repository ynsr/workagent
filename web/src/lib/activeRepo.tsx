import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import { useLocation, useSearchParams } from "react-router-dom"
import type { Repo } from "@/lib/api"
import { useRepos } from "@/lib/queries"

export const ACTIVE_REPO_STORAGE_KEY = "workagent-active-repo"

const EXCLUDED_PREFIXES = ["/repos", "/trackers", "/links", "/settings", "/doctor"] as const

/** Pages that display global configuration/mappings and ignore the active repo scope. */
/* eslint-disable-next-line react-refresh/only-export-components */
export function isRepoScopeExcludedPath(pathname: string): boolean {
  const norm = pathname || "/"
  return EXCLUDED_PREFIXES.some((prefix) => norm === prefix || norm.startsWith(`${prefix}/`))
}

function readStoredRepo(): string {
  try {
    return (localStorage.getItem(ACTIVE_REPO_STORAGE_KEY) ?? "").trim()
  } catch {
    return ""
  }
}

function writeStoredRepo(value: string): void {
  try {
    if (value) localStorage.setItem(ACTIVE_REPO_STORAGE_KEY, value)
    else localStorage.removeItem(ACTIVE_REPO_STORAGE_KEY)
  } catch {
    /* storage unavailable — state still applies for the session */
  }
}

export interface ActiveRepoContextValue {
  activeRepo: string
  setActiveRepo: (next: string) => void
  isExcluded: boolean
  isReady: boolean
  repos: Repo[]
}

const ActiveRepoContext = createContext<ActiveRepoContextValue | null>(null)

export function ActiveRepoProvider({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  const [params, setParams] = useSearchParams()
  const { data: reposData } = useRepos()

  const isExcluded = isRepoScopeExcludedPath(pathname)
  const urlRepo = isExcluded ? "" : (params.get("repo") ?? "").trim()
  const lastUrlRepoRef = useRef<string>("")

  const [rawRepo, setRawRepo] = useState<string>(() => urlRepo || readStoredRepo())

  // When a deep link arrives with a non-empty ?repo=<val> on a scoped route, adopt and persist it.
  useEffect(() => {
    if (urlRepo === lastUrlRepoRef.current) return
    lastUrlRepoRef.current = urlRepo
    if (urlRepo) {
      setRawRepo(urlRepo)
      writeStoredRepo(urlRepo)
    }
  }, [urlRepo])

  const isReady = reposData !== undefined
  const repos = useMemo(() => reposData ?? [], [reposData])
  const isKnown =
    rawRepo === "" ||
    rawRepo === "(other)" ||
    repos.some((r) => r.name === rawRepo)

  const activeRepo = !isReady ? rawRepo : isKnown ? rawRepo : ""

  // Drop stale stored repo once the registered repo list has loaded.
  useEffect(() => {
    if (isReady && rawRepo && !isKnown) {
      setRawRepo("")
      writeStoredRepo("")
    }
  }, [isReady, rawRepo, isKnown])

  const setActiveRepo = useCallback(
    (next: string) => {
      const cleaned = next.trim()
      setRawRepo(cleaned)
      writeStoredRepo(cleaned)
      if (!isExcluded && params.has("repo")) {
        const nextParams = new URLSearchParams(params)
        nextParams.delete("repo")
        setParams(nextParams, { replace: true })
      }
    },
    [isExcluded, params, setParams],
  )

  const value = useMemo<ActiveRepoContextValue>(
    () => ({ activeRepo, setActiveRepo, isExcluded, isReady, repos }),
    [activeRepo, setActiveRepo, isExcluded, isReady, repos],
  )

  return <ActiveRepoContext.Provider value={value}>{children}</ActiveRepoContext.Provider>
}

/* eslint-disable-next-line react-refresh/only-export-components */
export function useActiveRepo(): ActiveRepoContextValue {
  const ctx = useContext(ActiveRepoContext)
  const [params, setParams] = useSearchParams()
  const { data: reposData } = useRepos()
  const fallbackRepos = useMemo(() => reposData ?? [], [reposData])
  const setFallbackRepo = useCallback(
    (next: string) => {
      const cleaned = next.trim()
      const p = new URLSearchParams(params)
      if (cleaned) p.set("repo", cleaned)
      else p.delete("repo")
      setParams(p, { replace: true })
    },
    [params, setParams],
  )
  const fallback = useMemo<ActiveRepoContextValue>(() => {
    const isReady = reposData !== undefined
    const raw = (params.get("repo") ?? "").trim()
    const isKnown = raw === "" || raw === "(other)" || fallbackRepos.some((r) => r.name === raw)
    const activeRepo = !isReady ? raw : isKnown ? raw : ""
    return { activeRepo, setActiveRepo: setFallbackRepo, isExcluded: false, isReady, repos: fallbackRepos }
  }, [reposData, params, fallbackRepos, setFallbackRepo])
  return ctx ?? fallback
}
