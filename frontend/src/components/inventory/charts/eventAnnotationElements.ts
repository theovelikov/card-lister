import type { EventSeverity, PerformanceEvent } from "@/types";
import { createElement, type FunctionComponent, type ReactElement } from "react";
import { ReferenceArea, ReferenceLine, type ReferenceAreaProps, type ReferenceLineProps } from "recharts";
import { chartColors } from "./chartTheme";

export const MARKER_GLYPHS = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩"];

export function severityColor(severity: EventSeverity): string {
  const colors = chartColors();
  if (severity === "critical") return colors.red;
  if (severity === "warning") return colors.orange;
  return colors.axis;
}

/** Finds the nearest rendered category date at or after the target. */
export function snapDate(dates: string[], target: string): string | null {
  if (!dates.length) return null;
  if (target < dates[0] || target > dates[dates.length - 1]) return null;
  if (new Set(dates).has(target)) return target;
  return dates.find((date) => date >= target) ?? null;
}

export function visibleEvents(events: PerformanceEvent[], seriesDates: string[]): PerformanceEvent[] {
  const sorted = [...seriesDates].sort();
  return events.filter(
    (event) =>
      !event.end_date &&
      event.type !== "ad_sync_gap" &&
      event.type !== "sync_gap" &&
      snapDate(sorted, event.date) !== null
  );
}

export function eventReferenceLines(
  events: PerformanceEvent[],
  seriesDates: string[],
  options?: { yAxisId?: string | number }
): ReactElement[] {
  const sorted = [...seriesDates].sort();
  return visibleEvents(events, seriesDates).map((event, index) =>
    createElement(ReferenceLine as unknown as FunctionComponent<ReferenceLineProps>, {
      key: event.id,
      x: snapDate(sorted, event.date) ?? undefined,
      yAxisId: options?.yAxisId,
      stroke: severityColor(event.severity),
      strokeDasharray: "4 3",
      strokeWidth: 1.25,
      label: {
        value: MARKER_GLYPHS[index] ?? "•",
        position: "insideTop",
        fontSize: 11,
        fill: severityColor(event.severity),
      },
    })
  );
}

export function eventReferenceAreas(
  events: PerformanceEvent[],
  seriesDates: string[],
  options?: { yAxisId?: string | number }
): ReactElement[] {
  const sorted = [...seriesDates].sort();
  if (!sorted.length) return [];
  const last = sorted[sorted.length - 1];
  const colors = chartColors();
  const areas: ReactElement[] = [];
  for (const event of events) {
    if (event.type !== "ad_sync_gap" && event.type !== "sync_gap") continue;
    const x1 = snapDate(sorted, event.date) ?? (event.date <= last ? sorted[0] : null);
    if (x1 === null) continue;
    const x2 = event.end_date ? (snapDate(sorted, event.end_date) ?? last) : last;
    areas.push(
      createElement(ReferenceArea as unknown as FunctionComponent<ReferenceAreaProps>, {
        key: event.id,
        x1,
        x2,
        yAxisId: options?.yAxisId,
        fill: colors.orange,
        fillOpacity: 0.06,
        strokeOpacity: 0,
        label: { value: event.label, position: "insideTopRight", fontSize: 9, fill: colors.orange },
      })
    );
  }
  return areas;
}
