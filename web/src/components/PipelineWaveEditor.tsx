import { PipelineTargetPicker } from "@/components/PipelineTargetPicker"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { GripVertical, Plus, Trash2 } from "@/components/ui/icon"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  SortableDragHandle,
  SortableItem,
  SortableList,
} from "@/components/ui/sortable"

export interface BuilderItem {
  uid: string
  id: string
  kind: "flow" | "action"
  template: string
  action: string
  ref: string
  depends_on: string
  depends_on_explicit?: boolean
  run_mode: string
  extra_prompt: string
  extra_fields?: Record<string, unknown>
}

export interface BuilderWave {
  uid: string
  name: string
  on_failure: string
  approval_gate: boolean
  approval_message: string
  pre_wave: string
  post_wave: string
  pre_wave_raw?: unknown
  post_wave_raw?: unknown
  items: BuilderItem[]
}

const BUILTIN_ACTIONS = [
  "start",
  "review",
  "sync",
  "fix-comments",
  "fix-ci",
  "cleanup",
  "release",
  "prodtest",
]

export interface PipelineWaveEditorProps {
  waves: BuilderWave[]
  flowTemplates: { label: string; name: string }[]
  customActions: { label: string; name: string }[]
  onChange: (next: BuilderWave[]) => void
}

function makeItem(waveIdx: number, itemIdx: number, defaultFlow: string): BuilderItem {
  return {
    uid: `item_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    id: `w${waveIdx}_i${itemIdx}`,
    kind: defaultFlow ? "flow" : "action",
    template: defaultFlow,
    action: "review",
    ref: "",
    depends_on: "",
    run_mode: "",
    extra_prompt: "",
  }
}

export function PipelineWaveEditor({
  waves,
  flowTemplates,
  customActions,
  onChange,
}: PipelineWaveEditorProps) {
  const defaultFlow = flowTemplates[0]?.label ?? ""
  const actionOptions = [
    ...BUILTIN_ACTIONS,
    ...customActions.map((a) => a.label).filter((l) => !BUILTIN_ACTIONS.includes(l)),
  ]

  const updateWave = (idx: number, patch: Partial<BuilderWave>) => {
    onChange(waves.map((w, i) => (i === idx ? { ...w, ...patch } : w)))
  }

  const removeWave = (idx: number) => {
    onChange(waves.filter((_, i) => i !== idx))
  }

  const addWave = () => {
    const wi = waves.length
    onChange([
      ...waves,
      {
        uid: `wave_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
        name: `wave-${wi}`,
        on_failure: "",
        approval_gate: false,
        approval_message: "",
        pre_wave: "",
        post_wave: "",
        items: [makeItem(wi, 0, defaultFlow)],
      },
    ])
  }

  const reorderWaves = (oldIdx: number, newIdx: number) => {
    const copy = [...waves]
    const [moved] = copy.splice(oldIdx, 1)
    if (!moved) return
    copy.splice(newIdx, 0, moved)
    onChange(copy)
  }

  const updateItem = (wIdx: number, iIdx: number, patch: Partial<BuilderItem>) => {
    onChange(
      waves.map((w, wi) =>
        wi === wIdx
          ? {
              ...w,
              items: w.items.map((it, ii) => (ii === iIdx ? { ...it, ...patch } : it)),
            }
          : w,
      ),
    )
  }

  const addItem = (wIdx: number) => {
    const wave = waves[wIdx]
    if (!wave) return
    updateWave(wIdx, {
      items: [...wave.items, makeItem(wIdx, wave.items.length, defaultFlow)],
    })
  }

  const removeItem = (wIdx: number, iIdx: number) => {
    const wave = waves[wIdx]
    if (!wave) return
    updateWave(wIdx, {
      items: wave.items.filter((_, ii) => ii !== iIdx),
    })
  }

  return (
    <div className="space-y-3">
      <SortableList items={waves} getId={(w) => w.uid} onReorder={reorderWaves}>
        <ul className="space-y-3">
          {waves.map((wave, wIdx) => (
            <SortableItem
              key={wave.uid}
              id={wave.uid}
              className="rounded-md border border-border/70 bg-card"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 px-3 py-2">
                <div className="flex flex-1 flex-wrap items-center gap-2">
                  <SortableDragHandle label={`Reorder wave ${wIdx}`}>
                    <GripVertical className="size-3.5" />
                  </SortableDragHandle>
                  <span className="font-mono text-xs tabular-nums text-muted-foreground">
                    Wave {wIdx}
                  </span>
                  <Input
                    aria-label={`Wave ${wIdx} name`}
                    value={wave.name}
                    onChange={(e) => updateWave(wIdx, { name: e.target.value })}
                    className="h-7 w-40 text-xs"
                  />
                  <Select
                    value={wave.on_failure || "inherit"}
                    onValueChange={(v) =>
                      updateWave(wIdx, { on_failure: v === "inherit" ? "" : v })
                    }
                  >
                    <SelectTrigger className="h-7 w-44 text-xs" aria-label={`Wave ${wIdx} failure policy`}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="inherit">Inherit failure policy</SelectItem>
                      <SelectItem value="continue-independent">Continue independent</SelectItem>
                      <SelectItem value="fail-fast">Fail fast</SelectItem>
                    </SelectContent>
                  </Select>

                  <label className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Checkbox
                      checked={wave.approval_gate}
                      onCheckedChange={(checked) =>
                        updateWave(wIdx, { approval_gate: Boolean(checked) })
                      }
                    />
                    <span>Approval gate</span>
                  </label>
                </div>

                {waves.length > 1 ? (
                  <Button
                    size="icon-sm"
                    variant="destructive-ghost"
                    aria-label={`Remove wave ${wIdx}`}
                    onClick={() => removeWave(wIdx)}
                  >
                    <Trash2 className="size-3.5" />
                  </Button>
                ) : null}
              </div>

              <div className="space-y-3 p-3">
                {wave.approval_gate ? (
                  <div className="space-y-1">
                    <Label className="text-xs">Approval gate message (optional)</Label>
                    <Input
                      value={wave.approval_message}
                      onChange={(e) =>
                        updateWave(wIdx, { approval_message: e.target.value })
                      }
                      placeholder="Confirm staging checks before starting this wave…"
                      className="h-8 text-xs"
                    />
                  </div>
                ) : null}

                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <div className="space-y-1">
                    <Label className="text-xs">Pre-wave hook commands (one per line)</Label>
                    <textarea
                      rows={2}
                      value={wave.pre_wave}
                      onChange={(e) =>
                        updateWave(wIdx, { pre_wave: e.target.value, pre_wave_raw: undefined })
                      }
                      placeholder="Optional shell command…"
                      className="w-full rounded-md border border-input bg-transparent px-2.5 py-1.5 font-mono text-xs text-foreground shadow-xs placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-xs">Post-wave hook commands (one per line)</Label>
                    <textarea
                      rows={2}
                      value={wave.post_wave}
                      onChange={(e) =>
                        updateWave(wIdx, { post_wave: e.target.value, post_wave_raw: undefined })
                      }
                      placeholder="Optional shell command…"
                      className="w-full rounded-md border border-input bg-transparent px-2.5 py-1.5 font-mono text-xs text-foreground shadow-xs placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
                    />
                  </div>
                </div>

                <div className="divide-y divide-border/70 rounded-md border border-border/70">
                  {wave.items.map((item, iIdx) => (
                    <div key={item.uid} className="space-y-2 p-2.5">
                      <div className="grid grid-cols-1 gap-2 md:grid-cols-12">
                        <div className="md:col-span-2">
                          <Input
                            aria-label={`Wave ${wIdx} item ${iIdx} ID`}
                            value={item.id}
                            onChange={(e) => updateItem(wIdx, iIdx, { id: e.target.value })}
                            placeholder="w0_i0"
                            className="h-8 font-mono text-xs"
                          />
                        </div>

                        <div className="md:col-span-2">
                          <Select
                            value={item.kind}
                            onValueChange={(v) => {
                              const nextKind = v === "flow" ? "flow" : "action"
                              updateItem(wIdx, iIdx, {
                                kind: nextKind,
                                template:
                                  nextKind === "flow"
                                    ? item.template || defaultFlow
                                    : item.template,
                              })
                            }}
                          >
                            <SelectTrigger className="h-8 text-xs" aria-label={`Item ${item.id} kind`}>
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="flow">Flow</SelectItem>
                              <SelectItem value="action">Action</SelectItem>
                            </SelectContent>
                          </Select>
                        </div>

                        <div className="md:col-span-3">
                          {item.kind === "flow" ? (
                            flowTemplates.length > 0 ? (
                              <Select
                                value={item.template}
                                onValueChange={(v) => updateItem(wIdx, iIdx, { template: v })}
                              >
                                <SelectTrigger className="h-8 text-xs" aria-label={`Item ${item.id} flow template`}>
                                  <SelectValue placeholder="Flow template" />
                                </SelectTrigger>
                                <SelectContent>
                                  {flowTemplates.map((t) => (
                                    <SelectItem key={t.label} value={t.label}>
                                      {t.name} ({t.label})
                                    </SelectItem>
                                  ))}
                                </SelectContent>
                              </Select>
                            ) : (
                              <Input
                                aria-label={`Item ${item.id} flow template`}
                                value={item.template}
                                onChange={(e) => updateItem(wIdx, iIdx, { template: e.target.value })}
                                placeholder="Flow template label"
                                className="h-8 text-xs"
                              />
                            )
                          ) : (
                            <Select
                              value={item.action || "review"}
                              onValueChange={(v) => updateItem(wIdx, iIdx, { action: v })}
                            >
                              <SelectTrigger className="h-8 text-xs" aria-label={`Item ${item.id} action`}>
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                {actionOptions.map((a) => (
                                  <SelectItem key={a} value={a}>
                                    {a}
                                  </SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          )}
                        </div>

                        <div className="md:col-span-4">
                          <PipelineTargetPicker
                            value={item.ref}
                            onChange={(next) => updateItem(wIdx, iIdx, { ref: next })}
                            ariaLabel={`Item ${item.id} target`}
                          />
                        </div>

                        <div className="flex items-center justify-end md:col-span-1">
                          {wave.items.length > 1 ? (
                            <Button
                              size="icon-sm"
                              variant="destructive-ghost"
                              aria-label={`Remove item ${item.id}`}
                              onClick={() => removeItem(wIdx, iIdx)}
                            >
                              <Trash2 className="size-3.5" />
                            </Button>
                          ) : null}
                        </div>
                      </div>

                      <div className="grid grid-cols-1 gap-2 md:grid-cols-12">
                        <div className="md:col-span-4">
                          <Input
                            aria-label={`Item ${item.id} depends on`}
                            value={item.depends_on}
                            onChange={(e) =>
                              updateItem(wIdx, iIdx, {
                                depends_on: e.target.value,
                                depends_on_explicit: undefined,
                              })
                            }
                            placeholder="Depends on (comma-separated item IDs)"
                            className="h-7 font-mono text-xs"
                          />
                        </div>
                        <div className="md:col-span-3">
                          <Select
                            value={item.run_mode || "default"}
                            onValueChange={(v) =>
                              updateItem(wIdx, iIdx, { run_mode: v === "default" ? "" : v })
                            }
                          >
                            <SelectTrigger className="h-7 text-xs" aria-label={`Item ${item.id} run mode`}>
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="default">Default run mode</SelectItem>
                              <SelectItem value="headless">Headless</SelectItem>
                              <SelectItem value="acp">ACP</SelectItem>
                              <SelectItem value="terminal">Terminal</SelectItem>
                            </SelectContent>
                          </Select>
                        </div>
                        <div className="md:col-span-5">
                          <Input
                            aria-label={`Item ${item.id} extra prompt`}
                            value={item.extra_prompt}
                            onChange={(e) => updateItem(wIdx, iIdx, { extra_prompt: e.target.value })}
                            placeholder="Optional extra prompt…"
                            className="h-7 text-xs"
                          />
                        </div>
                      </div>
                    </div>
                  ))}
                </div>

                <Button size="xs" variant="quiet" onClick={() => addItem(wIdx)}>
                  <Plus className="size-3" />
                  Add item
                </Button>
              </div>
            </SortableItem>
          ))}
        </ul>
      </SortableList>

      <Button size="sm" variant="outline" onClick={addWave}>
        <Plus className="size-3.5" />
        Add wave
      </Button>
    </div>
  )
}
