"""
eBay listing export: CSV File Exchange format and Inventory API client.

Generates CSV files compatible with eBay's Seller Hub bulk upload format
for Pokemon TCG card singles (Category 183454).
"""

from __future__ import annotations

import csv
import html
import io
import re
import unicodedata

from app.models.card import Card, EbayExportSettings, EbayListingItem
from app.services.ebay_constants import (
    CONDITION_MAP,
    EBAY_CATEGORY_CCG_SINGLES,
    EBAY_CONDITION_LABEL,
)
from app.services.languages import ebay_language_name, language_tag
from app.services.price_enrichment import compute_listing_price

CSV_HEADERS = [
    "Action",
    "Category",
    "Title",
    "ConditionID",
    "C:Card Condition",
    "StartPrice",
    "Quantity",
    "Format",
    "Duration",
    "C:Game",
    "C:Card Name",
    "C:Card Number",
    "C:Set",
    "C:Rarity",
    "C:Finish",
    "C:Language",
    "C:Manufacturer",
    "C:Graded",
    "C:Type",
    "C:Card Type",
    "C:HP",
    "C:Artist",
    "C:Supertype",
    "C:Series",
    "C:Custom Label",
    "Description",
    "PicURL",
    "ShippingType",
    "ShippingService",
    "ShippingServiceCost",
    "ReturnsAcceptedOption",
    "ReturnsWithinOption",
]


_EBAY_MULTI_ITEM_WORDS = re.compile(r"\b(bundle|lot|collection|set of|bulk|wholesale)\b", re.IGNORECASE)


def _strip_multi_item_words(text: str) -> str:
    """Remove words that trigger eBay's miscategorization filter for singles."""
    return re.sub(r"\s+", " ", _EBAY_MULTI_ITEM_WORDS.sub("", text)).strip()


# Language names/tags live in one table shared with the frontend — see languages.py.
# Kept as module-level aliases because several modules already import these names.
_ebay_language_name = ebay_language_name


def _build_mtg_aspects(card: Card, finish: str, sku: str, language: str) -> dict[str, list[str]]:
    """eBay item specifics for a Magic: The Gathering single (Category 183454)."""
    aspects: dict[str, list[str]] = {
        "Game": ["Magic: The Gathering"],
        "Card Name": [card.display_name],
        "Card Number": [card.display_number],
        "Set": [card.display_set_name],
        "Language": [ebay_language_name(language)],
        "Manufacturer": ["Wizards of the Coast"],
        "Finish": [finish],
        "Graded": ["No"],
    }
    if card.rarity:
        aspects["Rarity"] = [card.rarity.title()]
    if card.set_year:
        aspects["Year Manufactured"] = [card.set_year]
    if sku:
        aspects["Custom Label"] = [sku]
    if card.artist:
        aspects["Artist"] = [card.artist]
    return {k: v for k, v in aspects.items() if v and v[0]}


def build_aspects(card: Card, finish: str, sku: str = "", language: str | None = None) -> dict[str, list[str]]:
    """Build the full set of eBay item specifics/aspects from card data.

    ``language`` is the card's *resolved* language (per-card override, else
    session, else DB row). It must be passed wherever the caller knows it:
    falling back to ``card.language`` alone is how a listing ends up titled
    "[JPN]" while its Language aspect still reads English.
    """
    lang = language or card.language
    if card.game == "mtg":
        return _build_mtg_aspects(card, finish, sku, lang)

    aspects: dict[str, list[str]] = {
        "Game": ["Pokémon TCG"],
        "Card Name": [card.display_name],
        "Card Number": [card.number],
        "Set": [card.display_set_name],
        "Language": [ebay_language_name(lang)],
        "Manufacturer": ["The Pokémon Company"],
        "Finish": [finish],
        "Graded": ["No"],
    }
    if card.rarity:
        aspects["Rarity"] = [card.rarity]
    if card.set_year:
        aspects["Year Manufactured"] = [card.set_year]
    if sku:
        aspects["Custom Label"] = [sku]
    if card.types:
        aspects["Type"] = [" ".join(card.types)]
    if card.subtypes:
        aspects["Card Type"] = [" ".join(card.subtypes)]
    if card.hp:
        aspects["HP"] = [card.hp]
    if card.artist:
        aspects["Artist"] = [card.artist]
    if card.supertype:
        aspects["Supertype"] = [card.supertype]
    if card.set_series:
        aspects["Series"] = [card.set_series]
    # Drop any aspect whose value ended up empty
    return {k: v for k, v in aspects.items() if v and v[0]}


