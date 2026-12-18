// Shared chart styling. Colors resolve from the app's CSS custom properties at
// runtime so charts stay in sync with the active light/dark theme.

function cssRgb(varName: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const raw = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
  // Tokens are stored space-separated ("105 115 255"); wrap as rgb().
  return raw ? `rgb(${raw})` : fallback;
}

export function chartColors() {
  return {
    accent: cssRgb("--color-accent", "rgb(105 115 255)"),
    accentSecondary: cssRgb("--color-accent-secondary", "rgb(140 150 255)"),
    green: "rgb(34 197 94)",
    yellow: "rgb(234 179 8)",
    orange: "rgb(249 115 22)",
    red: "rgb(239 68 68)",
    blue: "rgb(59 130 246)",
    purple: "rgb(168 85 247)",
    grid: cssRgb("--color-border", "rgb(63 63 70)"),
    axis: cssRgb("--color-content-faint", "rgb(120 120 130)"),
  };
}

// Diagnosis → accent color (kept here so charts and badges agree).
export const DIAGNOSIS_COLOR: Record<string, string> = {
  VISIBILITY_PROBLEM: "rgb(59 130 246)", // blue
  CLICK_PROBLEM: "rgb(234 179 8)", // amber
  CONVERSION_PROBLEM: "rgb(239 68 68)", // red
  WATCHER_NO_BUY: "rgb(168 85 247)", // purple
  HEALTHY: "rgb(34 197 94)", // green
  NO_DATA: "rgb(120 120 130)", // gray
};

export const SEGMENT_PALETTE = [
  "rgb(105 115 255)",
  "rgb(34 197 94)",
  "rgb(234 179 8)",
  "rgb(249 115 22)",
  "rgb(168 85 247)",
  "rgb(59 130 246)",
  "rgb(236 72 153)",
];

// Shared recharts tooltip styling (dark-surface card).
export function tooltipStyle() {
  return {
    contentStyle: {
      background: "rgb(var(--color-surface))",
      border: "1px solid rgb(var(--color-border))",
      borderRadius: "0.5rem",
      fontSize: "12px",
      color: "rgb(var(--color-content-primary))",
    },
    labelStyle: { color: "rgb(var(--color-content-muted))", fontSize: "11px" },
    itemStyle: { color: "rgb(var(--color-content-primary))" },
  };
}
