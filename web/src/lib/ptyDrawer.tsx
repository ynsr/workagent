/* eslint-disable react-refresh/only-export-components -- provider and hook live together */
import { createContext, useCallback, useContext, useState, type ReactNode } from "react"

interface PtyDrawerContextValue {
  activePtyId: string | null
  openPty: (ptyId: string) => void
  closePty: () => void
}

const PtyDrawerContext = createContext<PtyDrawerContextValue | null>(null)

export function PtyDrawerProvider({ children }: { children: ReactNode }) {
  const [activePtyId, setActivePtyId] = useState<string | null>(null)
  const openPty = useCallback((ptyId: string) => setActivePtyId(ptyId), [])
  const closePty = useCallback(() => setActivePtyId(null), [])

  return (
    <PtyDrawerContext.Provider value={{ activePtyId, openPty, closePty }}>
      {children}
    </PtyDrawerContext.Provider>
  )
}

const noop = (): void => undefined

export function usePtyDrawer(): PtyDrawerContextValue {
  const ctx = useContext(PtyDrawerContext)
  if (!ctx) {
    return {
      activePtyId: null,
      openPty: noop,
      closePty: noop,
    }
  }
  return ctx
}
