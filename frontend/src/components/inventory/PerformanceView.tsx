import { useAppInfo } from "@/hooks/useAppInfo";
import { useMarketing } from "@/hooks/useMarketing";
import { usePerformance, type RangeDays, type SegmentDim } from "@/hooks/usePerformance";
import { usePersistentState } from "@/hooks/usePersistentState";
import { useSetCoverage } from "@/hooks/useSetCoverage";
import { relativeTime } from "@/lib/format";
import { AlertTriangle, BarChart3, Loader2, RefreshCw } from "lucide-react";
import { ActionEffectivenessCard } from "./ActionEffectivenessCard";
import { AdHealthCard } from "./AdHealthCard";
import { AdPerformanceCard } from "./AdPerformanceCard";
import { AgingPanel } from "./AgingPanel";
import { DataFreshnessBanner } from "./DataFreshnessBanner";
import { FeesBreakdownCard } from "./FeesBreakdownCard";
import { FocusAreasPanel } from "./FocusAreasPanel";
import { HealthFixPreviewModal } from "./HealthFixPreviewModal";
import { MarkdownScheduleModal } from "./MarkdownScheduleModal";
import { NeedsAttentionPanel } from "./NeedsAttentionPanel";
import { PerformanceKpiRow } from "./PerformanceKpiRow";
import { PricingRollupCard } from "./PricingRollupCard";
import { RefreshButton } from "./RefreshButton";
import { RefreshConfirmModal } from "./RefreshConfirmModal";
import { SalesCadenceCard } from "./SalesCadenceCard";
import { SalesSlumpGuide } from "./SalesSlumpGuide";
import { SetCoveragePanel } from "./SetCoveragePanel";
import { SlowDayPanel } from "./SlowDayPanel";
import { SlumpAlertBanner } from "./SlumpAlertBanner";
import { SyncProgress } from "./SyncProgress";
import { Toast } from "./Toast";
import { BestTimeHeatmap } from "./charts/BestTimeHeatmap";
import { ChartCard } from "./charts/ChartCard";
import { ConversionFunnel } from "./charts/ConversionFunnel";
import { DistributionChart } from "./charts/DistributionChart";
import { ImpressionsTrendChart } from "./charts/ImpressionsTrendChart";
import { SalesRevenueChart } from "./charts/SalesRevenueChart";
import { SegmentBars } from "./charts/SegmentBars";
import { SoldVsMarketChart } from "./charts/SoldVsMarketChart";

type SubTab = "overview" | "insights" | "attention" | "coverage";

const SUB_TAB_LABEL: Record<SubTab, string> = {
  overview: "Overview",
  insights: "Store Insights",
  attention: "Needs Attention",
  coverage: "Set Coverage",
};

const RANGES: RangeDays[] = [30, 90, 365];
const SEGMENT_DIMS: { key: SegmentDim; label: string }[] = [
  { key: "set", label: "Set" },
  { key: "condition", label: "Condition" },
  { key: "price_band", label: "Price" },
];

