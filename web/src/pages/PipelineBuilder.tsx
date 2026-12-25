import { useEffect, useState } from "react"
import { Link, useNavigate, useSearchParams } from "react-router-dom"
import { toast } from "sonner"
import { PageHeader } from "@/components/PageHeader"
import { PipelinePreflightCard } from "@/components/PipelinePreflightCard"
import { PipelineWaveEditor } from "@/components/PipelineWaveEditor"
import {
  builderToSpec,
  defaultBuilderState,
  specToBuilder,
  type BuilderState,
} from "@/lib/pipelineBuilderSpec"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  AlertTriangle,
  ArrowLeft,
  Eye,
  Play,
  Plus,
} from "@/components/ui/icon"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  api,
  ApiError,
  type PipelinePreflightResult,
} from "@/lib/api"
import {
  useActions,
  useCreatePipeline,
  useCreatePipelineTemplate,
  useFlowTemplates,
  usePipeline,
  usePipelineTemplates,
} from "@/lib/queries"

export function PipelineBuilder() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const tplParam = searchParams.get("template") ?? ""
  const fromParam = searchParams.get("from") ?? ""

  const flowTemplatesQ = useFlowTemplates()
  const actionsQ = useActions()
  const pipelineTemplatesQ = usePipelineTemplates()
  const fromPipelineQ = usePipeline(fromParam || undefined)

  const createMut = useCreatePipeline()
  const saveTemplateMut = useCreatePipelineTemplate()

  const [state, setState] = useState<BuilderState>(() => defaultBuilderState())
  const [loadedSource, setLoadedSource] = useState("")
  const [activeTab, setActiveTab] = useState<"visual" | "raw">("visual")
  const [rawText, setRawText] = useState("")
  const [rawError, setRawError] = useState<string | null>(null)
  const [parsingRaw, setParsingRaw] = useState(false)

  const [preview, setPreview] = useState<PipelinePreflightResult | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [collisionError, setCollisionError] = useState<string | null>(null)
  const [forceCollision, setForceCollision] = useState(false)

  const [saveOpen, setSaveOpen] = useState(false)
  const [tplName, setTplName] = useState("")
  const [tplLabel, setTplLabel] = useState("")
  const [tplDesc, setTplDesc] = useState("")

  useEffect(() => {
    if (tplParam) {
      const targetKey = `tpl:${tplParam}`
      if (loadedSource === targetKey) return
      const match = (pipelineTemplatesQ.data?.templates ?? []).find(
        (t) => t.label === tplParam,
      )
      if (match) {
        setState(specToBuilder(match.spec))
        setRawText(JSON.stringify(match.spec, null, 2))
        setRawError(null)
        setPreview(null)
        setSubmitError(null)
        setCollisionError(null)
        setForceCollision(false)
        setLoadedSource(targetKey)
      }
      return
    }
    if (fromParam) {
      const targetKey = `from:${fromParam}`
      if (loadedSource === targetKey || !fromPipelineQ.data?.pipeline) return
      const p = fromPipelineQ.data.pipeline
      setState(specToBuilder(p.spec))
      setRawText(JSON.stringify(p.spec, null, 2))
      setRawError(null)
      setPreview(null)
      setSubmitError(null)
      setCollisionError(null)
      setForceCollision(false)
      setLoadedSource(targetKey)
    }
  }, [tplParam, fromParam, pipelineTemplatesQ.data, fromPipelineQ.data, loadedSource])

  const updateBuilderState = (updater: (prev: BuilderState) => BuilderState) => {
    setState(updater)
    setForceCollision(false)
    setCollisionError(null)
  }

  const handleLoadTemplate = (label: string) => {
    const match = (pipelineTemplatesQ.data?.templates ?? []).find(
      (t) => t.label === label,
    )
    if (!match) return
    const next = specToBuilder(match.spec)
    setState(next)
    setRawText(JSON.stringify(match.spec, null, 2))
    setRawError(null)
    setPreview(null)
    setSubmitError(null)
    setCollisionError(null)
    setForceCollision(false)
    toast.success(`Loaded template ${match.name}`)
  }

  const applyRawToBuilder = async (): Promise<boolean> => {
    setParsingRaw(true)
    setRawError(null)
    try {
      const res = await api.parsePipelineSpec(rawText)
      setState(specToBuilder(res.spec))
      setPreview(null)
      return true
    } catch (err) {
      setRawError(err instanceof Error ? err.message : "Invalid pipeline spec")
      return false
    } finally {
      setParsingRaw(false)
    }
  }

  const handleTabChange = async (next: string) => {
    if (next === "raw") {
      setRawText(JSON.stringify(builderToSpec(state), null, 2))
      setRawError(null)
      setActiveTab("raw")
      return
    }
    const ok = await applyRawToBuilder()
    if (ok) setActiveTab("visual")
  }

  const resolveCurrentSpec = async (): Promise<Record<string, unknown> | null> => {
    if (activeTab === "raw") {
      setParsingRaw(true)
      setRawError(null)
      try {
        const res = await api.parsePipelineSpec(rawText)
        setState(specToBuilder(res.spec))
        return res.spec
      } catch (err) {
        setRawError(err instanceof Error ? err.message : "Invalid pipeline spec")
        return null
      } finally {
        setParsingRaw(false)
      }
    }
    return builderToSpec(state)
  }

  const handlePreview = async () => {
    setSubmitError(null)
    setCollisionError(null)
    const spec = await resolveCurrentSpec()
    if (!spec) return
    try {
      const res = await createMut.mutateAsync({
        spec,
        dry_run: true,
        force: forceCollision,
      })
      if ("dry_run" in res && res.dry_run) {
        setPreview(res)
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setCollisionError(err.message)
      } else {
        setSubmitError(err instanceof Error ? err.message : "Preflight failed")
      }
    }
  }

  const handleLaunch = async () => {
    setSubmitError(null)
    setCollisionError(null)
    const spec = await resolveCurrentSpec()
    if (!spec) return
    try {
      const res = await createMut.mutateAsync({
        spec,
        dry_run: false,
        force: forceCollision,
      })
      if ("pipeline" in res) {
        toast.success(`Launched pipeline ${res.pipeline.name}`)
        navigate(`/pipelines/${encodeURIComponent(res.pipeline.id)}`)
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setCollisionError(err.message)
      } else {
        setSubmitError(err instanceof Error ? err.message : "Failed to launch pipeline")
      }
    }
  }

  const handleSaveTemplate = async () => {
    const spec = await resolveCurrentSpec()
    if (!spec) return
    try {
      await saveTemplateMut.mutateAsync({
        name: tplName.trim() || state.name.trim() || "Template",
        label: tplLabel.trim() || undefined,
        description: tplDesc.trim(),
        spec,
      })
      toast.success("Saved pipeline template")
      setSaveOpen(false)
      setTplName("")
      setTplLabel("")
      setTplDesc("")
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save template")
    }
  }

  const templates = pipelineTemplatesQ.data?.templates ?? []

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <Link to="/pipelines" className="inline-flex items-center gap-1 hover:text-foreground">
          <ArrowLeft className="size-3.5" />
          Pipelines
        </Link>
        <span>/</span>
        <span>New pipeline</span>
      </div>

      <PageHeader
        title="New pipeline"
        description="Compose waves, preview preflight targets, and launch a multi-wave pipeline."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {templates.length > 0 ? (
              <Select value="" onValueChange={handleLoadTemplate}>
                <SelectTrigger className="h-8 w-44 text-xs" aria-label="Load from template">
                  <SelectValue placeholder="Load from template" />
                </SelectTrigger>
                <SelectContent>
                  {templates.map((t) => (
                    <SelectItem key={t.label} value={t.label}>
                      {t.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            ) : null}
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setTplName(state.name)
                setSaveOpen(true)
              }}
            >
              <Plus className="size-3.5" />
              Save as template
            </Button>
          </div>
        }
      />

      <Tabs value={activeTab} onValueChange={(v) => void handleTabChange(v)}>
        <TabsList variant="segmented">
          <TabsTrigger value="visual">Visual Builder</TabsTrigger>
          <TabsTrigger value="raw">JSON / YAML</TabsTrigger>
        </TabsList>

        <TabsContent value="visual" className="mt-3 space-y-4">
          <div className="grid grid-cols-1 gap-3 rounded-md border border-border/70 bg-card p-3.5 sm:grid-cols-4">
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="pipeline-name" className="text-xs">Pipeline name</Label>
              <Input
                id="pipeline-name"
                value={state.name}
                onChange={(e) => updateBuilderState((s) => ({ ...s, name: e.target.value }))}
                className="h-8 text-sm"
              />
            </div>
            <div className="space-y-1">
              <Label className="text-xs">Failure policy</Label>
              <Select
                value={state.on_failure}
                onValueChange={(v) => updateBuilderState((s) => ({ ...s, on_failure: v }))}
              >
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="continue-independent">Continue independent</SelectItem>
                  <SelectItem value="fail-fast">Fail fast</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1">
                <Label htmlFor="pipeline-mc" className="text-xs">Concurrency</Label>
                <Input
                  id="pipeline-mc"
                  type="number"
                  min={0}
                  value={state.max_concurrency}
                  onChange={(e) => {
                    const n = Number(e.target.value)
                    updateBuilderState((s) => ({
                      ...s,
                      max_concurrency: Number.isFinite(n) && n >= 0 ? Math.trunc(n) : 0,
                    }))
                  }}
                  className="h-8 text-xs tabular-nums"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="pipeline-mpr" className="text-xs">Per repo</Label>
                <Input
                  id="pipeline-mpr"
                  type="number"
                  min={0}
                  value={state.max_per_repo}
                  onChange={(e) => {
                    const n = Number(e.target.value)
                    updateBuilderState((s) => ({
                      ...s,
                      max_per_repo: Number.isFinite(n) && n >= 0 ? Math.trunc(n) : 0,
                    }))
                  }}
                  className="h-8 text-xs tabular-nums"
                />
              </div>
            </div>
            <div className="sm:col-span-4 flex items-center gap-2 pt-1">
              <input
                id="pipeline-auto-fix-tool-bugs"
                type="checkbox"
                checked={state.auto_fix_tool_bugs}
                onChange={(e) =>
                  updateBuilderState((s) => ({
                    ...s,
                    auto_fix_tool_bugs: e.target.checked,
                  }))
                }
                className="size-3.5 rounded border-border accent-primary"
              />
              <Label htmlFor="pipeline-auto-fix-tool-bugs" className="text-xs font-normal text-foreground">
                Auto-fix detected tool bugs
              </Label>
              <span className="text-[11px] text-muted-foreground">
                PR-only flow (never releases); recursion-blocked.
              </span>
            </div>
          </div>

          <PipelineWaveEditor
            waves={state.waves}
            flowTemplates={flowTemplatesQ.data?.templates ?? []}
            customActions={actionsQ.data?.actions ?? []}
            onChange={(waves) => updateBuilderState((s) => ({ ...s, waves }))}
          />
        </TabsContent>

        <TabsContent value="raw" className="mt-3 space-y-2.5">
          <textarea
            aria-label="Pipeline JSON or YAML spec"
            value={rawText}
            onChange={(e) => {
              setRawText(e.target.value)
              setForceCollision(false)
              setCollisionError(null)
            }}
            rows={16}
            className="w-full rounded-md border border-input bg-card p-3 font-mono text-xs text-foreground shadow-xs focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
          />
          {rawError ? (
            <p role="alert" className="text-xs text-destructive">
              {rawError}
            </p>
          ) : null}
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={parsingRaw}
              onClick={async () => {
                const ok = await applyRawToBuilder()
                if (ok) {
                  setActiveTab("visual")
                  toast.success("Applied spec to visual builder")
                }
              }}
            >
              {parsingRaw ? "Validating…" : "Apply to builder"}
            </Button>
          </div>
        </TabsContent>
      </Tabs>

      {submitError ? (
        <div role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 px-3.5 py-2 text-xs text-destructive">
          {submitError}
        </div>
      ) : null}

      {collisionError || forceCollision ? (
        <div role="alert" className="space-y-2 rounded-md border border-status-needs-you/50 bg-status-needs-you/5 px-3.5 py-2.5 text-xs">
          <div className="flex items-start gap-2 text-foreground">
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-status-needs-you" />
            <div>
              <p className="font-medium">
                {collisionError
                  ? "Active target collision detected"
                  : "Collision override armed"}
              </p>
              {collisionError ? (
                <p className="mt-0.5 text-muted-foreground">{collisionError}</p>
              ) : null}
            </div>
          </div>
          <label className="inline-flex items-center gap-2 text-foreground">
            <Checkbox
              checked={forceCollision}
              onCheckedChange={(checked) => setForceCollision(Boolean(checked))}
            />
            <span>Force past active target collision (may run concurrent work on the same target)</span>
          </label>
        </div>
      ) : null}

      {preview ? <PipelinePreflightCard preview={preview} /> : null}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        <Button
          size="sm"
          variant="outline"
          disabled={createMut.isPending || parsingRaw}
          onClick={() => void handlePreview()}
        >
          <Eye className="size-3.5" />
          Preview (--dry-run)
        </Button>
        <Button
          size="sm"
          disabled={createMut.isPending || parsingRaw}
          onClick={() => void handleLaunch()}
        >
          <Play className="size-3.5" />
          {createMut.isPending ? "Launching…" : "Launch pipeline"}
        </Button>
      </div>

      <Dialog open={saveOpen} onOpenChange={setSaveOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader className="flex-col items-start gap-1">
            <DialogTitle>Save as pipeline template</DialogTitle>
            <DialogDescription>
              Store this pipeline spec for one-click reuse in Automation Library.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 p-4">
            <div className="space-y-1">
              <Label htmlFor="save-tpl-name" className="text-xs">Name</Label>
              <Input
                id="save-tpl-name"
                value={tplName}
                onChange={(e) => setTplName(e.target.value)}
                className="h-8 text-sm"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="save-tpl-label" className="text-xs">Label (optional)</Label>
              <Input
                id="save-tpl-label"
                value={tplLabel}
                onChange={(e) => setTplLabel(e.target.value)}
                placeholder="auto-generated from name"
                className="h-8 font-mono text-xs"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="save-tpl-desc" className="text-xs">Description</Label>
              <Input
                id="save-tpl-desc"
                value={tplDesc}
                onChange={(e) => setTplDesc(e.target.value)}
                className="h-8 text-xs"
              />
            </div>
            {rawError ? (
              <p role="alert" className="text-xs text-destructive">
                {rawError}
              </p>
            ) : null}
          </div>
          <div className="flex justify-end gap-2 border-t border-border px-4 py-3">
            <Button variant="quiet" onClick={() => setSaveOpen(false)}>
              Cancel
            </Button>
            <Button
              disabled={saveTemplateMut.isPending}
              onClick={() => void handleSaveTemplate()}
            >
              Save template
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
