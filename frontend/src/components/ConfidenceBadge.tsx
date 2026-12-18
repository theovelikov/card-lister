import { memo } from "react";

interface ConfidenceBadgeProps {
  confidence: number;
  showLabel?: boolean;
}

export default memo(function ConfidenceBadge({ confidence, showLabel = true }: ConfidenceBadgeProps) {
  let className: string;
  let label: string;

  if (confidence >= 85) {
    className = "badge-green";
    label = "High";
  } else if (confidence >= 65) {
    className = "badge-yellow";
    label = "Medium";
  } else {
    className = "badge-red";
    label = "Low";
  }

  return (
    <span className={className}>
      {confidence.toFixed(1)}%{showLabel && ` - ${label}`}
    </span>
  );
});
