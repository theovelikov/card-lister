from app.config import settings

EBAY_CATEGORY_CCG_SINGLES = "183454"
EBAY_API_BASE = "https://api.ebay.com"
EBAY_SANDBOX_BASE = "https://api.sandbox.ebay.com"
# The Finances API lives on its own host (apiz, note the z) in production.
EBAY_APIZ_BASE = "https://apiz.ebay.com"
EBAY_SANDBOX_APIZ_BASE = "https://apiz.sandbox.ebay.com"
MARKETPLACE_ID = "EBAY_US"


def base_url() -> str:
    return EBAY_SANDBOX_BASE if settings.ebay_use_sandbox else EBAY_API_BASE


def apiz_base_url() -> str:
    return EBAY_SANDBOX_APIZ_BASE if settings.ebay_use_sandbox else EBAY_APIZ_BASE


def headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Content-Language": "en-US",
        "X-EBAY-C-MARKETPLACE-ID": MARKETPLACE_ID,
    }


# eBay ConditionID values (post-2023 TCG overhaul: all ungraded = 4000)
CONDITION_MAP: dict[str, int] = {
    "NM": 4000,
    "LP": 4000,
    "MP": 4000,
    "HP": 4000,
    "DMG": 4000,
    "Graded": 2750,
}

# eBay human-readable condition labels
EBAY_CONDITION_LABEL: dict[str, str] = {
    "NM": "Near Mint or Better",
    "LP": "Good",
    "MP": "Acceptable",
    "HP": "Acceptable",
    "DMG": "Acceptable",
}

# Inventory API condition descriptor values (descriptor name "40001").
# eBay's CCG ungraded condition scale has only FOUR tiers (Near Mint or Better / Excellent /
# Very Good / Poor) — there is no "Damaged". So DMG legitimately collapses onto Poor (400017),
# the same value as HP. This round-trip is therefore LOSSY: a DMG card written to eBay reads
# back as HP via CONDITION_DESCRIPTOR_TO_CODE. The local inventory DB (which stores the
# seller-assigned NM/LP/MP/HP/DMG) is the authoritative source for the HP-vs-DMG distinction;
# audits must not "correct" a title from the descriptor alone. See price_audit.actual_condition.
UNGRADED_CARD_CONDITION_MAP: dict[str, str] = {
    "NM": "400010",
    "LP": "400015",
    "MP": "400016",
    "HP": "400017",
    "DMG": "400017",
}

# Reverse: descriptor value → condition code. Lossy by necessity — 400017 maps back to HP
# only; DMG cannot be recovered from the descriptor (see note above).
CONDITION_DESCRIPTOR_TO_CODE: dict[str, str] = {
    "400010": "NM",
    "400015": "LP",
    "400016": "MP",
    "400017": "HP",
}
