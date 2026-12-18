import type { FinishEstimate } from "@/types";

// Human-readable summary of a front-scan finish estimate, used as the badge's
// title tooltip. Example:
//   "Front scan: Reverse Holo (88% confident) — body foil 0.81, artwork 0.20"
// Appends "; exact pattern undecided (ball/cosmos possible)" when the
// pattern_undecided flag is present and "; low quality" when low_quality is set.
export function formatFinishEstimate(est: FinishEstimate): string {
  let text = `Front scan: ${est.finish} (${Math.round(est.confidence)}% confident)`;

  const m = est.metrics;
  if (m) {
    text += ` — body foil ${m.body_foil.toFixed(2)}, artwork ${m.artwork_foil.toFixed(2)}`;
  }

  if (est.flags.includes("pattern_undecided")) text += "; exact pattern undecided (ball/cosmos possible)";
  if (est.flags.includes("low_quality")) text += "; low quality";
  return text;
}
