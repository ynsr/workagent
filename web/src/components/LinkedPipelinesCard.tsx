import { Link } from "react-router-dom"
import { Layers } from "@/components/ui/icon"
import { StatusGlyph } from "@/components/StatusGlyph"
import {
  formatPipelineElapsed,
  parseParentRunDbId,
  pipelineStatusMeta,
} from "@/lib/pipelines"
import { usePipelines } from "@/lib/queries"

export interface LinkedPipelinesCardProps {
  runId: string
}

export function LinkedPipelinesCard({ runId }: LinkedPipelinesCardProps) {
  const dbId = parseParentRunDbId(runId)
  const { data } = usePipelines(
    dbId !== null ? { parent_run_id: dbId } : undefined,
    dbId !== null,
  )
  const pipelines = data?.pipelines ?? []

  if (dbId === null || pipelines.length === 0) {
    return null
  }

  return (
    <div
      className="mb-3 rounded-lg border border-border bg-card"
      data-testid="linked-pipelines-card"
    >
      <div className="flex items-center justify-between gap-2 border-b border-border px-3 py-2 text-xs">
        <div className="flex items-center gap-2 font-medium text-foreground">
          <Layers className="size-3.5 text-muted-foreground" aria-hidden />
          <span>
            Linked {pipelines.length === 1 ? "pipeline" : "pipelines"}
          </span>
        </div>
        <span className="tabular-nums text-muted-foreground">
          {pipelines.length}
        </span>
      </div>
      <ul className="divide-y divide-border">
        {pipelines.map((p) => {
          const elapsed = formatPipelineElapsed(p.started_at, p.finished_at)
          const meta = pipelineStatusMeta(p.status)
          return (
            <li
              key={p.id}
              className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
            >
              <div className="flex min-w-0 items-center gap-2">
                <StatusGlyph tone={meta.tone} />
                <Link
                  to={`/pipelines/${encodeURIComponent(p.id)}`}
                  className="truncate font-medium text-foreground underline-offset-2 hover:underline"
                >
                  {p.name}
                </Link>
              </div>
              <div className="flex items-center gap-3 text-xs text-muted-foreground tabular-nums">
                <span>
                  {p.done_items}/{p.item_count} items · {p.wave_count}{" "}
                  {p.wave_count === 1 ? "wave" : "waves"}
                </span>
                <span>{elapsed}</span>
              </div>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
