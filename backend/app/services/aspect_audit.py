"""Aspect Audit: detect eBay listings where title doesn't match item specifics."""

from __future__ import annotations

import logging
import re
import time
import unicodedata

from app.db.database import get_connection
from app.db.inventory_db import identity_by_listing
from app.models.card import EbayExportSettings
from app.services.cache_store import JsonCacheFile
from app.services.card_matching import (
    _build_inventory_lookup,
    _build_ptcgo_lookup,
    _build_set_name_list,
    _match_card_by_letter_number,
    _match_card_by_promo_number,
    _match_card_fallback,
    _match_card_from_title,
    _match_card_from_title_alias,
    _match_card_from_title_name_set,
)
from app.services.condition_resolution import _resolve_condition, actual_condition, title_condition_verdict
from app.services.ebay_cache_analysis import (
    _ENERGY_TYPES,
    _PACKAGING_WORDS,
    _collector_number,
    _norm_identity_name,
    _normalize_finish_value,
)
from app.services.ebay_constants import EBAY_CONDITION_LABEL
from app.services.ebay_export import _ebay_language_name, build_aspects
from app.services.ebay_inventory_cache import load_cache, sellable_items
from app.services.ebay_listing_dedup import (
    _normalize_title,
    build_existing_titles_from_cache,
    card_key_from_card,
    generate_varied_title,
)
from app.services.listing_health import _load_card
from app.services.title_parsing import (
    FILLER_WORDS,
    NON_NAME_WORDS,
    extract_condition,
    extract_finish,
    extract_language,
    extract_stamp,
    normalize_language,
)

logger = logging.getLogger(__name__)

_CACHE_FILE = JsonCacheFile("aspect_audit_cache.json")

_POKEMON_NUM_RE = re.compile(r"^(?:Pokemon\s+)?(.+?)\s+(\d{1,4})/(\d{1,4})")
_DASH_NUM_RE = re.compile(r"^(.+?)\s*[-–—]\s*(?:\(.*?\)\s*)?(?:.*?)(\d{1,4})/(\d{1,4})")
_DASH_SIMPLE_RE = re.compile(r"^(.+?)\s*[-–—]\s*")
# "<Name> <PTCGO_CODE> <number>[/<denom>]" e.g. "Ralts MEG 058/132", "Cottonee MEP 018".
# The code must be validated against real set codes (see _extract_from_title) so card
# suffixes like VMAX/EX/GX are never mistaken for a set.
_SETCODE_NUM_RE = re.compile(r"^(?:Pokemon\s+)?(.+?)\s+([A-Z]{2,4})\s+0*(\d{1,4})(?:/\d{1,4})?\b")


def _normalize(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = s.encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"\bbasic\b\s*", "", s.lower()).strip()
    s = re.sub(r"\bpokemon\b\s*", "", s).strip()
    s = re.sub(r"\s*[-–—]\s*\d+/\d+.*", "", s).strip()
    s = re.sub(r"\s*#\d+.*", "", s).strip()
    return s


def _extract_num(s: str) -> int | None:
    m = re.search(r"(\d+)", s)
    return int(m.group(1)) if m else None


def _extract_from_title(title: str, valid_codes: set[str] | None = None) -> tuple[str | None, str | None]:
    if valid_codes:
        m = _SETCODE_NUM_RE.match(title)
        if m and m.group(2) in valid_codes:
            name = re.sub(r"\bPokemon\b\s*", "", m.group(1), flags=re.IGNORECASE).strip()
            name = re.sub(r"\bBasic\b\s*", "", name).strip()
            return name, m.group(3)
    m = _DASH_NUM_RE.match(title)
    if m:
        name = m.group(1).strip()
        name = re.sub(r"\bPokemon\b\s*", "", name, flags=re.IGNORECASE).strip()
        name = re.sub(r"\s*\(.*?\)", "", name).strip()
        return name, m.group(2)
    m = _POKEMON_NUM_RE.match(title)
    if m:
        name = re.sub(r"\bBasic\b\s*", "", m.group(1)).strip()
        name = name.rstrip(" -–—")
        return name, m.group(2)
    m = _DASH_SIMPLE_RE.match(title)
    if m:
        name = m.group(1).strip()
        name = re.sub(r"\bPokemon\b\s*", "", name, flags=re.IGNORECASE).strip()
        name = re.sub(r"\s*\(.*?\)", "", name).strip()
        return name, None
    return None, None


