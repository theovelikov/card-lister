import type { PerformanceEvent } from "@/types";
import { MARKER_GLYPHS, severityColor, visibleEvents } from "./eventAnnotationElements";

// Recharts requires ReferenceLine/ReferenceArea to be DIRECT children of the
// chart element — wrapping them in a component makes them silently disappear.
// So these helpers return element arrays the chart spreads inline, and the
// human-readable legend is a normal component rendered below the chart.

/** Numbered legend rendered below an annotated chart (outside the SVG). */
export function EventLegend({ events, seriesDates }: { events: PerformanceEvent[]; seriesDates: string[] }) {
  const visible = visibleEvents(events, seriesDates);
  if (!visible.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
      {visible.map((ev, i) => (
        <span
          key={ev.id}
          className="inline-flex items-center gap-1 text-[11px] text-content-tertiary"
          title={typeof ev.detail === "object" && ev.detail !== null ? JSON.stringify(ev.detail) : undefined}
        >
          <span style={{ color: severityColor(ev.severity) }}>{MARKER_GLYPHS[i] ?? "•"}</span>
          <span className="text-content-faint">{ev.date.slice(5)}</span>
          {ev.label}
        </span>
      ))}
    </div>
  );
}
