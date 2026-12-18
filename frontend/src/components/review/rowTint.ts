// Row-level visual coding for the review table.
//   - Condition drives a background tint: NM stays neutral so only rows
//     needing attention get color; the ramp worsens with the grade.
//   - Finish drives a left-edge stripe: ONLY the reverse-holo family gets one
//     (a bold purple bar) because it's the finish that's easy to miss/mis-set.
//     Holo is the default and needs no mark, so holo/foil/etched get nothing.
//     Substring matching covers reverse variants (Reverse Holo, reverse foil).

export function conditionRowTint(condition: string): string {
  switch (condition) {
    case "LP":
      return "bg-yellow-500/[0.07] dark:bg-yellow-500/[0.09]";
    case "MP":
      return "bg-orange-500/[0.08] dark:bg-orange-500/[0.10]";
    case "HP":
      return "bg-red-500/[0.08] dark:bg-red-500/[0.10]";
    case "DMG":
      return "bg-red-500/[0.15] dark:bg-red-500/[0.18]";
    default:
      return "";
  }
}

export function finishStripeClass(finish: string): string {
  const f = (finish ?? "").toLowerCase();
  if (f.includes("reverse")) return "border-l-4 border-l-purple-500";
  return "";
}
