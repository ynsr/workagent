import { describe, expect, it } from "vitest"
import type { ActionRow, FlowTemplateRow, Repo, ScheduleRecord } from "@/lib/api"
import {
  extractActionRepos,
  extractScheduleRepos,
  extractTemplateRepos,
  filterByLibraryRepoScope,
} from "@/lib/libraryRepoScope"

const REPOS: Repo[] = [
  { name: "alpha", path: "/repos/alpha" },
  { name: "beta", path: "/repos/beta" },
]

describe("libraryRepoScope", () => {
  it("extracts repos from templates, actions, and schedules", () => {
    const tpl = {
      steps: [
        { kind: "start", config: { repo: "alpha" } },
        { kind: "review", config: { repos: ["/repos/beta", "alpha"] } },
      ],
    } as unknown as FlowTemplateRow
    expect(extractTemplateRepos(tpl)).toEqual(["alpha", "/repos/beta"])

    const action = { default_options: { repo: "alpha" } } as unknown as ActionRow
    expect(extractActionRepos(action)).toEqual(["alpha"])

    const schedObj = { args: { repo: "beta" } } as unknown as ScheduleRecord
    expect(extractScheduleRepos(schedObj)).toEqual(["beta"])

    const schedArr = { args: ["run", "--repo", "alpha", "--repo=/repos/beta"] } as unknown as ScheduleRecord
    expect(extractScheduleRepos(schedArr)).toEqual(["alpha", "/repos/beta"])
  })

  it("includes matching + global by default and hides global when toggled off", () => {
    const items = [
      { id: "global", repos: [] as string[] },
      { id: "alpha", repos: ["alpha"] },
      { id: "beta", repos: ["/repos/beta"] },
    ]
    const withGlobal = filterByLibraryRepoScope(items, (i) => i.repos, "alpha", REPOS, true)
    expect(withGlobal.visible.map((i) => i.id)).toEqual(["global", "alpha"])
    expect(withGlobal.hiddenGlobalCount).toBe(0)
    expect(withGlobal.hiddenOtherRepoCount).toBe(1)

    const repoOnly = filterByLibraryRepoScope(items, (i) => i.repos, "alpha", REPOS, false)
    expect(repoOnly.visible.map((i) => i.id)).toEqual(["alpha"])
    expect(repoOnly.hiddenGlobalCount).toBe(1)
    expect(repoOnly.hiddenOtherRepoCount).toBe(1)
  })
})
