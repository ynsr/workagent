import { useState } from "react"
import { useNavigate } from "react-router-dom"
import { safeHttpUrl } from "@/lib/format"
import { toast } from "sonner"
import { ClipboardList, ExternalLink, FlaskConical, History, Play, Rocket, Trash2, Zap } from "@/components/ui/icon"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ImmediateRunDialog, runsImmediately } from "@/components/ImmediateRunForm"
import { HarnessPicker } from "@/components/HarnessPicker"
import { RunResumeActions } from "@/components/RunActions"
import { RunModeSelect } from "@/components/StartForm"
import type { RunMode } from "@/lib/launchConfig"
import { messageRunModeArgs, messageScopeArgs } from "@/lib/messageLaunchConfig"
import { errorText } from "@/components/StatusFeedback"
import { useActions, useCreateRun, useFlowTemplates } from "@/lib/queries"
import { useConfirm } from "@/lib/confirm"
import { VALIDATE_CLAIMED_ISSUES_PROMPT } from "@/lib/messageLaunchConfig"
import { actionEffortOf, actionHarnessOf, actionModelOf, actionRunModeOf, buildImmediateMessageActionArgs, messageScoped } from "@/lib/messageRunConfig"
import type { ActionRow, FlowTemplateRow, MessageRow } from "@/lib/api"

/** Row overlay: Adhoc / Validate / Run action / Run flow / Delete.
 * Run buttons open the shared immediate run form first — seeded with the
 * row's label and message — unless the row opted into run_immediately. */
