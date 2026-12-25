import type { ITheme } from "@xterm/xterm"

/**
 * Semantic light/dark xterm.js themes aligned with `web/DESIGN.md` and
 * the indigo-slate palette in `web/src/index.css`.
 */
export function getPtyTheme(resolved: "light" | "dark"): ITheme {
  if (resolved === "dark") {
    return {
      background: "#161922",
      foreground: "#e4e7f0",
      cursor: "#a5b4fc",
      cursorAccent: "#161922",
      selectionBackground: "#3b4261",
      black: "#1d202b",
      red: "#f06445",
      green: "#4ade80",
      yellow: "#f59e0b",
      blue: "#60a5fa",
      magenta: "#c084fc",
      cyan: "#38bdf8",
      white: "#cbd5e1",
      brightBlack: "#64748b",
      brightRed: "#fb7185",
      brightGreen: "#86efac",
      brightYellow: "#fcd34d",
      brightBlue: "#93c5fd",
      brightMagenta: "#d8b4fe",
      brightCyan: "#7dd3fc",
      brightWhite: "#f8fafc",
    }
  }

  return {
    background: "#f8f9fc",
    foreground: "#1e2433",
    cursor: "#4338ca",
    cursorAccent: "#f8f9fc",
    selectionBackground: "#c7d2fe",
    black: "#1e2433",
    red: "#d9441f",
    green: "#16a34a",
    yellow: "#b45309",
    blue: "#2563eb",
    magenta: "#7e3af2",
    cyan: "#0284c7",
    white: "#e2e8f0",
    brightBlack: "#64748b",
    brightRed: "#dc2626",
    brightGreen: "#15803d",
    brightYellow: "#d97706",
    brightBlue: "#1d4ed8",
    brightMagenta: "#6d28d9",
    brightCyan: "#0369a1",
    brightWhite: "#0f172a",
  }
}
