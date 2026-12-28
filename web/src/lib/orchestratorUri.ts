import type { OrchestratorMetadata } from "@/lib/api"

export type ResolvedOrchestrator =
  | {
      mode: "web"
      harness: "gmd"
      kind: "chat"
      uri: string
      url: string
      resumeCommand: ""
    }
  | {
      mode: "pty"
      harness: "agy" | "omp"
      kind: "conversation" | "session" | "file"
      uri: string
      target: string
      resumeCommand: string
    }

const TOKEN_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]*$/

function shellQuote(value: string): string {
  if (/^[A-Za-z0-9_@%+=:,./-]+$/.test(value)) return value
  return `'${value.replaceAll("'", "'\\''")}'`
}

function isSafeHttpsUrl(raw: string): string | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol !== "https:" || !parsed.hostname) return null
    return trimmed
  } catch {
    return null
  }
}

function normalizePosixAbsPath(raw: string): string | null {
  if (/[\0\r\n]/.test(raw)) return null
  let norm = raw
  while (norm.startsWith("//")) {
    norm = norm.slice(1)
  }
  if (!norm.startsWith("/")) return null
  const parts = norm.split("/")
  if (parts.some((p) => p === "..")) return null
  return norm
}

/** Parse a canonical multi-harness orchestrator URI (`gmd://chat/https://...`,
 * bare `https://...`, `agy://conversation/<cid>`, `omp://session/<sid>`,
 * `omp://file/<path>`). Rejects non-https URLs and malformed targets. */
export function parseOrchestratorUri(raw: string | null | undefined): ResolvedOrchestrator | null {
  const text = (raw ?? "").trim()
  if (!text) return null

  if (text.startsWith("https://")) {
    const safeUrl = isSafeHttpsUrl(text)
    if (!safeUrl || new URL(safeUrl).hostname !== "gemini.google.com") return null
    return {
      mode: "web",
      harness: "gmd",
      kind: "chat",
      uri: `gmd://chat/${safeUrl}`,
      url: safeUrl,
      resumeCommand: "",
    }
  }

  const schemeIdx = text.indexOf("://")
  if (schemeIdx <= 0) return null
  const scheme = text.slice(0, schemeIdx).toLowerCase().trim()
  const rest = text.slice(schemeIdx + 3)

  if (scheme === "gmd") {
    const slashIdx = rest.indexOf("/")
    if (slashIdx <= 0) return null
    const kind = rest.slice(0, slashIdx).toLowerCase().trim()
    const target = rest.slice(slashIdx + 1)
    if (kind !== "chat") return null
    const safeUrl = isSafeHttpsUrl(target)
    if (!safeUrl) return null
    return {
      mode: "web",
      harness: "gmd",
      kind: "chat",
      uri: `gmd://chat/${safeUrl}`,
      url: safeUrl,
      resumeCommand: "",
    }
  }

  if (scheme === "agy") {
    const slashIdx = rest.indexOf("/")
    if (slashIdx <= 0) return null
    const kind = rest.slice(0, slashIdx).toLowerCase().trim()
    const target = rest.slice(slashIdx + 1)
    if (kind !== "conversation" || !TOKEN_RE.test(target)) return null
    return {
      mode: "pty",
      harness: "agy",
      kind: "conversation",
      uri: `agy://conversation/${target}`,
      target,
      resumeCommand: `agy-guard --dangerously-skip-permissions --conversation ${shellQuote(target)}`,
    }
  }

  if (scheme === "omp") {
    let kind: string
    let target: string
    if (rest.toLowerCase().startsWith("file:///")) {
      kind = "file"
      target = rest.slice("file://".length)
    } else {
      const slashIdx = rest.indexOf("/")
      if (slashIdx <= 0) return null
      kind = rest.slice(0, slashIdx).toLowerCase().trim()
      target = rest.slice(slashIdx + 1)
    }
    if (kind === "session") {
      if (!TOKEN_RE.test(target)) return null
      return {
        mode: "pty",
        harness: "omp",
        kind: "session",
        uri: `omp://session/${target}`,
        target,
        resumeCommand: `omp --approval-mode=yolo --resume ${shellQuote(target)}`,
      }
    }
    if (kind === "file") {
      const normPath = normalizePosixAbsPath(target)
      if (!normPath) return null
      return {
        mode: "pty",
        harness: "omp",
        kind: "file",
        uri: `omp://file/${normPath}`,
        target: normPath,
        resumeCommand: `omp --approval-mode=yolo --resume ${shellQuote(normPath)}`,
      }
    }
  }

  return null
}

/** Combine raw `notify_orchestrator_uri` with optional backend-resolved `OrchestratorMetadata`. */
export function resolveOrchestratorTarget(
  uri?: string | null,
  meta?: OrchestratorMetadata | null,
): ResolvedOrchestrator | null {
  const trimmedUri = (uri ?? "").trim()
  const effectiveUri = trimmedUri.length > 0 ? trimmedUri : (meta?.uri ?? "").trim()
  const parsed = parseOrchestratorUri(effectiveUri)
  if (!parsed) return null
  if (parsed.mode === "pty" && meta?.mode === "pty" && meta.resume_command?.trim()) {
    return { ...parsed, resumeCommand: meta.resume_command.trim() }
  }
  return parsed
}