def sanitize_ebay_title(title: str) -> str:
    normalized = unicodedata.normalize("NFKD", title)
    title = normalized.encode("ascii", "ignore").decode("ascii")
    return _strip_multi_item_words(title)


_language_tag = language_tag


def _effective_language(session_lang: str, card_lang: str, override: str | None = None) -> str:
    """Resolve a card's language: explicit override > session language > DB row.

    ``override`` is the per-card language set in Review — the user looking at the
    physical card, which beats both the scan partition they happened to choose and
    whatever language the matched DB row carries.
    """
    if override:
        return override
    if session_lang != "en":
        return session_lang
    return card_lang


# Tokens shed (in order) when a title exceeds 80 chars. {brand} ("Pokemon") goes
# first — it's the least unique term and only earns a spot when there's room, so the
# card name can lead the title. {finish} is intentionally NOT here — a real finish
# (Holo/Reverse Holo) must never be dropped for length; the front-loaded template
# keeps it early, and the final hard-truncate is the only remaining safety valve.
# Otherwise lowest buyer-search value first: brand → condition → rarity → year.
_DROP_ORDER = ["{brand}", "{condition}", "{rarity}", "{year}"]

_MIN_TITLE_LENGTH = 60


def _get_suffix_candidates(card: Card) -> list[str]:
    """Build an ordered list of short, natural suffix strings from card attributes."""
    candidates: list[str] = []
    if card.types:
        candidates.append(card.types[0])
    if card.subtypes:
        candidates.append(card.subtypes[0])
    if card.artist:
        parts = card.artist.strip().split()
        candidates.append(parts[-1] if parts else card.artist)
    if card.national_pokedex_numbers:
        candidates.append(f"#{card.national_pokedex_numbers[0]}")
    return candidates


_SPECIFIC_FINISH_WORDS: set[str] = set()


def _init_specific_finish_words() -> None:
    global _SPECIFIC_FINISH_WORDS
    if _SPECIFIC_FINISH_WORDS:
        return
    from app.services.title_parsing import BALL_STAMPS, REVERSE_STAMPS

    for stamp in BALL_STAMPS + REVERSE_STAMPS:
        _SPECIFIC_FINISH_WORDS.add(stamp.lower())
    _SPECIFIC_FINISH_WORDS |= {"cosmos", "cracked ice", "1st edition"}


def _is_specific_finish(finish: str) -> bool:
    """True when finish names a stamp pattern (not generic Holo/Reverse Holo/Normal)."""
    _init_specific_finish_words()
    fl = finish.lower()
    return any(word in fl for word in _SPECIFIC_FINISH_WORDS)


def _finish_from_rarity(rarity: str) -> str:
    """Derive a *safe* finish from a card's rarity when the listing's finish is unknown.

    A rarity that literally says "Holo" (e.g. "Rare Holo", "Rare Holo GX/EX/V",
    "Super Rare Holo") guarantees the base print is holographic, so "Holo" is a
    safer fallback than "Normal". Never returns "Reverse Holo" — reverse is a
    separate printing variant that rarity alone can't establish. Returns "" when
    the rarity doesn't imply holo, so the caller omits the finish rather than
    guessing.
    """
    return "Holo" if " holo" in f" {rarity.lower()}" else ""


