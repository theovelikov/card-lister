"""Shipping-insurance claims — detect, track deadlines, prepare filing packets.

When a buyer reports a package that never arrived or arrived broken, we refund
them; the shipping insurance reimburses the *seller* for the item's value. Which
insurer, which portal, and which deadline all depend on the label that shipped it,
and the windows are short — claimable refunds silently expire when nobody files.

Two label programs, two sets of rules (see ``compute_window``):

* **USPS** (Ground Advantage / Priority, tracking ``9…``) — $100 of indemnity is
  included in the postage. Filed at usps.com, **60 days from the mailing date**.
  There is no eBay-side claim action for these; Seller Hub's label row offers no
  "Create claim" because there is nothing eBay-side to claim against.
* **eBay Standard Envelope** (tracking ``ES…``) — Parcel Insurance Plan coverage,
  filed at the PIP portal, 90 days from the mailing date.

This module surfaces every refunded-and-shipped order still inside its window,
computes how much is recoverable and how long is left, and assembles a ready-to-
file proof-of-value packet. It cannot *file* — both portals are manual web forms —
so the last step stays a human click.

There is no reliable carrier delivery-status feed in eBay's APIs, so neither a
refund's *reason* (lost vs. damaged vs. return vs. remorse) nor whether the parcel
was delivered can be inferred here. Detection is deliberately inclusive; the user
confirms/dismisses each candidate and sets loss-vs-damage in the UI.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, date, datetime, timedelta

from app.db import claims_db, settings_db
from app.db.orders_db import get_order, get_order_line_items
from app.services.ebay_orders import fetch_order_tracking

logger = logging.getLogger(__name__)

# Settings keys: claimant info (name + PayPal email for the PIP form) and the
# currently "armed" claim the browser-extension autofill should fill next.
CLAIMANT_KEY = "claim_claimant"
ARMED_ORDER_KEY = "claim_armed_order"

# Filing windows, all anchored on the SHIP (mailing) date — USPS measures from
# mailing, never from delivery, so est_delivery below is display-only.
#   USPS  loss   → 15..60 days      damage → file at once, still ≤60 days
#   eSE   loss   → 30..90 days      damage → file at once, still ≤90 days
# Damage carries no minimum wait: there is nothing to wait for once the buyer has
# the broken item in hand.
USPS_DEADLINE_DAYS = 60
USPS_LOSS_WAIT_DAYS = 15
ESE_DEADLINE_DAYS = 90
ESE_LOSS_WAIT_DAYS = 30
DAMAGE_WAIT_DAYS = 0
TRANSIT_DAYS = 4  # ship_date + this ≈ estimated delivery (display only)
CLOSING_SOON_DAYS = 10  # UI urgency threshold

# What went wrong — drives the minimum wait, the portal's Loss/Damage radio, and
# what evidence the packet tells the user to gather.
REASONS = ("loss", "damage")
DEFAULT_REASON = "loss"

# Where each claim is filed depends on the LABEL SERVICE, which we infer from the
# tracking-number prefix (confirmed against live labels):
#   * eBay Standard Envelope (tracking "ES…", e.g. ESUS…) → built-in PIP protection,
#     filed at the Parcel Insurance Plan portal — NOT Seller Hub. $20 single /
#     $50 combined. This is the dominant path for cheap singles.
#   * USPS label (tracking "9…") → the $100 of indemnity included in Ground
#     Advantage/Priority postage, filed at usps.com. NOT an eBay action: Seller
#     Hub's label row has no "Create claim" for these.
SELLER_HUB_LABELS_URL = "https://www.ebay.com/ship/labels/seller-hub"
PIP_CLAIM_URL = "https://www.pip-claim.com/PIPClaim/eBayIntClaim/CreateeBayClaim"
# The Online Claims filing form itself (login-gated — it bounces through
# verified.usps.com and lands back on the claim wizard).
USPS_CLAIM_URL = "https://onlineclaims.usps.com/OICWeb/"
_ORDER_URL_TEMPLATE = "https://www.ebay.com/mesh/ord/details?orderid={order_id}&redirect=true"

# Coverage caps (payout is item price less shipping, capped at these).
ESE_CAP_SINGLE = 20.0
ESE_CAP_COMBINED = 50.0
USPS_INCLUDED_COVERAGE = 100.0

_ENRICH_CONCURRENCY = 5


def order_url(order_id: str) -> str:
    """Deep link to the eBay Seller Hub order detail (source of truth)."""
    return _ORDER_URL_TEMPLATE.format(order_id=order_id)


def classify_claim_path(tracking_number: str | None) -> str:
    """Route a claim by tracking prefix: 'ese' (PIP portal) | 'usps' | 'unknown'."""
    t = (tracking_number or "").upper().strip()
    if t.startswith("ES"):
        return "ese"  # eBay Standard Envelope
    if t[:1] == "9":
        return "usps"  # USPS Ground Advantage/Priority — $100 indemnity included
    return "unknown"


def _normalize_path(claim_path: str | None) -> str:
    """Fold the legacy 'shipcover' path into 'usps'.

    Rows synced before this were stamped 'shipcover' for every ``9…`` tracking on
    the assumption that eBay's ShipCover add-on covered them. It does not — those
    are plain USPS labels whose insurance is included in the postage and claimed at
    usps.com, on a 60-day clock rather than 90. Old rows re-map on read so their
    deadlines stop overstating the runway before the next sync rewrites them.
    """
    return "usps" if claim_path == "shipcover" else (claim_path or "unknown")


def _path_rules(claim_path: str) -> tuple[int, int]:
    """(minimum wait before a loss claim, hard deadline) in days from the ship date."""
    if _normalize_path(claim_path) == "ese":
        return ESE_LOSS_WAIT_DAYS, ESE_DEADLINE_DAYS
    # USPS — and 'unknown', deliberately: filing early costs nothing, while
    # assuming the longer eSE window on a USPS label loses the claim outright.
    return USPS_LOSS_WAIT_DAYS, USPS_DEADLINE_DAYS


def claim_routing(claim_path: str, item_count: int) -> dict:
    """Portal URL, coverage cap, and label for a claim path."""
    path = _normalize_path(claim_path)
    if path == "ese":
        cap = ESE_CAP_COMBINED if (item_count or 1) > 1 else ESE_CAP_SINGLE
        return {"claim_url": PIP_CLAIM_URL, "coverage_cap": cap, "path_label": "eBay Standard Envelope"}
    if path == "usps":
        return {
            "claim_url": USPS_CLAIM_URL,
            "coverage_cap": USPS_INCLUDED_COVERAGE,
            "path_label": "USPS (included insurance)",
        }
    return {"claim_url": SELLER_HUB_LABELS_URL, "coverage_cap": None, "path_label": "Unknown"}


# ---------------------------------------------------------------------------
# Pure date math (single source of truth for the filing window) — unit-tested.
# ---------------------------------------------------------------------------


def _parse_date(iso: str) -> date | None:
    if not iso:
        return None
    try:
        return date.fromisoformat(iso[:10])
    except ValueError:
        return None


def compute_window(ship_date: str, claim_path: str = "usps", reason: str = DEFAULT_REASON) -> dict:
    """Map a ship date to its filing window (all ISO date strings).

    Both bounds are measured from the ship (mailing) date. The deadline is set by
    the label program — 60 days on USPS, 90 on eBay Standard Envelope — and the
    opening date by what went wrong: a loss has to age (the carrier needs time to
    find it), damage can be filed the moment the buyer reports it.
    """
    d = _parse_date(ship_date)
    if d is None:
        return {"est_delivery": None, "window_open": None, "deadline": None}
    loss_wait, deadline_days = _path_rules(claim_path)
    wait = DAMAGE_WAIT_DAYS if reason == "damage" else loss_wait
    return {
        "est_delivery": (d + timedelta(days=TRANSIT_DAYS)).isoformat(),
        "window_open": (d + timedelta(days=wait)).isoformat(),
        "deadline": (d + timedelta(days=deadline_days)).isoformat(),
    }


def compute_status(window_open: str | None, deadline: str | None, today: date) -> str:
    """Filing-window lifecycle status for a claim as of ``today``."""
    dl = _parse_date(deadline or "")
    wo = _parse_date(window_open or "")
    if dl is not None and today > dl:
        return "expired"
    if wo is not None and today < wo:
        return "too_early"
    return "eligible"


def days_left(deadline: str | None, today: date) -> int | None:
    dl = _parse_date(deadline or "")
    return (dl - today).days if dl is not None else None


# ---------------------------------------------------------------------------
# Detection + sync
# ---------------------------------------------------------------------------


async def build_candidates(days: int = 120) -> tuple[list[dict], dict]:
    """Build claim candidates from already-synced orders + a live eBay check.

    Pulls refunded orders from the local DB, then for each one verifies live via
    the Fulfillment API that it actually shipped, and requires an eBay-purchased
    label (``shipping_cost > 0`` from the Finances rollup) — a label we didn't buy
    is a label whose insurance isn't ours to claim. Returns ``(candidates, skipped)``
    where ``skipped`` counts why orders were dropped (never shipped / no eBay
    label), so exclusions are reported rather than silent.

    The loss/damage reason is user-owned, so it is read back from any existing row
    and fed into the window math — a re-sync must not reset a damage claim's
    window to the longer loss wait.
    """
    since_iso = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    pool = await asyncio.to_thread(claims_db.get_refund_candidates, since_iso)
    skipped = {"no_ebay_label": 0, "not_shipped": 0}
    if not pool:
        return [], skipped

    reasons = await asyncio.to_thread(claims_db.get_claim_reasons)
    today = datetime.now(UTC).date()
    sem = asyncio.Semaphore(_ENRICH_CONCURRENCY)

    async def _one(order: dict) -> dict | None:
        order_id = order["ebay_order_id"]
        # Gate 1: shipped with an eBay-purchased label (else no ShipCover).
        label_cost = float(order.get("shipping_cost") or 0.0)
        if label_cost <= 0:
            skipped["no_ebay_label"] += 1
            return None
        # Gate 2: live-verify it actually shipped and grab ship date + tracking.
        async with sem:
            try:
                tracking = await fetch_order_tracking(order_id)
            except Exception:
                logger.exception("tracking fetch failed for %s", order_id)
                return None
        if not tracking or not tracking.get("shipped_date"):
            skipped["not_shipped"] += 1
            return None

        claim_path = classify_claim_path(tracking.get("tracking_number", ""))
        reason = reasons.get(order_id, DEFAULT_REASON)
        window = compute_window(tracking["shipped_date"], claim_path, reason)
        status = compute_status(window["window_open"], window["deadline"], today)
        return {
            "order_id": order_id,
            "ship_date": tracking["shipped_date"],
            "est_delivery": window["est_delivery"],
            "window_open": window["window_open"],
            "deadline": window["deadline"],
            "tracking_number": tracking.get("tracking_number", ""),
            "carrier": tracking.get("carrier", "USPS"),
            "delivery_status": "UNKNOWN",  # eBay exposes no carrier delivery scan
            "recoverable_value": round(order.get("total") or 0.0, 2),
            "refund_total": round(order.get("refund_total") or 0.0, 2),
            "label_cost": round(label_cost, 2),
            "claim_path": claim_path,
            "buyer_name": order.get("buyer_name", ""),
            "status": status,
        }

    results = await asyncio.gather(*[_one(o) for o in pool])
    return [c for c in results if c is not None], skipped


async def sync_claims(days: int = 120) -> dict:
    """Detect candidates and persist them (preserving user-set outcomes)."""
    candidates, skipped = await build_candidates(days)
    written = await asyncio.to_thread(claims_db.upsert_shipcover_claims, candidates)
    eligible = sum(1 for c in candidates if c["status"] == "eligible")
    return {
        "detected": len(candidates),
        "written": written,
        "eligible": eligible,
        "skipped_no_ebay_label": skipped["no_ebay_label"],
        "skipped_not_shipped": skipped["not_shipped"],
        "days": days,
    }


def list_claims() -> dict:
    """All persisted claims + derived urgency fields for the dashboard."""
    today = datetime.now(UTC).date()
    claims = claims_db.get_shipcover_claims()
    closing_soon = 0
    for c in claims:
        left = days_left(c.get("deadline"), today)
        c["days_left"] = left
        c["order_url"] = order_url(c["order_id"])
        # Fall back to re-deriving the path from tracking for rows synced before
        # claim_path existed (the column was added by migration → NULL until re-sync).
        path = _normalize_path(c.get("claim_path") or classify_claim_path(c.get("tracking_number")))
        c["claim_path"] = path
        c["reason"] = c.get("reason") or DEFAULT_REASON
        routing = claim_routing(path, c.get("item_count") or 1)
        c.update(routing)
        cap = routing["coverage_cap"]
        value = c.get("recoverable_value") or 0.0
        c["claimable"] = round(min(value, cap), 2) if cap else round(value, 2)
        c["closing_soon"] = (
            left is not None and 0 <= left <= CLOSING_SOON_DAYS and c.get("status") not in claims_db.USER_STATUSES
        )
        if c["closing_soon"]:
            closing_soon += 1
    return {"claims": claims, "total": len(claims), "closing_soon": closing_soon}


def set_reason(order_id: str, reason: str) -> bool:
    """Record what went wrong and re-derive the filing window from it.

    Damage has no minimum wait, so flipping a claim to ``damage`` moves its
    ``window_open`` back to the ship date — often straight from too_early to
    eligible. A user-set outcome (filed/paid/…) is left alone. Returns False if
    the order isn't a tracked claim.
    """
    claim = claims_db.get_shipcover_claim(order_id)
    if claim is None:
        return False
    path = _normalize_path(claim.get("claim_path") or classify_claim_path(claim.get("tracking_number")))
    window = compute_window(claim.get("ship_date") or "", path, reason)
    status = claim["status"]
    if status not in claims_db.USER_STATUSES:
        status = compute_status(window["window_open"], window["deadline"], datetime.now(UTC).date())
    return claims_db.set_claim_reason(order_id, reason, window, status)


def build_packet(order_id: str) -> dict | None:
    """Assemble a proof-of-value packet the seller pastes into the claim form."""
    claim = claims_db.get_shipcover_claim(order_id)
    order = get_order(order_id)
    if claim is None or order is None:
        return None

    line_items = get_order_line_items(order_id)
    orders_shape = [
        {
            "order_id": order_id,
            "status": order.get("status", ""),
            "line_items": [
                {
                    "item_id": li.get("ebay_item_id", ""),
                    "sku": li.get("sku", ""),
                    "title": li.get("title", ""),
                    "price": li.get("price", 0),
                    "quantity": li.get("quantity", 1),
                }
                for li in line_items
            ],
        }
    ]
    try:
        from app.services.inventory_service import enrich_orders_with_locations

        enrich_orders_with_locations(orders_shape)
    except Exception:
        logger.exception("packet enrichment failed for %s", order_id)
    items = orders_shape[0]["line_items"]

    today = datetime.now(UTC).date()
    left = days_left(claim.get("deadline"), today)
    claim_path = _normalize_path(claim.get("claim_path") or classify_claim_path(claim.get("tracking_number")))
    reason = claim.get("reason") or DEFAULT_REASON
    routing = claim_routing(claim_path, len(line_items) or 1)
    value = claim.get("recoverable_value") or 0.0
    cap = routing["coverage_cap"]
    claimable = round(min(value, cap), 2) if cap else round(value, 2)

    if claim_path == "ese":
        how = f"File at the PIP portal ({PIP_CLAIM_URL}) — this is eBay Standard Envelope, NOT Seller Hub."
    elif claim_path == "usps":
        how = (
            f"File at USPS Online Claims ({USPS_CLAIM_URL}) — Ground Advantage/Priority include "
            "$100 of indemnity. There is no eBay-side claim for these; Seller Hub's label row "
            "won't offer one."
        )
    else:
        how = "Unknown label service — check the label in Seller Hub to find the right claim path."

    # Damage claims are won or lost on evidence the buyer has to preserve, so say so.
    evidence = (
        "Photos of the damaged item AND its packaging; the recipient must keep both "
        "for possible inspection at a Post Office."
        if reason == "damage"
        else "Proof of value (this packet) plus the buyer's not-received message."
    )

    lines = [
        f"{'Damaged' if reason == 'damage' else 'Lost'}-package claim — order {order_id}  [{routing['path_label']}]",
        f"Buyer: {claim.get('buyer_name') or order.get('buyer_name', '')}",
        f"Ship date: {claim.get('ship_date') or '—'}   Carrier: {claim.get('carrier') or 'USPS'}",
        f"Tracking #: {claim.get('tracking_number') or '—'}",
        f"Can file after: {claim.get('window_open') or '—'}",
        f"Filing deadline: {claim.get('deadline') or '—'}" + (f" ({left} days left)" if left is not None else ""),
        f"Item value (sale price): ${value:.2f}",
        f"Coverage cap: {f'${cap:.2f}' if cap else 'n/a'}   Est. claimable: ${claimable:.2f}",
        f"Refund issued to buyer: ${claim.get('refund_total') or 0:.2f}",
        f"eBay label cost: ${claim.get('label_cost') or 0:.2f}",
        f"How to file: {how}",
        f"Evidence needed: {evidence}",
        f"View order: {order_url(order_id)}",
        "Items:",
    ]
    for it in items:
        loc = it.get("storage_location")
        name = it.get("card_name") or it.get("title") or ""
        lines.append(
            f"  • {name} — ${float(it.get('price') or 0):.2f}"
            + (f"  [{it.get('set_name')} {it.get('card_number')}]" if it.get("set_name") else "")
            + (f"  (was in {loc})" if loc else "")
        )

    return {
        "order_id": order_id,
        "buyer_name": claim.get("buyer_name") or order.get("buyer_name", ""),
        "ship_date": claim.get("ship_date"),
        "tracking_number": claim.get("tracking_number"),
        "carrier": claim.get("carrier"),
        "window_open": claim.get("window_open"),
        "deadline": claim.get("deadline"),
        "days_left": left,
        "recoverable_value": claim.get("recoverable_value"),
        "refund_total": claim.get("refund_total"),
        "label_cost": claim.get("label_cost"),
        "claim_path": claim_path,
        "reason": reason,
        "path_label": routing["path_label"],
        "coverage_cap": cap,
        "claimable": claimable,
        "items": items,
        "order_url": order_url(order_id),
        "claim_url": routing["claim_url"],
        "seller_hub_url": SELLER_HUB_LABELS_URL,
        "summary": "\n".join(lines),
    }


# ---------------------------------------------------------------------------
# Claimant info + browser-extension autofill bridge
# ---------------------------------------------------------------------------

_CLAIMANT_FIELDS = ("first_name", "last_name", "paypal_email", "ebay_username")


def _us_date(iso: str | None) -> str:
    """ISO date → MM/DD/YYYY, the format USPS Online Claims' date field expects."""
    d = _parse_date(iso or "")
    return d.strftime("%m/%d/%Y") if d else ""


