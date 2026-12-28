import type { BuilderWave } from "@/components/PipelineWaveEditor"

export interface BuilderState {
  name: string
  on_failure: string
  max_concurrency: number
  max_per_repo: number
  auto_fix_tool_bugs: boolean
  waves: BuilderWave[]
}

const KNOWN_ITEM_KEYS = new Set([
  "id",
  "kind",
  "template",
  "action",
  "ref",
  "depends_on",
  "run_mode",
  "extra_prompt",
])

export function defaultBuilderState(): BuilderState {
  return {
    name: "New pipeline",
    on_failure: "continue-independent",
    max_concurrency: 4,
    max_per_repo: 2,
    auto_fix_tool_bugs: false,
    waves: [
      {
        uid: "wave_init_0",
        name: "wave-0",
        on_failure: "",
        approval_gate: false,
        approval_message: "",
        pre_wave: "",
        post_wave: "",
        items: [
          {
            uid: "item_init_0",
            id: "w0_i0",
            kind: "action",
            template: "",
            action: "review",
            ref: "",
            depends_on: "",
            run_mode: "",
            extra_prompt: "",
          },
        ],
      },
    ],
  }
}

function safeNonNegInt(val: number, fallback: number): number {
  return Number.isFinite(val) && val >= 0 ? Math.trunc(val) : fallback
}

export function builderToSpec(st: BuilderState): Record<string, unknown> {
  return {
    name: st.name.trim() || "pipeline",
    on_failure: st.on_failure || "continue-independent",
    max_concurrency: safeNonNegInt(Number(st.max_concurrency), 4),
    max_per_repo: safeNonNegInt(Number(st.max_per_repo), 2),
    ...(st.auto_fix_tool_bugs ? { auto_fix_tool_bugs: true } : {}),
    waves: st.waves.map((w, wi) => {
      const waveObj: Record<string, unknown> = {
        name: w.name.trim() || `wave-${wi}`,
        items: w.items.map((it) => {
          const itemObj: Record<string, unknown> = {
            ...(it.extra_fields ?? {}),
            id: it.id.trim(),
            kind: it.kind,
            ref: it.ref.trim(),
          }
          if (it.kind === "flow") {
            const tpl = it.template.trim()
            if (tpl) {
              itemObj.template = tpl
            } else if (!Array.isArray(itemObj.steps) || itemObj.steps.length === 0) {
              itemObj.template = ""
            }
            delete itemObj.action
          } else {
            itemObj.action = it.action.trim()
            delete itemObj.template
          }
          const deps = it.depends_on
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean)
          if (deps.length > 0) {
            itemObj.depends_on = deps
          } else if (it.depends_on_explicit) {
            itemObj.depends_on = []
          } else {
            delete itemObj.depends_on
          }
          if (it.run_mode) itemObj.run_mode = it.run_mode
          else delete itemObj.run_mode
          if (it.extra_prompt.trim()) itemObj.extra_prompt = it.extra_prompt.trim()
          else delete itemObj.extra_prompt
          return itemObj
        }),
      }
      if (w.on_failure) waveObj.on_failure = w.on_failure
      if (w.approval_gate) {
        waveObj.approval_gate = w.approval_message.trim()
          ? { message: w.approval_message.trim() }
          : true
      }
      if (w.pre_wave_raw !== undefined) {
        waveObj.pre_wave = w.pre_wave_raw
      } else {
        const pre = w.pre_wave
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean)
        if (pre.length > 0) waveObj.pre_wave = pre
      }
      if (w.post_wave_raw !== undefined) {
        waveObj.post_wave = w.post_wave_raw
      } else {
        const post = w.post_wave
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean)
        if (post.length > 0) waveObj.post_wave = post
      }
      return waveObj
    }),
  }
}

function asStr(v: unknown, fallback = ""): string {
  return typeof v === "string" && v ? v : fallback
}

export function specToBuilder(raw: Record<string, unknown>): BuilderState {
  const rawWaves = Array.isArray(raw.waves) ? raw.waves : []
  const waves: BuilderWave[] = rawWaves.map((w, wi) => {
    const obj = (w && typeof w === "object" ? w : {}) as Record<string, unknown>
    const rawItems = Array.isArray(obj.items) ? obj.items : []
    const gate = obj.approval_gate
    const gateBool = Boolean(gate)
    const gateMsg =
      gate && typeof gate === "object"
        ? asStr((gate as Record<string, unknown>).message)
        : ""
    const hooksToStr = (h: unknown): string => {
      if (typeof h === "string") return h
      if (!Array.isArray(h)) return ""
      return h
        .map((e) => (typeof e === "string" ? e : e && typeof e === "object" ? asStr((e as Record<string, unknown>).cmd) : ""))
        .filter(Boolean)
        .join("\n")
    }
    const hasStructuredHooks = (h: unknown): boolean =>
      Array.isArray(h) && h.some((e) => e !== null && typeof e === "object")
    return {
      uid: `wave_${wi}_${Math.random().toString(36).slice(2, 6)}`,
      name: asStr(obj.name, `wave-${wi}`),
      on_failure: asStr(obj.on_failure),
      approval_gate: gateBool,
      approval_message: gateMsg,
      pre_wave: hooksToStr(obj.pre_wave),
      post_wave: hooksToStr(obj.post_wave),
      pre_wave_raw: hasStructuredHooks(obj.pre_wave) ? obj.pre_wave : undefined,
      post_wave_raw: hasStructuredHooks(obj.post_wave) ? obj.post_wave : undefined,
      items: rawItems.map((ri, ii) => {
        const it = (ri && typeof ri === "object" ? ri : {}) as Record<string, unknown>
        const hasExplicitDeps = Array.isArray(it.depends_on)
        const deps = hasExplicitDeps ? (it.depends_on as unknown[]).map(String).join(", ") : ""
        const extraFields: Record<string, unknown> = {}
        for (const [k, v] of Object.entries(it)) {
          if (!KNOWN_ITEM_KEYS.has(k)) {
            extraFields[k] = v
          }
        }
        return {
          uid: `item_${wi}_${ii}_${Math.random().toString(36).slice(2, 6)}`,
          id: asStr(it.id, `w${wi}_i${ii}`),
          kind: it.kind === "flow" ? "flow" : "action",
          template: asStr(it.template),
          action: asStr(it.action, "review"),
          ref: asStr(it.ref),
          depends_on: deps,
          depends_on_explicit: hasExplicitDeps && (it.depends_on as unknown[]).length === 0 ? true : undefined,
          run_mode: (() => {
            const rawMode = asStr(it.run_mode)
            if (rawMode === "acp" || rawMode === "preview") return "headless"
            return rawMode
          })(),
          extra_prompt: asStr(it.extra_prompt),
          extra_fields: Object.keys(extraFields).length > 0 ? extraFields : undefined,
        }
      }),
    }
  })
  return {
    name: asStr(raw.name, "Pipeline"),
    on_failure: asStr(raw.on_failure, "continue-independent"),
    max_concurrency: safeNonNegInt(Number(raw.max_concurrency ?? 4), 4),
    max_per_repo: safeNonNegInt(Number(raw.max_per_repo ?? 2), 2),
    auto_fix_tool_bugs: Boolean(raw.auto_fix_tool_bugs),
    waves: waves.length > 0 ? waves : defaultBuilderState().waves,
  }
}
