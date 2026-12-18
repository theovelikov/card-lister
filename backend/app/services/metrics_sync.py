"""Metrics sync — pull eBay traffic + watchers into the daily metrics table.

Ties together the Sell Analytics traffic report, Trading API watch counts, and
the inventory cache (price/quantity) into ``listing_metrics_daily`` rows.

There is no background scheduler in this app; the reliable trigger is the
``POST /api/inventory/analytics/sync`` endpoint (or the frontend "Refresh
analytics" button).  The first run backfills ~90 days of account-wide daily
history (the only history the single-dimension traffic report can give us) and
captures a trailing-30-day per-listing snapshot so the diagnosis works
immediately.

The eBay traffic report lags ~1-2 days, so every call reports through
``today - 2`` and the most recent days are re-upserted on each sync.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta

from app.db import metrics_db
from app.services import sync_progress
from app.services.ebay_analytics import fetch_traffic_by_day, fetch_traffic_by_listing
from app.services.ebay_auth import get_user_token
from app.services.ebay_inventory_cache import is_cache_stale, load_cache
from app.services.ebay_trading_api import fetch_watch_counts

logger = logging.getLogger(__name__)

# Sentinel item_id under which account-wide daily totals (DAY dimension) are
# stored.  Excluded from per-listing diagnosis everywhere downstream.
ACCOUNT_ITEM_ID = "__ACCOUNT__"

_REPORT_LAG_DAYS = 2
_LISTING_WINDOW_DAYS = 30
_BACKFILL_DAYS = 90
_RETENTION_DAYS = 180


def _build_price_lookup() -> dict[str, dict]:
    """{item_id: {price, quantity}} from the current inventory cache."""
    cached = load_cache()
    if not cached:
        return {}
    out: dict[str, dict] = {}
    for it in cached.get("items", []):
        iid = it.get("item_id")
        if iid and iid not in out:
            out[iid] = {"price": it.get("price"), "quantity": it.get("quantity")}
    return out


async def sync_metrics(backfill: bool = False) -> dict:
    """Sync traffic + watchers into ``listing_metrics_daily``.

    Returns a summary ``{backfilled, account_days, listings, watchers, pruned}``.
    Raises ``AnalyticsAuthError`` if the token lacks the analytics scope.

    Brackets the work with sync-progress begin/finish so the UI can poll live
    status; the logic lives in ``_sync_metrics``.
    """
    sync_progress.begin("Starting analytics sync…")
    try:
        return await _sync_metrics(backfill=backfill)
    finally:
        sync_progress.finish()


async def _sync_metrics(backfill: bool = False) -> dict:
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    # Refresh the inventory cache so the price/quantity snapshot is current.
    if is_cache_stale():
        try:
            from app.services.ebay_inventory_cache import fetch_and_cache_inventory

            await fetch_and_cache_inventory()
        except Exception as e:  # snapshot is best-effort; traffic is the point
            logger.warning("Inventory cache refresh before metrics sync failed: %s", e)

    today = datetime.now(UTC).date()
    report_end = today - timedelta(days=_REPORT_LAG_DAYS)
    report_date = report_end.isoformat()

    do_backfill = backfill or metrics_db.latest_metric_date() is None

    # --- Account-wide daily series (DAY dimension) ---
    sync_progress.set_progress("traffic_day", "Fetching daily traffic…")
    account_start = report_end - timedelta(days=_BACKFILL_DAYS if do_backfill else 7)
    day_rows = await fetch_traffic_by_day(account_start, report_end)
    account_rows = [
        {
            "item_id": ACCOUNT_ITEM_ID,
            "date": r["date"],
            "impressions_search": r.get("impressions_search"),
            "impressions_total": r.get("impressions_total"),
            "views": r.get("views"),
            "ctr": r.get("ctr"),
            "conversion": r.get("conversion"),
            "quantity_sold": r.get("quantity_sold"),
            "source": "backfill" if do_backfill else "sync",
        }
        for r in day_rows
    ]
    metrics_db.upsert_daily_metrics(account_rows)

    # --- Per-listing trailing-window snapshot (LISTING dimension) ---
    # Build the active-inventory price/quantity lookup first so we can scope the
    # traffic report to every active listing. Without this the unfiltered report
    # is capped at eBay's 200-row limit, leaving most listings with no traffic.
    prices = _build_price_lookup()
    listing_start = report_end - timedelta(days=_LISTING_WINDOW_DAYS)
    sync_progress.set_progress("traffic_listing", "Fetching listing traffic…")
    by_listing = await fetch_traffic_by_listing(listing_start, report_end, item_ids=list(prices.keys()))

    # --- Watchers (Trading API, best-effort) ---
    sync_progress.set_progress("watchers", "Fetching watcher counts…")
    watchers: dict[str, int] = {}
    try:
        watchers = await fetch_watch_counts()
    except Exception as e:
        logger.warning("Watch-count fetch during metrics sync failed: %s", e)

    # Merge traffic + watchers + price into one row per listing (union of the
    # listings that have any of the three signals).
    sync_progress.set_progress("save", "Saving metrics…")
    item_ids = set(by_listing) | set(watchers) | set(prices)
    item_ids.discard(ACCOUNT_ITEM_ID)
    source = "backfill" if do_backfill else "sync"
    listing_rows = []
    for iid in item_ids:
        traffic = by_listing.get(iid, {})
        pq = prices.get(iid, {})
        listing_rows.append(
            {
                "item_id": iid,
                "date": report_date,
                "impressions_search": traffic.get("impressions_search"),
                "impressions_total": traffic.get("impressions_total"),
                "views": traffic.get("views"),
                "ctr": traffic.get("ctr"),
                "conversion": traffic.get("conversion"),
                "quantity_sold": traffic.get("quantity_sold"),
                "watchers": watchers.get(iid),
                "price": pq.get("price"),
                "quantity_available": pq.get("quantity"),
                "source": source,
            }
        )
    metrics_db.upsert_daily_metrics(listing_rows)

    pruned = metrics_db.prune_older_than((report_end - timedelta(days=_RETENTION_DAYS)).isoformat())

    # --- Promoted Listings ad metrics (best-effort) ---
    # Folded into the same freshness pass so ad spend/impressions/sales don't rot
    # when nobody opens the Marketing tab. The old manual-only refresh let a real
    # Promoted Listings impression slide go unnoticed for weeks. Ad reports lag
    # ~1-2 days and poll asynchronously, so the fetch is flaky — keep it
    # best-effort (like watchers) so it never blocks the traffic sync.
    sync_progress.set_progress("ads", "Fetching ad metrics…")
    ad_rows = 0
    try:
        ad_summary = await sync_ad_metrics_tracked(days=_BACKFILL_DAYS if do_backfill else 14)
        ad_rows = ad_summary["rows"]
    except Exception as e:
        logger.warning("Ad-metrics fetch during metrics sync failed (recorded to ad_sync_status): %s", e)

    summary = {
        "backfilled": do_backfill,
        "account_days": len(account_rows),
        "listings": len(listing_rows),
        "watchers": len(watchers),
        "ad_rows": ad_rows,
        "pruned": pruned,
        "report_date": report_date,
    }
    logger.info("Metrics sync complete: %s", summary)
    return summary


async def sync_ad_metrics(days: int = 14) -> dict:
    """Pull Promoted Listings reports into ``ad_metrics_daily``.

    Two report tasks (the only dimension combos eBay supports): an account-wide
    daily series stored under the ``__ACCOUNT__`` sentinel, and per-listing
    window totals stored at the window-end date. Each runs one report task per
    Promoted Listings funding model (CPS + CPC — eBay rejects multi-model
    tasks). eBay generates reports asynchronously and they lag ~1-2 days; live
    account reports take 3+ minutes each, so this can run ~5-10 minutes.

    Shared by the automatic freshness pass (best-effort, above) and the manual
    ``POST /api/inventory/marketing/sync`` endpoint.
    """
    from app.db import ads_db
    from app.services.ebay_marketing import fetch_ad_account_daily, fetch_ad_listing_totals

    days = min(90, max(1, days))
    end = datetime.now(UTC) - timedelta(days=1)
    start = end - timedelta(days=days)
    daily = await fetch_ad_account_daily(start, end)
    listing_totals = await fetch_ad_listing_totals(start, end)

    end_date = end.date().isoformat()
    start_date = start.date().isoformat()
    rows = [{**r, "item_id": ACCOUNT_ITEM_ID} for r in daily]
    # Listing rows are window totals, not daily points — stamp the window so
    # downstream aggregates can never mistake them for a single day's traffic.
    rows += [{**r, "date": end_date, "window_start": start_date, "window_end": end_date} for r in listing_totals]
    written = await asyncio.to_thread(ads_db.upsert_ad_metrics, rows)
    return {
        "rows": written,
        "account_days": len(daily),
        "listings": len(listing_totals),
        "from": start_date,
        "to": end_date,
    }


_AD_SYNC_STATUS_KEY = "ad_sync_status"
_AD_SYNC_RETRIES = 2
_AD_SYNC_BACKOFF_SECONDS = (60, 180)


def get_ad_sync_status() -> dict:
    """Parsed ``ad_sync_status`` settings JSON, or ``{}`` when never recorded."""
    import json

    from app.db.settings_db import get_setting

    raw = get_setting(_AD_SYNC_STATUS_KEY)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return {}


def _save_ad_sync_status(updates: dict) -> None:
    import json

    from app.db.settings_db import save_setting

    status = get_ad_sync_status()
    status.update(updates)
    save_setting(_AD_SYNC_STATUS_KEY, json.dumps(status))


async def sync_ad_metrics_tracked(days: int = 14) -> dict:
    """``sync_ad_metrics`` with retries and a persistent success/error record.

    The ad fetch used to be fire-and-forget inside the traffic sync — when it
    started failing in June 2026 the only trace was a log warning, and the ad
    series sat dead for three weeks while the dashboard looked healthy. Every
    attempt now lands in the ``ad_sync_status`` setting (read by the dashboard
    freshness banner), and the final error is re-raised so callers still choose
    best-effort or not.
    """
    now = datetime.now(UTC).isoformat()
    await asyncio.to_thread(_save_ad_sync_status, {"last_attempt_at": now})
    last_error: Exception | None = None
    for attempt in range(_AD_SYNC_RETRIES + 1):
        try:
            summary = await sync_ad_metrics(days=days)
        except Exception as e:
            last_error = e
            await asyncio.to_thread(
                _save_ad_sync_status,
                {
                    "last_error": f"{type(e).__name__}: {str(e)[:300]}",
                    "last_error_at": datetime.now(UTC).isoformat(),
                },
            )
            if attempt < _AD_SYNC_RETRIES:
                await asyncio.sleep(_AD_SYNC_BACKOFF_SECONDS[attempt])
            continue
        await asyncio.to_thread(
            _save_ad_sync_status,
            {
                "last_success_at": datetime.now(UTC).isoformat(),
                "last_success_through": summary.get("to"),
                "last_error": None,
                "last_error_at": None,
            },
        )
        return summary
    raise last_error  # type: ignore[misc]  # loop always sets it on this path


# ---------------------------------------------------------------------------
# Automatic daily sync
# ---------------------------------------------------------------------------
#
# sync_metrics otherwise runs only on the manual "Refresh analytics" button, so
# an account nobody touches lets the daily series rot — which is exactly what
# hid a real impressions decline (the Performance trends went stale weeks back
# and nothing surfaced it). This gated ticker keeps __ACCOUNT__ current so the
# trend chart and freshness banner reflect reality. Mirrors the
# portfolio_analytics.daily_rebuild_loop pattern: no scheduler lib, just a
# ticker on the app event loop, started/cancelled by the FastAPI lifespan hook.

_AUTO_SYNC_SETTING = "metrics_auto_sync_enabled"
_DISABLED_VALUES = {"false", "0", "off", "no"}


async def maybe_sync_metrics() -> dict | None:
    """Sync traffic if auto-sync is enabled and the freshest day isn't captured.

    Returns the sync summary, or ``None`` when skipped (disabled, already
    current, or not connected). The eBay traffic report lags ``_REPORT_LAG_DAYS``,
    so ``today - lag`` is the freshest attainable day; we only sync when the
    latest stored date is older than that.
    """
    from app.db.settings_db import get_setting

    # Default ON — only an explicit off value disables it.
    flag = await asyncio.to_thread(get_setting, _AUTO_SYNC_SETTING)
    if flag is not None and str(flag).strip().lower() in _DISABLED_VALUES:
        return None

    freshest = datetime.now(UTC).date() - timedelta(days=_REPORT_LAG_DAYS)
    last = await asyncio.to_thread(metrics_db.latest_metric_date)
    if last:
        try:
            if date.fromisoformat(last) >= freshest:
                return None
        except ValueError:
            pass

    logger.info("Auto metrics sync: starting (last=%s, target=%s)", last, freshest.isoformat())
    try:
        summary = await sync_metrics(backfill=False)
    except Exception as e:  # not-connected / auth / transient — skip, retry next tick
        logger.warning("Auto metrics sync skipped: %s", e)
        return None
    logger.info("Auto metrics sync done: %s", summary)
    return summary


async def metrics_sync_loop(check_interval_hours: float = 6.0) -> None:
    """Gated ticker that keeps the daily metrics fresh for the Performance tab.

    Ticks a few times a day; ``maybe_sync_metrics`` no-ops once the freshest
    attainable day is already stored, so a successful sync naturally paces this
    to ~once per day. Gated by ``metrics_auto_sync_enabled`` (default on).
    """
    await asyncio.sleep(180)  # let boot + the first dashboard tick settle
    while True:
        try:
            await maybe_sync_metrics()
        except Exception:
            logger.exception("Metrics sync tick failed")
        # Independent side-passes: each is daily-gated internally and must not
        # block or be blocked by the traffic sync.
        try:
            from app.services.campaign_watch import maybe_snapshot_campaigns

            await maybe_snapshot_campaigns()
        except Exception:
            logger.exception("Campaign snapshot tick failed")
        try:
            from app.services.ebay_finances import maybe_sync_finances

            await maybe_sync_finances()
        except Exception:
            logger.exception("Finances auto-sync tick failed")
        await asyncio.sleep(check_interval_hours * 3600)
