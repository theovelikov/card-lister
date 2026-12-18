import type { AccountTimeseries, PerformanceEvent } from "@/types";
import { describe, expect, it } from "vitest";
import { snapDate, visibleEvents } from "./eventAnnotationElements";
import { buildTrendRows } from "./trendRows";

const DATES = ["2026-06-01", "2026-06-02", "2026-06-05", "2026-06-08"];

describe("snapDate", () => {
  it("returns exact matches", () => {
    expect(snapDate(DATES, "2026-06-02")).toBe("2026-06-02");
  });

  it("snaps to the next present date when the series is sparse", () => {
    expect(snapDate(DATES, "2026-06-03")).toBe("2026-06-05");
  });

  it("returns null outside the charted range", () => {
    expect(snapDate(DATES, "2026-05-20")).toBeNull();
    expect(snapDate(DATES, "2026-06-09")).toBeNull();
    expect(snapDate([], "2026-06-01")).toBeNull();
  });
});

describe("visibleEvents", () => {
  const ev = (over: Partial<PerformanceEvent>): PerformanceEvent => ({
    id: "x",
    date: "2026-06-02",
    type: "ad_rate_change",
    label: "Ad rate → 3%",
    severity: "warning",
    ...over,
  });

  it("keeps in-range point events and drops gaps/out-of-range", () => {
    const events = [ev({ id: "keep" }), ev({ id: "gap", type: "ad_sync_gap" }), ev({ id: "oor", date: "2026-07-01" })];
    expect(visibleEvents(events, DATES).map((e) => e.id)).toEqual(["keep"]);
  });
});

describe("buildTrendRows", () => {
  const iso = (daysAgo: number) => {
    const d = new Date();
    d.setDate(d.getDate() - daysAgo);
    return d.toISOString().slice(0, 10);
  };

  const data: AccountTimeseries = {
    organic: [
      { date: iso(3), impressions: 1000, impressions_search: 900, views: 50, ctr: 5, conversion: 2, sold: 1 },
      { date: iso(2), impressions: 1000, impressions_search: 900, views: 40, ctr: 4, conversion: 2, sold: 1 },
      { date: iso(1), impressions: 1000, impressions_search: 900, views: 30, ctr: 3, conversion: 2, sold: 1 },
    ],
    promoted: [
      { date: iso(3), impressions: 500, clicks: 20 },
      { date: iso(2), impressions: 400, clicks: 15 },
    ],
    dropped_outliers: 0,
  };

  it("nulls promoted values past adsThrough instead of faking zeros", () => {
    const rows = buildTrendRows(data, 30, iso(2));
    expect(rows[0].promoted).toBe(500);
    expect(rows[1].promoted).toBe(400);
    expect(rows[2].promoted).toBeNull(); // dead ad feed → visible break
    expect(rows[2].promoted_share).toBeNull();
    expect(rows[2].organic_views).toBeNull();
  });

  it("computes promoted share and the views split when clicks exist", () => {
    const rows = buildTrendRows(data, 30, iso(1));
    expect(rows[0].promoted_share).toBeCloseTo(33.3, 1);
    expect(rows[0].organic_views).toBe(30); // 50 views − 20 promoted clicks
    expect(rows[0].promoted_views).toBe(20);
  });

  it("treats missing promoted rows inside the live window as zero", () => {
    const rows = buildTrendRows(data, 30, iso(1));
    expect(rows[2].promoted).toBe(0); // in-window day with no ad row
  });
});
