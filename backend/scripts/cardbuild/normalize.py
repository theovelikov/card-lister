"""Card-number and product-name normalization helpers.

Extracted verbatim from scripts/build_card_db.py (which re-exports them) and
scripts/verify_card_coverage.py so other scripts can share them.
"""

import re

# Sets where card numbers should NOT be normalized (keep /total suffix)
# because the DB stores them that way to avoid collisions.
KEEP_FULL_NUMBER_SETS = {"mcap"}


def normalize_card_number(raw_number: str, set_id: str | None = None) -> str:
    """Normalize a raw card number to match DB format.

    Rules:
    - Strip the /total suffix (e.g. "175/217" -> "175") unless the set
      keeps full numbers (like MCAP).
    - For pure-digit numbers, strip leading zeros (e.g. "065" -> "65").
    - For alphanumeric prefixed numbers (e.g. "TG01", "RC1"), keep as-is
      after stripping the /total suffix.
    """
    if set_id and set_id in KEEP_FULL_NUMBER_SETS:
        return raw_number.strip()

    number = raw_number.split("/")[0].strip()
    if number.isdigit():
        number = str(int(number))  # "003" -> "3"
    return number


def _normalize_card_number(raw_number: str) -> str:
    """Normalize a raw TCGCSV card number: strip /total suffix and leading zeros."""
    return normalize_card_number(raw_number)


def _clean_product_name(name: str, number: str) -> str:
    """Strip the trailing ' - 003' style suffix from TCGCSV product names."""
    cleaned = name
    # Strip variant/promo parentheticals — they may follow the number suffix,
    # e.g. "Ceruledge - 098/193 (Cosmos Holo)", "Hop's Dubwool (Best Buy Exclusive)"
    cleaned = re.sub(r"\s*\([^)]*[Hh]olo[^)]*\)", "", cleaned)
    # "(Stamped)" plus set-branded stamps: "(Pitch Black Stamped)", "(Patch Black Stamp)" typo
    cleaned = re.sub(r"\s*\([^)]*\bStamp(?:ed)?\b[^)]*\)", "", cleaned, flags=re.IGNORECASE)
    # "[Staff]" promo tag only — bracketed text can be a real name part (e.g. "Unown [A]")
    cleaned = re.sub(r"\s*\[Staff\]", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\s*\([^)]*(?:Exclusive|Promo|General Mills|Premium Collection|Gold Bordered|Movie|E3|30th Celebration)[^)]*\)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    # Then strip " - NNN", " - NNN/NNN" or 30th Celebration's " - R/RGB" suffix
    cleaned = re.sub(r"\s*-\s*(?:\d+(?:/\d+)?|[RGB]/RGB)\s*$", "", cleaned)
    return cleaned.strip()