def _names_match(title_name: str, aspect_name: str) -> bool:
    a = _normalize(title_name)
    b = _normalize(aspect_name)
    return a == b or a in b or b in a or _alnum_key(a) == _alnum_key(b)


def _nums_match(title_num: str | None, aspect_num: str) -> bool:
    if not title_num or not aspect_num:
        return True
    t = _extract_num(title_num)
    a = _extract_num(aspect_num)
    if t is not None and a is not None:
        return t == a
    return True


_AUDIT_SKIP_WORDS = NON_NAME_WORDS | FILLER_WORDS | _ENERGY_TYPES | _PACKAGING_WORDS


def _comparable_set_tokens(s: str, exclude_words: frozenset[str] = frozenset()) -> frozenset[str]:
    """Set-name tokens normalized identically for BOTH the title and the Set
    aspect: ascii-folded (Pokémon == Pokemon), filler/rarity words skipped,
    digit tokens kept (they distinguish sets like "151")."""
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", s.lower())
    skip = _AUDIT_SKIP_WORDS | exclude_words
    tokens = ("promo" if t == "promos" else t for t in cleaned.split())
    return frozenset(t for t in tokens if t not in skip and (len(t) > 1 or t.isdigit()))


def _set_matches(title: str, aspect_name: str, aspect_set: str) -> bool:
    """False when the title's set words and the Set aspect are outright
    disjoint — the contaminated-donor-aspects signature. Requires ≥2 real
    (non-digit) title set tokens so stray words/numbers can't flag a
    legitimate listing."""
    name_words = frozenset(_norm_identity_name(aspect_name).split())
    a_toks = _comparable_set_tokens(aspect_set, name_words)
    if not a_toks:
        return True
    t = re.sub(r"\b\d{1,4}\s*/\s*\d{1,4}\b", "", title)
    t = re.sub(r"\(.*?\)", "", t)
    t_toks = _comparable_set_tokens(t, name_words)
    if sum(1 for tok in t_toks if not tok.isdigit()) < 2:
        return True
    if t_toks & a_toks:
        return True
    # Promo titles commonly join the set code and collector number (SWSH222),
    # while the Set aspect spells out "SWSH Black Star Promos".
    return any(re.search(rf"\b{re.escape(tok)}\d+\b", title, re.IGNORECASE) for tok in a_toks)


_RARE_HOLO_RE = re.compile(r"\brare\s+holo\b", re.IGNORECASE)


def _title_finish_display(title: str, aspect_name: str = "") -> str:
    """Raw (display-cased) explicit finish from a title.

    The rarity phrase "Rare Holo" is dropped once — it names a rarity, not a
    finish (a real finish keeps its own "Holo": "... Rare Holo Holo NM") —
    and words belonging to the card's own name are stripped so trainer cards
    like "Great Ball" or "Reverse Valley" don't read as finishes."""
    t = _RARE_HOLO_RE.sub("rare", title, count=1)
    for word in _norm_identity_name(aspect_name).split():
        t = re.sub(rf"\b{re.escape(word)}\b", " ", t, flags=re.IGNORECASE)
    return extract_finish(t) or extract_stamp(t).title()


def _finish_compatible(t_fin: str, a_fin: str) -> bool:
    """Equal, or one is a stamp-prefix of the fuller variant."""
    return t_fin == a_fin or a_fin.startswith(t_fin) or t_fin.startswith(a_fin)