export function PerformanceView({ visible }: { visible?: boolean }) {
  const h = usePerformance(visible);
  const { devMode } = useAppInfo();
  const [subTab, setSubTab] = usePersistentState<SubTab>("performance-subtab", "overview");
  const m = useMarketing(!!visible && subTab === "insights", h.showToast, h.handleRefresh);
  const cov = useSetCoverage(!!visible && subTab === "coverage");

  const d = h.data;
  const hasData = !!d?.computed_at;
  // All windows are precomputed server-side; switching range is a pure local
  // lookup — no refetch. (Recompute/Sync buttons still recompute everything.)
  const view = d?.windows?.[String(h.range)];

  // Fraction of listings the diagnosis engine is blind on (no traffic synced).
  // Every listing lands in exactly one diagnosis bucket, so the breakdown sums
  // to the full count. A high NO_DATA share means a backfill sync is overdue.
  const breakdown = d?.diagnosis_breakdown ?? {};
  const totalDiagnosed = Object.values(breakdown).reduce((a, b) => a + (b ?? 0), 0);
  const noDataCount = breakdown.NO_DATA ?? 0;
  const noDataShare = totalDiagnosed ? noDataCount / totalDiagnosed : 0;
  const showNoDataBanner = totalDiagnosed > 0 && noDataShare >= 0.4;

  const scoreBuckets = d
    ? [
        { label: "80-100", count: d.score_dist?.excellent ?? 0 },
        { label: "60-79", count: d.score_dist?.good ?? 0 },
        { label: "40-59", count: d.score_dist?.fair ?? 0 },
        { label: "0-39", count: d.score_dist?.poor ?? 0 },
      ]
    : [];
  const scoreColors = ["rgb(34 197 94)", "rgb(234 179 8)", "rgb(249 115 22)", "rgb(239 68 68)"];

  return (
    <>
      {/* Sub-tabs */}
      <div className="mb-4 flex gap-1">
        {(["overview", "insights", "attention", "coverage"] as SubTab[]).map((key) => (
          <button
            key={key}
            onClick={() => setSubTab(key)}
            className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
              subTab === key ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
            }`}
          >
            {SUB_TAB_LABEL[key]}
            {key === "attention" && (h.data?.diagnoses.length ?? 0) > 0 && (
              <span className="ml-1.5 rounded-full bg-orange-500/15 px-1.5 py-0.5 font-mono text-[10px] text-orange-500">
                {h.data?.diagnoses.length}
              </span>
            )}
          </button>
        ))}
      </div>

      {subTab === "coverage" ? (
        <div className="mt-4">
          <p className="mb-4 text-sm text-content-muted">
            How much of each set you have listed live on eBay — what selection shoppers see, and where the gaps are
            worth acquiring. Default scope is reverse holo.
          </p>
          <SetCoveragePanel {...cov} />
        </div>
      ) : (
        <>
          {/* Header */}
          <div className="flex flex-wrap items-start justify-between gap-3">
            <p className="text-sm text-content-muted">
              Track impressions, clicks, conversion, and sales — then act on underperforming listings.
              {h.autoSyncing ? (
                <span className="text-content-faint"> &middot; refreshing latest eBay traffic…</span>
              ) : (
                d?.computed_at && (
                  <span className="text-content-faint"> &middot; Last computed {relativeTime(d.computed_at)}</span>
                )
              )}
            </p>
            <div className="flex items-center gap-2">
              <div className="flex rounded-lg border border-border p-0.5">
                {RANGES.map((r) => (
                  <button
                    key={r}
                    onClick={() => h.setRange(r)}
                    className={`rounded-md px-2 py-1 text-xs font-medium transition-colors ${
                      h.range === r ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
                    }`}
                  >
                    {r === 365 ? "1y" : `${r}d`}
                  </button>
                ))}
              </div>
              <button
                onClick={() => h.handleSync(!hasData)}
                disabled={h.syncing || h.refreshing}
                className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
              >
                {h.syncing ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
                {h.syncing ? "Syncing..." : "Sync eBay"}
              </button>
              <RefreshButton
                onClick={() => h.handleRefresh()}
                loading={h.refreshing}
                disabled={h.refreshing || h.syncing}
              />
            </div>
          </div>

          {/* Re-consent banner */}
          {h.authStatus?.needs_reconsent && (
            <div className="mt-3 flex items-center gap-2 rounded-lg border border-yellow-500/30 bg-yellow-500/5 px-4 py-2.5 text-sm text-yellow-600 dark:text-yellow-400">
              <AlertTriangle size={15} />
              <span>
                eBay traffic data (impressions, CTR, conversion) needs a one-time re-authorization. Reconnect eBay in
                Settings to enable the Analytics scope.
              </span>
            </div>
          )}

          {d && (
            <DataFreshnessBanner
              d={d}
              syncing={h.syncing}
              refreshing={h.refreshing}
              onSync={() => h.handleSync(false)}
              syncingAds={m.syncingAds}
              onSyncAds={m.runSyncAds}
            />
          )}

          {/* Most listings have no synced traffic — the diagnosis engine is blind on them */}
          {showNoDataBanner && (
            <div className="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-orange-500/30 bg-orange-500/5 px-4 py-2.5 text-sm text-orange-600 dark:text-orange-400">
              <AlertTriangle size={15} className="shrink-0" />
              <span className="min-w-0 flex-1">
                {noDataCount.toLocaleString()} of {totalDiagnosed.toLocaleString()} listings (
                {Math.round(noDataShare * 100)}%) have no traffic data yet, so they can't be diagnosed. Sync eBay
                analytics with a backfill to light them up.
              </span>
              <button
                onClick={() => h.handleSync(true)}
                disabled={h.syncing || h.refreshing}
                className="inline-flex shrink-0 items-center gap-2 rounded-lg bg-orange-500 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-orange-600 disabled:opacity-60"
              >
                {h.syncing ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
                {h.syncing ? "Syncing..." : "Sync + backfill"}
              </button>
            </div>
          )}

          {/* Sync progress (eBay traffic + watchers) */}
          <SyncProgress status={h.syncStatus} className="mt-3" />

          {/* Progress */}
          {h.applyProgress && (
            <div className="mt-3 flex items-center gap-2 rounded-lg border border-accent/20 bg-accent/5 px-4 py-2.5 text-sm text-accent">
              <Loader2 size={14} className="animate-spin" />
              {h.applyProgress}
            </div>
          )}

          {/* Empty state */}
          {!hasData && !h.loading ? (
            <div className="mx-auto max-w-lg py-20 text-center">
              <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-accent/10">
                <BarChart3 size={28} className="text-accent" />
              </div>
              <h2 className="text-xl font-bold text-content-primary">Performance analytics</h2>
              <p className="mx-auto mt-2 max-w-sm text-sm text-content-muted">
                Sync your eBay traffic and sales, then see funnel metrics, trends, and one-click fixes for listings that
                aren't getting engagement.
              </p>
              <button
                onClick={() => h.handleSync(true)}
                disabled={h.syncing}
                className="mt-6 inline-flex items-center gap-2 rounded-lg bg-accent px-5 py-2.5 text-sm font-medium text-white shadow-md shadow-accent/25 transition-colors hover:bg-accent-hover disabled:opacity-60"
              >
                {h.syncing ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
                {h.syncing ? "Syncing..." : "Sync eBay analytics"}
              </button>
            </div>
          ) : h.loading && !d ? (
            <div className="flex flex-col items-center justify-center py-20 text-center">
              <Loader2 size={24} className="animate-spin text-content-muted" />
              <p className="mt-3 text-sm text-content-muted">Loading performance…</p>
            </div>
          ) : (
            d && (
              <div className="mt-4">
                {subTab === "overview" ? (
                  !view ? (
                    <div className="py-20 text-center text-sm text-content-muted">Refresh to view the dashboard.</div>
                  ) : (
                    <div className="space-y-4">
                      <SlumpAlertBanner
                        alerts={d.alerts}
                        events={d.events}
                        syncingAds={m.syncingAds}
                        onSyncAds={m.runSyncAds}
                      />
                      <SalesCadenceCard cadence={d.sales_cadence} />
                      <PerformanceKpiRow kpis={view.kpis} wow={d.wow} />
                      <FocusAreasPanel
                        d={d}
                        onNavigate={(tab, filter) => {
                          setSubTab(tab);
                          if (filter) h.setDiagnosisFilter(filter);
                        }}
                      />
                      <ImpressionsTrendChart
                        data={d.account_timeseries}
                        range={h.range}
                        events={d.events}
                        adsThrough={d.ad_health?.ads_through ?? d.ads_through}
                      />
                      <div className="grid gap-4 lg:grid-cols-2">
                        <ChartCard title="Conversion funnel" subtitle="Impressions → views → sales">
                          <ConversionFunnel funnel={view.funnel} />
                        </ChartCard>
                        <ChartCard title="Sales & revenue over time" height={260}>
                          <SalesRevenueChart data={view.timeseries} events={d.events} />
                        </ChartCard>
                        <ChartCard
                          title="Days to sell"
                          subtitle={`Median ${d.days_to_sell?.median ?? 0}d · ${d.days_to_sell?.sample ?? 0} sold`}
                        >
                          <DistributionChart data={d.days_to_sell?.distribution ?? []} />
                        </ChartCard>
                        <ChartCard title="Listing quality score">
                          <DistributionChart data={scoreBuckets} colors={scoreColors} />
                        </ChartCard>
                        <ChartCard
                          title="Revenue by segment"
                          right={
                            <div className="flex rounded-lg border border-border p-0.5">
                              {SEGMENT_DIMS.map((s) => (
                                <button
                                  key={s.key}
                                  onClick={() => h.setSegmentDim(s.key)}
                                  className={`rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors ${
                                    h.segmentDim === s.key
                                      ? "bg-accent/15 text-accent"
                                      : "text-content-tertiary hover:text-content-primary"
                                  }`}
                                >
                                  {s.label}
                                </button>
                              ))}
                            </div>
                          }
                        >
                          <SegmentBars rows={view.segments?.[h.segmentDim] ?? []} />
                        </ChartCard>
                        <ChartCard
                          title="Best time to list"
                          subtitle="When your cards sell (buyer purchase time)"
                          className="lg:col-span-2"
                        >
                          <BestTimeHeatmap grid={d.best_time?.grid ?? []} />
                        </ChartCard>
                      </div>
                      {devMode && <SalesSlumpGuide wow={d.wow} funnel={view.funnel} relist={d.relist_check} />}
                    </div>
                  )
                ) : subTab === "insights" ? (
                  <div className="space-y-4">
                    <SlowDayPanel
                      slow={view?.slow_day ?? d.slow_day}
                      wow={d.wow}
                      recs={d.slow_day_recs}
                      applying={h.applying || m.boosting}
                      runAction={h.runAction}
                      onAdBoost={m.runAdBoost}
                      onMarkdown={m.openMarkdownModal}
                    />
                    <div className="grid gap-4 lg:grid-cols-2">
                      <PricingRollupCard rollup={d.pricing_rollup} onDone={h.onRepriceDone} />
                      <ChartCard
                        title="Sold vs market"
                        subtitle="Where realized prices land against market value"
                        height={280}
                      >
                        <SoldVsMarketChart
                          data={d.sold_vs_market}
                          backfilling={h.backfilling}
                          onBackfill={h.runBackfillMarket}
                        />
                      </ChartCard>
                    </div>
                    <FeesBreakdownCard
                      fees={view?.fees}
                      rangeLabel={h.range === 365 ? "1y" : `${h.range}d`}
                      syncing={h.syncingFees}
                      onSync={h.runSyncFinances}
                    />
                    <AdHealthCard adHealth={d.ad_health} syncingAds={m.syncingAds} onSyncAds={m.runSyncAds} />
                    <AdPerformanceCard
                      ads={view?.ads ?? d.ads}
                      adListings={d.ad_listings}
                      markdowns={m.markdowns}
                      syncingAds={m.syncingAds}
                      reverting={m.reverting}
                      onSyncAds={m.runSyncAds}
                      onRevertBoosts={m.runRevertBoosts}
                      onDeleteMarkdown={m.removeMarkdown}
                    />
                    <AgingPanel
                      aging={d.aging}
                      applying={h.applying}
                      trendCache={h.trendCache}
                      loadTrend={h.loadTrend}
                      runAction={h.runAction}
                    />
                    <ActionEffectivenessCard data={d.action_effectiveness} />
                  </div>
                ) : (
                  <NeedsAttentionPanel
                    diagnoses={h.diagnoses}
                    diagnosisFilter={h.diagnosisFilter}
                    setDiagnosisFilter={h.setDiagnosisFilter}
                    diagnosisCount={h.diagnosisCount}
                    applying={h.applying}
                    trendCache={h.trendCache}
                    loadTrend={h.loadTrend}
                    runAction={h.runAction}
                  />
                )}
              </div>
            )
          )}
        </>
      )}

      {m.markdownItems && (
        <MarkdownScheduleModal
          items={m.markdownItems}
          busy={m.schedulingMarkdown}
          onConfirm={({ pct, startDate, endDate }) =>
            m.confirmMarkdown({ pct, startDate: `${startDate}T00:00:00`, endDate: `${endDate}T23:59:59` })
          }
          onCancel={m.dismissMarkdownModal}
        />
      )}

      {h.previews && (
        <HealthFixPreviewModal
          previews={h.previews}
          applying={h.applying}
          onApply={h.applyOptimize}
          onCancel={h.dismissPreviews}
        />
      )}

      {h.pendingRelist && (
        <RefreshConfirmModal items={h.pendingRelist} onConfirm={h.confirmRelist} onCancel={h.cancelRelist} />
      )}

      <Toast toast={h.toast} />
    </>
  );
}
