import type { ConditionEstimate } from "@/types";
import { formatConditionEstimate } from "@/utils/conditionEstimate";
import { AlertTriangle, Sparkles } from "lucide-react";

// Suggest-only provenance badge for a back-scan condition estimate.
//   - estimate < NM and ≠ current → amber chip naming the suggested grade; when
//     onApply is provided the chip is a button that applies the suggestion.
//   - estimate === current        → tiny muted "auto" badge (the dropdown already
//                                   matches the suggestion).
export function ConditionEstimateBadge({
  estimate,
  currentCondition,
  onApply,
}: {
  estimate: ConditionEstimate;
  currentCondition: string;
  onApply?: (condition: string) => void;
}) {
  const isWear = estimate.condition !== "NM";
  const isAuto = estimate.condition === currentCondition;
  if (!isWear && !isAuto) return null;

  const tooltip = formatConditionEstimate(estimate);

  if (isAuto) {
    return (
      <span
        title={tooltip}
        className="inline-flex items-center gap-0.5 rounded bg-amber-50 px-1 text-[9px] font-medium uppercase tracking-wide text-amber-700 dark:bg-amber-950/40 dark:text-amber-400"
      >
        <Sparkles size={9} className="flex-shrink-0" />
        auto
      </span>
    );
  }

  const chip = (
    <>
      <AlertTriangle size={11} className="flex-shrink-0" />
      <span>scan: {estimate.condition}</span>
    </>
  );
  const chipClass =
    "inline-flex items-center gap-1 whitespace-nowrap rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-950/40 dark:text-amber-400";

  if (!onApply) {
    return (
      <span title={tooltip} className={chipClass}>
        {chip}
      </span>
    );
  }
  return (
    <button
      type="button"
      title={`${tooltip}\nClick to set condition to ${estimate.condition}`}
      onClick={() => onApply(estimate.condition)}
      className={`${chipClass} transition-colors hover:bg-amber-100 dark:hover:bg-amber-950/70`}
    >
      {chip}
    </button>
  );
}
