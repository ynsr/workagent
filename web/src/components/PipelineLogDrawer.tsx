import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Copy, RefreshCw, X } from "@/components/ui/icon"
import { Skeleton } from "@/components/ui/skeleton"
import { Tooltip } from "@/components/ui/tooltip"
import { usePipelineLog } from "@/lib/queries"

export interface PipelineLogDrawerProps {
  pipelineId: string
  pipelineName: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function PipelineLogDrawer({
  pipelineId,
  pipelineName,
  open,
  onOpenChange,
}: PipelineLogDrawerProps) {
  const logQ = usePipelineLog(pipelineId, open)
  const lines = logQ.data?.lines ?? []

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(lines.join("\n"))
      toast.success("Copied coordinator log")
    } catch {
      toast.error("Could not copy log to clipboard")
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <DialogTitle>Coordinator log — {pipelineName}</DialogTitle>
              <DialogDescription className="font-mono text-xs">
                {pipelineId}
                {logQ.data?.truncated ? " · showing last 200 lines" : ""}
              </DialogDescription>
            </div>
            <div className="flex items-center gap-1.5">
              <Button
                size="xs"
                variant="quiet"
                disabled={logQ.isFetching}
                onClick={() => void logQ.refetch()}
              >
                <RefreshCw className={`size-3.5 ${logQ.isFetching ? "animate-spin motion-reduce:animate-none" : ""}`} />
                Refresh
              </Button>
              <Button
                size="xs"
                variant="quiet"
                disabled={lines.length === 0}
                onClick={() => void handleCopy()}
              >
                <Copy className="size-3.5" />
                Copy
              </Button>
              <Tooltip label="Close">
                <Button
                  size="icon-sm"
                  variant="quiet"
                  aria-label="Close"
                  onClick={() => onOpenChange(false)}
                >
                  <X className="size-4" />
                </Button>
              </Tooltip>
            </div>
          </div>
        </DialogHeader>

        <div className="max-h-[65vh] overflow-auto rounded-md border border-border/70 bg-muted/30 p-3">
          {logQ.isPending ? (
            <div className="space-y-2">
              <Skeleton className="h-4 w-3/4" />
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-4 w-5/6" />
            </div>
          ) : logQ.error ? (
            <p className="text-xs text-destructive">
              {logQ.error instanceof Error ? logQ.error.message : "Failed to load log"}
            </p>
          ) : !logQ.data?.exists || lines.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              No coordinator log output yet for this pipeline.
            </p>
          ) : (
            <pre className="whitespace-pre-wrap break-all font-mono text-xs leading-relaxed text-foreground">
              {lines.join("\n")}
            </pre>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