def _finish_matches(title: str, aspect_finish: str, aspect_name: str = "") -> bool:
    """False when the title and the Finish aspect explicitly name different
    finishes. Silent on either side is not a mismatch, and a bare stamp word
    is compatible with any fuller variant of the same stamp.

    The title finish is read both raw and with the card's own name words
    stripped, and either reading may match: stripping protects trainer cards
    named after stamps ("Great Ball", "Reverse Valley"), while the raw
    reading protects stamps that SHARE words with the card name ("Team
    Rocket's Mimikyu" + "Team Rocket Reverse Holo")."""
    if not (aspect_finish or "").strip():
        return True
    rarity_stripped = _RARE_HOLO_RE.sub("rare", title, count=1)
    raw_fin_src = extract_finish(rarity_stripped) or extract_stamp(rarity_stripped)
    t_fin_raw = _normalize_finish_value(raw_fin_src) if raw_fin_src else ""
    stripped_src = _title_finish_display(title, aspect_name)
    t_fin_stripped = _normalize_finish_value(stripped_src) if stripped_src else ""
    if not t_fin_stripped:
        # Every finish word in the title belongs to the card's own name.
        return True
    a_fin = _normalize_finish_value(aspect_finish)
    return _finish_compatible(t_fin_stripped, a_fin) or (bool(t_fin_raw) and _finish_compatible(t_fin_raw, a_fin))


def _db_identity_verdict(
    entry: dict | None,
    title: str,
    title_name: str | None,
    title_num: str | None,
    aspect_name: str,
    aspect_num: str,
    aspect_set: str,
) -> str | None:
    """Arbitrate a title-vs-aspects disagreement with the inventory DB.

    Returns ``"title"`` (DB agrees with the title — the aspects are wrong),
    ``"aspects"`` (DB agrees with the aspects — the title is wrong), or None
    when the DB has no trusted identity or doesn't discriminate. Only rows
    with a full, consistent identity are consulted (see identity_by_listing).
    """
    if not entry:
        return None
    db_name = _norm_identity_name(entry.get("card_name", ""))
    db_num = _collector_number(entry.get("card_number", ""))
    db_name_words = frozenset(db_name.split())
    db_set_toks = _comparable_set_tokens(entry.get("set_name", ""), db_name_words)
    if not db_name or not db_num or not db_set_toks:
        return None

    def _name_agrees(other: str | None) -> bool | None:
        n = _norm_identity_name(other or "")
        if not n:
            return None
        return n == db_name or n in db_name or db_name in n

    def _num_agrees(other: str | None) -> bool | None:
        n = _collector_number(other or "")
        if not n:
            return None
        return n == db_num

    def _side_score(checks: list[bool | None]) -> tuple[int, int]:
        """(positive agreements, contradictions) ignoring unknowns."""
        return sum(1 for c in checks if c is True), sum(1 for c in checks if c is False)

    a_set_toks = _comparable_set_tokens(aspect_set, db_name_words)
    aspects_hits, aspects_misses = _side_score(
        [
            _name_agrees(aspect_name),
            _num_agrees(aspect_num),
            bool(a_set_toks & db_set_toks) if a_set_toks else None,
        ]
    )

    stripped_title = re.sub(r"\(.*?\)", "", re.sub(r"\b\d{1,4}\s*/\s*\d{1,4}\b", "", title))
    t_toks = _comparable_set_tokens(stripped_title, db_name_words)
    title_set_known = sum(1 for tok in t_toks if not tok.isdigit()) >= 2
    title_hits, title_misses = _side_score(
        [
            _name_agrees(title_name),
            _num_agrees(title_num),
            bool(t_toks & db_set_toks) if title_set_known else None,
        ]
    )

    if title_hits and not title_misses and aspects_misses:
        return "title"
    if aspects_hits and not aspects_misses and title_misses:
        return "aspects"
    return None


def _condition_matches(title: str, item: dict, inv_lookup: dict[str, dict]) -> bool | None:
    """Compare title condition against the card's actual condition (inventory DB first).

    The eBay descriptor collapses HP and DMG into one tier, so it can't distinguish them;
    the seller-assigned condition in the local inventory DB is authoritative.
    """
    return title_condition_verdict(extract_condition(title).upper(), item, inv_lookup)


