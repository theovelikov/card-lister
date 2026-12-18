import { MapPin } from "lucide-react";
import { memo } from "react";

interface StorageBadgeProps {
  locationLabel: string;
  position: number;
  /** Render as a static inline element instead of an absolute-positioned overlay */
  inline?: boolean;
}

export default memo(function StorageBadge({ locationLabel, position, inline }: StorageBadgeProps) {
  if (inline) {
    return (
      <div className="mt-0.5">
        <span className="inline-flex items-center gap-0.5 rounded bg-blue-600/80 px-1.5 py-0.5 text-[10px] font-medium text-white">
          <MapPin size={8} />
          {locationLabel} #{position}
        </span>
      </div>
    );
  }

  return (
    <span className="pointer-events-none absolute bottom-0.5 left-1.5 inline-flex items-center gap-0.5 rounded bg-blue-600/80 px-1 py-0.5 text-[11px] font-medium text-white">
      <MapPin size={9} />
      {locationLabel} #{position}
    </span>
  );
});
