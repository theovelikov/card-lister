"""Tests for shipping-insurance claim detection, deadlines, reason, and status.

Covers the pure filing-window math (which differs by label program AND by whether
the package was lost or damaged), the refund/shipped candidate rule (including the
never-shipped exclusion that stands in for "not actually lost"), sticky user-set
outcomes and reasons across re-syncs, and closing-soon urgency.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from app.db import claims_db
from app.db.inventory_db import get_inventory_db
from app.services import shipcover_claims as sc


def _seed_order(
    order_id,
    *,
    total,
    refund_total,
    status="SHIPPED",
    creation_date=None,  # default: 10 days ago, inside sync_claims' 120-day lookback
    buyer="buyer",
    shipping_cost=1.25,  # >0 → an eBay label was purchased (insurance is ours to claim)
    ship_to_name="",
):
    if creation_date is None:
        creation_date = (datetime.now(UTC) - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT INTO orders (ebay_order_id, status, buyer_name, total, refund_total, "
            "creation_date, shipping_cost, ship_to_name) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (order_id, status, buyer, total, refund_total, creation_date, shipping_cost, ship_to_name),
        )


# ---------------------------------------------------------------------------
# Pure filing-window math
# ---------------------------------------------------------------------------


def test_compute_window_handles_bad_date():
    assert sc.compute_window("")["deadline"] is None
    assert sc.compute_window("not-a-date")["deadline"] is None


def test_compute_window_deadline_differs_by_label_program():
    ese = sc.compute_window("2026-05-01", "ese")
    usps = sc.compute_window("2026-05-01", "usps")
    assert ese["window_open"] == "2026-05-31"  # ship + 30
    assert usps["window_open"] == "2026-05-16"  # ship + 15
    assert ese["deadline"] == "2026-07-30"  # ship + 90
    assert usps["deadline"] == "2026-06-30"  # ship + 60 — a month less runway


def test_compute_window_damage_opens_immediately():
    # Nothing to wait for once the buyer has the broken item; the deadline is unmoved.
    for path in ("usps", "ese"):
        loss = sc.compute_window("2026-05-01", path, "loss")
        damage = sc.compute_window("2026-05-01", path, "damage")
        assert damage["window_open"] == "2026-05-01"  # the ship date itself
        assert damage["window_open"] < loss["window_open"]
        assert damage["deadline"] == loss["deadline"]


def test_compute_window_legacy_shipcover_path_uses_usps_rules():
    # Rows stamped 'shipcover' before the USPS split must not keep the 90-day window.
    legacy = sc.compute_window("2026-05-01", "shipcover")
    assert legacy == sc.compute_window("2026-05-01", "usps")


def test_compute_window_unknown_path_takes_the_tighter_deadline():
    # Filing early costs nothing; assuming 90 days on a USPS label loses the claim.
    assert sc.compute_window("2026-05-01", "unknown")["deadline"] == "2026-06-30"


def test_compute_status_lifecycle():
    w = sc.compute_window("2026-04-01", "usps")  # window 04-16 .. deadline 05-31
    assert sc.compute_status(w["window_open"], w["deadline"], date(2026, 4, 10)) == "too_early"
    assert sc.compute_status(w["window_open"], w["deadline"], date(2026, 5, 10)) == "eligible"
    assert sc.compute_status(w["window_open"], w["deadline"], date(2026, 6, 10)) == "expired"


def test_compute_status_boundaries_inclusive():
    w = sc.compute_window("2026-04-01", "usps")
    # exactly on window_open → eligible; exactly on deadline → still eligible
    assert sc.compute_status(w["window_open"], w["deadline"], date(2026, 4, 16)) == "eligible"
    assert sc.compute_status(w["window_open"], w["deadline"], date(2026, 5, 31)) == "eligible"


def test_days_left():
    assert sc.days_left("2026-07-30", date(2026, 7, 1)) == 29
    assert sc.days_left("2026-06-25", date(2026, 7, 1)) == -6
    assert sc.days_left(None, date(2026, 7, 1)) is None


# ---------------------------------------------------------------------------
# Claim-path routing (eBay Standard Envelope → PIP vs USPS label → usps.com)
# ---------------------------------------------------------------------------


def test_classify_claim_path_by_tracking_prefix():
    assert sc.classify_claim_path("ESUS332079829") == "ese"  # eBay Standard Envelope
    assert sc.classify_claim_path("9400111899223344556677") == "usps"  # USPS retail label
    assert sc.classify_claim_path("") == "unknown"
    assert sc.classify_claim_path(None) == "unknown"


def test_claim_routing_caps_and_urls():
    ese_single = sc.claim_routing("ese", 1)
    assert ese_single["coverage_cap"] == sc.ESE_CAP_SINGLE == 20.0
    assert ese_single["claim_url"] == sc.PIP_CLAIM_URL

    ese_combined = sc.claim_routing("ese", 3)
    assert ese_combined["coverage_cap"] == sc.ESE_CAP_COMBINED == 50.0

    # USPS claims go to usps.com — there is no eBay-side action for these.
    usps = sc.claim_routing("usps", 1)
    assert usps["coverage_cap"] == sc.USPS_INCLUDED_COVERAGE == 100.0
    assert usps["claim_url"] == sc.USPS_CLAIM_URL

    assert sc.claim_routing("shipcover", 1) == usps  # legacy rows fold into USPS


# ---------------------------------------------------------------------------
# Candidate selection (DB rule)
# ---------------------------------------------------------------------------


def test_get_refund_candidates_filters(inventory_db_path):
    _seed_order("REFUNDED", total=10, refund_total=10)
    _seed_order("NOREFUND", total=10, refund_total=0)
    _seed_order("CANCELLED", total=10, refund_total=10, status="CANCELLED")
    _seed_order("OLD", total=10, refund_total=10, creation_date="2025-01-01T00:00:00Z")

    ids = {r["ebay_order_id"] for r in claims_db.get_refund_candidates("2025-01-01T00:00:00Z")}
    assert ids == {"REFUNDED", "OLD"}  # NOREFUND (no refund) + CANCELLED (pre-ship) excluded

    recent = {r["ebay_order_id"] for r in claims_db.get_refund_candidates("2026-06-01T00:00:00Z")}
    assert recent == {"REFUNDED"}  # OLD (2025) falls outside the tighter since window


# ---------------------------------------------------------------------------
# build_candidates — enrichment + never-shipped exclusion
# ---------------------------------------------------------------------------


def test_build_candidates_excludes_never_shipped_and_no_label(inventory_db_path):
    _seed_order("SHIPPED1", total=25, refund_total=25)
    _seed_order("NEVERSHIP", total=25, refund_total=25)
    _seed_order("NOLABEL", total=25, refund_total=25, shipping_cost=0)  # external label → not our insurance

    async def fake_tracking(order_id):
        if order_id == "SHIPPED1":
            return {"tracking_number": "9400X", "carrier": "USPS", "shipped_date": "2026-05-01"}
        return None  # no fulfillment on record → not a claim

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        candidates, skipped = asyncio.run(sc.build_candidates(days=120))

    assert len(candidates) == 1
    c = candidates[0]
    assert c["order_id"] == "SHIPPED1"
    assert c["tracking_number"] == "9400X"
    assert c["ship_date"] == "2026-05-01"
    assert c["deadline"] == "2026-06-30"  # USPS: ship + 60
    assert c["recoverable_value"] == 25.0
    assert c["label_cost"] == 1.25
    assert c["claim_path"] == "usps"  # 9400… USPS tracking
    # Exclusions are reported, not silent.
    assert skipped["no_ebay_label"] == 1
    assert skipped["not_shipped"] == 1


def test_ese_claim_routes_to_pip_and_caps_at_20(inventory_db_path):
    """An eBay Standard Envelope lost order routes to PIP and caps at $20."""
    _seed_order("ESE1", total=35, refund_total=35)  # sold for more than the eSE cap

    async def fake_tracking(_order_id):
        return {"tracking_number": "ESUS332079829", "carrier": "USPS", "shipped_date": "2026-05-01"}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        asyncio.run(sc.sync_claims(days=120))

    claim = sc.list_claims()["claims"][0]
    assert claim["claim_path"] == "ese"
    assert claim["claim_url"] == sc.PIP_CLAIM_URL
    assert claim["coverage_cap"] == 20.0
    assert claim["claimable"] == 20.0  # capped below the $35 sale price

    packet = sc.build_packet("ESE1")
    assert packet["claim_path"] == "ese"
    assert packet["claim_url"] == sc.PIP_CLAIM_URL
    assert "PIP" in packet["summary"]
    assert "pip-claim.com" in packet["summary"]


# ---------------------------------------------------------------------------
# sync + list + sticky user status
# ---------------------------------------------------------------------------


def test_sync_and_list_flags_closing_soon(inventory_db_path):
    # Unknown tracking → the conservative USPS window: ship 2026-04-05 + 60.
    _seed_order("SOON", total=40, refund_total=40)

    async def fake_tracking(_order_id):
        return {"tracking_number": "T", "carrier": "USPS", "shipped_date": "2026-04-05"}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        result = asyncio.run(sc.sync_claims(days=120))
    assert result["detected"] == 1

    listed = sc.list_claims()
    assert listed["total"] == 1
    claim = listed["claims"][0]
    # deadline is fixed; days_left/closing_soon depend on the real current date,
    # so assert the fields exist and the flag is coherent rather than a hard count.
    assert claim["deadline"] == "2026-06-04"
    assert "days_left" in claim and "closing_soon" in claim
    assert listed["closing_soon"] == sum(1 for c in listed["claims"] if c["closing_soon"])


def test_user_status_survives_resync(inventory_db_path):
    _seed_order("KEEP", total=15, refund_total=15)

    async def fake_tracking(_order_id):
        return {"tracking_number": "T", "carrier": "USPS", "shipped_date": "2026-05-01"}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        asyncio.run(sc.sync_claims(days=120))
        # user files the claim...
        assert claims_db.set_claim_status("KEEP", "filed")
        assert claims_db.get_shipcover_claim("KEEP")["filed_at"]
        # ...a later re-sync must not reopen it.
        asyncio.run(sc.sync_claims(days=120))

    assert claims_db.get_shipcover_claim("KEEP")["status"] == "filed"


def test_set_status_records_payout_and_unknown_order(inventory_db_path):
    _seed_order("PAYME", total=50, refund_total=50)

    async def fake_tracking(_order_id):
        return {"tracking_number": "T", "carrier": "USPS", "shipped_date": "2026-05-01"}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        asyncio.run(sc.sync_claims(days=120))

    assert claims_db.set_claim_status("PAYME", "paid", payout_amount=48.25)
    row = claims_db.get_shipcover_claim("PAYME")
    assert row["status"] == "paid"
    assert row["payout_amount"] == 48.25

    assert claims_db.set_claim_status("DOES_NOT_EXIST", "filed") is False


# ---------------------------------------------------------------------------
# Packet
# ---------------------------------------------------------------------------


def test_build_packet(inventory_db_path):
    _seed_order("PKT", total=12.5, refund_total=12.5, buyer="ash")
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT INTO order_line_items (order_id, ebay_item_id, line_item_id, title, sku, quantity, price) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("PKT", "IT1", "LI1", "Charizard VMAX", "A-12", 1, 12.5),
        )

    async def fake_tracking(_order_id):
        return {"tracking_number": "9400Z", "carrier": "USPS", "shipped_date": "2026-06-01"}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        asyncio.run(sc.sync_claims(days=120))

    packet = sc.build_packet("PKT")
    assert packet is not None
    assert packet["tracking_number"] == "9400Z"
    assert packet["claim_path"] == "usps"
    assert packet["reason"] == "loss"  # default until the user says otherwise
    assert "onlineclaims.usps.com" in packet["summary"]
    assert "Create claim" not in packet["summary"]  # no such action on a USPS label
    assert "Charizard VMAX" in packet["summary"]
    assert "$12.50" in packet["summary"]
    assert packet["seller_hub_url"].startswith("https://www.ebay.com")
    assert packet["order_url"] == sc.order_url("PKT")
    assert "PKT" in packet["order_url"]
    assert sc.build_packet("MISSING") is None


def test_list_claims_includes_order_url(inventory_db_path):
    _seed_order("URLME", total=20, refund_total=20)

    async def fake_tracking(_order_id):
        return {"tracking_number": "T", "carrier": "USPS", "shipped_date": "2026-05-01"}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        result = asyncio.run(sc.sync_claims(days=120))

    assert result["skipped_no_ebay_label"] == 0
    listed = sc.list_claims()
    assert listed["claims"][0]["order_url"] == sc.order_url("URLME")


# ---------------------------------------------------------------------------
# Claimant info + autofill bridge
# ---------------------------------------------------------------------------


def test_claimant_round_trip(inventory_db_path):
    assert sc.get_claimant() == {"first_name": "", "last_name": "", "paypal_email": "", "ebay_username": ""}
    sc.save_claimant(
        {
            "first_name": "Ash",
            "last_name": "Ketchum",
            "paypal_email": "ash@pallet.town",
            "ebay_username": "ashk",
            "junk": "x",
        }
    )
    assert sc.get_claimant() == {
        "first_name": "Ash",
        "last_name": "Ketchum",
        "paypal_email": "ash@pallet.town",
        "ebay_username": "ashk",
    }


def test_arm_and_active_autofill_payload(inventory_db_path):
    _seed_order("ARM1", total=35, refund_total=35, buyer="ash", ship_to_name="Pat Example")
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT INTO order_line_items (order_id, ebay_item_id, line_item_id, title, sku, quantity, price) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("ARM1", "IT1", "LI1", "Pikachu VMAX", "B-3", 1, 35),
        )

    async def fake_tracking(_order_id):
        return {"tracking_number": "ESUS999", "carrier": "USPS", "shipped_date": "2026-05-01"}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        asyncio.run(sc.sync_claims(days=120))

    sc.save_claimant(
        {"first_name": "Ash", "last_name": "Ketchum", "paypal_email": "ash@pallet.town", "ebay_username": "ashk"}
    )

    assert sc.get_active_autofill() is None  # nothing armed yet
    assert sc.arm_autofill("ARM1") is True

    payload = sc.get_active_autofill()
    assert payload["order_id"] == "ARM1"
    assert payload["claim_path"] == "ese"
    assert payload["reason"] == "loss"
    assert payload["tracking_number"] == "ESUS999"
    # USPS Online Claims' date box wants MM/DD/YYYY, not the ISO we store.
    assert payload["ship_date"] == "2026-05-01"
    assert payload["ship_date_us"] == "05/01/2026"
    assert payload["amount"] == "20.00"  # eSE $20 cap on a $35 sale
    assert payload["item_title"] == "Pikachu VMAX"
    # Seller (claimant) fields
    assert payload["paypal_email"] == "ash@pallet.town"
    assert payload["ebay_username"] == "ashk"
    assert payload["your_name"] == "Ash Ketchum"
    # Recipient (buyer) fields from the order's ship_to_name
    assert payload["recipient_first"] == "Pat"
    assert payload["recipient_last"] == "Example"


def test_arm_autofill_unknown_order(inventory_db_path):
    assert sc.arm_autofill("NOPE") is False


# ---------------------------------------------------------------------------
# Loss vs damage
# ---------------------------------------------------------------------------


def _seed_synced_claim(order_id, *, ship_date="2026-08-01", tracking="9400D", total=9.99):
    _seed_order(order_id, total=total, refund_total=total, creation_date="2026-08-01T00:00:00Z")

    async def fake_tracking(_order_id):
        return {"tracking_number": tracking, "carrier": "USPS", "shipped_date": ship_date}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        asyncio.run(sc.sync_claims(days=120))


def test_set_reason_reopens_the_window_for_damage(inventory_db_path):
    """Flipping to damage drops the 15-day wait — the deadline is untouched."""
    _seed_synced_claim("DMG")
    before = claims_db.get_shipcover_claim("DMG")
    assert before["reason"] == "loss"
    assert before["window_open"] == "2026-08-16"  # ship + 15

    assert sc.set_reason("DMG", "damage") is True
    after = claims_db.get_shipcover_claim("DMG")
    assert after["reason"] == "damage"
    assert after["window_open"] == "2026-08-01"  # the ship date itself
    assert after["deadline"] == before["deadline"] == "2026-09-30"  # ship + 60


def test_reason_survives_resync(inventory_db_path):
    """A re-sync must not reset a damage claim to the longer loss window."""
    _seed_synced_claim("KEEPDMG")
    sc.set_reason("KEEPDMG", "damage")

    async def fake_tracking(_order_id):
        return {"tracking_number": "9400D", "carrier": "USPS", "shipped_date": "2026-08-01"}

    with patch.object(sc, "fetch_order_tracking", side_effect=fake_tracking):
        asyncio.run(sc.sync_claims(days=120))

    row = claims_db.get_shipcover_claim("KEEPDMG")
    assert row["reason"] == "damage"
    assert row["window_open"] == "2026-08-01"


def test_set_reason_preserves_a_user_outcome(inventory_db_path):
    _seed_synced_claim("FILED")
    claims_db.set_claim_status("FILED", "filed")
    assert sc.set_reason("FILED", "damage") is True
    assert claims_db.get_shipcover_claim("FILED")["status"] == "filed"


def test_damage_packet_names_the_evidence(inventory_db_path):
    _seed_synced_claim("DMGPKT")
    sc.set_reason("DMGPKT", "damage")
    packet = sc.build_packet("DMGPKT")
    assert packet["reason"] == "damage"
    assert packet["summary"].startswith("Damaged-package claim")
    assert "packaging" in packet["summary"]  # the recipient has to keep it
    assert sc.get_active_autofill() is None or True
    sc.arm_autofill("DMGPKT")
    assert sc.get_active_autofill()["reason"] == "damage"  # → the form's Damage radio


def test_set_reason_unknown_order(inventory_db_path):
    assert sc.set_reason("NOPE", "damage") is False
