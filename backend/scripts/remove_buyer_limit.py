"""Remove quantityLimitPerBuyer from all active eBay listings.

Usage:
    # Dry run (preview count):
    python scripts/remove_buyer_limit.py

    # Actually submit to eBay:
    python scripts/remove_buyer_limit.py --execute
"""

import asyncio
import sys
from pathlib import Path
from urllib.parse import quote

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.config import load_persisted_settings

load_persisted_settings()

import httpx

from app.services.ebay_auth import get_user_token
from app.services.ebay_constants import base_url
from app.services.ebay_constants import headers as api_headers
from app.services.ebay_inventory_cache import load_cache


async def run(execute: bool, resume_after: str | None = None) -> None:
    token = await get_user_token()
    if not token:
        print("ERROR: Not connected to eBay. Please connect in Settings first.")
        return

    cached = load_cache()
    if not cached or not cached.get("items"):
        print("ERROR: No inventory cache found. Sync inventory from eBay first.")
        return

    skus = sorted({item["sku"] for item in cached["items"] if item.get("sku")})
    if resume_after:
        try:
            idx = skus.index(resume_after)
            skus = skus[idx + 1 :]
            print(f"Resuming after SKU '{resume_after}', {len(skus)} SKUs remaining\n")
        except ValueError:
            print(f"WARNING: resume SKU '{resume_after}' not found, processing all")
    print(f"{len(skus)} SKUs to process\n", flush=True)

    if not execute:
        print("DRY RUN — no changes made. Run with --execute to submit to eBay.")
        return

    success = 0
    errors = 0
    skipped = 0

    async with httpx.AsyncClient() as client:
        for i, sku in enumerate(skus):
            if i > 0 and i % 500 == 0:
                token = await get_user_token()

            try:
                resp = await asyncio.wait_for(
                    client.get(
                        f"{base_url()}/sell/inventory/v1/offer?sku={quote(sku, safe='')}",
                        headers=api_headers(token),
                        timeout=30.0,
                    ),
                    timeout=45.0,
                )
            except Exception:
                errors += 1
                print(f"  FAIL GET: {sku} (timeout)", flush=True)
                continue
            if resp.status_code != 200:
                skipped += 1
                continue

            offers = resp.json().get("offers", [])
            for offer in offers:
                offer_id = offer["offerId"]
                offer["quantityLimitPerBuyer"] = 0
                for field in ("offerId", "status", "listing", "sku"):
                    offer.pop(field, None)
                try:
                    r = await asyncio.wait_for(
                        client.put(
                            f"{base_url()}/sell/inventory/v1/offer/{offer_id}",
                            headers=api_headers(token),
                            json=offer,
                            timeout=30.0,
                        ),
                        timeout=45.0,
                    )
                    if r.status_code in (200, 204):
                        success += 1
                    elif r.status_code == 401:
                        token = await get_user_token()
                        if token:
                            r2 = await asyncio.wait_for(
                                client.put(
                                    f"{base_url()}/sell/inventory/v1/offer/{offer_id}",
                                    headers=api_headers(token),
                                    json=offer,
                                    timeout=30.0,
                                ),
                                timeout=45.0,
                            )
                            if r2.status_code in (200, 204):
                                success += 1
                            else:
                                print(f"  FAIL: {offer_id} ({r2.status_code})", flush=True)
                                errors += 1
                    else:
                        print(f"  FAIL: {offer_id} ({r.status_code})", flush=True)
                        errors += 1
                except Exception:
                    print(f"  FAIL: {offer_id} (timeout)", flush=True)
                    errors += 1

            if (i + 1) % 50 == 0:
                print(f"  ...processed {i + 1}/{len(skus)} SKUs ({success} updated, {errors} errors)", flush=True)
                await asyncio.sleep(0.5)

    print(f"\nDone: {success} updated, {errors} errors, {skipped} skipped")


def main():
    execute = "--execute" in sys.argv
    resume_after = None
    for i, arg in enumerate(sys.argv):
        if arg == "--resume-after" and i + 1 < len(sys.argv):
            resume_after = sys.argv[i + 1]
    asyncio.run(run(execute, resume_after))


if __name__ == "__main__":
    main()