def _try_match_from_title(title_name: str, card_number: str, conn, current_set: str | None = None) -> dict | None:
    names = [title_name]
    stripped = re.sub(r"\s+(?:V|VSTAR|VMAX|ex)\s*$", "", title_name, flags=re.IGNORECASE)
    if stripped != title_name:
        names = [title_name, stripped]
    basic = "Basic " + title_name
    if "Energy" in title_name and not title_name.startswith("Basic "):
        names.append(basic)

    nums = [card_number]
    collector = _collector_number(card_number)
    if collector and collector not in nums:
        nums.append(collector)
    for number in tuple(nums):
        padded = number.zfill(3)
        if padded not in nums:
            nums.append(padded)

    if current_set:
        for num in nums:
            for name in names:
                for col in ("name_en", "name"):
                    row = conn.execute(
                        f"SELECT * FROM cards WHERE number = ? AND {col} = ? AND set_name = ?",
                        (num, name, current_set),
                    ).fetchone()
                    if row:
                        return dict(row)
        for num in nums:
            for name in names:
                for col in ("name_en", "name"):
                    rows = conn.execute(
                        f"SELECT * FROM cards WHERE number = ? AND {col} LIKE ? AND set_name = ?",
                        (num, name + "%", current_set),
                    ).fetchall()
                    if len(rows) == 1:
                        return dict(rows[0])

    for num in nums:
        for name in names:
            for col in ("name_en", "name"):
                row = conn.execute(
                    f"SELECT * FROM cards WHERE number = ? AND {col} = ?",
                    (num, name),
                ).fetchone()
                if row:
                    return dict(row)

    for num in nums:
        for name in names:
            for col in ("name_en", "name"):
                rows = conn.execute(
                    f"SELECT * FROM cards WHERE number = ? AND {col} LIKE ?",
                    (num, name + "%"),
                ).fetchall()
                if len(rows) == 1:
                    return dict(rows[0])

    return None


def _match_card_id_from_title(
    title: str,
    set_names: list[str],
    ptcgo_lookup: dict[str, list[str]],
    conn,
) -> str | None:
    """Resolve a card id purely from the listing title.

    The forward auto-fix trusts the title over the (mismatched) item specifics,
    so it must NOT fall back to the aspects to find a card. Reuses the same
    multi-strategy matchers price-audit/listing-health use, which tolerate the
    set name and finish words sitting between the Pokémon name and its number
    (e.g. "Psyduck Sun & Moon Reverse Holo 28/149") — exactly the case the old
    naive name-equals lookup choked on.
    """
    strategies = (
        lambda: _match_card_from_title_name_set(title, conn, ptcgo_lookup),
        lambda: _match_card_from_title(title, set_names, conn),
        lambda: _match_card_from_title_alias(title, conn),
        lambda: _match_card_fallback(title, conn),
        lambda: _match_card_by_promo_number(title, conn),
        lambda: _match_card_by_letter_number(title, conn),
    )
    for strategy in strategies:
        card_id, _ = strategy()
        if card_id:
            return card_id
    return None


def _alnum_key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _title_supports_card(title_name: str, title: str, card, title_num: str | None = None) -> bool:
    """Guard the forward auto-fix: the card matched from the title's number+set
    must actually be the card the title NAMES.

    A number+set lookup happily returns a different Pokémon when the title's name
    and number disagree (e.g. "Latios 13/30 XY Trainer Kit" -> Tangela #13,
    "Ice Rider Calyrex VMAX 046/198" -> Pikachu VMAX #46, "Darkrai 057/091 Trick
    or Trade" -> Gengar #57). Suggesting that card's name as the correction is
    confidently wrong, so require the matched name to appear in the title. Compares
    on alphanumerics only, in either direction, so suffixes ("Hydreigon" vs
    "Hydreigon ex") and punctuation ("Pikachu & Zekrom GX" vs "...-GX") don't
    cause false rejects.
    """
    if title_num:
        stated_num = _collector_number(title_num)
        card_num = _collector_number(getattr(card, "number", ""))
        if stated_num and card_num and stated_num != card_num:
            return False

    tn = _alnum_key(title_name)
    ft = _alnum_key(title)
    for nm in (card.display_name, getattr(card, "name", ""), getattr(card, "name_en", "")):
        c = _alnum_key(nm or "")
        if not c:
            continue
        if c in ft or (tn and (c in tn or tn in c)):
            return True
    return False


