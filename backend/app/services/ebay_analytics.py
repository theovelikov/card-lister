"""eBay Sell Analytics API — listing traffic report.

Wraps ``GET /sell/analytics/v1/traffic_report``.  The report supports a single
dimension per call:

* ``LISTING`` — metrics aggregated per listing over the date range (drives the
  per-listing diagnosis: impressions / CTR / conversion / units).
* ``DAY``     — account-wide metrics per calendar day (drives trend charts; the
  only way to backfill real daily history).

Requires the ``sell.analytics.readonly`` OAuth scope.  Because that scope was
added after the app's original consent, a 401/403 here means the stored refresh
token predates it — surfaced as ``AnalyticsAuthError`` so callers can prompt a
re-consent.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date

import httpx

from app.services import sync_progress
from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import MARKETPLACE_ID, base_url, headers
from app.services.retry import request_with_retries

logger = logging.getLogger(__name__)

_TRAFFIC_PATH = "/sell/analytics/v1/traffic_report"

# eBay metric key -> our DB column name.
_METRIC_MAP = {
    "LISTING_IMPRESSION_SEARCH_RESULTS_PAGE": "impressions_search",
    "LISTING_IMPRESSION_TOTAL": "impressions_total",
    "LISTING_VIEWS_TOTAL": "views",
    "CLICK_THROUGH_RATE": "ctr",
    "SALES_CONVERSION_RATE": "conversion",
    "TRANSACTION": "quantity_sold",
}
_METRICS_PARAM = ",".join(_METRIC_MAP.keys())


class AnalyticsError(RuntimeError):
    """Traffic report call failed."""


class AnalyticsAuthError(AnalyticsError):
    """401/403 — token lacks the analytics scope; re-consent required."""


def _date_filter(start: date, end: date) -> str:
    """eBay date_range filter using the compact YYYYMMDD..YYYYMMDD form."""
    return f"date_range:[{start.strftime('%Y%m%d')}..{end.strftime('%Y%m%d')}]"


def _parse_report(payload: dict) -> list[dict]:
    """Flatten a traffic_report response into rows.

    Each row: ``{dimension: <listing id or YYYY-MM-DD>, **mapped metrics}``.
    Metric columns absent from the response are simply omitted.
    """
    header = payload.get("header") or {}
    metric_keys = [m.get("key") for m in header.get("metrics", [])]
    rows: list[dict] = []
    for record in payload.get("records", []):
        dim_vals = record.get("dimensionValues") or []
        if not dim_vals:
            continue
        row: dict = {"dimension": dim_vals[0].get("value")}
        for i, mv in enumerate(record.get("metricValues", [])):
            if i >= len(metric_keys):
                break
            col = _METRIC_MAP.get(metric_keys[i])
            if col is None:
                continue
            val = mv.get("value")
            if val is None:
                continue
            row[col] = val
        rows.append(row)
    return rows


async def _request_report(dimension: str, start: date, end: date, listing_ids: list[str] | None = None) -> dict:
    """Execute one traffic_report call with retry/backoff. Returns the payload.

    ``listing_ids`` adds a ``listing_ids`` filter so the report is scoped to a
    specific set of listings — required to get past the unfiltered LISTING
    report's hard cap of 200 rows.
    """
    token = await get_user_token()
    if not token:
        raise AnalyticsAuthError("Not connected to eBay. Please connect in Settings.")

    params = [
        ("dimension", dimension),
        ("metric", _METRICS_PARAM),
        ("filter", f"marketplace_ids:{{{MARKETPLACE_ID}}}"),
        ("filter", _date_filter(start, end)),
    ]
    if listing_ids:
        params.append(("filter", "listing_ids:{" + "|".join(listing_ids) + "}"))

    async with httpx.AsyncClient() as client:
        try:
            resp = await request_with_retries(
                lambda: client.get(
                    f"{base_url()}{_TRAFFIC_PATH}",
                    headers=headers(token),
                    params=params,
                    timeout=30.0,
                ),
                retry_exceptions=(Exception,),
                label=f"traffic_report {dimension}",
            )
        except Exception as e:
            raise AnalyticsError(str(e)) from e

    if resp.status_code in (401, 403):
        raise AnalyticsAuthError(
            f"Analytics API returned {resp.status_code} — re-consent required for sell.analytics.readonly"
        )
    if resp.status_code == 429:
        raise AnalyticsError("Analytics API rate limited (429). Try again later.")
    if resp.status_code >= 500:
        raise AnalyticsError(f"Analytics API HTTP {resp.status_code}")
    if resp.status_code != 200:
        raise AnalyticsError(f"Analytics API HTTP {resp.status_code}: {resp.text[:300]}")
    return resp.json()


def _rows_to_map(payload: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in _parse_report(payload):
        item_id = row.pop("dimension", None)
        if item_id:
            out[item_id] = row
    return out


# eBay accepts ~200 ids per listing_ids filter; cap batches and bound concurrency.
_LISTING_IDS_PER_CALL = 200
_MAX_CONCURRENT_LISTING_CALLS = 4


async def fetch_traffic_by_listing(start: date, end: date, item_ids: list[str] | None = None) -> dict[str, dict]:
    """Per-listing metrics aggregated over [start, end].

    Returns ``{item_id: {impressions_search, impressions_total, views, ctr,
    conversion, quantity_sold}}``.  The ``LISTING`` dimension value is the
    eBay legacy ItemID, which matches our cache ``item_id`` directly.

    The unfiltered report is capped by eBay at 200 listings. Pass ``item_ids``
    (the active inventory) to fetch in ``listing_ids``-filtered batches so every
    listing is covered, not just the top 200. A batch that fails after retries
    is logged and skipped (partial coverage beats none); auth failures bubble.
    """
    if not item_ids:
        return _rows_to_map(await _request_report("LISTING", start, end))

    ids = [i for i in dict.fromkeys(item_ids) if i]  # dedupe, keep order, drop empties
    batches = [ids[i : i + _LISTING_IDS_PER_CALL] for i in range(0, len(ids), _LISTING_IDS_PER_CALL)]
    sem = asyncio.Semaphore(_MAX_CONCURRENT_LISTING_CALLS)
    total_batches = len(batches)
    done_batches = 0

    def _report_batch_progress() -> None:
        nonlocal done_batches
        done_batches += 1
        label = (
            f"Fetching listing traffic ({done_batches}/{total_batches})"
            if total_batches > 1
            else "Fetching listing traffic…"
        )
        sync_progress.set_progress("traffic_listing", label, done_batches, total_batches)

    async def _batch(chunk: list[str]) -> dict[str, dict]:
        async with sem:
            try:
                payload = await _request_report("LISTING", start, end, listing_ids=chunk)
            except AnalyticsAuthError:
                raise
            except AnalyticsError as e:
                logger.warning("listing traffic batch failed (%d ids): %s", len(chunk), e)
                return {}
            finally:
                _report_batch_progress()
            return _rows_to_map(payload)

    out: dict[str, dict] = {}
    for result in await asyncio.gather(*[_batch(b) for b in batches]):
        out.update(result)
    return out


async def fetch_traffic_by_day(start: date, end: date) -> list[dict]:
    """Account-wide metrics per day over [start, end].

    Returns ``[{date: 'YYYY-MM-DD', impressions_total, views, quantity_sold,
    ctr, conversion, ...}]`` sorted by date.
    """
    payload = await _request_report("DAY", start, end)
    rows: list[dict] = []
    for row in _parse_report(payload):
        day = row.pop("dimension", None)
        if not day:
            continue
        # eBay's DAY dimension returns the date as compact YYYYMMDD (e.g.
        # "20260603"), NOT ISO. Normalize to YYYY-MM-DD so it matches the ISO
        # dates everything else writes/reads — otherwise the lexicographic date
        # filter ('2026-05-06' >= '20260603' is False) silently drops every
        # account row and the funnel/CTR/conversion read empty.
        row["date"] = _normalize_day(day)
        rows.append(row)
    rows.sort(key=lambda r: r["date"])
    return rows


def _normalize_day(day: str) -> str:
    """Coerce an eBay DAY-dimension value to ISO ``YYYY-MM-DD``.

    Handles compact ``YYYYMMDD`` and already-ISO inputs (with optional time
    suffix); falls back to the first 10 chars for anything unexpected.
    """
    digits = day.strip()
    if len(digits) == 8 and digits.isdigit():
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return digits[:10]
