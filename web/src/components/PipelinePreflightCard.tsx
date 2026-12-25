import type { PipelinePreflightResult } from "@/lib/api"

export function PipelinePreflightCard({ preview }: { preview: PipelinePreflightResult }) {
  return (
    <div className="space-y-2 rounded-md border border-border/70 bg-card p-3.5 text-xs">
      <div className="font-medium text-foreground">
        Preflight preview ({preview.waves.length} waves)
      </div>
      {preview.warnings.length > 0 ? (
        <ul className="list-disc space-y-0.5 pl-4 text-status-needs-you">
          {preview.warnings.map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
      ) : null}
      <div className="divide-y divide-border/70 rounded border border-border/70">
        {preview.waves.map((w) => (
          <div key={w.wave_index} className="px-2.5 py-2">
            <div className="font-medium text-foreground">
              Wave {w.wave_index}: {w.name}
            </div>
            <div className="mt-1 space-y-0.5 text-muted-foreground">
              {w.items.map((it) => (
                <div key={it.item_id} className="font-mono">
                  {it.item_id} · {it.kind} ·{" "}
                  {it.canonical_target && it.canonical_target.length > 0
                    ? it.canonical_target
                    : it.ref}
                  {it.repo_key ? ` (${it.repo_key})` : ""}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
