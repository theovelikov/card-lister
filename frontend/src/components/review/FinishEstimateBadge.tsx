import type { FinishEstimate } from "@/types";
import { formatFinishEstimate } from "@/utils/finishEstimate";
import { Sparkles } from "lucide-react";

// Suggest-only provenance badge for a front-scan finish estimate.
//   - estimate ≠ current finish → amber chip naming the detected finish (the
//     actionable case); when onApply is provided the chip is a button that
//     applies the suggestion.
//   - estimate === current      → tiny muted "auto" badge (the dropdown already
//                                 matches the suggestion — neutral, not alarming).
//   - estimate not offered by the matched card (e.g. the match was changed to a
//     holo-only promo after a "Normal" scan) → nothing; applying it would set a
//     finish the card doesn't have.
export function FinishEstimateBadge({
  estimate,
  currentFinish,
  availableFinishes,
  onApply,
}: {
  estimate: FinishEstimate;
  currentFinish: string;
  availableFinishes?: string[];
  onApply?: (finish: string) => void;
}) {
  const tooltip = formatFinishEstimate(estimate);

  if (estimate.finish !== currentFinish && availableFinishes && !availableFinishes.includes(estimate.finish)) {
    return null;
  }

  if (estimate.finish === currentFinish) {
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
      <Sparkles size={11} className="flex-shrink-0" />
      <span>scan: {estimate.finish}</span>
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
      title={`${tooltip}\nClick to set finish to ${estimate.finish}`}
      onClick={() => onApply(estimate.finish)}
      className={`${chipClass} transition-colors hover:bg-amber-100 dark:hover:bg-amber-950/70`}
    >
      {chip}
    </button>
  );
}