def _dedup_rarity_finish(rarity: str, finish: str) -> tuple[str, str]:
    """Remove redundancy between rarity and finish for eBay titles."""
    if finish == "Normal":
        return rarity, ""
    if _is_specific_finish(finish):
        if " holo" in rarity.lower():
            rarity = re.sub(r"\s+[Hh]olo\b", "", rarity)
        return rarity, finish
    if finish in ("Holo", "Holofoil") and "holo" in rarity.lower():
        # Keep the holo signal in the (truncation-protected) finish token rather
        # than letting it ride on the droppable rarity, so length-trimming can
        # never silently de-holo the title.
        rarity = re.sub(r"\s+[Hh]olo\b", "", rarity)
        return rarity, finish
    if finish == "Reverse Holo" and " holo" in rarity.lower():
        rarity = re.sub(r"\s+[Hh]olo\b", "", rarity)
        return rarity, finish
    return rarity, finish


def _tidy_dropped_tokens(title: str) -> str:
    """Clean up the punctuation a dropped/empty token leaves behind.

    A template like "{name} - {set_name} ({condition}) {finish}" renders "()" and a
    dangling dash once length-trimming empties a token, so strip empty bracket
    pairs and orphaned separators before the title is measured.
    """
    title = re.sub(r"[(\[]\s*[)\]]", "", title)
    title = re.sub(r"(?:\s*[-|,]\s*){2,}", " - ", title)
    title = re.sub(r"^\s*[-|,]\s*|\s*[-|,]\s*$", "", title)
    return title


def generate_title(card: Card, finish: str, template: str, condition: str = "", language: str = "") -> str:
    """Generate an eBay listing title from card data and a template string.

    ``language`` is the card's already-resolved language and is authoritative
    when given; "" means "unknown", falling back to the matched DB row. It must
    NOT re-run the session fallback here — that would swallow a deliberate
    override *to* English on a card whose DB row is Japanese.

    If the title exceeds 80 chars, progressively drops low-priority tokens
    (hp, condition, rarity, finish) until it fits.
    """
    eff_lang = language or card.language
    is_mtg = card.game == "mtg"
    if is_mtg:
        # MTG rarities ("common"/"mythic") carry no holo signal; skip the
        # Pokemon rarity/finish dedup and title-case the rarity for display.
        display_rarity = (card.rarity or "").title()
        display_finish = finish if finish and finish != "Non-Foil" else ""
    else:
        display_rarity, display_finish = _dedup_rarity_finish(card.rarity or "", finish)
    replacements = {
        "{name}": card.display_name,
        "{card_number}": card.card_number,
        "{set_name}": card.display_set_name,
        "{rarity}": display_rarity,
        "{finish}": display_finish,
        "{set}": card.set_code,
        "{set_id}": card.set_code,
        "{year}": card.set_year,
        "{condition}": condition,
        "{brand}": "MTG" if is_mtg else "Pokemon",
        "{language}": _language_tag(eff_lang),
    }

    def _build(repl: dict[str, str]) -> str:
        t = template
        for key, val in repl.items():
            t = t.replace(key, val)
        t = sanitize_ebay_title(t)
        t = _tidy_dropped_tokens(t)
        t = re.sub(r"\s+", " ", t).strip()
        lang_tag = _language_tag(eff_lang)
        if lang_tag and lang_tag not in t:
            t = f"{t} [{lang_tag}]"
            t = re.sub(r"\s+", " ", t).strip()
        return t

    title = _build(replacements)

    # Phase 1: DROP — if over 80 chars, progressively remove low-priority tokens
    if len(title) > 80:
        drop_order = [t for t in _DROP_ORDER if not (t == "{brand}" and template.lstrip().startswith("{brand}"))]
        for token in drop_order:
            if token in template:
                replacements[token] = ""
                title = _build(replacements)
                if len(title) <= 80:
                    break
        if len(title) > 80:
            title = title[:77].rsplit(" ", 1)[0] + "..."

    # Phase 2: PAD — if under 60 chars, append suffix candidates for searchability.
    # Keep a trailing brand anchor ("Pokemon TCG") last by padding *before* it.
    if len(title) < _MIN_TITLE_LENGTH:
        base, brand_tail = title, ""
        for anchor in (" Pokemon TCG", " Pokemon", " TCG"):
            if title.endswith(anchor):
                base, brand_tail = title[: -len(anchor)], anchor
                break
        candidates = _get_suffix_candidates(card)
        candidates = [c for c in candidates if c.lower() not in title.lower()]
        for suffix in candidates:
            padded = f"{base} {suffix}"
            if len(padded) + len(brand_tail) <= 80:
                base = padded
            if len(base) + len(brand_tail) >= _MIN_TITLE_LENGTH:
                break
        title = base + brand_tail

    return title


