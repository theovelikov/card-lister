"""Card Kingdom buylist CSV export for English Magic cards."""

from __future__ import annotations

import csv
import io
from collections import OrderedDict

from app.models.card import EbayListingItem

CSV_HEADERS = ["Title", "Edition", "Foil", "Qty"]
MAX_ROWS = 500
MAX_CARDS = 5000


def effective_language(item: EbayListingItem, fallback: str = "en") -> str:
    """The language this physical copy is, per-item override winning over the card."""
    return (item.language or item.card.language or fallback or "en").lower()


def is_english(item: EbayListingItem, fallback: str = "en") -> bool:
    """Whether Card Kingdom would buy this copy at all -- their buylist is English-only."""
    return effective_language(item, fallback) == "en"


def _is_foil(finish: str) -> bool:
    """Map the app's MTG finish vocabulary to Card Kingdom's boolean field."""
    return finish.strip().lower() in {"foil", "etched"}


def export_csv(items: list[EbayListingItem], language: str = "en") -> str:
    """Generate a CSV accepted by Card Kingdom's buylist import tool.

    Card Kingdom cannot represent collector number, condition, or etched foil.
    Repeated copies of the same exact app card/finish are combined, while
    distinct printings remain separate even when their four output fields are
    identical so the importer can ask the user to resolve each printing.

    Card Kingdom's buylist is English-only, so foreign printings are dropped
    rather than raised on: a single Japanese card in a 250-card stack must not
    cost the other 249 their export. The preflight is where the user sees
    them: :func:`app.services.cardkingdom_buylist.validate` lists each one as a
    skipped row rather than dropping it silently.
    """
    rows: OrderedDict[tuple[str, bool], dict[str, str | int]] = OrderedDict()
    dropped: list[str] = []

    for item in items:
        card = item.card
        if card.game != "mtg":
            raise ValueError("Card Kingdom CSV export only supports Magic cards.")

        if not is_english(item, language):
            dropped.append(card.display_name)
            continue

        if item.quantity <= 0:
            raise ValueError(
                f"{card.display_name} has an invalid quantity ({item.quantity}); quantities must be positive."
            )

        foil = _is_foil(item.finish)
        key = (card.id, foil)
        if key in rows:
            rows[key]["Qty"] = int(rows[key]["Qty"]) + item.quantity
        else:
            rows[key] = {
                "Title": card.buylist_name,
                "Edition": card.display_set_name,
                "Foil": "TRUE" if foil else "FALSE",
                "Qty": item.quantity,
            }

    if not rows:
        if dropped:
            raise ValueError(
                f"Card Kingdom only accepts English cards, and all {len(dropped)} of these are foreign printings."
            )
        raise ValueError("No cards are available to export.")
    if len(rows) > MAX_ROWS:
        raise ValueError(f"Card Kingdom accepts at most {MAX_ROWS} rows; this export has {len(rows)}.")

    total_cards = sum(int(row["Qty"]) for row in rows.values())
    if total_cards > MAX_CARDS:
        raise ValueError(f"Card Kingdom accepts at most {MAX_CARDS} cards; this export has {total_cards}.")

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_HEADERS, extrasaction="ignore")
    writer.writerows(rows.values())
    return output.getvalue()
