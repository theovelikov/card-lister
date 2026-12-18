"""eBay Finances API — transaction-level fees, shipping labels, and refunds.

Wraps ``GET /sell/finances/v1/transaction`` (note: production host is
``apiz.ebay.com``) and rolls transactions up into per-order financials:

* ``SALE``           → marketplace fees per order/line item (FVF, fixed
                       per-order fee, ad fees, international fee, …)
* ``SHIPPING_LABEL`` → label cost keyed by order
* ``REFUND``         → refunded amount

``net_proceeds = order total − fees − labels − refunds``. This is *proceeds*,
not profit — the app doesn't track card acquisition cost (COGS).

Requires the ``sell.finances`` OAuth scope, which post-dates the original
consent: a 401/403 is surfaced as ``FinancesAuthError`` so callers can show
the existing re-consent banner.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import httpx

from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import apiz_base_url, headers

logger = logging.getLogger(__name__)

_FIN_PATH = "/sell/finances/v1/transaction"
_PAGE_LIMIT = 1000
_MAX_SLICE_DAYS = 90  # Finances date filter caps at 90 days per call


class FinancesError(RuntimeError):
    """Finances API call failed."""


class FinancesAuthError(FinancesError):
    """401/403 — token lacks the finances scope; re-consent required."""


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


async def fetch_transactions(start: datetime, end: datetime) -> list[dict]:
    """All transactions in [start, end], fetched in ≤90-day slices, paginated."""
    token = await get_user_token()
    if not token:
        raise FinancesError("Not connected to eBay. Please connect in Settings.")

    out: list[dict] = []
    async with httpx.AsyncClient() as client:
        slice_start = start
        while slice_start < end:
            slice_end = min(slice_start + timedelta(days=_MAX_SLICE_DAYS), end)
            offset = 0
            while True:
                resp = await client.get(
                    f"{apiz_base_url()}{_FIN_PATH}",
                    headers=headers(token),
                    params={
                        "filter": f"transactionDate:[{_iso_z(slice_start)}..{_iso_z(slice_end)}]",
                        "limit": _PAGE_LIMIT,
                        "offset": offset,
                    },
                    timeout=60.0,
                )
                if resp.status_code in (401, 403):
                    raise FinancesAuthError(
                        f"Finances API returned {resp.status_code} — re-consent required for sell.finances"
                    )
                if resp.status_code == 204:
                    break
                if resp.status_code != 200:
                    raise FinancesError(f"Finances API HTTP {resp.status_code}: {resp.text[:300]}")
                data = resp.json()
                txns = data.get("transactions") or []
                out.extend(txns)
                total = data.get("total", 0)
                offset += _PAGE_LIMIT
                if offset >= total or not txns:
                    break
            slice_start = slice_end
    return out


def rollup_order_financials(transactions: list[dict]) -> dict[str, dict]:
    """Aggregate transactions into per-order financials.

    Returns ``{order_id: {fees: [{line_item_id, fee_type, amount, date}],
    total_fees, shipping_cost, refund_total}}``.
    """
    orders: dict[str, dict] = {}

    def bucket(order_id: str) -> dict:
        return orders.setdefault(order_id, {"fees": [], "total_fees": 0.0, "shipping_cost": 0.0, "refund_total": 0.0})

    for t in transactions:
        order_id = t.get("orderId")
        if not order_id:
            continue
        ttype = t.get("transactionType")
        date = (t.get("transactionDate") or "")[:10]

        if ttype == "SALE":
            b = bucket(order_id)
            seen_line_fees = False
            for li in t.get("orderLineItems") or []:
                lid = li.get("lineItemId")
                for fee in li.get("marketplaceFees") or []:
                    amount = float((fee.get("amount") or {}).get("value") or 0)
                    if not amount:
                        continue
                    seen_line_fees = True
                    b["fees"].append(
                        {
                            "line_item_id": lid,
                            "fee_type": fee.get("feeType") or "OTHER",
                            "amount": amount,
                            "date": date,
                        }
                    )
                    b["total_fees"] += amount
            if not seen_line_fees:
                # Older payloads only carry the order-level total.
                total_fee = float((t.get("totalFeeAmount") or {}).get("value") or 0)
                if total_fee:
                    b["fees"].append(
                        {"line_item_id": None, "fee_type": "TOTAL_FEES", "amount": total_fee, "date": date}
                    )
                    b["total_fees"] += total_fee
        elif ttype == "SHIPPING_LABEL":
            amount = float((t.get("amount") or {}).get("value") or 0)
            b = bucket(order_id)
            # Label refunds arrive as CREDIT bookings — net them out.
            if (t.get("bookingEntry") or "").upper() == "CREDIT":
                b["shipping_cost"] -= amount
            else:
                b["shipping_cost"] += amount
        elif ttype == "REFUND":
            amount = float((t.get("amount") or {}).get("value") or 0)
            bucket(order_id)["refund_total"] += abs(amount)

    for b in orders.values():
        for key in ("total_fees", "shipping_cost", "refund_total"):
            b[key] = round(b[key], 2)
    return orders


async def sync_finances(days: int = 90) -> dict:
    """Pull transactions and persist per-order fees + financial rollups."""
    from app.db import finances_db

    end = datetime.now(UTC)
    start = end - timedelta(days=min(730, max(1, days)))
    transactions = await fetch_transactions(start, end)
    rollups = rollup_order_financials(transactions)
    updated = finances_db.apply_order_financials(rollups)
    return {
        "transactions": len(transactions),
        "orders_updated": updated,
        "from": start.date().isoformat(),
        "to": end.date().isoformat(),
    }


# Auto-sync: fee data used to arrive only when the user pressed the manual
# sync button, so recent weeks' net_proceeds sat NULL and every net-margin
# figure quietly under-reported. Same gated-ticker idiom as metrics_sync.

_FIN_AUTO_SETTING = "finances_auto_sync_enabled"
_FIN_STATUS_KEY = "finances_sync_status"
_FIN_MIN_INTERVAL_HOURS = 24
_FIN_MIN_SYNC_DAYS = 45
_DISABLED_VALUES = {"false", "0", "off", "no"}


async def maybe_sync_finances() -> dict | None:
    """Close the net-proceeds gap if one exists; daily-throttled, default ON.

    Skips when disabled, when no recent order is missing fee data, or when the
    last auto attempt was under ``_FIN_MIN_INTERVAL_HOURS`` ago (Finances
    transactions genuinely lag a few days — hammering won't make fees appear).
    """
    import asyncio
    import json
    import logging

    from app.db import finances_db
    from app.db.settings_db import get_setting, save_setting

    logger = logging.getLogger(__name__)

    flag = await asyncio.to_thread(get_setting, _FIN_AUTO_SETTING)
    if flag is not None and str(flag).strip().lower() in _DISABLED_VALUES:
        return None

    gap = await asyncio.to_thread(finances_db.net_proceeds_gap)
    if not gap["orders_missing"]:
        return None

    raw = await asyncio.to_thread(get_setting, _FIN_STATUS_KEY)
    status: dict = {}
    if raw:
        try:
            status = json.loads(raw)
        except (ValueError, TypeError):
            status = {}
    last_attempt = status.get("last_attempt_at")
    if last_attempt:
        try:
            elapsed = datetime.now(UTC) - datetime.fromisoformat(last_attempt)
            if elapsed < timedelta(hours=_FIN_MIN_INTERVAL_HOURS):
                return None
        except (ValueError, TypeError):
            pass

    status["last_attempt_at"] = datetime.now(UTC).isoformat()
    # Cover back past the oldest missing order so one pass closes the gap.
    days = _FIN_MIN_SYNC_DAYS
    if gap["oldest_missing"]:
        try:
            oldest = datetime.fromisoformat(gap["oldest_missing"]).replace(tzinfo=UTC)
            days = max(days, (datetime.now(UTC) - oldest).days + 2)
        except (ValueError, TypeError):
            pass
    try:
        summary = await sync_finances(days=days)
    except Exception as e:  # not-connected / scope / transient — retry tomorrow
        status["last_error"] = f"{type(e).__name__}: {str(e)[:300]}"
        status["last_error_at"] = datetime.now(UTC).isoformat()
        await asyncio.to_thread(save_setting, _FIN_STATUS_KEY, json.dumps(status))
        logger.warning("Finances auto-sync failed: %s", e)
        return None
    status["last_success_at"] = datetime.now(UTC).isoformat()
    status["last_error"] = None
    status["last_error_at"] = None
    await asyncio.to_thread(save_setting, _FIN_STATUS_KEY, json.dumps(status))
    logger.info("Finances auto-sync done: %s (gap was %s orders)", summary, gap["orders_missing"])
    return summary
