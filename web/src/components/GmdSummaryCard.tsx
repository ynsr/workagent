import type { GmdResult } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"

function outcomeVariant(outcome: string): "secondary" | "outline" | "destructive" {
  const norm = outcome.trim().toLowerCase()
  if (norm === "failed") return "destructive"
  if (norm === "blocked") return "outline"
  return "secondary"
}

export function GmdSummaryCard({ result }: { result: GmdResult }) {
  return (
    <Card className="mb-4">
      <CardHeader className="pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="text-base">Gemini Web Result</CardTitle>
            {result.outcome ? (
              <Badge variant={outcomeVariant(result.outcome)}>{result.outcome}</Badge>
            ) : null}
            {result.status && result.status !== "ok" ? (
              <Badge variant="outline">{result.status}</Badge>
            ) : null}
          </div>
          {result.task_id ? (
            <span className="font-mono text-xs text-muted-foreground">{result.task_id}</span>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {result.summary ? (
          <p className="whitespace-pre-wrap text-foreground">{result.summary}</p>
        ) : null}
        {result.changed_files.length > 0 ? (
          <div>
            <div className="mb-1 text-xs font-medium text-muted-foreground">Changed files</div>
            <div className="flex flex-wrap gap-1.5">
              {result.changed_files.map((file, idx) => (
                <Badge key={`${idx}-${file}`} variant="outline" className="font-mono text-xs">
                  {file}
                </Badge>
              ))}
            </div>
          </div>
        ) : null}
        {result.commands_run.length > 0 ? (
          <div>
            <div className="mb-1 text-xs font-medium text-muted-foreground">Commands run</div>
            <ul className="space-y-1 font-mono text-xs text-muted-foreground">
              {result.commands_run.map((cmd, idx) => (
                <li key={`${idx}-${cmd}`} className="rounded bg-muted/50 px-2 py-1">
                  {cmd}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </CardContent>
    </Card>
  )
}
