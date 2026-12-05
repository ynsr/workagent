import type { ReactNode } from "react"
import { useSearchParams } from "react-router-dom"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"

export interface TabDefinition<T extends string> {
  readonly id: T
  readonly label: string
  readonly content: () => ReactNode
}

export interface TabbedPageProps<T extends string> {
  label: string
  tabs: readonly TabDefinition<T>[]
  initialTab: T
}

export function TabbedPage<T extends string>({ label, tabs, initialTab }: TabbedPageProps<T>) {
  const [params, setParams] = useSearchParams()
  const tabParam = params.get("tab")
  const matched = tabs.find((t) => t.id === tabParam)
  const activeTab = matched ?? tabs.find((t) => t.id === initialTab) ?? tabs[0]!

  function selectTab(next: T) {
    const nextParams = new URLSearchParams(params)
    nextParams.set("tab", next)
    setParams(nextParams, { replace: true })
  }

  return (
    <Tabs value={activeTab.id} onValueChange={(v) => selectTab(v as T)}>
      <TabsList
        variant="segmented"
        aria-label={label}
        className="mb-4 max-w-full flex-wrap"
      >
        {tabs.map((t) => (
          <TabsTrigger key={t.id} variant="segmented" value={t.id}>
            {t.label}
          </TabsTrigger>
        ))}
      </TabsList>
      {tabs.map((t) => (
        <TabsContent key={t.id} value={t.id}>
          {t.id === activeTab.id ? t.content() : null}
        </TabsContent>
      ))}
    </Tabs>
  )
}
