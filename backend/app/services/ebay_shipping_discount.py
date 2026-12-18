"""eBay combined-shipping discount profiles and fulfillment-policy attachment.

A flat shipping discount profile with EachAdditionalAmount=$0.00 makes a
multi-listing cart checkout charge shipping once per order instead of once per
listing. The profile lives on the seller account (Trading API
Get/SetShippingDiscountProfiles) and takes effect when referenced from the
fulfillment policy's domestic shipping option (Sell Account API).
"""

from __future__ import annotations

import copy
from xml.etree import ElementTree

import httpx

from app.services.ebay_constants import base_url, headers
from app.services.ebay_trading_xml import (
    EBAY_XML_NS,
    parse_ack,
    trading_post,
    xml_escape,
)


def build_get_discount_profiles_xml() -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<GetShippingDiscountProfilesRequest xmlns="urn:ebay:apis:eBLBaseComponents"/>'
    )


def build_set_discount_profile_xml(name: str, combined_duration: str = "Days_30") -> str:
    # DiscountName picks the account-wide flat-discount model; setting it may
    # replace existing flat profiles that use a different model.
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<SetShippingDiscountProfilesRequest xmlns="urn:ebay:apis:eBLBaseComponents">'
        "<CurrencyID>USD</CurrencyID>"
        f"<CombinedDuration>{xml_escape(combined_duration)}</CombinedDuration>"
        "<ModifyActionCode>Add</ModifyActionCode>"
        "<FlatShippingDiscount>"
        "<DiscountName>EachAdditionalAmount</DiscountName>"
        "<DiscountProfile>"
        f"<DiscountProfileName>{xml_escape(name)}</DiscountProfileName>"
        '<EachAdditionalAmount currencyID="USD">0.00</EachAdditionalAmount>'
        "</DiscountProfile>"
        "</FlatShippingDiscount>"
        "</SetShippingDiscountProfilesRequest>"
    )


def parse_flat_discount_profiles(resp_text: str) -> dict:
    """Parse GetShippingDiscountProfilesResponse into a plain dict."""
    root = ElementTree.fromstring(resp_text)
    ns = f"{{{EBAY_XML_NS}}}"

    def _float_or_none(text: str | None) -> float | None:
        try:
            return float(text) if text is not None else None
        except ValueError:
            return None

    profiles = []
    for prof in root.findall(f".//{ns}FlatShippingDiscount/{ns}DiscountProfile"):
        profiles.append(
            {
                "id": prof.findtext(f"{ns}DiscountProfileID") or "",
                "name": prof.findtext(f"{ns}DiscountProfileName") or "",
                "each_additional": _float_or_none(prof.findtext(f"{ns}EachAdditionalAmount")),
                "each_additional_off": _float_or_none(prof.findtext(f"{ns}EachAdditionalAmountOff")),
                "each_additional_percent_off": _float_or_none(prof.findtext(f"{ns}EachAdditionalPercentOff")),
            }
        )
    return {
        "currency": root.findtext(f".//{ns}CurrencyID") or "",
        "combined_duration": root.findtext(f".//{ns}CombinedDuration") or "",
        "flat_profiles": profiles,
    }


def find_zero_additional_profile(profiles: list[dict], base_shipping_cost: float | None = None) -> dict | None:
    """First flat profile that ships each additional item free.

    Qualifies either via the set-price model (EachAdditionalAmount == 0) or the
    amount-off model when the discount covers the full base shipping cost
    (EachAdditionalAmountOff >= base cost, e.g. $1.00 off a $1.00 charge).
    """
    for prof in profiles:
        if prof.get("each_additional") == 0.0:
            return prof
        if prof.get("each_additional_percent_off") == 100.0:
            return prof
        off = prof.get("each_additional_off")
        if off is not None and base_shipping_cost is not None and off >= base_shipping_cost:
            return prof
    return None


def apply_discount_to_policy(policy: dict, discount_profile_id: str) -> dict:
    """Return a PUT-ready copy of a fulfillment policy with the flat discount
    profile attached to its DOMESTIC shipping option.

    Raises ValueError if the policy has no domestic shipping option.
    """
    body = copy.deepcopy(policy)
    body.pop("fulfillmentPolicyId", None)
    domestic = [opt for opt in body.get("shippingOptions", []) if opt.get("optionType") == "DOMESTIC"]
    if not domestic:
        raise ValueError("Fulfillment policy has no DOMESTIC shipping option")
    for opt in domestic:
        opt["shippingDiscountProfileId"] = discount_profile_id
    return body


async def get_flat_discount_profiles(client: httpx.AsyncClient, token: str) -> dict:
    resp = await trading_post(client, token, "GetShippingDiscountProfiles", build_get_discount_profiles_xml())
    if resp.status_code != 200:
        raise RuntimeError(f"GetShippingDiscountProfiles HTTP {resp.status_code}")
    ok, err = parse_ack(resp.text)
    if not ok:
        raise RuntimeError(f"GetShippingDiscountProfiles failed: {err}")
    return parse_flat_discount_profiles(resp.text)


async def create_flat_discount_profile(
    client: httpx.AsyncClient,
    token: str,
    name: str,
    combined_duration: str = "Days_30",
) -> None:
    """Create a $0-each-additional flat discount profile. The response does not
    reliably include the new profile id — re-fetch profiles to obtain it."""
    resp = await trading_post(
        client,
        token,
        "SetShippingDiscountProfiles",
        build_set_discount_profile_xml(name, combined_duration),
    )
    if resp.status_code != 200:
        raise RuntimeError(f"SetShippingDiscountProfiles HTTP {resp.status_code}")
    ok, err = parse_ack(resp.text)
    if not ok:
        raise RuntimeError(f"SetShippingDiscountProfiles failed: {err}")


async def get_fulfillment_policy(client: httpx.AsyncClient, token: str, policy_id: str) -> dict:
    resp = await client.get(
        f"{base_url()}/sell/account/v1/fulfillment_policy/{policy_id}",
        headers=headers(token),
        timeout=15.0,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"GET fulfillment_policy/{policy_id} HTTP {resp.status_code}: {resp.text[:300]}")
    return resp.json()


async def set_policy_discount_profile(
    client: httpx.AsyncClient,
    token: str,
    policy_id: str,
    policy: dict,
    discount_profile_id: str,
) -> dict:
    """PUT the full fulfillment policy back with the discount profile attached."""
    body = apply_discount_to_policy(policy, discount_profile_id)
    resp = await client.put(
        f"{base_url()}/sell/account/v1/fulfillment_policy/{policy_id}",
        headers=headers(token),
        json=body,
        timeout=15.0,
    )
    if resp.status_code not in (200, 204):
        raise RuntimeError(f"PUT fulfillment_policy/{policy_id} HTTP {resp.status_code}: {resp.text[:500]}")
    return body
