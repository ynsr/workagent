import { useState } from "react"
import { Plus } from "@/components/ui/icon"
import { toast } from "sonner"
import { useNavigate } from "react-router-dom"
import { ChainEditor, validateChain } from "@/components/ChainEditor"
import { SegmentedControl, SuggestIconButton } from "@/components/FormControls"
import { HarnessPicker } from "@/components/HarnessPicker"
import { IconPicker } from "@/components/IconPicker"
import { ScriptField } from "@/components/ScriptBlock"
import { errorText } from "@/components/StatusFeedback"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { useConfig, useCreateRun } from "@/lib/queries"
import {
  ROW_CATEGORIES,
  buildFlowTemplateUpsertArgs,
  isRunImmediateTemplate,
  type RowCategory,
} from "@/lib/messageRunConfig"
import type { FlowStep, FlowTemplateRow } from "@/lib/api"

export interface FlowTemplateFormSeed {
  editingLabel: string | null
  name: string
  label: string
  icon: string
  steps: FlowStep[]
  pre: string
  post: string
  lineageNote: string | null
  category: RowCategory
  runImmediately: boolean
  harness: string
  model: string
  effort: string
}

export const EMPTY_FLOW_TEMPLATE_SEED: FlowTemplateFormSeed = {
  editingLabel: null,
  name: "",
  label: "",
  icon: "Zap",
  steps: [],
  pre: "",
  post: "",
  lineageNote: null,
  category: "worktree",
  runImmediately: false,
  harness: "",
  model: "",
  effort: "",
}

/** Seed a draft from an existing template (edit). */
export function seedFromTemplate(row: FlowTemplateRow): FlowTemplateFormSeed {
  return {
    editingLabel: row.label,
    name: row.name,
    label: row.label,
    icon: row.icon?.trim() ? row.icon : "Zap",
    steps: row.steps ?? [],
    pre: row.pre_execution ?? "",
    post: row.post_execution ?? "",
    lineageNote: null,
    category: row.category === "message" ? "message" : "worktree",
    runImmediately: isRunImmediateTemplate(row),
    harness: row.default_harness ?? "",
    model: row.default_model ?? "",
    effort: row.default_effort ?? "",
  }
}

function slug(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/_{2,}/g, "_")
}

/** Add/update card for the Flow Templates page. Owns the draft state; the
 * page re-mounts it (via key) to seed an edit, clone, or compose draft.
 * Category and run_immediately are first-class fields (backend columns). */
