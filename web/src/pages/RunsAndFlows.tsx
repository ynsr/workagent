import { useSearchParams } from "react-router-dom"
import { TabbedPage, type TabDefinition } from "@/components/TabbedPage"
import { Flows } from "@/pages/Flows"
import { Runs } from "@/pages/Runs"

type RunsTab = "runs" | "flows"

const TABS: readonly TabDefinition<RunsTab>[] = [
  { id: "flows", label: "Flows", content: () => <Flows /> },
  { id: "runs", label: "Runs", content: () => <Runs /> },
]

export function RunsAndFlows({ initialTab = "flows" }: { initialTab?: RunsTab } = {}) {
  const [params] = useSearchParams()
  const hasRunsFilter = !params.get("tab") && (Boolean(params.get("target")) || Boolean(params.get("flow")))
  return <TabbedPage label="Runs and Flows" tabs={TABS} initialTab={hasRunsFilter ? "runs" : initialTab} />
}