def get_claimant() -> dict:
    """Persisted claimant info (name + PayPal email) for the claim forms."""
    raw = settings_db.get_setting(CLAIMANT_KEY)
    data = {}
    if raw:
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            data = {}
    return {k: data.get(k, "") for k in _CLAIMANT_FIELDS}


def save_claimant(data: dict) -> dict:
    """Persist claimant info; returns the stored subset."""
    stored = {k: str(data.get(k, "") or "") for k in _CLAIMANT_FIELDS}
    settings_db.save_setting(CLAIMANT_KEY, json.dumps(stored))
    return stored


def arm_autofill(order_id: str) -> bool:
    """Mark a claim as the one the browser extension should autofill next.

    Returns False if the order isn't a tracked claim.
    """
    if claims_db.get_shipcover_claim(order_id) is None:
        return False
    settings_db.save_setting(ARMED_ORDER_KEY, order_id)
    return True


def get_active_autofill() -> dict | None:
    """Normalized field map for the armed claim — consumed by the extension.

    Returns ``None`` when nothing is armed or the armed claim vanished. Values are
    plain strings so the content script can drop them straight into form fields.

    Covers the whole USPS Online Claims wizard: package (tracking + ship date),
    mailer role, the recipient's address, the item and its value, and a nickname.
    The seller's own Payment Address is deliberately absent — we don't store it,
    and a half-filled payee section is worse than an empty one.
    """
    order_id = settings_db.get_setting(ARMED_ORDER_KEY)
    if not order_id:
        return None
    packet = build_packet(order_id)
    if packet is None:
        return None
    claimant = get_claimant()
    order = get_order(order_id) or {}
    first_item = packet["items"][0] if packet["items"] else {}
    item_title = first_item.get("card_name") or first_item.get("title") or ""

    # The "Ship To Recipient" fields want the buyer's real name — that's the order's
    # ship_to_name, NOT the seller/claimant. Split on the first space.
    ship_to = (order.get("ship_to_name") or "").strip()
    recip_first, _, recip_last = ship_to.partition(" ")
    your_name = f"{claimant['first_name']} {claimant['last_name']}".strip()
    # USPS's ZIP Code field takes the 5-digit base; eBay stores ZIP+4.
    zip5 = (order.get("ship_to_postal_code") or "").split("-")[0].strip()
    # Item Description is capped at 120 chars on the USPS form.
    description = item_title[:120]

    return {
        "order_id": order_id,
        "claim_path": packet["claim_path"],
        "path_label": packet["path_label"],
        "reason": packet["reason"],  # "loss" | "damage" → the form's Claim Type radio
        "tracking_number": packet.get("tracking_number") or "",
        "ship_date": packet.get("ship_date") or "",
        "ship_date_us": _us_date(packet.get("ship_date")),
        "amount": f"{packet.get('claimable') or 0:.2f}",
        "item_title": item_title,
        "item_name": item_title,
        "item_description": description,
        # We are always the sender — we bought the label and issued the refund.
        "mailer_role": "mailer",
        # The claim's own label in the USPS dashboard; the order id makes it greppable.
        "claim_nickname": f"eBay {order_id}",
        "purchase_date_us": _us_date((order.get("creation_date") or "")[:10]),
        # Seller (claimant) fields:
        "ebay_username": claimant["ebay_username"],
        "your_name": your_name,
        "paypal_email": claimant["paypal_email"],
        # Recipient (buyer) fields, from the order:
        "recipient_first": recip_first,
        "recipient_last": recip_last or recip_first,
        "recipient_address1": order.get("ship_to_address1") or "",
        "recipient_address2": order.get("ship_to_address2") or "",
        "recipient_city": order.get("ship_to_city") or "",
        "recipient_state": order.get("ship_to_state") or "",
        "recipient_zip": zip5,
        "recipient_phone": order.get("buyer_phone") or "",
    }