export function MessageRowActions({ row, onDone }: { row: MessageRow; onDone?: () => void }) {
  const navigate = useNavigate()
  const confirm = useConfirm()
  const createRun = useCreateRun()
  const { data: actionsData } = useActions()
  const { data: templatesData } = useFlowTemplates()
  const actions: ActionRow[] = messageScoped(actionsData?.actions ?? [], "message")
  const templates: FlowTemplateRow[] = messageScoped(templatesData?.templates ?? [], "message")
  const [prompt, setPrompt] = useState("")
  const [runMode, setRunMode] = useState<RunMode>("headless")
  const [harness, setHarness] = useState("")
  const [model, setModel] = useState("")
  const [effort, setEffort] = useState("")
  const [actionLabel, setActionLabel] = useState("")
  const [templateLabel, setTemplateLabel] = useState("")
  const [runForm, setRunForm] = useState<{ kind: "action" | "flow"; label: string } | null>(null)

  function handleRunClick(kind: "action" | "flow", label: string) {
    // Immediate actions launch straight away (standard confirm; the message
    // itself is the ref). Flows always need a worktree ref, so they go
    // through the shared run form first.
    const act = kind === "action" ? actions.find((a) => a.label === label) : undefined
    if (kind === "action" && runsImmediately(kind, act)) {
      void spawn(
        buildImmediateMessageActionArgs(label, row.message_id, { runMode: actionRunModeOf(act ?? {}) as RunMode, harness: actionHarnessOf(act ?? {}), model: actionModelOf(act ?? {}), effort: actionEffortOf(act ?? {}) }),
        true,
        "Message action started",
      )
      return
    }
    setRunForm({ kind, label })
  }

  async function spawn(args: string[], needsConfirm: boolean, okMsg: string) {
    try {
      const { run_id } = await createRun.mutateAsync({ command: "message", args, confirm: needsConfirm })
      toast.success(okMsg, { action: { label: "View run", onClick: () => navigate(`/runs/${run_id}`) } })
      onDone?.()
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleDelete() {
    const ok = await confirm({ title: `Delete message ${row.message_id}?`, confirmLabel: "Delete" })
    if (!ok) return
    await spawn(["remove", row.message_id, "--yes"], true, "Message delete started")
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="flex items-center gap-1">
        <Input className="h-8 w-44" placeholder="Custom prompt…" value={prompt} onChange={(e) => setPrompt(e.target.value)} />
        <RunModeSelect idPrefix="msg-adhoc-mode" value={runMode} onChange={setRunMode} hidePreview harness={harness} />
        <HarnessPicker
          idPrefix="msg-adhoc"
          compact
          allowDefault
          harness={harness}
          model={model}
          effort={effort}
          onHarnessChange={(v) => { setHarness(v); setModel(""); setEffort("") }}
          onModelChange={setModel}
          onEffortChange={setEffort}
        />
        <Button variant="outline" size="sm" disabled={!prompt.trim()}
          onClick={() => void spawn(["custom-prompt", row.message_id, "--prompt", prompt.trim(), ...messageScopeArgs({ harness, model, effort }), ...messageRunModeArgs(runMode), "--yes"], true, "Custom prompt started")}>
          <Play aria-hidden /> Custom Prompt
        </Button>
        <Button variant="outline" size="sm"
          onClick={() => void spawn(["verify-jira", row.message_id, "--prompt", VALIDATE_CLAIMED_ISSUES_PROMPT, ...messageScopeArgs({ harness, model, effort }), ...messageRunModeArgs(runMode), "--yes"], true, "Verify & file Jira started")}>
          <FlaskConical aria-hidden /> Verify & File Jira
        </Button>
      </div>
      {actions.length > 0 && (
        <div className="flex items-center gap-1">
          <Label className="sr-only">Action</Label>
          <select className="h-8 rounded-md border bg-background px-2 text-sm" value={actionLabel}
            onChange={(e) => setActionLabel(e.target.value)} aria-label="Message action">
            <option value="">Run action…</option>
            {actions.map((a) => <option key={a.label} value={a.label}>{a.name}</option>)}
          </select>
          <Button variant="outline" size="sm" disabled={!actionLabel}
            onClick={() => handleRunClick("action", actionLabel)}>
            <Zap aria-hidden /> Run
          </Button>
        </div>
      )}
      {templates.length > 0 && (
        <div className="flex items-center gap-1">
          <Label className="sr-only">Flow</Label>
          <select className="h-8 rounded-md border bg-background px-2 text-sm" value={templateLabel}
            onChange={(e) => setTemplateLabel(e.target.value)} aria-label="Message flow">
            <option value="">Run flow…</option>
            {templates.map((t) => <option key={t.label} value={t.label}>{t.name}</option>)}
          </select>
          <Button variant="outline" size="sm" disabled={!templateLabel}
            onClick={() => handleRunClick("flow", templateLabel)}>
            <ClipboardList aria-hidden /> Run
          </Button>
        </div>
      )}
      <Button
        variant="outline"
        size="sm"
        title={`Open runs for ${row.message_id}`}
        onClick={() => navigate(`/runs?message=${encodeURIComponent(row.message_id)}`)}
      >
        <Rocket aria-hidden /> Open runs
        {(row.run_count ?? 0) > 0 ? (
          <Badge variant="secondary" className="ml-1 px-1.5 py-0 text-[11px]">
            {row.run_count}
          </Badge>
        ) : null}
      </Button>
      {row.latest_run?.harness_name === "gmd" && safeHttpUrl(row.latest_run.chat_url) ? (
        <Button variant="outline" size="sm" asChild title={`Continue Gemini chat (${safeHttpUrl(row.latest_run.chat_url)})`}>
          <a href={safeHttpUrl(row.latest_run.chat_url)!} target="_blank" rel="noreferrer">
            <ExternalLink aria-hidden /> Open chat
          </a>
        </Button>
      ) : row.latest_run?.workdir && row.latest_run.session_file ? (
        <RunResumeActions
          runId={row.latest_run.id}
          worktree={row.latest_run.workdir}
          sessionFile={row.latest_run.session_file}
          transcriptReady={row.latest_run.transcript_ready}
          harnessName={row.latest_run.harness_name}
          resumeCommand={row.latest_run.resume_command}
          variant="outline"
        />
      ) : (
        <Button
          variant="outline"
          size="sm"
          disabled
          title={`No resumable session for ${row.message_id} yet`}
        >
          <History aria-hidden /> Resume
        </Button>
      )}
      <Button variant="outline" size="sm" onClick={() => void handleDelete()}>
        <Trash2 aria-hidden /> Delete
      </Button>
      {runForm ? (
        <ImmediateRunDialog kind={runForm.kind} category="message" lockCategory preset={runForm.label} messageRef={row.message_id} onClose={() => setRunForm(null)} />
      ) : null}
    </div>
  )
}
