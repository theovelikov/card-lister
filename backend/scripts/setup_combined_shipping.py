"""Set up combined shipping so a multi-listing order charges shipping ONCE.

Creates (or reuses) a flat shipping discount profile with $0.00 for each
additional item and attaches it to the fulfillment policy used by all listings.
Result: a cart of N different listings charges $1 total shipping, not $1 x N.

Usage:
    # Dry run (show current state + planned changes):
    python scripts/setup_combined_shipping.py

    # Apply to eBay:
    python scripts/setup_combined_shipping.py --execute

    # Audit options:
    python scripts/setup_combined_shipping.py --no-audit
    python scripts/setup_combined_shipping.py --audit-sample 100
    python scripts/setup_combined_shipping.py --audit-all
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# Load persisted eBay mode (sandbox vs production) — must happen before any imports
from app.config import load_persisted_settings

load_persisted_settings()

import httpx

from app.db import inventory_db  # noqa: F401 — must initialize before settings_db (circular import)
from app.db.settings_db import get_ebay_export_settings
from app.services.ebay_auth import get_user_token
from app.services.ebay_inventory_cache import load_cache
from app.services.ebay_shipping_discount import (
    apply_discount_to_policy,
    build_set_discount_profile_xml,
    create_flat_discount_profile,
    find_zero_additional_profile,
    get_flat_discount_profiles,
    get_fulfillment_policy,
    set_policy_discount_profile,
)
from app.services.ebay_trading_xml import EBAY_XML_NS, parse_ack, trading_post

DEFAULT_PROFILE_NAME = "Combined order $0 additional"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="apply changes to eBay (default: dry run)")
    parser.add_argument("--profile-name", default=DEFAULT_PROFILE_NAME)
    parser.add_argument("--combined-duration", default="Days_30")
    parser.add_argument("--no-audit", action="store_true", help="skip the listing audit")
    parser.add_argument("--audit-sample", type=int, default=50, help="number of listings to spot-check")
    parser.add_argument("--audit-all", action="store_true", help="audit every cached listing (slow)")
    return parser.parse_args()


def _describe_policy(policy: dict) -> None:
    print(f"  Policy: {policy.get('name', '?')} ({policy.get('fulfillmentPolicyId', '?')})")
    for opt in policy.get("shippingOptions", []):
        services = opt.get("shippingServices") or []
        first = services[0] if services else {}
        cost = (first.get("shippingCost") or {}).get("value", "?")
        print(
            f"    {opt.get('optionType', '?'):<13s} costType={opt.get('costType', '?')} "
            f"service={first.get('shippingServiceCode', '?')} cost=${cost} "
            f"discountProfileId={opt.get('shippingDiscountProfileId') or 'none'}"
        )


def _domestic_discount_id(policy: dict) -> str | None:
    for opt in policy.get("shippingOptions", []):
        if opt.get("optionType") == "DOMESTIC":
            # eBay returns "0" when no profile is attached
            profile_id = opt.get("shippingDiscountProfileId")
            return profile_id if profile_id and profile_id != "0" else None
    return None


def _domestic_base_cost(policy: dict) -> float | None:
    for opt in policy.get("shippingOptions", []):
        if opt.get("optionType") == "DOMESTIC":
            for svc in opt.get("shippingServices") or []:
                value = (svc.get("shippingCost") or {}).get("value")
                if value is not None:
                    try:
                        return float(value)
                    except ValueError:
                        return None
    return None


def _build_audit_get_item_xml(item_id: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<GetItemRequest xmlns="urn:ebay:apis:eBLBaseComponents">'
        f"<ItemID>{item_id}</ItemID>"
        "<OutputSelector>ItemID</OutputSelector>"
        "<OutputSelector>Item.SellerProfiles</OutputSelector>"
        "<OutputSelector>Item.ShippingDetails</OutputSelector>"
        "</GetItemRequest>"
    )


async def _audit_one(client: httpx.AsyncClient, token: str, item: dict, policy_id: str) -> dict:
    from xml.etree import ElementTree

    item_id = item.get("item_id", "")
    result = {"item_id": item_id, "sku": item.get("sku", ""), "title": item.get("title", "")}
    try:
        resp = await trading_post(client, token, "GetItem", _build_audit_get_item_xml(item_id))
        ok, err = parse_ack(resp.text) if resp.status_code == 200 else (False, f"HTTP {resp.status_code}")
        if not ok:
            result["status"] = "ERROR"
            result["detail"] = err
            return result
        ns = f"{{{EBAY_XML_NS}}}"
        root = ElementTree.fromstring(resp.text)
        profile_id = root.findtext(f".//{ns}SellerShippingProfile/{ns}ShippingProfileID")
        if profile_id == policy_id:
            result["status"] = "OK"
        elif profile_id:
            profile_name = root.findtext(f".//{ns}SellerShippingProfile/{ns}ShippingProfileName") or "?"
            result["status"] = "MISMATCHED POLICY"
            result["detail"] = f"uses policy {profile_id} ({profile_name})"
        else:
            cost = root.findtext(f".//{ns}ShippingServiceOptions/{ns}ShippingServiceCost") or "?"
            result["status"] = "INLINE SHIPPING"
            result["detail"] = f"no shipping policy; inline cost ${cost}"
    except Exception as exc:
        result["status"] = "ERROR"
        result["detail"] = str(exc)
    return result


async def run_audit(client: httpx.AsyncClient, token: str, policy_id: str, args: argparse.Namespace) -> None:
    cache = load_cache()
    items = (cache or {}).get("items") or []
    if not items:
        print("\nAudit skipped: no cached inventory (data/ebay_inventory_cache_*.json).")
        return

    targets = items if args.audit_all else items[: args.audit_sample]
    print(f"\nAuditing {len(targets)} of {len(items)} cached listings for shipping policy usage...")

    sem = asyncio.Semaphore(5)
    results: list[dict] = []

    async def _worker(item: dict) -> None:
        async with sem:
            results.append(await _audit_one(client, token, item, policy_id))
            if len(results) % 20 == 0:
                print(f"  ...{len(results)}/{len(targets)}")
                await asyncio.sleep(1)

    await asyncio.gather(*(_worker(it) for it in targets))

    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    bad = [r for r in results if r["status"] != "OK"]
    if bad:
        print(f"\n{'ITEM ID':<14s} {'SKU':<14s} {'STATUS':<18s} DETAIL")
        print("-" * 90)
        for r in bad:
            title = r["title"][:30]
            print(f"{r['item_id']:<14s} {r['sku']:<14s} {r['status']:<18s} {r.get('detail', '')}  [{title}]")
    print(f"\nAudit summary: {counts}")
    if bad:
        print("No automatic revision performed — review the list above.")
    else:
        print("All audited listings use the fulfillment policy — covered by this fix.")


async def run(args: argparse.Namespace) -> int:
    export_settings = get_ebay_export_settings()
    policy_id = (export_settings or {}).get("fulfillment_policy_id")
    if not policy_id:
        print("ERROR: no fulfillment_policy_id in ebay_export_settings — configure eBay policies in Settings first.")
        return 1

    token = await get_user_token()
    if not token:
        print("ERROR: Not connected to eBay. Please connect in Settings.")
        return 1

    async with httpx.AsyncClient() as client:
        # --- BEFORE state ---
        print("=== BEFORE ===")
        profiles = await get_flat_discount_profiles(client, token)
        print(f"  Combined payment period: {profiles['combined_duration'] or 'not set'}")
        if profiles["flat_profiles"]:
            for p in profiles["flat_profiles"]:
                if p["each_additional_off"] is not None:
                    rule = f"${p['each_additional_off']} OFF each additional"
                else:
                    rule = f"each additional costs ${p['each_additional']}"
                print(f"  Flat discount profile: id={p['id']} name={p['name']!r} ({rule})")
        else:
            print("  Flat discount profiles: none")

        policy = await get_fulfillment_policy(client, token, policy_id)
        _describe_policy(policy)

        base_cost = _domestic_base_cost(policy)
        existing = find_zero_additional_profile(profiles["flat_profiles"], base_cost)
        attached_id = _domestic_discount_id(policy)
        if existing and attached_id == existing["id"]:
            print("\nAlready configured — domestic shipping option uses the $0-additional flat rule.")
            if not args.no_audit:
                await run_audit(client, token, policy_id, args)
            return 0

        # --- Step 1: ensure discount profile ---
        if existing:
            discount_id = existing["id"]
            print(f"\nReusing existing $0-additional profile: id={discount_id} name={existing['name']!r}")
        elif not args.execute:
            discount_id = "<new-profile-id>"
            print("\nWould create flat discount profile via SetShippingDiscountProfiles:")
            print(f"  {build_set_discount_profile_xml(args.profile_name, args.combined_duration)}")
        else:
            print(f"\nCreating flat discount profile {args.profile_name!r}...")
            await create_flat_discount_profile(client, token, args.profile_name, args.combined_duration)
            profiles = await get_flat_discount_profiles(client, token)
            created = find_zero_additional_profile(profiles["flat_profiles"], base_cost)
            if not created:
                print("ERROR: profile created but not found on re-fetch — aborting before policy update.")
                return 1
            discount_id = created["id"]
            print(f"  Created: id={discount_id}")

        # --- Step 2: attach to fulfillment policy ---
        if not args.execute:
            body = apply_discount_to_policy(policy, discount_id)
            print(
                f"\nWould PUT fulfillment policy {policy_id} with "
                f"shippingOptions[DOMESTIC].shippingDiscountProfileId: {attached_id or 'none'} -> {discount_id}"
            )
            print(json.dumps(body, indent=2)[:2000])
            print("\nDRY RUN — no changes made. Run with --execute to apply.")
        else:
            print(f"\nUpdating fulfillment policy {policy_id}...")
            await set_policy_discount_profile(client, token, policy_id, policy, discount_id)
            after = await get_fulfillment_policy(client, token, policy_id)
            print("=== AFTER ===")
            _describe_policy(after)
            if _domestic_discount_id(after) != discount_id:
                print("ERROR: policy updated but shippingDiscountProfileId did not round-trip — check Seller Hub.")
                return 1
            print(
                f"\nDone: orders combining multiple listings now charge shipping once "
                f"(profile {discount_id} on policy {policy_id})."
            )

        if not args.no_audit:
            await run_audit(client, token, policy_id, args)

    return 0


def main() -> None:
    args = parse_args()
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
