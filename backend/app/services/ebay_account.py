"""
eBay Account API integration for fetching seller business policies.

Retrieves fulfillment, payment, and return policies from the user's eBay
account and persists them locally as JSON so we don't hit the API on every
page load. A manual refresh re-fetches from eBay.
"""

from __future__ import annotations

import asyncio
import time

import httpx

from app.config import settings
from app.services.cache_store import JsonCacheFile
from app.services.ebay_auth import get_user_token, require_user_token
from app.services.ebay_constants import (
    MARKETPLACE_ID,
)
from app.services.ebay_constants import (
    base_url as _base_url,
)
from app.services.ebay_constants import (
    headers as _headers,
)
from app.services.listing_location import ListingSetupError, item_location

DEFAULT_LOCATION_KEY = "cardlister-default"
LOCATION_ZIP_MISSING = (
    "Add your ZIP code under Settings → Listings → Item location first, then create the eBay location again."
)


def _policies_file() -> JsonCacheFile:
    env = "sandbox" if settings.ebay_use_sandbox else "production"
    return JsonCacheFile(f"ebay_policies_{env}.json", indent=2)


_POLICY_META = {
    "fulfillment_policy": ("fulfillmentPolicies", "fulfillmentPolicyId"),
    "payment_policy": ("paymentPolicies", "paymentPolicyId"),
    "return_policy": ("returnPolicies", "returnPolicyId"),
}


async def _fetch_policy_list(
    client: httpx.AsyncClient,
    token: str,
    policy_type: str,
) -> list[dict]:
    """Fetch a single policy type from the eBay Account API.

    policy_type is one of: fulfillment_policy, payment_policy, return_policy
    """
    url = f"{_base_url()}/sell/account/v1/{policy_type}?marketplace_id={MARKETPLACE_ID}"
    resp = await client.get(url, headers=_headers(token), timeout=15.0)

    if resp.status_code != 200:
        raise RuntimeError(f"Failed to fetch {policy_type}: {resp.status_code} {resp.text}")

    data = resp.json()
    list_key, id_key = _POLICY_META[policy_type]
    policies = data.get(list_key, [])

    return [
        {
            "id": p.get(id_key, ""),
            "name": p.get("name", "Unnamed"),
            "description": p.get("description", ""),
        }
        for p in policies
    ]


async def _fetch_inventory_locations(
    client: httpx.AsyncClient,
    token: str,
) -> list[dict]:
    """Fetch inventory locations from the eBay Inventory API."""
    url = f"{_base_url()}/sell/inventory/v1/location"
    resp = await client.get(url, headers=_headers(token), timeout=15.0)

    if resp.status_code != 200:
        return []

    data = resp.json()
    locations = data.get("locations", [])

    result = []
    for loc in locations:
        key = loc.get("merchantLocationKey", "")
        name = loc.get("name") or key
        addr = loc.get("location", {}).get("address", {})
        parts = [addr.get("city"), addr.get("stateOrProvince"), addr.get("country")]
        description = ", ".join(p for p in parts if p)
        result.append({"id": key, "name": name, "description": description})

    return result


async def fetch_all_policies(token: str) -> dict:
    """Fetch all business policy types and inventory locations from eBay."""
    async with httpx.AsyncClient() as client:
        fulfillment, payment, returns, locations = await asyncio.gather(
            _fetch_policy_list(client, token, "fulfillment_policy"),
            _fetch_policy_list(client, token, "payment_policy"),
            _fetch_policy_list(client, token, "return_policy"),
            _fetch_inventory_locations(client, token),
        )

    return {
        "fulfillment_policies": fulfillment,
        "payment_policies": payment,
        "return_policies": returns,
        "inventory_locations": locations,
    }


def _save_policies(policies: dict) -> None:
    _policies_file().save({"fetched_at": time.time(), **policies})


def _load_policies() -> dict | None:
    return _policies_file().load()


async def get_policies() -> dict | None:
    """Return cached policies, or None if none have been fetched yet."""
    data = await asyncio.to_thread(_load_policies)
    if not data:
        return None
    return {
        "fulfillment_policies": data.get("fulfillment_policies", []),
        "payment_policies": data.get("payment_policies", []),
        "return_policies": data.get("return_policies", []),
        "inventory_locations": data.get("inventory_locations", []),
        "fetched_at": data.get("fetched_at"),
    }


async def refresh_policies() -> dict:
    """Re-fetch policies from eBay and persist them. Returns the fresh data."""
    token = await get_user_token()
    if not token:
        raise RuntimeError("Not connected to eBay. Please connect in Settings.")

    policies = await fetch_all_policies(token)
    await asyncio.to_thread(_save_policies, policies)

    return {
        **policies,
        "fetched_at": time.time(),
    }


def clear_policies() -> None:
    """Remove persisted policies (e.g. on disconnect)."""
    _policies_file().delete()


def _location_address(city_state: str, postal_code: str) -> dict[str, str]:
    address = {"postalCode": postal_code, "country": "US"}
    city, _, state = city_state.partition(",")
    if city.strip():
        address["city"] = city.strip()
    if state.strip():
        address["stateOrProvince"] = state.strip()
    return address


def _ebay_error(resp: httpx.Response) -> str:
    try:
        errors = resp.json().get("errors") or []
        message = errors[0].get("longMessage") or errors[0].get("message")
    except (ValueError, AttributeError, IndexError):
        message = ""
    return message or f"eBay answered {resp.status_code}"


async def create_default_location(city_state: str, postal_code: str) -> dict:
    city_state, postal_code = await asyncio.to_thread(item_location, city_state, postal_code)
    if not postal_code:
        raise ListingSetupError(LOCATION_ZIP_MISSING)
    token = await require_user_token()
    body = {
        "location": {"address": _location_address(city_state, postal_code)},
        "locationTypes": ["WAREHOUSE"],
        "merchantLocationStatus": "ENABLED",
        "name": "Card Lister",
    }
    url = f"{_base_url()}/sell/inventory/v1/location/{DEFAULT_LOCATION_KEY}"
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, headers=_headers(token), json=body, timeout=15.0)
    if resp.status_code not in (200, 201, 204, 409):
        raise RuntimeError(f"eBay could not create your inventory location: {_ebay_error(resp)}")
    policies = await refresh_policies()
    return {**policies, "merchant_location_key": DEFAULT_LOCATION_KEY}
