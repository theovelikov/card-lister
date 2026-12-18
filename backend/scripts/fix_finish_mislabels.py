#!/usr/bin/env python3
"""Fix live eBay listings whose finish label contradicts the card's front scan.

The audit ``data/finish_label_audit.csv`` (produced by
``scripts/audit_finish_labels.py``) lists listings whose stored finish label the
pattern estimator confidently contradicts — e.g. an "Energy Symbol Reverse Holo"
whose scan shows a Poke Ball watermark. This script turns each contradiction into
one of three concrete repairs and, only under ``--apply --production``, executes
them through the app's own eBay + inventory pathways.

Per-row decision (see the module-level ``_bucket`` docstring):

  * REVISE in place  — the flagged copy is alone on its listing, or every sibling
    copy on the listing ALSO scans to the same target finish (the whole listing
    is mislabeled the same way). We rewrite title + Finish aspect + price on the
    existing listing.
  * MOVE to existing — a pooled listing whose siblings scan to the current label
    (or abstain) and another live listing already exists for this card + target
    finish. We repoint the copy (source qty -1, target qty +1).
  * MOVE to new      — same as MOVE-existing but no target listing exists yet, so
    one is published for the copy.

SAFETY
------
  * Default run (no flags) is a READ-ONLY dry-run: it prints the full plan and
    touches nothing (no DB writes, no eBay calls).
  * Standalone scripts default to SANDBOX. ``--production`` targets the real eBay
    account; ``--apply`` performs writes and is REFUSED without ``--production``.
  * Apply is idempotent: a row whose inventory finish already equals its target
    is skipped.
  * The two Dratini rows that share source listing 206000000101 both move OUT;
    source requantify is grouped per listing and run once, so the source loses
    both copies in a single revise.

Usage (from backend/):
    .venv/bin/python -m scripts.fix_finish_mislabels                    # dry-run (sandbox)
    .venv/bin/python -m scripts.fix_finish_mislabels --production       # dry-run vs real data
    .venv/bin/python -m scripts.fix_finish_mislabels --only Box6-24-75  # one row
    .venv/bin/python -m scripts.fix_finish_mislabels --limit 3          # first 3 rows
    .venv/bin/python -m scripts.fix_finish_mislabels --apply --production  # EXECUTE (real account)
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import app.db.inventory_db  # noqa: F401  (resolves settings_db circular import)
from app.config import DATA_DIR, settings

AUDIT_CSV = BACKEND_DIR / "data" / "finish_label_audit.csv"
UPLOADS = DATA_DIR / "uploads"

# Buckets.
REVISE = "REVISE"
MOVE_EXISTING = "MOVE_EXISTING"
MOVE_NEW = "MOVE_NEW"

# Row dispositions.
OK = "ok"
SKIP = "skip"
NEEDS_MANUAL = "NEEDS_MANUAL"


# ---------------------------------------------------------------------------
# Session-store card lookup (copied verbatim from
# scripts/build_finish_pattern_dataset.py so the two stay in lock-step).
# ---------------------------------------------------------------------------


def card_for_slot(location: str) -> dict | None:
    """$.result.top_match.card JSON for the slot's session card, or None."""
    from app.services import scan_preview_index

    ref = scan_preview_index.lookup(location)
    if ref is None:
        return None
    session_id, card_id = ref
    try:
        with sqlite3.connect(f"file:{scan_preview_index._DB_PATH}?mode=ro", uri=True) as conn:
            row = conn.execute(
                """
                SELECT json_extract(c.value, '$.result.top_match.card')
                FROM session_store s, json_each(s.data, '$.cards') c
                WHERE s.id = ? AND json_extract(c.value, '$.id') = ?
                LIMIT 1
                """,
                (session_id, card_id),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row or not row[0]:
        return None
    try:
        return json.loads(row[0])
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Read-only helpers
# ---------------------------------------------------------------------------


def _latest_inventory_row(location: str) -> dict | None:
    """The latest inventory row for a storage_location (highest id wins)."""
    with sqlite3.connect(f"file:{DATA_DIR / 'inventory.db'}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM inventory WHERE storage_location = ? ORDER BY id DESC LIMIT 1",
            (location,),
        ).fetchone()
    return dict(row) if row else None


def _available_sibling_locations(ebay_item_id: str, exclude_location: str) -> list[str]:
    """Distinct available storage_locations sharing a listing, minus the flagged one."""
    with sqlite3.connect(f"file:{DATA_DIR / 'inventory.db'}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT DISTINCT storage_location FROM inventory "
            "WHERE ebay_item_id = ? AND status = 'available' AND storage_location != ?",
            (ebay_item_id, exclude_location),
        ).fetchall()
    # 'Missing SKU' is a shared no-scan sentinel — it can never confirm a finish,
    # so it only ever counts as a non-naming sibling; keep it in the list so the
    # "every sibling names the target" test correctly fails when one is present.
    return [r["storage_location"] for r in rows]


def _resolve_card_from_db(card_id: str | None):
    """Fresh Card (with tcgplayer_prices_json) from cards.db by id, or None."""
    if not card_id:
        return None
    from app.db.database import get_connection
    from app.models.card import Card

    conn = get_connection()
    try:
        crow = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
    finally:
        conn.close()
    if not crow:
        return None
    try:
        return Card.from_row(dict(crow))
    except Exception:
        return None


def _sibling_names_target(location: str, target_finish: str) -> bool:
    """True when ``location``'s front scan confidently resolves to ``target_finish``.

    Mirrors ``audit_finish_labels.py`` exactly: derive the card's candidate
    finishes, split them with ``_classify_candidates``, then read the pattern with
    ``_resolve_pattern`` over the front preview. A slot with no usable scan (no
    preview, ``data:`` URI, missing file, no identified card) can never confirm a
    finish, so it returns False.
    """
    from PIL import Image

    from app.models.card import Card
    from app.services import scan_preview_index
    from app.services.finish_estimation import (
        _classify_candidates,
        _resolve_pattern,
        get_available_finishes,
    )

    preview = scan_preview_index.get_preview(location, side="front")
    if not preview or preview.startswith("data:"):
        return False
    path = UPLOADS / preview.replace("/uploads/", "")
    if not path.exists():
        return False
    card_dict = card_for_slot(location)
    if not card_dict:
        return False
    try:
        candidates = get_available_finishes(Card.model_validate(card_dict))
    except Exception:
        return False
    emittable, exotic_reverses = _classify_candidates(candidates)
    holo_exotics = [c for c in candidates if c not in emittable and c not in exotic_reverses]
    try:
        img = Image.open(path).convert("RGB")
    except OSError:
        return False
    named = _resolve_pattern(img, exotic_reverses, holo_exotics, [])
    return named == target_finish


def _every_sibling_names_target(siblings: list[str], target_finish: str) -> tuple[bool, int]:
    """Do ALL siblings scan to the target? Short-circuits on the first that doesn't.

    Returns ``(all_named, n_checked)``. An empty sibling list is vacuously True
    (the flagged copy is alone on its listing).
    """
    checked = 0
    for loc in siblings:
        checked += 1
        if not _sibling_names_target(loc, target_finish):
            return False, checked
    return True, checked


def _retitle(title: str, old_finish: str, new_finish: str) -> str | None:
    """Replace the first occurrence of ``old_finish`` in ``title`` with ``new_finish``.

    Prefers a word-boundary match (so "Holo" doesn't hit "Holographic"); falls
    back to a plain first-occurrence substring replace. Returns None when the old
    finish phrase is absent (caller then tries ``label_raw``, else NEEDS_MANUAL).
    """
    if not title or not old_finish:
        return None
    m = re.search(rf"\b{re.escape(old_finish)}\b", title)
    if m:
        return title[: m.start()] + new_finish + title[m.end() :]
    if old_finish in title:
        return title.replace(old_finish, new_finish, 1)
    return None


def _cache_item(item_id: str) -> dict:
    """The cached eBay item (live title/price/aspects) for a listing, or {}."""
    from app.services.ebay_inventory_cache import load_cache

    for it in (load_cache() or {}).get("items", []):
        if str(it.get("item_id")) == str(item_id):
            return it
    return {}


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


@dataclass
class RowPlan:
    location: str
    card_name: str
    set_id: str
    label: str
    label_raw: str
    target_finish: str  # scan_says
    row_id: int | None = None
    card_id: str | None = None
    source_item_id: str | None = None
    bucket: str | None = None
    status: str = OK
    reason: str = ""
    old_finish: str = ""
    old_title: str = ""
    new_title: str = ""
    old_price: float | None = None
    new_price: float | None = None
    price_note: str = ""
    target_item_id: str | None = None  # for MOVE buckets; "NEW" for MOVE_NEW
    target_title: str = ""
    n_siblings: int = 0
    n_siblings_checked: int = 0
    flags: list[str] = field(default_factory=list)


def _build_plan(only: str | None, limit: int | None) -> list[RowPlan]:
    from app.db.inventory_db import search_listings_by_card
    from app.db.settings_db import get_ebay_export_settings
    from app.models.card import EbayExportSettings, select_priced_variant
    from app.services.ebay_export import generate_title
    from app.services.price_enrichment import compute_listing_price

    export = EbayExportSettings(**(get_ebay_export_settings() or {}))

    audit_rows = list(csv.DictReader(AUDIT_CSV.open()))
    if only:
        audit_rows = [r for r in audit_rows if r["location"] == only]
    if limit:
        audit_rows = audit_rows[:limit]

    plans: list[RowPlan] = []
    for r in audit_rows:
        p = RowPlan(
            location=r["location"],
            card_name=r["card_name"],
            set_id=r["set_id"],
            label=r["label"],
            label_raw=r["label_raw"],
            target_finish=r["scan_says"],
        )

        inv = _latest_inventory_row(p.location)
        if inv is None:
            p.status = NEEDS_MANUAL
            p.reason = "no inventory row for this storage_location"
            plans.append(p)
            continue

        p.row_id = inv["id"]
        p.source_item_id = inv["ebay_item_id"]
        p.old_finish = inv["finish"] or ""
        condition = inv["condition"] or "NM"

        if inv["status"] != "available":
            p.status = NEEDS_MANUAL
            p.reason = f"latest inventory row is '{inv['status']}', not available"
            plans.append(p)
            continue

        # Idempotency: an already-fixed row (finish already == target) is skipped.
        if p.old_finish == p.target_finish:
            p.status = SKIP
            p.reason = "inventory finish already equals target"
            plans.append(p)
            continue

        # Resolve the identified card (for candidates + fresh prices).
        card_dict = card_for_slot(p.location)
        p.card_id = (card_dict or {}).get("id")
        card = _resolve_card_from_db(p.card_id)
        if card is None and card_dict:
            # Fall back to the session snapshot when the catalog lookup misses.
            try:
                from app.models.card import Card

                card = Card.model_validate(card_dict)
            except Exception:
                card = None
        if card is None:
            p.status = NEEDS_MANUAL
            p.reason = "could not resolve the identified card (no scan card / no catalog row)"
            plans.append(p)
            continue

        # --- Bucket: REVISE vs MOVE -------------------------------------------
        siblings = _available_sibling_locations(p.source_item_id, p.location)
        p.n_siblings = len(siblings)
        all_named, checked = _every_sibling_names_target(siblings, p.target_finish)
        p.n_siblings_checked = checked

        # Title source: prefer the LIVE eBay title (cache), else the denormalized
        # inventory title. Apply runs under --production, so the cache is live.
        cache_item = _cache_item(p.source_item_id)
        p.old_price = cache_item.get("price")
        live_title = cache_item.get("title") or inv["title"] or ""
        p.old_title = live_title

        if all_named:
            p.bucket = REVISE
        else:
            # A pooled copy that is genuinely a different finish → move it out.
            # Look for another live listing for this exact card + target finish,
            # EXCLUDING the source listing (so a copy stranded on the correct-finish
            # listing under a wrong row label still moves to a distinct home, and
            # both Dratini copies leave 206000000101).
            matches = search_listings_by_card(
                inv["card_name"] or "", inv["set_name"] or "", inv["card_number"] or "", inv["language"] or "en"
            )
            target = next(
                (
                    m
                    for m in matches
                    if (m.get("finish") or "").lower() == p.target_finish.lower()
                    and str(m.get("ebay_item_id")) != str(p.source_item_id)
                ),
                None,
            )
            if target is not None:
                p.bucket = MOVE_EXISTING
                p.target_item_id = str(target["ebay_item_id"])
                p.target_title = target.get("title") or ""
            else:
                p.bucket = MOVE_NEW
                p.target_item_id = "NEW"

        # --- Price for the target finish --------------------------------------
        variant = select_priced_variant(card.tcgplayer_prices, p.target_finish)
        if variant is not None and variant.market is not None:
            p.new_price = compute_listing_price(card, export, condition, p.target_finish)
        if p.new_price is None:
            p.new_price = p.old_price
            p.price_note = "price_unchanged (no priced variant for target finish)"
            p.flags.append("price_unchanged")
        elif p.old_price is not None and abs(p.new_price - p.old_price) < 0.005:
            p.price_note = "unchanged"
        else:
            p.price_note = "changed"

        # --- Title for the row ------------------------------------------------
        if p.bucket == REVISE:
            new_title = _retitle(p.old_title, p.label, p.target_finish)
            if new_title is None and p.label_raw and p.label_raw != p.label:
                new_title = _retitle(p.old_title, p.label_raw, p.target_finish)
            if new_title is None:
                p.status = NEEDS_MANUAL
                p.reason = (
                    f"finish phrase not found in title (tried {p.label!r}"
                    + (f" and {p.label_raw!r}" if p.label_raw != p.label else "")
                    + ") — cannot retitle safely"
                )
            else:
                p.new_title = new_title
        elif p.bucket == MOVE_EXISTING:
            # The copy inherits the target listing's existing (correct) title.
            p.new_title = p.target_title or "(target listing title)"
        else:  # MOVE_NEW
            p.new_title = generate_title(
                card, p.target_finish, export.title_template, condition, inv["language"] or "en"
            )

        plans.append(p)

    return plans


# ---------------------------------------------------------------------------
# Dry-run printing
# ---------------------------------------------------------------------------


def _fmt_price(v: float | None) -> str:
    return f"${v:.2f}" if isinstance(v, (int, float)) else "?"


def _print_plan(plans: list[RowPlan]) -> None:
    print("\n" + "=" * 100)
    print("PLAN")
    print("=" * 100)
    for p in plans:
        head = f"{p.location}  |  {p.card_name} ({p.set_id})  |  row_id={p.row_id}  listing={p.source_item_id}"
        print(f"\n{head}")
        if p.status == SKIP:
            print(f"    SKIP — {p.reason}")
            continue
        if p.status == NEEDS_MANUAL:
            print(f"    NEEDS_MANUAL — {p.reason}")
            # Still surface what we know so the user can act.
            print(f"      finish : {p.old_finish!r} -> {p.target_finish!r}")
            if p.old_title:
                print(f"      title  : {p.old_title!r}")
            continue

        sib = (
            "alone on listing"
            if p.n_siblings == 0
            else f"{p.n_siblings} sibling(s), checked {p.n_siblings_checked} before deciding"
        )
        print(f"    bucket : {p.bucket}   ({sib})")
        print(f"    finish : {p.old_finish!r} -> {p.target_finish!r}")
        print(f"    title  : {p.old_title!r}")
        print(f"          -> {p.new_title!r}")
        price_line = f"    price  : {_fmt_price(p.old_price)} -> {_fmt_price(p.new_price)}"
        if p.price_note:
            price_line += f"   [{p.price_note}]"
        print(price_line)
        if p.bucket == MOVE_EXISTING:
            print(f"    move   : listing {p.source_item_id} (qty -1)  ->  listing {p.target_item_id} (qty +1)")
        elif p.bucket == MOVE_NEW:
            print(f"    move   : listing {p.source_item_id} (qty -1)  ->  NEW listing (qty 1)")

    _print_source_requantify(plans)
    _print_summary(plans)


def _print_source_requantify(plans: list[RowPlan]) -> None:
    """Show how many copies leave each source listing (grouped, so a shared
    source that loses two copies is requantified once)."""
    leaving: dict[str, int] = {}
    for p in plans:
        if p.status == OK and p.bucket in (MOVE_EXISTING, MOVE_NEW) and p.source_item_id:
            leaving[p.source_item_id] = leaving.get(p.source_item_id, 0) + 1
    if not leaving:
        return
    print("\n" + "-" * 100)
    print("SOURCE LISTING REQUANTIFY (grouped per listing — applied once each)")
    print("-" * 100)
    from app.db.inventory_db import count_available_for_listing

    for iid, n in sorted(leaving.items()):
        cur = count_available_for_listing(iid)
        print(f"    {iid}: {cur} available -> {cur - n} after {n} copy(ies) move out")


def _print_summary(plans: list[RowPlan]) -> None:
    revise = sum(1 for p in plans if p.status == OK and p.bucket == REVISE)
    move = sum(1 for p in plans if p.status == OK and p.bucket in (MOVE_EXISTING, MOVE_NEW))
    move_existing = sum(1 for p in plans if p.status == OK and p.bucket == MOVE_EXISTING)
    move_new = sum(1 for p in plans if p.status == OK and p.bucket == MOVE_NEW)
    skipped = sum(1 for p in plans if p.status == SKIP)
    manual = sum(1 for p in plans if p.status == NEEDS_MANUAL)
    print("\n" + "=" * 100)
    print("SUMMARY")
    print("=" * 100)
    print(f"    revise      : {revise}")
    print(f"    move        : {move}  (existing={move_existing}, new={move_new})")
    print(f"    skipped     : {skipped}")
    print(f"    needs-manual: {manual}")
    print(f"    total rows  : {len(plans)}")


# ---------------------------------------------------------------------------
# Apply (only under --apply --production)
# ---------------------------------------------------------------------------


def _revise_item_specifics(item_id: str, card, finish: str, sku: str) -> dict[str, str]:
    """Full item-specifics for a REVISE: the listing's cached aspects with Finish
    updated (ReviseItem replaces the whole ItemSpecifics block, so we must resend
    everything), falling back to a freshly built aspect set."""
    from app.services.ebay_export import build_aspects

    cached = _cache_item(item_id)
    aspects = dict(cached.get("aspects") or {})
    if aspects:
        aspects["Finish"] = finish
        return aspects
    raw = build_aspects(card, finish, sku)
    return {k: v[0] for k, v in raw.items() if v}


def _set_inventory_finish_title(row_ids: list[int], finish: str, title: str | None) -> None:
    """Direct-SQL update of finish (and optional title) on inventory rows."""
    from datetime import UTC, datetime

    from app.db.inventory_db import get_inventory_db

    if not row_ids:
        return
    now = datetime.now(UTC).isoformat()
    sets = ["finish = ?"]
    params: list = [finish]
    if title is not None:
        sets.append("title = ?")
        params.append(title)
    sets.append("updated_at = ?")
    params.append(now)
    placeholders = ",".join("?" for _ in row_ids)
    with get_inventory_db() as conn:
        conn.execute(f"UPDATE inventory SET {', '.join(sets)} WHERE id IN ({placeholders})", [*params, *row_ids])


async def _apply(plans: list[RowPlan]) -> None:
    from app.db.inventory_db import (
        attach_rows_to_listing,
        count_available_for_listing,
        location_exists,
        mark_rows_ended,
        unend_rows,
        update_rows_item_id,
    )
    from app.models.card import EbayExportSettings, EbayListingItem
    from app.routers.inventory.locations import (
        _collect_images,
        _load_export_settings,
        _requantify_source_listings,
    )
    from app.services.ebay_inventory import bulk_publish
    from app.services.ebay_trading_api import revise_listing

    actionable = [p for p in plans if p.status == OK]
    results = {"revised": 0, "moved": 0, "errors": 0}

    # -- REVISE ------------------------------------------------------------
    for p in [p for p in actionable if p.bucket == REVISE]:
        card = _resolve_card_from_db(p.card_id)
        sku = "" if p.location == "Missing SKU" else p.location
        specifics = _revise_item_specifics(p.source_item_id, card, p.target_finish, sku)
        try:
            res = await revise_listing(p.source_item_id, title=p.new_title, price=p.new_price, item_specifics=specifics)
        except Exception as e:
            print(f"  ERR revise {p.location} ({p.source_item_id}) — {e}")
            results["errors"] += 1
            continue
        if res.get("status") != "revised":
            print(f"  ERR revise {p.location} ({p.source_item_id}) — {res.get('error', 'unknown')}")
            results["errors"] += 1
            continue
        _set_inventory_finish_title([p.row_id], p.target_finish, p.new_title)
        results["revised"] += 1
        print(f"  OK  revise {p.location} -> {p.target_finish} @ {_fmt_price(p.new_price)}")

    # -- MOVE (DB detach/repoint/new-listing first; requantify grouped) -----
    affected_sources: set[str] = set()
    targets_to_requantify: set[str] = set()

    for p in [p for p in actionable if p.bucket == MOVE_EXISTING]:
        if p.location != "Missing SKU" and location_exists(p.target_item_id, p.location):
            print(f"  ERR move {p.location} — already exists on target {p.target_item_id}; skipped")
            results["errors"] += 1
            continue
        update_rows_item_id([p.row_id], p.target_item_id)
        _set_inventory_finish_title([p.row_id], p.target_finish, p.new_title if p.target_title else None)
        affected_sources.add(p.source_item_id)
        targets_to_requantify.add(p.target_item_id)
        results["moved"] += 1
        print(f"  OK  move {p.location} -> existing {p.target_item_id}")

    settings_obj: EbayExportSettings | None = None
    for p in [p for p in actionable if p.bucket == MOVE_NEW]:
        if settings_obj is None:
            settings_obj = _load_export_settings()
        card = _resolve_card_from_db(p.card_id)
        inv = _latest_inventory_row(p.location) or {}
        images = _collect_images([inv], card)
        if not images:
            print(f"  ERR move-new {p.location} — no image available; skipped")
            results["errors"] += 1
            continue
        # Detach from source FIRST so bulk_publish can't revise the source instead.
        if mark_rows_ended([p.row_id]) < 1:
            print(f"  ERR move-new {p.location} — row no longer available; skipped")
            results["errors"] += 1
            continue
        custom_label = None if p.location == "Missing SKU" else p.location
        item = EbayListingItem(
            card=card,
            condition=inv.get("condition") or "NM",
            finish=p.target_finish,
            price=p.new_price,
            quantity=1,
            custom_label=custom_label,
            custom_title=p.new_title,
            image_urls=images,
        )
        try:
            pub = await bulk_publish(
                [item], settings_obj, inv.get("language") or "en", dedupe_existing=False, record_inventory=False
            )
        except Exception as e:
            unend_rows([p.row_id])
            print(f"  ERR move-new {p.location} — publish failed ({e}); row restored")
            results["errors"] += 1
            continue
        pub_results = pub.get("results") or []
        primary = next(
            (r for r in pub_results if r.get("status") == "published"), pub_results[0] if pub_results else {}
        )
        new_id = primary.get("listing_id")
        if primary.get("status") != "published" or not new_id or str(new_id) == str(p.source_item_id):
            unend_rows([p.row_id])
            print(f"  ERR move-new {p.location} — no new listing id ({primary.get('error')}); row restored")
            results["errors"] += 1
            continue
        attach_rows_to_listing([p.row_id], new_id, title=primary.get("title") or p.new_title, finish=p.target_finish)
        affected_sources.add(p.source_item_id)
        results["moved"] += 1
        print(f"  OK  move {p.location} -> NEW listing {new_id}")

    # Requantify each affected SOURCE once (a shared source loses all its copies
    # in one revise), then each TARGET once.
    if affected_sources:
        counts = {iid: count_available_for_listing(iid) for iid in affected_sources}
        source_updates = await _requantify_source_listings(counts)
        for u in source_updates:
            print(f"  source requantify {u['item_id']} -> {u.get('new_quantity')} ({u.get('ebay')})")
    for tid in targets_to_requantify:
        qty = count_available_for_listing(tid)
        try:
            res = await revise_listing(tid, quantity=qty)
            print(f"  target requantify {tid} -> {qty} ({res.get('status')})")
        except Exception as e:
            print(f"  ERR target requantify {tid} — {e}")
            results["errors"] += 1

    print("\n" + "=" * 100)
    print("APPLY RESULTS")
    print("=" * 100)
    print(f"    revised: {results['revised']}   moved: {results['moved']}   errors: {results['errors']}")


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="execute the plan (requires --production)")
    ap.add_argument("--production", action="store_true", help="target the REAL eBay account (default: sandbox)")
    ap.add_argument("--limit", type=int, default=None, help="process only the first N audit rows")
    ap.add_argument("--only", type=str, default=None, help="process only this storage_location")
    args = ap.parse_args()

    # Standalone scripts default to SANDBOX; --production flips to the real account.
    settings.ebay_use_sandbox = not args.production
    env = "SANDBOX" if settings.ebay_use_sandbox else "PRODUCTION (real account)"
    print(f"[env] targeting {env}  (ebay_use_sandbox={settings.ebay_use_sandbox})")

    if not AUDIT_CSV.exists():
        print(f"Audit CSV not found: {AUDIT_CSV}")
        sys.exit(1)

    if args.apply and not args.production:
        print("\nRefusing to --apply against SANDBOX: these are live production listings.")
        print("Re-run with '--apply --production' to touch the real account.")
        sys.exit(2)

    print(f"[plan] building from {AUDIT_CSV.name} ...")
    plans = _build_plan(args.only, args.limit)
    _print_plan(plans)

    if not args.apply:
        print("\nDry run — nothing was changed. Re-run with '--apply --production' to execute.")
        return

    print("\n" + "=" * 100)
    print("APPLYING (--apply --production)")
    print("=" * 100)
    asyncio.run(_apply(plans))


if __name__ == "__main__":
    main()