def _match_explicit_title_identity(
    title_name: str | None,
    title_num: str | None,
    aspect_set: str,
    set_ok: bool,
    conn,
) -> dict | None:
    """Prefer the title's explicit name+number over fuzzy title matching.

    Several sets contain sibling cards with the same name (Frigibax #57 and
    #58 in Paldea Evolved, for example).  The fuzzy matchers can legitimately
    find either sibling, so an explicit collector number must win.  The Set
    aspect is only used to disambiguate when it already agrees with the title;
    a known-bad Set aspect must never steer the forward correction.
    """
    if not title_name or not title_num:
        return None
    number = _collector_number(title_num)
    if not number:
        return None
    return _try_match_from_title(
        title_name,
        number,
        conn,
        current_set=aspect_set if set_ok and aspect_set else None,
    )


def _targeted_identity_fix(
    mismatch_type: str,
    aspects: dict[str, str],
    title_name: str | None,
    title_num: str | None,
) -> dict[str, str] | None:
    """Safe last-resort fix for identity fields stated explicitly in a title.

    This keeps the full specifics container (eBay replaces it wholesale) and
    changes only fields for which the audit has direct title evidence.  It is
    intentionally not used for Set: free-form set extraction is too ambiguous.
    """
    updates: dict[str, str] = {}
    if mismatch_type in {"name", "both"} and title_name and not re.match(r"^#?\d+$", title_name):
        updates["Card Name"] = title_name
    if mismatch_type in {"number", "both"} and title_num:
        number = _collector_number(title_num)
        if number:
            updates["Card Number"] = number
    changed = {key: value for key, value in updates.items() if aspects.get(key) != value}
    return {**aspects, **changed} if changed else None


