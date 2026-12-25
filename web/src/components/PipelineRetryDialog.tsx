import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"

export interface PipelineRetryDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  pipelineName: string
  itemId?: string | null
  pending?: boolean
  onSubmit: (opts: { item_id?: string; fresh_retry: boolean; prompt?: string }) => Promise<void> | void
}

export function PipelineRetryDialog({
  open,
  onOpenChange,
  pipelineName,
  itemId,
  pending = false,
  onSubmit,
}: PipelineRetryDialogProps) {
  const [mode, setMode] = useState<"resume" | "fresh">("resume")
  const [prompt, setPrompt] = useState("")

  useEffect(() => {
    if (open) {
      setMode("resume")
      setPrompt("")
    }
  }, [open, itemId])

  const isFresh = mode === "fresh"

  const handleModeChange = (next: string) => {
    const m = next === "fresh" ? "fresh" : "resume"
    setMode(m)
    if (m === "fresh") {
      setPrompt("")
    }
  }

  const handleSubmit = async () => {
    const payload: { item_id?: string; fresh_retry: boolean; prompt?: string } = {
      fresh_retry: isFresh,
    }
    if (itemId) payload.item_id = itemId
    if (!isFresh && prompt.trim()) {
      payload.prompt = prompt.trim()
    }
    await onSubmit(payload)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader className="flex-col items-start gap-1">
          <DialogTitle>
            {itemId ? `Retry item ${itemId}` : `Retry failed items in ${pipelineName}`}
          </DialogTitle>
          <DialogDescription>
            Choose whether to resume the existing harness chat or start a fresh linked attempt.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 p-4">
          <div className="space-y-2">
            <Label>Recovery mode</Label>
            <Tabs value={mode} onValueChange={handleModeChange}>
              <TabsList variant="segmented" className="w-full">
                <TabsTrigger value="resume" className="flex-1">
                  Resume harness chat
                </TabsTrigger>
                <TabsTrigger value="fresh" className="flex-1">
                  Fresh linked retry
                </TabsTrigger>
              </TabsList>
            </Tabs>
            <p className="text-xs text-muted-foreground">
              {isFresh
                ? "Starts a new linked attempt while preserving retry lineage. Steer prompt is disabled for fresh retries."
                : "Continues the existing harness session in place with an optional steering note."}
            </p>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="pipeline-retry-prompt">Steer prompt (optional)</Label>
            <textarea
              id="pipeline-retry-prompt"
              value={prompt}
              disabled={isFresh || pending}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder={
                isFresh
                  ? "Disabled for fresh linked retry"
                  : "Optional instructions to steer the resumed session…"
              }
              rows={3}
              className="flex min-h-[72px] w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50"
            />
          </div>
        </div>

        <div className="flex justify-end gap-2 border-t border-border px-4 py-3">
          <Button variant="quiet" onClick={() => onOpenChange(false)} disabled={pending}>
            Cancel
          </Button>
          <Button onClick={() => void handleSubmit()} disabled={pending}>
            {pending ? "Retrying…" : isFresh ? "Start fresh retry" : "Resume and retry"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
