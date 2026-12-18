import type { AccountTimeseries } from "@/types";

function cutoffISO(rangeDays: number): string {
  const date = new Date();
  date.setDate(date.getDate() - rangeDays);
  return date.toISOString().slice(0, 10);
}

export interface TrendRow {
  date: string;
  impressions: number;
  promoted: number | null;
  views: number;
  organic_views: number | null;
  promoted_views: number | null;
  ctr: number;
  conversion: number;
  promoted_share: number | null;
}

/** Promoted values past `adsThrough` become null so a dead ad feed renders as a visible break. */
export function buildTrendRows(data: AccountTimeseries, rangeDays: number, adsThrough?: string | null): TrendRow[] {
  const cut = cutoffISO(rangeDays);
  const promoByDate = new Map(data.promoted.map((point) => [point.date, point]));
  return data.organic
    .filter((point) => point.date >= cut)
    .map((point) => {
      const promo = promoByDate.get(point.date);
      const adsDead = adsThrough != null && point.date > adsThrough;
      const promoted = adsDead ? null : (promo?.impressions ?? 0);
      const clicks = adsDead ? null : (promo?.clicks ?? null);
      const total = point.impressions + (promoted ?? 0);
      const promotedShare = promoted !== null && total > 0 ? Math.round((promoted / total) * 1000) / 10 : null;
      const organicViews = clicks === null ? null : Math.max(0, point.views - clicks);
      return {
        date: point.date,
        impressions: point.impressions,
        promoted,
        views: point.views,
        organic_views: organicViews,
        promoted_views: clicks,
        ctr: point.ctr ?? 0,
        conversion: point.conversion ?? 0,
        promoted_share: promotedShare,
      };
    });
}
