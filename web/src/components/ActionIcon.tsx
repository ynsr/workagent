import { resolveActionIcon } from "@/components/ui/action-icons"

/** Icon by stored name; unknown/blank names fall back to Zap. */
export function ActionIcon({ name, className }: { name?: string | null; className?: string }) {
  const Cmp = resolveActionIcon(name)
  return <Cmp className={className} aria-hidden />
}
