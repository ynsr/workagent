import { useEffect, useRef, useState } from "react"
import { Terminal } from "@xterm/xterm"
import { FitAddon } from "@xterm/addon-fit"
import "@xterm/xterm/css/xterm.css"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Tooltip } from "@/components/ui/tooltip"
import { CheckCircle2, Square, SquareTerminal, X } from "@/components/ui/icon"
import { errorText } from "@/components/StatusFeedback"
import { ptyWebSocketUrl, type PtySession } from "@/lib/api"
import { useConfirm } from "@/lib/confirm"
import { usePtyDrawer } from "@/lib/ptyDrawer"
import { getPtyTheme } from "@/lib/ptyTheme"
import { useFinishPtySession, usePtySessions, useStopPtySession } from "@/lib/queries"
import { useOptionalTheme } from "@/lib/theme"
import { cn } from "@/lib/utils"

type ConnState = "connecting" | "connected" | "reconnecting" | "disconnected" | "exited"

function sessionTitle(session: PtySession | null, ptyId: string): string {
  if (!session) return `Terminal ${ptyId}`
  if (session.orchestrator_uri) {
    const h = session.harness ? ` (${session.harness})` : ""
    if (session.flow_id != null) return `Orchestrator${h} · Flow #${session.flow_id}`
    return `Orchestrator${h}`
  }
  if (session.flow_id != null) {
    const stepPart = session.step_index != null ? ` · step ${session.step_index}` : ""
    const wtPart = session.worktree_ref ? ` · ${session.worktree_ref}` : ""
    return `Flow #${session.flow_id}${stepPart}${wtPart}`
  }
  if (session.worktree_ref) return session.worktree_ref
  if (session.harness) return `${session.harness} terminal`
  return `Terminal ${ptyId}`
}

