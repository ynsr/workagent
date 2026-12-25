import { useMemo } from "react"
import { StatusGlyph } from "@/components/StatusGlyph"
import { Button } from "@/components/ui/button"
import type { PipelineEdge, PipelineItem, PipelineWave } from "@/lib/api"
import { pipelineStatusMeta } from "@/lib/pipelines"

export interface PipelineDagOverviewProps {
  waves: PipelineWave[]
  items: PipelineItem[]
  edges: PipelineEdge[]
  onSelectItem: (item: PipelineItem) => void
}

const COL_W = 196
const COL_GAP = 56
const ROW_H = 52
const ROW_GAP = 12
const PAD_X = 16
const PAD_Y = 34

interface NodePos {
  item: PipelineItem
  x: number
  y: number
}

export function PipelineDagOverview({
  waves,
  items,
  edges,
  onSelectItem,
}: PipelineDagOverviewProps) {
  const layout = useMemo(() => {
    const orderedWaves = [...waves].sort((a, b) => a.wave_index - b.wave_index)
    const byWave = new Map<number, PipelineItem[]>()
    for (const it of items) {
      const list = byWave.get(it.wave_index) ?? []
      list.push(it)
      byWave.set(it.wave_index, list)
    }

    const posMap = new Map<string, NodePos>()
    let maxRows = 1

    orderedWaves.forEach((w, colIdx) => {
      const waveItems = byWave.get(w.wave_index) ?? []
      maxRows = Math.max(maxRows, waveItems.length)
      const x = PAD_X + colIdx * (COL_W + COL_GAP)
      waveItems.forEach((item, rowIdx) => {
        const y = PAD_Y + rowIdx * (ROW_H + ROW_GAP)
        posMap.set(item.item_id, { item, x, y })
      })
    })

    const width =
      PAD_X * 2 +
      Math.max(1, orderedWaves.length) * COL_W +
      Math.max(0, orderedWaves.length - 1) * COL_GAP
    const height =
      PAD_Y + maxRows * ROW_H + Math.max(0, maxRows - 1) * ROW_GAP + 16

    const paths = edges
      .map((edge) => {
        const src = posMap.get(edge.from)
        const dst = posMap.get(edge.to)
        if (!src || !dst) return null
        if (src.x === dst.x) {
          const cx = src.x + COL_W / 2
          if (dst.y === src.y + ROW_H + ROW_GAP) {
            return {
              key: `${edge.from}->${edge.to}`,
              d: `M ${cx} ${src.y + ROW_H} L ${cx} ${dst.y}`,
            }
          }
          const rx = src.x + COL_W
          const y1 = src.y + ROW_H / 2
          const y2 = dst.y + ROW_H / 2
          const bow = Math.min(14, PAD_X - 2)
          return {
            key: `${edge.from}->${edge.to}`,
            d: `M ${rx} ${y1} C ${rx + bow} ${y1}, ${rx + bow} ${y2}, ${rx} ${y2}`,
          }
        }
        const x1 = src.x + COL_W
        const y1 = src.y + ROW_H / 2
        const x2 = dst.x
        const y2 = dst.y + ROW_H / 2
        const dx = Math.max(24, Math.abs(x2 - x1) * 0.45)
        return {
          key: `${edge.from}->${edge.to}`,
          d: `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`,
        }
      })
      .filter((p): p is { key: string; d: string } => p !== null)

    return { orderedWaves, nodes: Array.from(posMap.values()), paths, width, height }
  }, [waves, items, edges])

  return (
    <div className="overflow-x-auto rounded-md border border-border/70 bg-card p-3">
      <div
        className="relative"
        style={{ width: layout.width, height: layout.height }}
      >
        {layout.orderedWaves.map((w, colIdx) => (
          <div
            key={w.wave_index}
            className="absolute top-1 truncate text-xs font-medium text-muted-foreground"
            style={{
              left: PAD_X + colIdx * (COL_W + COL_GAP),
              width: COL_W,
            }}
          >
            <span className="font-mono tabular-nums">W{w.wave_index}</span> · {w.name}
          </div>
        ))}

        <svg
          aria-hidden="true"
          data-testid="pipeline-dag-edges"
          width={layout.width}
          height={layout.height}
          className="pointer-events-none absolute inset-0 text-border"
        >
          {layout.paths.map((p) => (
            <path
              key={p.key}
              d={p.d}
              fill="none"
              stroke="currentColor"
              strokeWidth={1.5}
            />
          ))}
        </svg>

        {layout.nodes.map(({ item, x, y }) => {
          const meta = pipelineStatusMeta(item.status)
          return (
            <div
              key={item.item_id}
              className="absolute"
              style={{ left: x, top: y, width: COL_W, height: ROW_H }}
            >
              <Button
                variant="outline"
                onClick={() => onSelectItem(item)}
                className="flex h-full w-full flex-col items-start justify-center gap-0.5 px-2.5 py-1.5 text-left"
              >
                <span className="flex w-full items-center gap-1.5">
                  <StatusGlyph tone={meta.tone} />
                  <span className="truncate font-mono text-xs font-medium text-foreground">
                    {item.item_id}
                  </span>
                </span>
                <span className="w-full truncate text-[11px] font-normal text-muted-foreground">
                  {item.ref}
                </span>
              </Button>
            </div>
          )
        })}
      </div>
    </div>
  )
}
