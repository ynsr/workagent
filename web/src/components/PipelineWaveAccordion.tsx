import { useMemo } from "react"
import { PipelineItemRow } from "@/components/PipelineItemRow"
import { StatusLabel } from "@/components/StatusGlyph"
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Check, CircleAlert } from "@/components/ui/icon"
import type {
  OrchestratorMetadata,
  PipelineEdge,
  PipelineItem,
  PipelineStatus,
  PipelineWave,
} from "@/lib/api"
import { pipelineStatusMeta } from "@/lib/pipelines"

export interface PipelineWaveAccordionProps {
  waves: PipelineWave[]
  items: PipelineItem[]
  edges: PipelineEdge[]
  pipelineId?: string
  pipelineStatus: PipelineStatus
  pipelineOrchestratorUri?: string
  pipelineOrchestrator?: OrchestratorMetadata | null
  waitingGateWave: number | null
  openWaves: string[]
  onOpenWavesChange: (next: string[]) => void
  highlightedItemId?: string | null
  onApproveGate: () => void
  approvingGate?: boolean
  onRetryItem: (item: PipelineItem) => void
  onSkipItem: (item: PipelineItem, reason: string) => Promise<boolean>
  onTriggerAutoFix?: (bugId: string) => void
  autoFixingBugId?: string | null
  skipping?: boolean
  nowMs?: number
}

export function PipelineWaveAccordion({
  waves,
  items,
  edges,
  pipelineId,
  pipelineStatus,
  pipelineOrchestratorUri,
  pipelineOrchestrator,
  waitingGateWave,
  openWaves,
  onOpenWavesChange,
  highlightedItemId,
  onApproveGate,
  approvingGate = false,
  onRetryItem,
  onSkipItem,
  onTriggerAutoFix,
  autoFixingBugId = null,
  skipping = false,
  nowMs,
}: PipelineWaveAccordionProps) {
  const itemsByWave = useMemo(() => {
    const map = new Map<number, PipelineItem[]>()
    for (const it of items) {
      const list = map.get(it.wave_index) ?? []
      list.push(it)
      map.set(it.wave_index, list)
    }
    return map
  }, [items])

  const upstreamByItem = useMemo(() => {
    const map = new Map<string, string[]>()
    for (const edge of edges) {
      const list = map.get(edge.to) ?? []
      list.push(edge.from)
      map.set(edge.to, list)
    }
    return map
  }, [edges])

  return (
    <div className="rounded-md border border-border/70 bg-card px-3">
      <Accordion
        type="multiple"
        value={openWaves}
        onValueChange={onOpenWavesChange}
      >
        {waves.map((wave) => {
          const waveKey = String(wave.wave_index)
          const waveItems = itemsByWave.get(wave.wave_index) ?? []
          const doneCount = waveItems.filter(
            (i) => i.status === "done" || i.status === "skipped",
          ).length
          const meta = pipelineStatusMeta(wave.status)
          const isGateWaiting =
            pipelineStatus === "waiting_approval" &&
            (waitingGateWave === wave.wave_index || wave.status === "waiting_approval")

          return (
            <AccordionItem key={waveKey} value={waveKey}>
              <AccordionTrigger
                summary={
                  <span className="tabular-nums">
                    {doneCount} / {waveItems.length} items
                  </span>
                }
              >
                <span className="font-mono text-xs tabular-nums text-muted-foreground">
                  Wave {wave.wave_index}
                </span>
                <span className="truncate font-medium text-foreground">
                  {wave.name}
                </span>
                <StatusLabel tone={meta.tone}>{meta.label}</StatusLabel>
                {wave.on_failure ? (
                  <Badge variant="outline" className="text-[11px] font-normal">
                    {wave.on_failure}
                  </Badge>
                ) : null}
              </AccordionTrigger>

              <AccordionContent className="space-y-2.5">
                {isGateWaiting ? (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-status-needs-you/40 bg-status-needs-you/5 px-3 py-2 text-xs">
                    <div className="flex items-center gap-2 text-foreground">
                      <CircleAlert className="size-4 shrink-0 text-status-needs-you" />
                      <span>
                        {wave.approval_gate?.message ??
                          `Approval gate required before continuing wave ${wave.wave_index} (${wave.name}).`}
                      </span>
                    </div>
                    <Button
                      size="xs"
                      disabled={approvingGate}
                      onClick={onApproveGate}
                    >
                      <Check className="size-3" />
                      Approve gate
                    </Button>
                  </div>
                ) : null}

                {(wave.pre_wave.length > 0 || wave.post_wave.length > 0 || wave.hook_error) ? (
                  <div className="space-y-1 rounded-md bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
                    {wave.pre_wave.length > 0 ? (
                      <div>
                        Pre-wave hooks ({wave.pre_wave.length}):{" "}
                        <span className="font-mono text-foreground">
                          {wave.pre_wave.map((h) => h.cmd).join(" ; ")}
                        </span>
                      </div>
                    ) : null}
                    {wave.post_wave.length > 0 ? (
                      <div>
                        Post-wave hooks ({wave.post_wave.length}):{" "}
                        <span className="font-mono text-foreground">
                          {wave.post_wave.map((h) => h.cmd).join(" ; ")}
                        </span>
                      </div>
                    ) : null}
                    {wave.hook_status ? (
                      <div>
                        Hook status: <span className="text-foreground">{wave.hook_status}</span>
                        {wave.hook_phase ? ` (${wave.hook_phase})` : ""}
                      </div>
                    ) : null}
                    {wave.hook_error ? (
                      <p className="text-destructive">{wave.hook_error}</p>
                    ) : null}
                  </div>
                ) : null}

                {waveItems.length === 0 ? (
                  <p className="px-3 py-2 text-xs text-muted-foreground">
                    No items in this wave.
                  </p>
                ) : (
                  <div className="divide-y divide-border/70 rounded-md border border-border/70">
                    {waveItems.map((item) => (
                      <PipelineItemRow
                        key={item.item_id}
                        item={item}
                        pipelineId={pipelineId}
                        pipelineStatus={pipelineStatus}
                        pipelineOrchestratorUri={pipelineOrchestratorUri}
                        pipelineOrchestrator={pipelineOrchestrator}
                        upstreamIds={upstreamByItem.get(item.item_id) ?? []}
                        onRetry={onRetryItem}
                        onSkip={onSkipItem}
                        onTriggerAutoFix={onTriggerAutoFix}
                        autoFixingBugId={autoFixingBugId}
                        skipping={skipping}
                        highlighted={highlightedItemId === item.item_id}
                        nowMs={nowMs}
                      />
                    ))}
                  </div>
                )}
              </AccordionContent>
            </AccordionItem>
          )
        })}
      </Accordion>
    </div>
  )
}
