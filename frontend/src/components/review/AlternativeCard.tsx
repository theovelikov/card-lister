import ConfidenceBadge from "@/components/ConfidenceBadge";
import type { CardEntry } from "@/types";
import { displayName } from "@/types";
import { AlertTriangle, Check } from "lucide-react";
import { CardImage } from "./CardImage";

export function AlternativeCard({
  alt,
  onClick,
  fullWidth,
}: {
  alt: NonNullable<CardEntry["result"]>["alternatives"][number];
  onClick: () => void;
  fullWidth?: boolean;
}) {
  return (
    <button
      onClick={onClick}
      className={`flex items-center gap-3 rounded-lg border border-border bg-elevated/30 p-2${fullWidth ? "" : ".5"} text-left transition-colors hover:border-accent/50 hover:bg-elevated/60 ${fullWidth ? "w-full" : ""}`}
    >
      <div className="h-20 w-[58px] flex-shrink-0 overflow-hidden rounded border border-border-input bg-elevated">
        <CardImage src={alt.card.image_url_small} alt={displayName(alt.card)} />
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-content-primary">{displayName(alt.card)}</p>
        <p className="truncate text-[13px] text-content-secondary">{alt.card.set_name}</p>
        <p className="text-xs text-content-tertiary">
          #{alt.card.number}
          {alt.card.rarity && ` · ${alt.card.rarity}`}
        </p>
        <div className="mt-1 flex items-center gap-1">
          <ConfidenceBadge confidence={alt.confidence} showLabel={false} />
          {alt.set_verification?.verified === true && (
            <span title="Set symbol matches" className="text-green-500">
              <Check size={12} />
            </span>
          )}
          {alt.set_verification?.verified === false && (
            <span title="Set symbol mismatch">
              <AlertTriangle size={11} className="text-amber-500" />
            </span>
          )}
        </div>
      </div>
    </button>
  );
}