def run_aspect_audit() -> dict:
    cached = load_cache()
    if not cached:
        raise RuntimeError("No eBay inventory cache. Sync from eBay first.")

    # Skip listings that aren't live AND in stock: no point auditing aspects on
    # a sold/shipped card. sellable_items adds the stock gate to the Active gate.
    items = sellable_items(cached)
    if not items:
        return {"total_checked": 0, "total_mismatched": 0, "scanned_at": int(time.time()), "items": []}

    inv_lookup = _build_inventory_lookup()
    inv_identity = identity_by_listing()
    conn = get_connection()
    try:
        set_names = _build_set_name_list(conn)
        ptcgo_lookup = _build_ptcgo_lookup(conn)
        valid_codes = set(ptcgo_lookup)

        existing_titles = build_existing_titles_from_cache()
        settings = EbayExportSettings()

        seen: set[str] = set()
        mismatches: list[dict] = []

        for item in items:
            item_id = item.get("item_id", "")
            if not item_id or item_id in seen:
                continue
            seen.add(item_id)

            aspects = item.get("aspects") or {}
            aspect_name = (aspects.get("Card Name") or "").strip()
            aspect_num = (aspects.get("Card Number") or "").strip()
            aspect_set = (aspects.get("Set") or "").strip()
            aspect_finish = (aspects.get("Finish") or "").strip()
            title = item.get("title", "")

            if not aspect_name or not title:
                continue

            title_name, title_num = _extract_from_title(title, valid_codes)

            # A title the name-extractor can't parse can still contradict the
            # aspects on set/finish/condition — don't skip it wholesale.
            name_ok = _names_match(title_name, aspect_name) if title_name else True
            num_ok = _nums_match(title_num, aspect_num)
            set_ok = _set_matches(title, aspect_name, aspect_set)
            finish_ok = _finish_matches(title, aspect_finish, aspect_name)

            cond_result = _condition_matches(title, item, inv_lookup)
            cond_ok = cond_result is not False

            # An explicit title qualifier is buyer-visible evidence and wins
            # over stale local metadata (e.g. a Japanese card titled "[JPN]"
            # whose inventory row was accidentally stored as language=en).
            title_lang_tag = extract_language(title)
            title_lang = normalize_language(title_lang_tag) if title_lang_tag else ""
            inv_lang = (inv_identity.get(str(item_id)) or {}).get("language") or ""
            expected_lang = title_lang or inv_lang
            expected_language = _ebay_language_name(expected_lang) if expected_lang else ""
            lang_ok = not expected_language or (aspects.get("Language") or "").strip() == expected_language

            if name_ok and num_ok and set_ok and finish_ok and cond_ok and lang_ok:
                continue

            db_verdict = _db_identity_verdict(
                inv_identity.get(str(item_id)),
                title,
                title_name,
                title_num,
                aspect_name,
                aspect_num,
                aspect_set,
            )

            display_cond = actual_condition(item, inv_lookup)
            if display_cond:
                aspects = {
                    **aspects,
                    "Card Condition": EBAY_CONDITION_LABEL.get(display_cond, display_cond),
                }

            if name_ok and num_ok and set_ok and finish_ok:
                mismatch_type = "condition" if not cond_ok else "language"
            elif re.match(r"^#?\d+$", aspect_name):
                mismatch_type = "name"
            elif not name_ok and not num_ok:
                mismatch_type = "both"
            elif not name_ok:
                mismatch_type = "name"
            elif not num_ok:
                mismatch_type = "number"
            elif not set_ok:
                mismatch_type = "set"
            else:
                mismatch_type = "finish"

            suggested_aspects = None
            suggested_card_name = None
            suggested_set_name = None

            # Language-only mismatch: the title/identity are right, only the
            # Language specific is wrong. Skip card matching (a title match can
            # land on another language's DB row and suggest the bad value back);
            # co-push the full current specifics with Language corrected from
            # the inventory DB (partial pushes replace the whole container).
            if mismatch_type == "language":
                mismatches.append(
                    {
                        "item_id": item_id,
                        "title": title,
                        "image_url": item.get("image_url"),
                        "image_urls": item.get("image_urls") or ([item["image_url"]] if item.get("image_url") else []),
                        "current_aspects": aspects,
                        "title_name": title_name,
                        "title_num": title_num,
                        "title_condition": extract_condition(title).upper() or None,
                        "suggested_card_id": None,
                        "suggested_card_name": None,
                        "suggested_set_name": None,
                        "suggested_aspects": {**aspects, "Language": expected_language},
                        "suggested_title": None,
                        "inverted_title": None,
                        "mismatch_type": mismatch_type,
                        "db_verdict": db_verdict,
                    }
                )
                continue

            # Exact title identity comes first.  Fuzzy matching can pick the
            # wrong sibling when a set has multiple cards with the same name.
            exact_row = _match_explicit_title_identity(title_name, title_num, aspect_set, set_ok, conn)
            card_id = exact_row["id"] if exact_row else _match_card_id_from_title(title, set_names, ptcgo_lookup, conn)

            if card_id:
                card = _load_card(card_id, conn)
                if card and not _title_supports_card(title_name or "", title, card, title_num):
                    # Number+set matched a card the title doesn't name — don't
                    # suggest a wrong Card Name. The invert path still covers it.
                    card = None
                    card_id = None
            else:
                card = None

            if not card and db_verdict == "title":
                # The title couldn't be matched directly, but the inventory DB
                # (trusted identity rows) agrees with it — look the card up by
                # the DB identity instead so the forward fix is still offered.
                entry = inv_identity.get(str(item_id)) or {}
                db_num = _collector_number(entry.get("card_number", ""))
                if entry.get("card_name") and db_num:
                    row = _try_match_from_title(
                        entry["card_name"], db_num, conn, current_set=entry.get("set_name") or None
                    )
                    if row:
                        card = _load_card(row["id"], conn)
                        card_id = row["id"] if card else None

            if card:
                suggested_card_name = card.display_name
                suggested_set_name = card.display_set_name
                # Trust a finish written in the title over the (mismatched)
                # eBay Finish specific; fall back to the stored value, then Normal.
                finish = (
                    _title_finish_display(title, aspect_name) or (item.get("aspects") or {}).get("Finish") or "Normal"
                )
                sku = item.get("sku", "")
                raw = build_aspects(card, finish, sku)
                suggested_aspects = {k: v[0] for k, v in raw.items() if v}
                if expected_language:
                    # The inventory DB is authoritative on language — a title
                    # match can land on another language's DB row.
                    suggested_aspects["Language"] = expected_language
            elif mismatch_type == "finish":
                # No card match needed to fix a finish contradiction: co-push
                # the full current specifics with only Finish corrected from
                # the title (partial pushes replace the whole container).
                title_fin = _title_finish_display(title, aspect_name)
                if title_fin:
                    suggested_aspects = {**aspects, "Finish": title_fin}

            suggested_title = None
            if cond_result is False:
                title_cond_raw = extract_condition(title)
                resolved = actual_condition(item, inv_lookup)
                if title_cond_raw and resolved:
                    suggested_title = re.sub(
                        r"(?i)\b" + re.escape(title_cond_raw) + r"\b",
                        resolved,
                        title,
                        count=1,
                    )

            inverted_title = None
            if aspect_name and aspect_num:
                current_set = (item.get("aspects") or {}).get("Set", "").strip()
                inv_card_data = _try_match_from_title(
                    aspect_name,
                    aspect_num,
                    conn,
                    current_set=current_set or None,
                )
                if inv_card_data:
                    inv_card = _load_card(inv_card_data["id"], conn)
                    if inv_card:
                        inv_finish = (item.get("aspects") or {}).get("Finish", "Normal")
                        condition = actual_condition(item, inv_lookup) or _resolve_condition(item, inv_lookup)
                        filtered_titles = existing_titles
                        if existing_titles is not None and title:
                            key = card_key_from_card(inv_card)
                            if key in existing_titles:
                                norm_before = _normalize_title(title)
                                filtered = [t for t in existing_titles[key] if _normalize_title(t) != norm_before]
                                if len(filtered) != len(existing_titles[key]):
                                    filtered_titles = {**existing_titles, key: filtered}
                        inverted_title = generate_varied_title(
                            inv_card,
                            inv_finish,
                            settings.title_template,
                            condition,
                            filtered_titles,
                        )

            # Prefer a catalog-backed inverse fix when only the aspects resolve.
            # Otherwise, an explicit name or number in the title is enough for
            # a narrow last-resort correction.  This prevents numeric donor
            # names ("Card Name: #10") from becoming permanent no-fix rows.
            if suggested_aspects is None and inverted_title is None:
                suggested_aspects = _targeted_identity_fix(mismatch_type, aspects, title_name, title_num)

            image_urls = item.get("image_urls") or ([item["image_url"]] if item.get("image_url") else [])

            mismatches.append(
                {
                    "item_id": item_id,
                    "title": title,
                    "image_url": item.get("image_url"),
                    "image_urls": image_urls,
                    "current_aspects": aspects,
                    "title_name": title_name,
                    "title_num": title_num,
                    "title_condition": extract_condition(title).upper() or None,
                    "suggested_card_id": card_id,
                    "suggested_card_name": suggested_card_name,
                    "suggested_set_name": suggested_set_name,
                    "suggested_aspects": suggested_aspects,
                    "suggested_title": suggested_title,
                    "inverted_title": inverted_title,
                    "mismatch_type": mismatch_type,
                    "db_verdict": db_verdict,
                }
            )

        result = {
            "total_checked": len(seen),
            "total_mismatched": len(mismatches),
            "scanned_at": int(time.time()),
            "items": mismatches,
        }
        _save_cache(result)
        return result
    finally:
        conn.close()


def load_cached_audit() -> dict | None:
    return _CACHE_FILE.load()


def _save_cache(result: dict) -> None:
    _CACHE_FILE.save(result)
