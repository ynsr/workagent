import { useEffect, useRef, useState } from "react"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Check, Copy, Download, Square, X } from "@/components/ui/icon"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { artifactContentUrl, fetchArtifactText, type Artifact } from "@/lib/api"
import { exactDateTime, relativeDate } from "@/lib/format"
import { useArtifactDetail } from "@/lib/queries"
import { cn } from "@/lib/utils"

function isMarkdown(filename: string, mimeType: string): boolean {
  const lower = filename.toLowerCase()
  return (
    mimeType.startsWith("text/markdown") ||
    lower.endsWith(".md") ||
    lower.endsWith(".markdown")
  )
}

function isImage(mimeType: string): boolean {
  return mimeType.toLowerCase().startsWith("image/")
}

function isTextLike(filename: string, mimeType: string): boolean {
  const mime = mimeType.toLowerCase()
  if (
    mime.startsWith("text/") ||
    mime === "application/json" ||
    mime === "application/yaml" ||
    mime === "application/toml" ||
    mime === "application/xml" ||
    mime.endsWith("+json") ||
    mime.endsWith("+xml")
  ) {
    return true
  }
  const lower = filename.toLowerCase()
  return /\.(txt|log|json|ya?ml|toml|ini|cfg|csv|tsv|sql|sh|py|ts|tsx|js|jsx|css|html|xml)$/.test(lower)
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export interface ArtifactReaderDialogProps {
  artifact: Artifact | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function ArtifactReaderDialog({
  artifact,
  open,
  onOpenChange,
}: ArtifactReaderDialogProps) {
  const [expanded, setExpanded] = useState(false)
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null)
  const [textContent, setTextContent] = useState<string | null>(null)
  const [loadingContent, setLoadingContent] = useState(false)
  const [contentError, setContentError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const copyTimerRef = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current)
        copyTimerRef.current = null
      }
    }
  }, [])

  const detailQ = useArtifactDetail(open && artifact ? artifact.id : null)
  const activeArtifact = detailQ.data?.artifact ?? artifact
  const versions = detailQ.data?.versions ?? []
  const effectiveVersion =
    selectedVersion ?? activeArtifact?.current_version ?? 1
  const versionMeta = versions.find((v) => v.version === effectiveVersion)
  const filename = versionMeta?.filename ?? activeArtifact?.filename ?? ""
  const mimeType = versionMeta?.mime_type ?? activeArtifact?.mime_type ?? "application/octet-stream"
  const sizeBytes = versionMeta?.size_bytes ?? activeArtifact?.size_bytes ?? 0

  const mdMode = isMarkdown(filename, mimeType)
  const imgMode = isImage(mimeType)
  const textMode = !mdMode && !imgMode && isTextLike(filename, mimeType)

  useEffect(() => {
    setSelectedVersion(null)
    setCopied(false)
  }, [artifact?.id, open])

  const activeArtifactId = activeArtifact?.id ?? null

  useEffect(() => {
    if (!open || !activeArtifactId || imgMode || (!mdMode && !textMode)) {
      setTextContent(null)
      setContentError(null)
      setLoadingContent(false)
      return
    }
    let cancelled = false
    setLoadingContent(true)
    setContentError(null)
    fetchArtifactText(activeArtifactId, effectiveVersion)
      .then((text) => {
        if (!cancelled) setTextContent(text)
      })
      .catch((err) => {
        if (!cancelled) {
          setContentError(err instanceof Error ? err.message : "Failed to load artifact")
          setTextContent(null)
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingContent(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, activeArtifactId, effectiveVersion, mdMode, textMode, imgMode])

  async function handleCopy() {
    if (textContent === null) return
    try {
      await navigator.clipboard.writeText(textContent)
      setCopied(true)
      toast.success("Copied artifact content")
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current)
      }
      copyTimerRef.current = window.setTimeout(() => {
        copyTimerRef.current = null
        setCopied(false)
      }, 1500)
    } catch {
      toast.error("Failed to copy to clipboard")
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className={cn(
          expanded
            ? "max-w-[96vw] h-[94vh] max-h-[94vh]"
            : "max-w-4xl h-[82vh] max-h-[82vh]",
        )}
        data-testid="artifact-reader-dialog"
      >
        <DialogHeader className="bg-muted/30 shrink-0">
          <div className="min-w-0 flex-1 space-y-0.5">
            <div className="flex items-center gap-2">
              <DialogTitle className="truncate font-mono">{filename || "Artifact"}</DialogTitle>
              {activeArtifact ? (
                <Badge variant="outline" className="text-[10px] uppercase">
                  {activeArtifact.kind}
                </Badge>
              ) : null}
            </div>
            {activeArtifact ? (
              <DialogDescription className="flex flex-wrap items-center gap-x-2 text-[11px]">
                <span className="font-mono">{activeArtifact.id}</span>
                <span>•</span>
                <span>{mimeType}</span>
                <span>•</span>
                <span>{formatBytes(sizeBytes)}</span>
                <span>•</span>
                <span title={exactDateTime(versionMeta?.created_at ?? activeArtifact.updated_at)}>
                  {relativeDate(versionMeta?.created_at ?? activeArtifact.updated_at)}
                </span>
              </DialogDescription>
            ) : null}
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {versions.length > 0 ? (
              <Select
                value={String(effectiveVersion)}
                onValueChange={(val) => setSelectedVersion(Number(val))}
              >
                <SelectTrigger className="h-7 w-24 font-mono text-xs" aria-label="Artifact version">
                  <SelectValue placeholder={`v${effectiveVersion}`} />
                </SelectTrigger>
                <SelectContent>
                  {versions.map((v) => (
                    <SelectItem key={v.version} value={String(v.version)} className="font-mono text-xs">
                      v{v.version}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            ) : null}

            {(mdMode || textMode) && textContent !== null ? (
              <Button
                variant="outline"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => void handleCopy()}
                aria-label="Copy content"
              >
                {copied ? <Check className="mr-1 size-3.5" /> : <Copy className="mr-1 size-3.5" />}
                {copied ? "Copied" : "Copy"}
              </Button>
            ) : null}

            {activeArtifact ? (
              <Button variant="outline" size="sm" className="h-7 px-2 text-xs" asChild>
                <a
                  href={artifactContentUrl(activeArtifact.id, {
                    version: effectiveVersion,
                    download: true,
                  })}
                  download={filename}
                >
                  <Download className="mr-1 size-3.5" />
                  Download
                </a>
              </Button>
            ) : null}

            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2 text-xs"
              onClick={() => setExpanded((prev) => !prev)}
              aria-label={expanded ? "Restore size" : "Expand"}
              data-testid="artifact-expand-toggle"
            >
              <Square className="mr-1 size-3" />
              {expanded ? "Restore" : "Expand"}
            </Button>

            <Button
              variant="ghost"
              size="icon"
              className="size-7"
              onClick={() => onOpenChange(false)}
              aria-label="Close"
            >
              <X className="size-4" />
            </Button>
          </div>
        </DialogHeader>

        <div className="bg-background min-h-0 flex-1 overflow-auto p-4">
          {loadingContent ? (
            <div className="space-y-2">
              <Skeleton className="h-5 w-1/3" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-5/6" />
              <Skeleton className="h-32 w-full" />
            </div>
          ) : contentError ? (
            <div className="border-border bg-muted/40 text-destructive rounded-md border p-3 text-xs">
              {contentError}
            </div>
          ) : mdMode ? (
            <div
              className="text-foreground space-y-3 text-sm leading-relaxed"
              data-testid="artifact-markdown-view"
            >
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  h1: ({ children }) => (
                    <h1 className="text-foreground border-border border-b pb-1.5 text-xl font-semibold">
                      {children}
                    </h1>
                  ),
                  h2: ({ children }) => (
                    <h2 className="text-foreground pt-2 text-lg font-semibold">{children}</h2>
                  ),
                  h3: ({ children }) => (
                    <h3 className="text-foreground pt-1 text-base font-semibold">{children}</h3>
                  ),
                  p: ({ children }) => <p className="text-foreground">{children}</p>,
                  a: ({ href, children }) => (
                    <a
                      href={href}
                      target="_blank"
                      rel="noreferrer"
                      className="text-primary underline underline-offset-2"
                    >
                      {children}
                    </a>
                  ),
                  ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
                  ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
                  blockquote: ({ children }) => (
                    <blockquote className="border-border bg-muted/40 text-muted-foreground rounded-r-md border-l-2 px-3 py-1.5">
                      {children}
                    </blockquote>
                  ),
                  table: ({ children }) => (
                    <div className="border-border overflow-x-auto rounded-md border">
                      <table className="w-full border-collapse text-left text-xs">{children}</table>
                    </div>
                  ),
                  thead: ({ children }) => <thead className="bg-muted">{children}</thead>,
                  th: ({ children }) => (
                    <th className="border-border text-foreground border-b px-3 py-1.5 font-semibold">
                      {children}
                    </th>
                  ),
                  td: ({ children }) => (
                    <td className="border-border text-foreground border-b px-3 py-1.5 align-top">
                      {children}
                    </td>
                  ),
                  pre: ({ children }) => (
                    <pre className="bg-muted border-border text-foreground overflow-x-auto rounded-md border p-3 font-mono text-xs">
                      {children}
                    </pre>
                  ),
                  code: ({ className, children }) => {
                    const isBlock = Boolean(className?.includes("language-"))
                    return (
                      <code
                        className={cn(
                          "font-mono text-xs",
                          isBlock ? "text-foreground" : "bg-muted text-foreground rounded px-1 py-0.5",
                          className,
                        )}
                      >
                        {children}
                      </code>
                    )
                  },
                }}
              >
                {textContent ?? ""}
              </ReactMarkdown>
            </div>
          ) : imgMode && activeArtifact ? (
            <div className="flex items-center justify-center p-2" data-testid="artifact-image-view">
              <img
                src={artifactContentUrl(activeArtifact.id, { version: effectiveVersion })}
                alt={filename}
                className="border-border max-h-[68vh] max-w-full rounded-md border object-contain"
              />
            </div>
          ) : textMode ? (
            <pre
              className="bg-muted text-foreground border-border overflow-x-auto rounded-md border p-3 font-mono text-xs leading-relaxed"
              data-testid="artifact-text-view"
            >
              {textContent ?? ""}
            </pre>
          ) : activeArtifact ? (
            <div
              className="border-border bg-muted/20 flex flex-col items-center justify-center gap-3 rounded-md border p-8 text-center text-xs"
              data-testid="artifact-binary-view"
            >
              <p className="text-foreground font-medium">Binary artifact preview not available</p>
              <p className="text-muted-foreground">
                {filename} ({mimeType}, {formatBytes(sizeBytes)})
              </p>
              <Button variant="default" size="sm" asChild>
                <a
                  href={artifactContentUrl(activeArtifact.id, {
                    version: effectiveVersion,
                    download: true,
                  })}
                  download={filename}
                >
                  <Download className="mr-1.5 size-3.5" />
                  Download file
                </a>
              </Button>
            </div>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  )
}
