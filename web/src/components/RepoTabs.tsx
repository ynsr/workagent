import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useRepoTabs } from "@/lib/useRepoTabs"

type RepoTabs = ReturnType<typeof useRepoTabs>

/** "All repos" + per-repo pill tabs (?repo=), with an "(other)" bucket.
 * Shared by Runs (StatusTable keeps its own count-in-label variant). */
export function RepoTabsRow({ repoTabs }: { repoTabs: RepoTabs }) {
  const activeValue = repoTabs.repoFilter || "__all__"
  return (
    <Tabs
      value={activeValue}
      onValueChange={(v) => repoTabs.setRepo(v === "__all__" ? "" : v)}
      className="mb-4"
    >
      <TabsList variant="pills" aria-label="Filter by repo">
        <TabsTrigger variant="pills" value="__all__">
          All repos
        </TabsTrigger>
        {repoTabs.tabs.names.map((n) => (
          <TabsTrigger key={n} variant="pills" value={n}>
            {n} ({repoTabs.tabs.counts.get(n) ?? 0})
          </TabsTrigger>
        ))}
        {repoTabs.tabs.other > 0 ? (
          <TabsTrigger variant="pills" value="(other)">
            (other) ({repoTabs.tabs.other})
          </TabsTrigger>
        ) : null}
      </TabsList>
    </Tabs>
  )
}
