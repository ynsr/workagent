import { useEffect, useState } from "react"
import { toast } from "sonner"
import { Monitor, Moon, RotateCcw, Sun } from "@/components/ui/icon"
import { HarnessPicker } from "@/components/HarnessPicker"
import { PageHeader } from "@/components/PageHeader"
import { errorText } from "@/components/StatusFeedback"
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { useConfig, useCreateRun } from "@/lib/queries"
import {
  OPTOUT_ACTIONS,
  OPTOUT_LABELS,
  clearOptOuts,
  getOptOuts,
  getVerbose,
  setOptOut,
  setVerbose,
  type OptOutAction,
} from "@/lib/settings"
import { useTheme } from "@/lib/theme"
import { cn } from "@/lib/utils"

const THEME_OPTIONS = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
] as const
export function Settings() {
  const { theme, setTheme } = useTheme()
  const { data: cfg } = useConfig()
  const createRun = useCreateRun()
  const [pending, setPending] = useState<{ value: string; baseline: string | undefined } | null>(null)
  const [pendingModel, setPendingModel] = useState<{ value: string; baseline: string | undefined } | null>(null)
  const [pendingEffort, setPendingEffort] = useState<{ value: string; baseline: string | undefined } | null>(null)
  const optimisticActive = pending !== null && cfg?.default_harness === pending.baseline
  const resolvedHarness = optimisticActive ? pending.value : cfg?.default_harness
  const currentHarness = resolvedHarness && resolvedHarness.length > 0 ? resolvedHarness : "agy"
  const optimisticModelActive = pendingModel !== null && cfg?.default_model === pendingModel.baseline
  const currentModel = (optimisticModelActive ? pendingModel.value : cfg?.default_model) ?? ""
  const optimisticEffortActive = pendingEffort !== null && cfg?.default_effort === pendingEffort.baseline
  const currentEffort = (optimisticEffortActive ? pendingEffort.value : cfg?.default_effort) ?? ""

  useEffect(() => {
    if (pending !== null && cfg?.default_harness !== pending.baseline) {
      setPending(null)
    }
  }, [cfg?.default_harness, pending])

  useEffect(() => {
    if (pendingModel !== null && cfg?.default_model !== pendingModel.baseline) {
      setPendingModel(null)
    }
  }, [cfg?.default_model, pendingModel])

  useEffect(() => {
    if (pendingEffort !== null && cfg?.default_effort !== pendingEffort.baseline) {
      setPendingEffort(null)
    }
  }, [cfg?.default_effort, pendingEffort])

  const [verbose, setVerboseState] = useState(() => getVerbose())
  const [optOuts, setOptOutsState] = useState<Partial<Record<OptOutAction, boolean>>>(
    () => getOptOuts(),
  )

  async function handleDefaultHarness(next: string) {
    if (next === currentHarness) return
    const baseline = cfg?.default_harness
    const modelBaseline = cfg?.default_model
    const effortBaseline = cfg?.default_effort
    setPending({ value: next, baseline })
    if (currentModel) setPendingModel({ value: "", baseline: modelBaseline })
    if (currentEffort) setPendingEffort({ value: "", baseline: effortBaseline })
    try {
      await createRun.mutateAsync({
        command: "config",
        args: ["set", "default-harness", next],
        confirm: false,
      })
      toast.success(`Default AI harness set to ${next}`)
    } catch (err) {
      setPending((cur) => (cur?.value === next && cur.baseline === baseline ? null : cur))
      setPendingModel((cur) => (cur?.baseline === modelBaseline ? null : cur))
      setPendingEffort((cur) => (cur?.baseline === effortBaseline ? null : cur))
      toast.error(errorText(err))
    }
  }

  async function handleDefaultModel(next: string) {
    if (next === currentModel) return
    const baseline = cfg?.default_model
    setPendingModel({ value: next, baseline })
    try {
      await createRun.mutateAsync({
        command: "config",
        args: ["set", "default-model", next],
        confirm: false,
      })
      toast.success(next ? `Default AI model set to ${next}` : "Default AI model reset to harness default")
    } catch (err) {
      setPendingModel((cur) => (cur?.value === next && cur.baseline === baseline ? null : cur))
      toast.error(errorText(err))
    }
  }

  async function handleDefaultEffort(next: string) {
    if (next === currentEffort) return
    const baseline = cfg?.default_effort
    setPendingEffort({ value: next, baseline })
    try {
      await createRun.mutateAsync({
        command: "config",
        args: ["set", "default-effort", next],
        confirm: false,
      })
      toast.success(next ? `Default effort set to ${next}` : "Default effort reset to harness default")
    } catch (err) {
      setPendingEffort((cur) => (cur?.value === next && cur.baseline === baseline ? null : cur))
      toast.error(errorText(err))
    }
  }

  function handleVerbose(next: boolean) {
    setVerboseState(next)
    setVerbose(next)
    toast.success(next ? "Verbose runs on (-v)" : "Verbose runs off")
  }

  function handleOptOut(action: OptOutAction, value: boolean) {
    setOptOut(action, value)
    setOptOutsState((prev) => ({ ...prev, [action]: value }))
  }

  function handleResetOptOuts() {
    clearOptOuts()
    setOptOutsState({})
    toast.success("All confirmation opt-outs cleared")
  }

  return (
    <div className="mx-auto grid max-w-3xl gap-6">
      <PageHeader
        title="Settings"
      />

      <div className="rounded-lg bg-card divide-y divide-border/70">
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5">
          <span className="text-[13px] font-medium">Theme</span>
          <div
            role="radiogroup"
            aria-label="Theme"
            className="inline-flex h-8 items-center gap-0.5 rounded-md border border-border/70 bg-muted/40 p-0.5"
          >
            {THEME_OPTIONS.map(({ value, label, icon: Icon }) => (
              <Button variant="ghost"
                key={value}
                type="button"
                role="radio"
                aria-checked={theme === value}
                onClick={() => setTheme(value)}
                className={cn(
                  "inline-flex h-7 items-center justify-center gap-1.5 rounded-sm px-2.5 text-[13px] font-medium transition-colors",
                  theme === value
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <Icon aria-hidden className="size-3.5" />
                {label}
              </Button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5">
          <span className="text-[13px] font-medium">Default AI Harness</span>
          <HarnessPicker
            idPrefix="settings-default"
            allowDefault={false}
            harness={currentHarness}
            model={currentModel}
            effort={currentEffort}
            onHarnessChange={(next) => void handleDefaultHarness(next)}
            onModelChange={(next) => void handleDefaultModel(next)}
            onEffortChange={(next) => void handleDefaultEffort(next)}
            label="Default harness"
          />
        </div>

        <div className="flex items-center justify-between gap-3 px-4 py-2.5">
          <Label htmlFor="verbose-switch" className="flex items-center gap-2 text-[13px] font-medium">
            <span>Verbose runs</span>
            <span className="font-mono text-xs font-normal text-muted-foreground">-v</span>
          </Label>
          <Switch
            id="verbose-switch"
            checked={verbose}
            onCheckedChange={handleVerbose}
            aria-label="Verbose runs"
          />
        </div>

        <Accordion type="single" collapsible className="px-4">
          <AccordionItem value="optouts">
            <AccordionTrigger
              summary={(() => {
                const count = Object.values(optOuts).filter((v) => v === true).length
                return count > 0 ? `${count} active` : "None"
              })()}
            >
              Confirmation opt-outs
            </AccordionTrigger>
            <AccordionContent className="grid gap-3 pt-1">
              <div className="divide-y divide-border/70">
                {OPTOUT_ACTIONS.map((action) => (
                  <div
                    key={action}
                    className="flex items-center justify-between py-2"
                  >
                    <Label htmlFor={`optout-${action}`} className="text-[13px] font-normal">
                      {OPTOUT_LABELS[action]}
                    </Label>
                    <Switch
                      id={`optout-${action}`}
                      checked={optOuts[action] === true}
                      onCheckedChange={(v) => handleOptOut(action, v)}
                      aria-label={`Ask again for ${OPTOUT_LABELS[action]}`}
                    />
                  </div>
                ))}
              </div>
              <div className="flex justify-end">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={handleResetOptOuts}
                  disabled={Object.values(optOuts).every((v) => v !== true)}
                >
                  <RotateCcw aria-hidden /> Reset all
                </Button>
              </div>
            </AccordionContent>
          </AccordionItem>
        </Accordion>
      </div>
    </div>
  )
}