def generate_description(card: Card, finish: str, language: str | None = None) -> str:
    """Generate HTML description for an eBay listing.

    ``language`` is the card's resolved language; it must match the Language
    aspect and the title tag, or the listing contradicts itself.
    """
    name = html.escape(card.display_name)
    set_name = html.escape(_strip_multi_item_words(card.display_set_name))
    number = html.escape(card.card_number)
    rarity = html.escape(card.rarity or "N/A")
    types_str = html.escape(", ".join(card.types)) if card.types else "N/A"
    subtypes_str = html.escape(", ".join(card.subtypes)) if card.subtypes else "N/A"
    hp = html.escape(card.hp or "N/A")
    finish_esc = html.escape(finish)
    artist = html.escape(card.artist or "N/A")
    language_name = html.escape(ebay_language_name(language or card.language))

    markup = f"""<div style="font-family: Arial, sans-serif; max-width: 600px;">
<h2>{name} - {set_name}</h2>
<table style="border-collapse: collapse; width: 100%;">
<tr><td style="padding: 4px 8px; font-weight: bold;">Card Number:</td><td style="padding: 4px 8px;">{number}</td></tr>
<tr><td style="padding: 4px 8px; font-weight: bold;">Set:</td><td style="padding: 4px 8px;">{set_name}</td></tr>
<tr><td style="padding: 4px 8px; font-weight: bold;">Rarity:</td><td style="padding: 4px 8px;">{rarity}</td></tr>
<tr><td style="padding: 4px 8px; font-weight: bold;">Type:</td><td style="padding: 4px 8px;">{types_str}</td></tr>
<tr><td style="padding: 4px 8px; font-weight: bold;">Subtype:</td><td style="padding: 4px 8px;">{subtypes_str}</td></tr>
<tr><td style="padding: 4px 8px; font-weight: bold;">HP:</td><td style="padding: 4px 8px;">{hp}</td></tr>
<tr><td style="padding: 4px 8px; font-weight: bold;">Finish:</td><td style="padding: 4px 8px;">{finish_esc}</td></tr>
<tr><td style="padding: 4px 8px; font-weight: bold;">Language:</td><td style="padding: 4px 8px;">{language_name}</td></tr>
<tr><td style="padding: 4px 8px; font-weight: bold;">Artist:</td><td style="padding: 4px 8px;">{artist}</td></tr>
</table>"""

    if card.flavor_text:
        markup += f'\n<p style="font-style: italic; margin-top: 12px;">"{html.escape(card.flavor_text)}"</p>'

    markup += """
<p style="margin-top: 12px; font-size: 12px; color: #666;">
Please review all photos carefully for condition assessment.
Ships in a penny sleeve inside a top loader with tracking.
</p>
</div>"""

    return markup


def _storage_note(item: EbayListingItem) -> str:
    """Build a hidden HTML comment with storage location for seller reference."""
    if not item.storage:
        return ""
    return f"<!-- STORAGE: {item.storage.locationLabel} / Slot {item.storage.position} -->"


CARDS_WITHOUT_PHOTOS_HEADER = "X-Cards-Without-Photos"


def _is_public_url(url: str | None) -> bool:
    return bool(url) and url.startswith(("https://", "http://"))


def public_picture_urls(item: EbayListingItem) -> list[str]:
    own = [url for url in item.image_urls if _is_public_url(url)]
    if own:
        return own
    catalog = item.card.image_url_large or item.card.image_url_small
    return [catalog] if _is_public_url(catalog) else []


