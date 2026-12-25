import { Link } from "react-router-dom"
import { StatusGlyph, type StatusTone } from "@/components/StatusGlyph"

function parentRunTone(state: string): StatusTone {
  switch (state) {
    case "running":
      return "working"
    case "failed":
      return "failed"
    case "needs_input":
      return "needs-you"
    case "cancelled":
      return "cancelled"
    case "succeeded":
    case "finished":
      return "done"
    default:
      return "unknown"
  }
}
import { Button } from "@/components/ui/button"
import { Check, CircleAlert, SquareTerminal } from "@/components/ui/icon"
import type { PipelineDetail as PipelineDetailModel, PipelineWave } from "@/lib/api"

export interface PipelineDetailBannersProps {
  pipeline: PipelineDetailModel
  waitingWaveObj: PipelineWave | undefined
  approvingGate: boolean
  onApproveGate: () => void
}

export function PipelineDetailBanners({
  pipeline,
  waitingWaveObj,
  approvingGate,
  onApproveGate,
}: PipelineDetailBannersProps) {
  return (
    <>
      {pipeline.status === "waiting_approval" ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-status-needs-you/40 bg-status-needs-you/5 px-3.5 py-2.5 text-sm">
          <div className="flex items-center gap-2">
            <CircleAlert className="size-4 shrink-0 text-status-needs-you" />
            <span>
              Waiting for approval gate on{" "}
              <span className="font-medium">
                {waitingWaveObj
                  ? `Wave ${waitingWaveObj.wave_index} (${waitingWaveObj.name})`
                  : `wave ${pipeline.waiting_gate_wave ?? 0}`}
              </span>
              .
            </span>
          </div>
          <Button size="xs" disabled={approvingGate} onClick={onApproveGate}>
            <Check className="size-3" />
            Approve gate
          </Button>
        </div>
      ) : null}

      {pipeline.parent_run_id !== null ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border/70 bg-muted/30 px-3.5 py-2 text-xs">
          <div className="flex items-center gap-2">
            <SquareTerminal className="size-3.5 text-muted-foreground" />
            <span className="text-muted-foreground">Supervising orchestrator</span>
            {pipeline.parent_run ? (
              <>
                <StatusGlyph tone={parentRunTone(pipeline.parent_run.state)} />
                <span className="font-medium text-foreground">
                  {pipeline.parent_run.command}
                </span>
              </>
            ) : null}
            <span className="font-mono text-muted-foreground">
              db-{pipeline.parent_run_id}
            </span>
          </div>
          <Button asChild size="xs" variant="quiet">
            <Link to={`/runs/db-${pipeline.parent_run_id}`}>Open orchestrator run</Link>
          </Button>
        </div>
      ) : null}

      {pipeline.error ? (
        <div className="rounded-md border border-destructive/40 bg-destructive/5 px-3.5 py-2 text-xs text-destructive">
          {pipeline.error}
        </div>
      ) : null}
    </>
  )
}