export function PtyTerminalDrawer() {
  const { activePtyId, closePty } = usePtyDrawer()
  const themeCtx = useOptionalTheme()
  const resolved: "light" | "dark" =
    themeCtx?.resolved ??
    (typeof document !== "undefined" && document.documentElement.classList.contains("dark")
      ? "dark"
      : "light")
  const confirm = useConfirm()
  const { data } = usePtySessions()
  const finishMut = useFinishPtySession()
  const stopMut = useStopPtySession()

  const [maximized, setMaximized] = useState(false)
  const [connState, setConnState] = useState<ConnState>("connecting")
  const [exitCode, setExitCode] = useState<number | null>(null)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const exitedRef = useRef(false)

  const session: PtySession | null = activePtyId
    ? (data?.sessions ?? []).find((s) => s.pty_id === activePtyId) ?? null
    : null

  const isRunning = session ? session.state === "running" : connState !== "exited"

  // Keep exitedRef synced with polled session state to avoid pointless reconnects.
  useEffect(() => {
    if (session?.state === "exited") {
      exitedRef.current = true
      setExitCode(session.exit_code ?? null)
      setConnState("exited")
    }
  }, [session?.state, session?.exit_code])

  // Keep xterm theme synced with light/dark mode.
  useEffect(() => {
    if (termRef.current) {
      termRef.current.options.theme = getPtyTheme(resolved)
    }
  }, [resolved])

  // Refit terminal when maximized toggles.
  useEffect(() => {
    const fit = fitRef.current
    const term = termRef.current
    if (!fit || !term) return
    const id = window.requestAnimationFrame(() => {
      try {
        fit.fit()
        const ws = wsRef.current
        if (ws?.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows }))
        }
      } catch {
        // Container may be unmounted or zero-sized in tests.
      }
    })
    return () => window.cancelAnimationFrame(id)
  }, [maximized])

  // Mount xterm.js and connect WebSocket for activePtyId.
  useEffect(() => {
    if (!activePtyId || !containerRef.current) return

    exitedRef.current = false
    setConnState("connecting")
    setExitCode(null)

    const term = new Terminal({
      cursorBlink: true,
      fontFamily: '"JetBrains Mono Variable", ui-monospace, SFMono-Regular, Menlo, monospace',
      fontSize: 13,
      lineHeight: 1.25,
      theme: getPtyTheme(resolved),
      scrollback: 5000,
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(containerRef.current)
    term.focus()
    termRef.current = term
    fitRef.current = fit

    const sendResize = () => {
      try {
        fit.fit()
      } catch {
        return
      }
      const ws = wsRef.current
      if (ws?.readyState === WebSocket.OPEN && term.cols > 0 && term.rows > 0) {
        ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows }))
      }
    }

    const rafId = window.requestAnimationFrame(sendResize)

    let disposed = false
    let hasConnectedOnce = false
    let reconnectTimer: number | null = null
    let attempt = 0

    const connect = () => {
      if (disposed || exitedRef.current) return
      const ws = new WebSocket(ptyWebSocketUrl(activePtyId))
      ws.binaryType = "arraybuffer"
      wsRef.current = ws

      ws.onopen = () => {
        if (disposed) {
          ws.close()
          return
        }
        if (hasConnectedOnce) {
          term.reset()
        }
        hasConnectedOnce = true
        attempt = 0
        setConnState("connected")
        sendResize()
        term.focus()
      }

      ws.onmessage = (ev) => {
        if (typeof ev.data === "string") {
          try {
            const msg = JSON.parse(ev.data) as { type?: string; exit_code?: number | null; state?: string }
            if (msg.type === "exit") {
              exitedRef.current = true
              setExitCode(msg.exit_code ?? null)
              setConnState("exited")
            } else if (msg.type === "ready" && msg.state === "exited") {
              exitedRef.current = true
              setExitCode(msg.exit_code ?? null)
              setConnState("exited")
            }
          } catch {
            // Ignore malformed control frames.
          }
          return
        }
        if (ev.data instanceof ArrayBuffer) {
          term.write(new Uint8Array(ev.data))
        }
      }

      ws.onclose = (ev) => {
        if (disposed || exitedRef.current) return
        if (ev.code === 4401 || ev.code === 4403 || ev.code === 4404) {
          setConnState("disconnected")
          return
        }
        attempt += 1
        if (attempt > 6) {
          setConnState("disconnected")
          return
        }
        setConnState("reconnecting")
        const delay = Math.min(5000, 400 * Math.pow(1.6, attempt - 1))
        reconnectTimer = window.setTimeout(connect, delay)
      }

      ws.onerror = () => {
        // onclose handles reconnect.
      }
    }

    connect()

    const dataDisp = term.onData((data) => {
      const ws = wsRef.current
      if (ws?.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "input", data }))
      }
    })

    let ro: ResizeObserver | null = null
    if (typeof ResizeObserver !== "undefined" && containerRef.current) {
      ro = new ResizeObserver(() => sendResize())
      ro.observe(containerRef.current)
    }

    return () => {
      disposed = true
      window.cancelAnimationFrame(rafId)
      if (reconnectTimer != null) window.clearTimeout(reconnectTimer)
      ro?.disconnect()
      dataDisp.dispose()
      const ws = wsRef.current
      wsRef.current = null
      if (ws) ws.close()
      termRef.current = null
      fitRef.current = null
      term.dispose()
    }
    // Intentionally omit `resolved` so theme changes do not reconnect the WS.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activePtyId])

  if (!activePtyId) return null

  const title = sessionTitle(session, activePtyId)

  async function handleFinish() {
    if (!activePtyId || finishMut.isPending) return
    try {
      await finishMut.mutateAsync(activePtyId)
      toast.success("Signalled session to finish and continue flow")
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  async function handleStop() {
    if (!activePtyId || stopMut.isPending) return
    const ok = await confirm({
      title: `Stop session ${title}`,
      description: session?.orchestrator_uri
        ? "This terminates the running orchestrator terminal session. You can resume it later."
        : "This terminates the running terminal process and pauses the flow step. You can resume it later.",
      destructive: true,
      confirmLabel: "Stop Session",
    })
    if (!ok) return
    try {
      await stopMut.mutateAsync(activePtyId)
      toast.success("Terminal session stopped")
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/40"
      role="dialog"
      aria-modal="true"
      aria-label="Interactive terminal"
    >
      <div
        className={cn(
          "flex h-full flex-col border-l bg-background shadow-xl transition-[width] duration-150",
          maximized ? "w-full" : "w-full max-w-5xl",
        )}
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-2.5">
            <SquareTerminal aria-hidden className="size-4 shrink-0 text-muted-foreground" />
            <div className="min-w-0">
              <p className="truncate font-mono text-sm font-medium">{title}</p>
              <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <span
                  aria-hidden
                  className={cn(
                    "inline-block size-2 rounded-full",
                    connState === "connected" && isRunning
                      ? "bg-emerald-500 animate-pulse motion-reduce:animate-none"
                      : connState === "exited" || connState === "disconnected" || !isRunning
                        ? "bg-muted-foreground/50"
                        : "bg-amber-500",
                  )}
                />
                <span>
                  {connState === "connected" && isRunning
                    ? "Connected"
                    : connState === "reconnecting"
                      ? "Reconnecting…"
                      : connState === "connecting"
                        ? "Connecting…"
                        : connState === "disconnected"
                          ? "Disconnected"
                          : `Exited${exitCode != null ? ` (${exitCode})` : ""}`}
                </span>
                <span className="font-mono opacity-70">· {activePtyId}</span>
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {isRunning && session?.flow_id != null && !session?.orchestrator_uri ? (
              <Button
                size="sm"
                onClick={() => void handleFinish()}
                disabled={finishMut.isPending}
              >
                <CheckCircle2 aria-hidden className="size-3.5" />
                {finishMut.isPending ? "Finishing…" : "Finish Planning & Continue Flow"}
              </Button>
            ) : null}
            {isRunning ? (
              <Button
                size="sm"
                variant="destructive-ghost"
                onClick={() => void handleStop()}
                disabled={stopMut.isPending}
              >
                <Square aria-hidden className="size-3.5" />
                {stopMut.isPending ? "Stopping…" : "Stop Session"}
              </Button>
            ) : null}
            <Button
              size="xs"
              variant="quiet"
              onClick={() => setMaximized((m) => !m)}
            >
              {maximized ? "Restore" : "Maximize"}
            </Button>
            <Tooltip label="Detach (keeps session running)">
              <Button
                size="icon-sm"
                variant="quiet"
                aria-label="Detach terminal"
                onClick={closePty}
              >
                <X aria-hidden className="size-4" />
              </Button>
            </Tooltip>
          </div>
        </div>

        <div
          ref={containerRef}
          className={cn(
            "min-h-0 flex-1 overflow-hidden p-2",
            resolved === "dark" ? "bg-[#161922]" : "bg-[#f8f9fc]",
          )}
        />
      </div>
    </div>
  )
}
