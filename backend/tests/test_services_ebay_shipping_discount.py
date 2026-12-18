"""Tests for ebay_shipping_discount pure helpers (XML build/parse, policy shaping)."""

import pytest

from app.services.ebay_shipping_discount import (
    apply_discount_to_policy,
    build_set_discount_profile_xml,
    find_zero_additional_profile,
    parse_flat_discount_profiles,
)

# Amount-off model: $1.00 OFF each additional item (real account shape)
GET_PROFILES_AMOUNT_OFF_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<GetShippingDiscountProfilesResponse xmlns="urn:ebay:apis:eBLBaseComponents">
  <Ack>Success</Ack>
  <CurrencyID>USD</CurrencyID>
  <CombinedDuration>Days_30</CombinedDuration>
  <FlatShippingDiscount>
    <DiscountName>EachAdditionalAmountOff</DiscountName>
    <DiscountProfile>
      <DiscountProfileID>1400000024</DiscountProfileID>
      <DiscountProfileName>Cheaper</DiscountProfileName>
      <EachAdditionalAmountOff>1.0</EachAdditionalAmountOff>
    </DiscountProfile>
  </FlatShippingDiscount>
</GetShippingDiscountProfilesResponse>"""

GET_PROFILES_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<GetShippingDiscountProfilesResponse xmlns="urn:ebay:apis:eBLBaseComponents">
  <Ack>Success</Ack>
  <CurrencyID>USD</CurrencyID>
  <CombinedDuration>Days_30</CombinedDuration>
  <FlatShippingDiscount>
    <DiscountName>EachAdditionalAmount</DiscountName>
    <DiscountProfile>
      <DiscountProfileID>1111</DiscountProfileID>
      <DiscountProfileName>Half off extras</DiscountProfileName>
      <EachAdditionalAmount currencyID="USD">0.5</EachAdditionalAmount>
    </DiscountProfile>
    <DiscountProfile>
      <DiscountProfileID>2222</DiscountProfileID>
      <DiscountProfileName>Combined order $0 additional</DiscountProfileName>
      <EachAdditionalAmount currencyID="USD">0.0</EachAdditionalAmount>
    </DiscountProfile>
  </FlatShippingDiscount>
</GetShippingDiscountProfilesResponse>"""

GET_PROFILES_PERCENT_OFF_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<GetShippingDiscountProfilesResponse xmlns="urn:ebay:apis:eBLBaseComponents">
  <Ack>Success</Ack>
  <CurrencyID>USD</CurrencyID>
  <CombinedDuration>Days_30</CombinedDuration>
  <FlatShippingDiscount>
    <DiscountName>EachAdditionalPercentOff</DiscountName>
    <DiscountProfile>
      <DiscountProfileID>1400000014</DiscountProfileID>
      <DiscountProfileName>Cheaper</DiscountProfileName>
      <EachAdditionalPercentOff>100.0</EachAdditionalPercentOff>
    </DiscountProfile>
  </FlatShippingDiscount>
</GetShippingDiscountProfilesResponse>"""


def test_build_set_discount_profile_xml():
    xml = build_set_discount_profile_xml("Cards & more", "Days_14")
    assert "<ModifyActionCode>Add</ModifyActionCode>" in xml
    assert '<EachAdditionalAmount currencyID="USD">0.00</EachAdditionalAmount>' in xml
    assert "<DiscountProfileName>Cards &amp; more</DiscountProfileName>" in xml
    assert "<CombinedDuration>Days_14</CombinedDuration>" in xml


def test_parse_flat_discount_profiles():
    parsed = parse_flat_discount_profiles(GET_PROFILES_RESPONSE)
    assert parsed["currency"] == "USD"
    assert parsed["combined_duration"] == "Days_30"
    assert parsed["flat_profiles"] == [
        {
            "id": "1111",
            "name": "Half off extras",
            "each_additional": 0.5,
            "each_additional_off": None,
            "each_additional_percent_off": None,
        },
        {
            "id": "2222",
            "name": "Combined order $0 additional",
            "each_additional": 0.0,
            "each_additional_off": None,
            "each_additional_percent_off": None,
        },
    ]


def test_parse_amount_off_model():
    parsed = parse_flat_discount_profiles(GET_PROFILES_AMOUNT_OFF_RESPONSE)
    assert parsed["flat_profiles"] == [
        {
            "id": "1400000024",
            "name": "Cheaper",
            "each_additional": None,
            "each_additional_off": 1.0,
            "each_additional_percent_off": None,
        },
    ]


def test_find_zero_additional_profile():
    parsed = parse_flat_discount_profiles(GET_PROFILES_RESPONSE)
    match = find_zero_additional_profile(parsed["flat_profiles"])
    assert match is not None and match["id"] == "2222"
    assert find_zero_additional_profile([{"id": "1", "each_additional": 0.5}]) is None
    assert find_zero_additional_profile([]) is None


def test_find_zero_additional_profile_amount_off():
    profiles = parse_flat_discount_profiles(GET_PROFILES_AMOUNT_OFF_RESPONSE)["flat_profiles"]
    # $1 off covers a $1 base charge -> effectively $0 additional
    match = find_zero_additional_profile(profiles, base_shipping_cost=1.0)
    assert match is not None and match["id"] == "1400000024"
    # $1 off does NOT cover a $2 base charge
    assert find_zero_additional_profile(profiles, base_shipping_cost=2.0) is None
    # without a known base cost, amount-off profiles can't qualify
    assert find_zero_additional_profile(profiles) is None


def test_find_zero_additional_profile_100_percent_off():
    profiles = parse_flat_discount_profiles(GET_PROFILES_PERCENT_OFF_RESPONSE)["flat_profiles"]
    assert profiles[0]["each_additional_percent_off"] == 100.0
    assert find_zero_additional_profile(profiles)["id"] == "1400000014"


def test_apply_discount_to_policy():
    policy = {
        "fulfillmentPolicyId": "280000000014",
        "name": "$1 flat",
        "shippingOptions": [
            {
                "optionType": "DOMESTIC",
                "costType": "FLAT_RATE",
                "shippingServices": [{"shippingServiceCode": "USPSFirstClass"}],
            },
            {"optionType": "INTERNATIONAL", "costType": "FLAT_RATE"},
        ],
    }
    body = apply_discount_to_policy(policy, "2222")
    assert "fulfillmentPolicyId" not in body
    assert body["shippingOptions"][0]["shippingDiscountProfileId"] == "2222"
    assert "shippingDiscountProfileId" not in body["shippingOptions"][1]
    # original untouched
    assert "shippingDiscountProfileId" not in policy["shippingOptions"][0]
    assert policy["fulfillmentPolicyId"] == "280000000014"


def test_apply_discount_to_policy_no_domestic():
    with pytest.raises(ValueError):
        apply_discount_to_policy({"shippingOptions": [{"optionType": "INTERNATIONAL"}]}, "2222")
