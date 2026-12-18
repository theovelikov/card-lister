"""eBay Marketing API — Promoted Listings (General/COST_PER_SALE) + markdown sales.

Wraps the pieces of ``/sell/marketing/v1`` the Performance tab uses:

* Campaigns + per-listing ads — read current ad rates, bulk create/update them
  (the "ad boost before a slow day" lever). Per-listing rate updates only work
  on fixed-rate COST_PER_SALE campaigns; smart/auto-rate campaigns reject them.
* Listing performance report — async report-task flow (create → poll →
  download) feeding ``ad_metrics_daily`` with spend/clicks/ad-attributed sales,
  one task per funding model (General/CPS + Advanced/CPC), rows merged.
* Item price markdowns — eBay-side scheduled percentage-off sales. eBay runs
  the schedule itself (startDate/endDate), which is exactly what the slow-day
  markdown lever needs since this app has no background scheduler. Markdown
  promotions require an eBay Store subscription; the API error is surfaced as
  ``MarketingStoreRequiredError`` so the UI can explain instead of failing.

Requires the ``sell.marketing`` OAuth scope — already consented for Send Offer,
so no re-consent is needed.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

import httpx

from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import MARKETPLACE_ID, base_url, headers

logger = logging.getLogger(__name__)

_MKT_BASE = "/sell/marketing/v1"


class MarketingError(RuntimeError):
    """Marketing API call failed."""


class MarketingAuthError(MarketingError):
    """401/403 — token lacks the marketing scope; re-consent required."""


class MarketingStoreRequiredError(MarketingError):
    """Markdown promotions need an eBay Store subscription."""


async def _token() -> str:
    token = await get_user_token()
    if not token:
        raise MarketingError("Not connected to eBay. Please connect in Settings.")
    return token


def _check(resp: httpx.Response, label: str) -> None:
    if resp.status_code in (401, 403):
        raise MarketingAuthError(f"{label} returned {resp.status_code} — sell.marketing scope problem")
    if resp.status_code >= 400:
        text = resp.text[:400]
        # eBay error 36101 / "store subscription" → markdowns unavailable.
        if "store" in text.lower() and "subscription" in text.lower():
            raise MarketingStoreRequiredError("Markdown sales require an eBay Store subscription.")
        raise MarketingError(f"{label} HTTP {resp.status_code}: {text}")


# ---------------------------------------------------------------------------
# Campaigns + ads
# ---------------------------------------------------------------------------


async def get_campaigns() -> list[dict]:
    """All ad campaigns, flagged with whether per-listing rate updates work."""
    token = await _token()
    out: list[dict] = []
    limit, offset = 100, 0
    async with httpx.AsyncClient() as client:
        while True:
            resp = await client.get(
                f"{base_url()}{_MKT_BASE}/ad_campaign",
                headers=headers(token),
                params={"limit": limit, "offset": offset},
                timeout=30.0,
            )
            _check(resp, "ad_campaign")
            data = resp.json()
            for c in data.get("campaigns", []):
                funding = c.get("fundingStrategy") or {}
                model = funding.get("fundingModel")
                # Smart-targeting / dynamic-rate campaigns reject per-listing bids.
                fixed_rate = model == "COST_PER_SALE" and funding.get("adRateStrategy") != "DYNAMIC"
                out.append(
                    {
                        "campaign_id": c.get("campaignId"),
                        "name": c.get("campaignName"),
                        "status": c.get("campaignStatus"),
                        "funding_model": model,
                        "bid_percentage": funding.get("bidPercentage"),
                        "supports_listing_rates": fixed_rate,
                    }
                )
            total = data.get("total", 0)
            offset += limit
            if offset >= total or not data.get("campaigns"):
                break
    return out


async def usable_campaign() -> dict | None:
    """The first running COST_PER_SALE campaign that accepts per-listing rates."""
    campaigns = await get_campaigns()
    for c in campaigns:
        if c["status"] == "RUNNING" and c["supports_listing_rates"]:
            return c
    return None


async def get_campaign_ads(campaign_id: str) -> dict[str, float]:
    """listing_id -> current bidPercentage for every ad in the campaign."""
    token = await _token()
    out: dict[str, float] = {}
    limit, offset = 500, 0
    async with httpx.AsyncClient() as client:
        while True:
            resp = await client.get(
                f"{base_url()}{_MKT_BASE}/ad_campaign/{campaign_id}/ad",
                headers=headers(token),
                params={"limit": limit, "offset": offset},
                timeout=30.0,
            )
            _check(resp, "campaign ads")
            data = resp.json()
            for ad in data.get("ads", []):
                lid = ad.get("listingId")
                bid = ad.get("bidPercentage")
                if lid and bid is not None:
                    try:
                        out[lid] = float(bid)
                    except (TypeError, ValueError):
                        continue
            total = data.get("total", 0)
            offset += limit
            if offset >= total or not data.get("ads"):
                break
    return out


def _bulk_results(data: dict, key: str) -> dict[str, str]:
    """listing_id -> status from a bulk ads response (ignores per-ad errors)."""
    out: dict[str, str] = {}
    for r in data.get(key, []):
        lid = r.get("listingId")
        if lid:
            code = r.get("statusCode") or 0
            out[lid] = "ok" if 200 <= int(code) < 300 else (r.get("errors") or [{}])[0].get("message", "error")
    return out


async def bulk_create_ads(campaign_id: str, rates: list[tuple[str, float]]) -> dict[str, str]:
    """Add listings to the campaign at the given bid percentages."""
    token = await _token()
    body = {"requests": [{"listingId": lid, "bidPercentage": f"{pct:.1f}"} for lid, pct in rates]}
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url()}{_MKT_BASE}/ad_campaign/{campaign_id}/bulk_create_ads_by_listing_id",
            headers=headers(token),
            json=body,
            timeout=60.0,
        )
    _check(resp, "bulk_create_ads")
    return _bulk_results(resp.json() if resp.text else {}, "responses")


async def bulk_update_ad_rates(campaign_id: str, rates: list[tuple[str, float]]) -> dict[str, str]:
    """Update bid percentages for listings already in the campaign."""
    token = await _token()
    body = {"requests": [{"listingId": lid, "bidPercentage": f"{pct:.1f}"} for lid, pct in rates]}
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url()}{_MKT_BASE}/ad_campaign/{campaign_id}/bulk_update_ads_bid_by_listing_id",
            headers=headers(token),
            json=body,
            timeout=60.0,
        )
    _check(resp, "bulk_update_ad_rates")
    return _bulk_results(resp.json() if resp.text else {}, "responses")


# ---------------------------------------------------------------------------
# Listing performance report (async report-task flow)
# ---------------------------------------------------------------------------

_REPORT_POLL_SECONDS = 5
_REPORT_POLL_MAX = 72  # ~6 minutes per task (live CPS account reports take 3+)

# Dimension combos verified against the live ad_report_task API (others, like
# listing_id+day, are rejected despite appearing in the metadata):
# - ACCOUNT_PERFORMANCE_REPORT + [day]                 → daily spend/revenue series
# - LISTING_PERFORMANCE_REPORT + [campaign_id, listing_id] → per-listing window totals


# Both Promoted Listings models, so CPC (Advanced) spend/sales aren't silently
# dropped from account ROAS. eBay rejects multi-model report tasks (error
# 35124), so each model gets its own task and the rows are merged. Metric keys
# are also per-model (error 35122): CPC only supports the cpc_-prefixed
# variants, which _parse_report_tsv maps back to the canonical names.
_FUNDING_MODEL_METRICS = {
    "COST_PER_SALE": ["impressions", "clicks", "ad_fees", "sales", "sale_amount"],
    "COST_PER_CLICK": [
        "cpc_impressions",
        "cpc_clicks",
        "cpc_ad_fees_payout_currency",
        "cpc_attributed_sales",
        "cpc_sale_amount_payout_currency",
    ],
}
_FUNDING_MODELS = tuple(_FUNDING_MODEL_METRICS)
_SUM_FIELDS = ("impressions", "clicks", "ad_fees", "sales", "sale_amount")


async def fetch_ad_account_daily(start: datetime, end: datetime) -> list[dict]:
    """Account-wide daily ad metrics: ``{date, impressions, clicks, ad_fees,
    sales, sale_amount}`` per day, summed across funding models."""
    rows = await _run_report_all_models("ACCOUNT_PERFORMANCE_REPORT", ["day"], start, end)
    return _merge_rows([r for r in rows if r.get("date")], key_field="date")


async def fetch_ad_listing_totals(start: datetime, end: datetime) -> list[dict]:
    """Per-listing ad totals over the window (no daily split — eBay doesn't
    support listing_id+day): ``{item_id, campaign_id, impressions, ...}``.
    Summed across funding models — ``ad_metrics_daily`` is keyed on
    (item_id, date), so a listing promoted under both models must land as one
    row or the second upsert clobbers the first."""
    rows = await _run_report_all_models("LISTING_PERFORMANCE_REPORT", ["campaign_id", "listing_id"], start, end)
    return _merge_rows([r for r in rows if r.get("item_id")], key_field="item_id")


def _merge_rows(rows: list[dict], key_field: str) -> list[dict]:
    """Collapse rows sharing ``key_field`` into one, summing the metric fields
    (first row wins for everything else, e.g. campaign_id)."""
    merged: dict[str, dict] = {}
    for row in rows:
        cur = merged.get(row[key_field])
        if cur is None:
            merged[row[key_field]] = dict(row)
            continue
        for f in _SUM_FIELDS:
            if row.get(f) is not None:
                cur[f] = (cur.get(f) or 0) + row[f]
    return list(merged.values())


async def _run_report_all_models(report_type: str, dims: list[str], start: datetime, end: datetime) -> list[dict]:
    """Run one report task per funding model and concatenate the rows.

    COST_PER_SALE (General) is required — a failure there propagates.
    COST_PER_CLICK (Advanced) is best-effort so accounts without CPC campaigns
    can never break the whole ad sync.
    """
    results = await asyncio.gather(
        *(_run_report_task(report_type, dims, start, end, fm) for fm in _FUNDING_MODELS),
        return_exceptions=True,
    )
    rows: list[dict] = []
    for fm, res in zip(_FUNDING_MODELS, results, strict=True):
        if isinstance(res, BaseException):
            if fm == "COST_PER_SALE":
                raise res
            logger.warning("%s (%s) report failed: %s", report_type, fm, res)
        else:
            rows.extend(res)
    return rows


async def _run_report_task(
    report_type: str, dims: list[str], start: datetime, end: datetime, funding_model: str
) -> list[dict]:
    """Create + poll + download one ad report task; returns parsed TSV rows."""
    token = await _token()
    if funding_model == "COST_PER_CLICK" and report_type == "LISTING_PERFORMANCE_REPORT":
        # CPC listing reports require ad_group_id as well (error 35119); the
        # parser ignores the extra column.
        dims = ["campaign_id", "ad_group_id", "listing_id"]
    body = {
        "reportType": report_type,
        "reportFormat": "TSV_GZIP",
        "marketplaceId": MARKETPLACE_ID,
        "dateFrom": start.strftime("%Y-%m-%dT00:00:00.000Z"),
        "dateTo": end.strftime("%Y-%m-%dT23:59:59.999Z"),
        "dimensions": [{"dimensionKey": d} for d in dims],
        "metricKeys": _FUNDING_MODEL_METRICS[funding_model],
        "fundingModels": [funding_model],
    }
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url()}{_MKT_BASE}/ad_report_task",
            headers=headers(token),
            json=body,
            timeout=30.0,
        )
        _check(resp, "ad_report_task")
        location = resp.headers.get("Location") or resp.headers.get("location") or ""
        task_id = location.rstrip("/").split("/")[-1]
        if not task_id:
            raise MarketingError("ad_report_task returned no task id")

        report_id = None
        for _ in range(_REPORT_POLL_MAX):
            await asyncio.sleep(_REPORT_POLL_SECONDS)
            poll = await client.get(
                f"{base_url()}{_MKT_BASE}/ad_report_task/{task_id}",
                headers=headers(token),
                timeout=30.0,
            )
            _check(poll, "ad_report_task poll")
            status = poll.json().get("reportTaskStatus")
            if status == "SUCCESS":
                report_id = poll.json().get("reportId") or task_id
                break
            if status == "FAILED":
                raise MarketingError("Ad report task failed on eBay's side")
        if not report_id:
            raise MarketingError("Ad report task timed out — try again in a few minutes")

        dl = await client.get(
            f"{base_url()}{_MKT_BASE}/ad_report/{report_id}",
            headers=headers(token),
            timeout=60.0,
        )
        _check(dl, "ad_report download")
        return _parse_report_tsv(_decode_report(dl))


def _decode_report(resp: httpx.Response) -> str:
    """The report downloads as TSV_GZIP; httpx only auto-decompresses when the
    server sets Content-Encoding, so fall back to manual gunzip on magic bytes."""
    raw = resp.content
    if raw[:2] == b"\x1f\x8b":
        import contextlib
        import gzip

        with contextlib.suppress(OSError):
            raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def _parse_report_day(val: str) -> str | None:
    """Report dates arrive as 'May 10, 2026' — coerce to ISO."""
    val = val.strip()
    if not val:
        return None
    if len(val) == 10 and val[4] == "-":
        return val
    try:
        return datetime.strptime(val, "%b %d, %Y").date().isoformat()
    except ValueError:
        try:
            return datetime.strptime(val, "%B %d, %Y").date().isoformat()
        except ValueError:
            return None


def _parse_report_tsv(text: str) -> list[dict]:
    """Parse a TSV ad report download (verified live format).

    Header row example: ``day\\timpressions\\tclicks\\tad_fees\\tsales\\t
    sale_amount\\tchannels`` or ``campaign_id\\tlisting_id\\t…``. Money fields
    arrive as ``USD 1.23``; dates as ``May 10, 2026``.
    """
    col_map = {
        "listing_id": "item_id",
        "day": "date",
        "campaign_id": "campaign_id",
        "impressions": "impressions",
        "clicks": "clicks",
        "ad_fees": "ad_fees",
        "sales": "sales",
        "sale_amount": "sale_amount",
        # CPC (Advanced) reports name the same concepts with cpc_ prefixes.
        "cpc_impressions": "impressions",
        "cpc_clicks": "clicks",
        "cpc_ad_fees_payout_currency": "ad_fees",
        "cpc_attributed_sales": "sales",
        "cpc_sale_amount_payout_currency": "sale_amount",
    }
    lines = [ln for ln in text.splitlines() if ln.strip()]
    header_idx = next(
        (i for i, ln in enumerate(lines) if "impressions" in ln.lower() and "\t" in ln),
        None,
    )
    if header_idx is None:
        return []
    headers_row = [h.strip().lower() for h in lines[header_idx].split("\t")]
    rows: list[dict] = []
    for ln in lines[header_idx + 1 :]:
        parts = ln.split("\t")
        row: dict = {}
        for i, raw in enumerate(parts):
            if i >= len(headers_row):
                break
            key = col_map.get(headers_row[i])
            if not key:
                continue
            val = raw.strip()
            if key in ("item_id", "campaign_id"):
                row[key] = val
            elif key == "date":
                day = _parse_report_day(val)
                if day:
                    row[key] = day
            else:
                num = val.split()[-1].replace(",", "") if val else ""
                try:
                    row[key] = float(num) if key in ("ad_fees", "sale_amount") else int(float(num))
                except ValueError:
                    continue
        if row.get("item_id") or row.get("date"):
            rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Markdown sales (eBay-scheduled percentage-off promotions)
# ---------------------------------------------------------------------------


def _ebay_ts(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def markdown_body(name: str, start: datetime, end: datetime, item_ids: list[str], pct: int, image_url: str) -> dict:
    return {
        "name": name[:90],
        "description": name[:90],
        "promotionImageUrl": image_url,
        "marketplaceId": MARKETPLACE_ID,
        "startDate": _ebay_ts(start),
        "endDate": _ebay_ts(end),
        "promotionStatus": "SCHEDULED",
        "applyFreeShipping": False,
        "autoSelectFutureInventory": False,
        "blockPriceReductionInItemRevision": True,
        "selectedInventoryDiscounts": [
            {
                "discountBenefit": {"percentageOffItem": str(pct)},
                "inventoryCriterion": {"inventoryCriterionType": "INVENTORY_BY_VALUE", "listingIds": item_ids},
            }
        ],
    }


async def create_markdown(
    name: str, start: datetime, end: datetime, item_ids: list[str], pct: int, image_url: str
) -> str:
    token = await _token()
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url()}{_MKT_BASE}/item_price_markdown",
            headers=headers(token),
            json=markdown_body(name, start, end, item_ids, pct, image_url),
            timeout=60.0,
        )
    _check(resp, "create markdown")
    location = resp.headers.get("Location") or resp.headers.get("location") or ""
    promo_id = location.rstrip("/").split("/")[-1]
    if not promo_id:
        raise MarketingError("Markdown created but no promotion id returned")
    return promo_id


async def list_markdowns() -> list[dict]:
    """Active + scheduled markdown promotions."""
    token = await _token()
    out: list[dict] = []
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{base_url()}{_MKT_BASE}/promotion",
            headers=headers(token),
            params={"marketplace_id": MARKETPLACE_ID, "promotion_type": "MARKDOWN_SALE", "limit": 100},
            timeout=30.0,
        )
        _check(resp, "list markdowns")
        for p in (resp.json() or {}).get("promotions", []):
            out.append(
                {
                    "promotion_id": p.get("promotionId"),
                    "name": p.get("name"),
                    "status": p.get("promotionStatus"),
                    "start_date": p.get("startDate"),
                    "end_date": p.get("endDate"),
                }
            )
    return out


async def delete_markdown(promotion_id: str) -> None:
    token = await _token()
    async with httpx.AsyncClient() as client:
        resp = await client.delete(
            f"{base_url()}{_MKT_BASE}/item_price_markdown/{promotion_id}",
            headers=headers(token),
            timeout=30.0,
        )
    _check(resp, "delete markdown")
