import type { ConditionEstimate } from "@/types";

// Human-readable summary of a back-scan condition estimate, used as the badge's
// title tooltip. Example:
//   "Back scan: LP — edge whitening up to 6.1% (bottom), 1/4 corners worn"
// Appends "; possible crease" and/or "; sleeve suspected (low confidence)" when
// those flags are present.
export function formatConditionEstimate(est: ConditionEstimate): string {
  const parts: string[] = [];

  const edges = est.metrics.edge_whitening;
  let worstEdge: string | null = null;
  let worstVal = 0;
  for (const [edge, value] of Object.entries(edges)) {
    if (value != null && value > worstVal) {
      worstVal = value;
      worstEdge = edge;
    }
  }
  if (worstEdge && worstVal > 0) {
    parts.push(`edge whitening up to ${(worstVal * 100).toFixed(1)}% (${worstEdge})`);
  }

  const worn = est.metrics.corners_worn;
  if (worn > 0) {
    parts.push(`${worn}/4 corners worn`);
  }

  let text = `Back scan: ${est.condition}`;
  if (parts.length > 0) text += ` — ${parts.join(", ")}`;
  if (est.flags.includes("possible_crease")) text += "; possible crease";
  if (est.flags.includes("sleeve_suspected")) text += "; sleeve suspected (low confidence)";
  return text;
}