export function FlowTemplateFormCard({ seed, knownActions, usedIcons, onDone }: {
  seed: FlowTemplateFormSeed
  knownActions: { label: string; name: string }[]
  /** Icons already taken by other rows (excludes the row being edited). */
  usedIcons?: string[]
  onDone: () => void
}) {
  const navigate = useNavigate()
  const createRun = useCreateRun()
  const [name, setName] = useState(seed.name)
  const [label, setLabel] = useState(seed.label)
  const [labelDirty, setLabelDirty] = useState(seed.editingLabel !== null)
  const [steps, setSteps] = useState<FlowStep[]>(seed.steps)
  const [pre, setPre] = useState(seed.pre)
  const [post, setPost] = useState(seed.post)
  const [icon, setIcon] = useState(seed.icon?.trim() ? seed.icon : "Zap")
  const [category, setCategory] = useState<RowCategory>(seed.category)
  const [runImmediately, setRunImmediately] = useState(seed.runImmediately)
  const [harness, setHarness] = useState(seed.harness)
  const [model, setModel] = useState(seed.model)
  const [effort, setEffort] = useState(seed.effort)
  const [saving, setSaving] = useState(false)
  const isEdit = seed.editingLabel !== null
  const labelValid = /^[a-z0-9_]+$/.test(label)

  function handleNameChange(value: string) {
    setName(value)
    if (!isEdit && !labelDirty) setLabel(slug(value))
  }

  function handleLabelChange(value: string) {
    setLabel(value)
    setLabelDirty(true)
  }

  async function handleSave() {
    if (!name.trim() || !labelValid || validateChain(steps, { flowDefaults: { harness, model, effort }, cfg }).length > 0 || saving) return
    setSaving(true)
    try {
      const { run_id } = await createRun.mutateAsync({
        command: "flow",
        confirm: true,
        args: buildFlowTemplateUpsertArgs(seed.editingLabel, {
          name, label, icon, steps, pre, post, runImmediately, category, harness, model, effort,
        }),
      })
      toast.success(isEdit ? "Flow template update started" : "Flow template add started", {
        action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) },
      })
      onDone()
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setSaving(false)
    }
  }

  const { data: cfg } = useConfig()
  const chainErrors = validateChain(steps, { flowDefaults: { harness, model, effort }, cfg })
  const canSave = name.trim().length > 0 && labelValid && steps.length > 0 && chainErrors.length === 0 && !saving

  return (
    <Card className="order-1 h-fit lg:order-2">
      <CardHeader>
        <CardTitle>{isEdit ? `Edit ${seed.editingLabel}` : "Add a template"}</CardTitle>
        <CardDescription>
          {isEdit
            ? "flow template update replaces all fields; renaming the label retargets flow history."
            : "flow template add --name --label creates the row; run it per worktree from the Dashboard."}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <div className="grid gap-2">
          <Label htmlFor="flow-name">Name</Label>
          <Input
            id="flow-name"
            value={name}
            onChange={(e) => handleNameChange(e.target.value)}
            placeholder="Full review cycle"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
        <div className="grid gap-2">
          <Label htmlFor="flow-label">Label</Label>
          <Input
            id="flow-label"
            value={label}
            onChange={(e) => handleLabelChange(e.target.value)}
            placeholder="full_review_cycle"
            autoComplete="off"
            spellCheck={false}
            className="font-mono text-[13px]"
          />
          <p className="text-xs text-muted-foreground">Lowercase letters, digits, underscores only (^[a-z0-9_]+$).</p>
        </div>
        <div className="grid gap-2">
          <Label htmlFor="flow-icon">Icon</Label>
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <IconPicker id="flow-icon" value={icon} onChange={setIcon} />
            </div>
            <SuggestIconButton
              command="flow"
              args={["template", "suggest-icon",
                ...(name.trim() ? ["--name", name.trim()] : []),
                ...(label.trim() ? ["--label", label.trim()] : []),
                ...(steps.length > 0 ? ["--steps", JSON.stringify(steps)] : []),
                ...(pre.trim() ? ["--pre-execution", pre.trim()] : []),
                ...(post.trim() ? ["--post-execution", post.trim()] : []),
                ...((usedIcons ?? []).length > 0 ? ["--used-icons", (usedIcons ?? []).join(",")] : []),
                "--json"]}
              onSuggest={setIcon}
              disabled={saving || (!name.trim() && steps.length === 0)}
            />
          </div>
        </div>
        <SegmentedControl
          idPrefix="flow-category"
          label="Category"
          hint="— worktree templates surface on the Dashboard; message templates on the Messages page"
          options={ROW_CATEGORIES.map((c) => ({ value: c, label: c }))}
          value={category}
          onChange={setCategory}
        />
        <div className="grid gap-2">
          <Label>Default harness, model &amp; effort</Label>
          <HarnessPicker
            idPrefix="flow-template"
            harness={harness}
            model={model}
            effort={effort}
            onHarnessChange={(v) => { setHarness(v); setModel(""); setEffort("") }}
            onModelChange={setModel}
            onEffortChange={setEffort}
            allowDefault
          />
        </div>
        <div className="grid gap-2">
          <Label>Steps</Label>
          {seed.lineageNote ? (
            <p className="text-xs text-muted-foreground">{seed.lineageNote}</p>
          ) : null}
          <ChainEditor mode="edit" steps={steps} onChange={setSteps} knownActions={knownActions} flowDefaults={{ harness, model, effort }} />
        </div>
        <ScriptField id="flow-pre" label="Pre-execution script" value={pre} onChange={setPre} placeholder={"#!/bin/bash\nmake lint"} />
        <ScriptField id="flow-post" label="Post-execution script" value={post} onChange={setPost} placeholder={"#!/bin/bash\nmake test"} />
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={runImmediately}
            onChange={(e) => setRunImmediately(e.target.checked)}
          />
          Run immediately (skip the run form; the standard confirm still applies)
        </label>
        <div className="flex gap-2">
          <Button className="flex-1" onClick={() => void handleSave()} disabled={!canSave}>
            <Plus aria-hidden />
            {saving ? "Saving…" : isEdit ? "Save changes" : "Add template"}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}
