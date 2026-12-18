import type { ExportPlatform } from "@/types";
import { Check } from "lucide-react";

interface PlatformBadgeProps {
  platform: ExportPlatform;
  active: boolean;
  disabled?: boolean;
  onToggle: () => void;
}

export function PlatformBadge({ platform, active, disabled, onToggle }: PlatformBadgeProps) {
  const config = {
    ebay: {
      label: "eBay",
      activeBg: "bg-blue-500/20 text-blue-400 border-blue-500/40",
      inactiveBg:
        "bg-elevated/50 text-content-tertiary border-border hover:text-content-secondary hover:border-border-input",
    },
    tcgplayer: {
      label: "TCGPlayer",
      activeBg: "bg-purple-500/20 text-purple-400 border-purple-500/40",
      inactiveBg:
        "bg-elevated/50 text-content-tertiary border-border hover:text-content-secondary hover:border-border-input",
    },
  }[platform];

  return (
    <button
      onClick={(e) => {
        e.stopPropagation();
        if (!disabled) onToggle();
      }}
      disabled={disabled}
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors ${
        active ? config.activeBg : config.inactiveBg
      } ${disabled ? "cursor-default opacity-80" : ""}`}
      title={
        disabled
          ? `Published on ${config.label}`
          : active
            ? `Listed on ${config.label} (click to unmark)`
            : `Mark as listed on ${config.label}`
      }
    >
      {active && <Check size={11} />}
      {config.label}
    </button>
  );
}