def cards_without_photos(items: list[EbayListingItem]) -> int:
    return sum(1 for item in items if not public_picture_urls(item))


def build_csv_row(
    item: EbayListingItem,
    settings: EbayExportSettings,
    seen_titles: dict[str, list[str]] | None = None,
    language: str = "en",
) -> dict[str, str]:
    """Build a single CSV row for an eBay listing."""
    from app.services.ebay_listing_dedup import generate_varied_title

    card = item.card
    # One resolution for the whole row, so title, description and the Language
    # aspect can't disagree with each other.
    eff_lang = _effective_language(language, card.language, item.language)
    if item.custom_title:
        title = item.custom_title
    elif seen_titles is not None:
        title = generate_varied_title(
            card,
            item.finish,
            settings.title_template,
            item.condition,
            seen_titles,
            language=eff_lang,
        )
    else:
        title = generate_title(card, item.finish, settings.title_template, item.condition, language=eff_lang)
    description = generate_description(card, item.finish, eff_lang)

    price = item.price
    if price is None:
        price = compute_listing_price(card, settings, item.condition, item.finish)

    returns_option = "ReturnsAccepted" if settings.returns_accepted else "ReturnsNotAccepted"

    custom_label = item.custom_label or ""
    if not custom_label and item.storage:
        custom_label = f"{item.storage.locationLabel}-{item.storage.position}"
    if item.storage:
        description += _storage_note(item)

    aspects = build_aspects(card, item.finish, custom_label, language=eff_lang)

    def _aspect(key: str) -> str:
        vals = aspects.get(key, [])
        return ", ".join(vals) if vals else ""

    return {
        "Action": "Add",
        "Category": EBAY_CATEGORY_CCG_SINGLES,
        "Title": title,
        "ConditionID": str(CONDITION_MAP.get(item.condition, item.condition_id)),
        "C:Card Condition": EBAY_CONDITION_LABEL.get(item.condition, item.condition),
        "StartPrice": f"{price:.2f}" if price else "",
        "Quantity": str(item.quantity),
        "Format": "FixedPrice",
        "Duration": "GTC",
        "C:Game": _aspect("Game"),
        "C:Card Name": _aspect("Card Name"),
        "C:Card Number": _aspect("Card Number"),
        "C:Set": _aspect("Set"),
        "C:Rarity": _aspect("Rarity"),
        "C:Finish": _aspect("Finish"),
        "C:Language": _aspect("Language"),
        "C:Manufacturer": _aspect("Manufacturer"),
        "C:Graded": _aspect("Graded"),
        "C:Type": _aspect("Type"),
        "C:Card Type": _aspect("Card Type"),
        "C:HP": _aspect("HP"),
        "C:Artist": _aspect("Artist"),
        "C:Supertype": _aspect("Supertype"),
        "C:Series": _aspect("Series"),
        "C:Custom Label": _aspect("Custom Label"),
        "Description": description,
        "PicURL": "|".join(public_picture_urls(item)),
        "ShippingType": settings.shipping_type,
        "ShippingService": settings.shipping_service,
        "ShippingServiceCost": f"{settings.shipping_cost:.2f}",
        "ReturnsAcceptedOption": returns_option,
        "ReturnsWithinOption": f"Days_{settings.returns_within_days}",
    }


def export_csv(
    items: list[EbayListingItem],
    settings: EbayExportSettings,
    language: str = "en",
) -> str:
    """Generate a complete CSV string for eBay File Exchange upload."""
    from app.services.ebay_listing_dedup import card_key_from_card

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_HEADERS)
    writer.writeheader()

    seen_titles: dict[str, list[str]] = {}

    for item in items:
        row = build_csv_row(item, settings, seen_titles, language=language)
        # Track the title we just generated for within-batch dedup
        key = card_key_from_card(item.card)
        seen_titles.setdefault(key, []).append(row["Title"])
        writer.writerow(row)

    return output.getvalue()
