"""Title-parsing match strategies: structured titles, aliases, and fallbacks."""

from __future__ import annotations

import json
import re
import sqlite3

from app.models.card import CardPrices, finish_to_variant_key
from app.services.card_matching.lookups import _JAPANESE_RE, _pick_card_for_language
from app.services.card_matching.set_resolution import (
    _normalize_set_name,
    _resolve_set_candidates,
    resolve_set_from_title,
)
from app.services.store_exclusive import (
    is_store_exclusive_url,
    store_name_from_url,
    title_mentions_store,
)
from app.services.title_parsing import extract_finish

_NUM_RE = re.compile(r"\b(\d{1,4})/(\d{1,4})\b")
_ALPHA_NUM_RE = re.compile(r"\b([A-Z]+\d{1,4})/(\d{1,4})\b")
# Letter-only card numbers, e.g. JPN 25th Anniversary energies "DAR/29"
_LETTER_NUM_RE = re.compile(r"\b([A-Z]{2,4})/(\d{1,4})\b")
# Black Star promo numbers carry the series prefix and no denominator
_PROMO_NUM_RE = re.compile(r"\b((?:SWSH|SVP|HGSS|SM|XY|BW|DP)\d{1,4})\b")
_DASH_TITLE_RE = re.compile(r"^(.+?) - (.+?) \(")
_DOUBLE_DASH_RE = re.compile(r"^(.+?) - (\d+) - (.+?) \(")


def _fallback_by_set_id(
    card_number: str,
    raw_number: str,
    set_name: str,
    title: str,
    conn: sqlite3.Connection,
) -> str | None:
    """When number + set_name finds nothing, try number + set_id.

    Handles sets where pokemontcg.io assigns different set_names to cards
    within the same set_id (e.g. SV9 split between 'Journey Together'
    and 'Battle Partners').
    """
    set_id_rows = conn.execute("SELECT DISTINCT set_id FROM cards WHERE set_name = ?", (set_name,)).fetchall()
    for sid_row in set_id_rows:
        numbers = [card_number] if card_number == raw_number else [card_number, raw_number]
        placeholders = ",".join("?" * len(numbers))
        rows = conn.execute(
            f"SELECT id FROM cards WHERE number IN ({placeholders}) AND set_id = ?",
            (*numbers, sid_row["set_id"]),
        ).fetchall()
        card_id = _pick_card_for_language(rows, title, conn)
        if card_id:
            return card_id
    return None


def _pick_card_by_variant(rows: list, title: str, finish: str, conn: sqlite3.Connection) -> str | None:
    """When multiple cards match name+set, pick the one with the cheapest
    matching variant for the given finish. Falls back to language-based pick."""
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]["id"]
    is_jp = bool(_JAPANESE_RE.search(title))
    candidates = [r for r in rows if r["id"].startswith("ja-") == is_jp]
    if not candidates:
        if is_jp:
            return None
        candidates = rows
    if len(candidates) == 1:
        return candidates[0]["id"]

    def _demoted(url: str | None) -> bool:
        # A retail store-exclusive is demoted unless the title names its store.
        return is_store_exclusive_url(url) and not title_mentions_store(title, store_name_from_url(url))

    if not finish:
        return min(candidates, key=lambda r: _demoted(_card_url(r["id"], conn)))["id"]

    variant_key = finish_to_variant_key(finish)
    stamp_key = variant_key.replace("stamped_", "stamp_")
    scored: list[tuple[str, float | None, bool]] = []
    for r in candidates:
        row = conn.execute("SELECT tcgplayer_prices_json, tcgplayer_url FROM cards WHERE id = ?", (r["id"],)).fetchone()
        url = row["tcgplayer_url"] if row else None
        price: float | None = None
        if row and row["tcgplayer_prices_json"]:
            try:
                prices = CardPrices.from_tcgcsv(json.loads(row["tcgplayer_prices_json"]))
                variant = getattr(prices, variant_key, None)
                if variant is None and stamp_key != variant_key:
                    variant = getattr(prices, stamp_key, None)
                if variant and variant.market is not None:
                    price = variant.market
            except (json.JSONDecodeError, ValueError):
                pass
        scored.append((r["id"], price, _demoted(url)))

    priced = [s for s in scored if s[1] is not None]
    if priced:
        min_price = min(s[1] for s in priced)
        # Among candidates within a cent of the cheapest, prefer the non-exclusive.
        ties = [s for s in priced if s[1] <= min_price + 0.01]
        ties.sort(key=lambda s: (s[2], s[1]))
        return ties[0][0]
    # No candidate had a price for this finish: prefer non-exclusive, keep order.
    scored.sort(key=lambda s: s[2])
    return scored[0][0]


def _card_url(card_id: str, conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT tcgplayer_url FROM cards WHERE id = ?", (card_id,)).fetchone()
    return row["tcgplayer_url"] if row else None


def _detect_finish_from_title(text: str) -> str:
    return extract_finish(text)


def _match_card_from_title(title: str, set_names: list[str], conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """Parse card number and set name from a structured eBay title.
    Returns (card_id, finish_hint)."""
    m = _NUM_RE.search(title)
    if m:
        raw_number = m.group(1)
        card_number = raw_number.lstrip("0") or "0"
        full_number = m.group(0)
    else:
        lm = _LETTER_NUM_RE.search(title)
        if lm:
            raw_number = lm.group(1)
            card_number = raw_number
            full_number = lm.group(0)
        else:
            raw_number = None
            card_number = None
            full_number = None

    def _try_number_set(
        num: str, raw: str, db_set: str, finish_ctx: str | None = None, full: str | None = None
    ) -> tuple[str | None, str | None]:
        # Chinese sets (Gem Pack) store the full fraction ("1201/05") as the
        # card number, so the whole match is a candidate alongside the numerator.
        numbers = list(dict.fromkeys(n for n in (num, raw, full) if n))
        placeholders = ",".join("?" * len(numbers))
        rows = conn.execute(
            f"SELECT id FROM cards WHERE number IN ({placeholders}) AND set_name = ?",
            (*numbers, db_set),
        ).fetchall()
        cid = _pick_card_for_language(rows, title, conn)
        if cid:
            return cid, _detect_finish_from_title(finish_ctx or title)
        cid = _fallback_by_set_id(num, raw, db_set, title, conn)
        if cid:
            return cid, _detect_finish_from_title(finish_ctx or title)
        return None, None

    if card_number:
        for alias_re, db_set_template in _TITLE_SET_ALIASES:
            am = alias_re.search(title)
            if am:
                db_set = db_set_template.format(*am.groups()) if am.groups() else db_set_template
                result = _try_number_set(card_number, raw_number, db_set, full=full_number)
                if result[0]:
                    return result

        for set_name in set_names:
            if set_name in title:
                finish_ctx = title.split(set_name, 1)[-1]
                result = _try_number_set(card_number, raw_number, set_name, finish_ctx, full=full_number)
                if result[0]:
                    return result

    for set_name in set_names:
        idx = title.find(set_name)
        if idx < 0:
            continue
        pre = title[:idx].rstrip()
        bare_m = re.search(r"\b(\d{1,4})\s*$", pre)
        if not bare_m:
            continue
        bare_num = bare_m.group(1).lstrip("0") or "0"
        if card_number and bare_num == card_number:
            continue
        finish_ctx = title.split(set_name, 1)[-1]
        result = _try_number_set(bare_num, bare_m.group(1), set_name, finish_ctx)
        if result[0]:
            return result

    # Final fallback: resolve the set from a standalone PTCGO code in the title
    # (e.g. "Ralts MEG 058/132" -> "Mega Evolution"). Only fires when every
    # set-name/alias strategy above failed, so it can only turn a non-match into
    # a match — never override an earlier, more specific one.
    if card_number:
        resolved = resolve_set_from_title(title)
        if resolved:
            result = _try_number_set(card_number, raw_number, resolved, full=full_number)
            if result[0]:
                return result

    return None, None


def _match_card_by_letter_number(title: str, conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """Match letter-coded numbers (e.g. "DAR/29" → JPN energy reprints).

    The same code recurs across many Japanese sets, so a candidate only wins
    when its set name — or at least a two-word prefix of it — appears in the
    title (e.g. "25th Anniversary" → "25th Anniversary Collection")."""
    m = _LETTER_NUM_RE.search(title)
    if not m:
        return None, None
    rows = conn.execute("SELECT id, set_name FROM cards WHERE number = ?", (m.group(1),)).fetchall()
    title_l = title.lower()
    exact, prefix = [], []
    for r in rows:
        set_l = r["set_name"].lower()
        if set_l in title_l:
            exact.append(r)
            continue
        words = set_l.split()
        if len(words) >= 2 and " ".join(words[:2]) in title_l:
            prefix.append(r)
    candidates = exact or prefix
    card_id = _pick_card_for_language(candidates, title, conn)
    if card_id:
        return card_id, _detect_finish_from_title(title)
    return None, None


def _match_card_by_promo_number(title: str, conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """Match Black Star promo cards by their prefixed number alone
    (e.g. "Oshawott SWSH222 Holo", "Xerneas EX XY149") — these numbers are
    unique across the DB, so no set name is needed. Wired in as the very last
    strategy so it can only turn a non-match into a match."""
    m = _PROMO_NUM_RE.search(title)
    if not m:
        return None, None
    rows = conn.execute("SELECT id FROM cards WHERE number = ?", (m.group(1),)).fetchall()
    card_id = _pick_card_for_language(rows, title, conn)
    if card_id:
        return card_id, _detect_finish_from_title(title)
    return None, None


_TITLE_SET_ALIASES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"Trick[- ]or[- ]Trade(?:\s+BOOster)?\s+2023", re.IGNORECASE), "Trick or Trade BOOster Bundle 2023"),
    (re.compile(r"Trick[- ]or[- ]Trade(?:\s+BOOster)?\s+2024", re.IGNORECASE), "Trick or Trade BOOster Bundle 2024"),
    (re.compile(r"Trick[- ]or[- ]Trade(?:\s+BOOster)?(?:\s+2022)?", re.IGNORECASE), "Trick or Trade BOOster Bundle"),
    (re.compile(r"Terastal Fest(?:ival)?", re.IGNORECASE), "Terastal Fest ex"),
    (re.compile(r"Gem Pack Vol(?:ume)?\.?\s*1", re.IGNORECASE), "Gem Pack Vol. 1"),
    (re.compile(r"Gem Pack Vol(?:ume)?\.?\s*2", re.IGNORECASE), "Gem Pack Vol. 2"),
    (re.compile(r"Gem Pack Vol(?:ume)?\.?\s*3", re.IGNORECASE), "Gem Pack Vol. 3"),
    (re.compile(r"Gem Pack Vol(?:ume)?\.?\s*4", re.IGNORECASE), "Gem Pack Vol. 4"),
    (re.compile(r"Gem Pack Vol(?:ume)?\.?\s*5", re.IGNORECASE), "Gem Pack Vol. 5"),
    (re.compile(r"Starter Deck(?:s)? 100 Battle Collection", re.IGNORECASE), "Starter Decks 100 Battle Collection"),
    (re.compile(r"Miscellaneous Cards\s*(?:&|and)\s*Products", re.IGNORECASE), "Miscellaneous Cards & Products"),
    (re.compile(r"Pokemon GO\b", re.IGNORECASE), "Pokémon GO"),
    (re.compile(r"Scarlet & Violet Promo", re.IGNORECASE), "Scarlet & Violet Black Star Promos"),
    (re.compile(r"\bP\s+Scarlet & Violet\b", re.IGNORECASE), "Scarlet & Violet Black Star Promos"),
    (re.compile(r"Scarlet & Violet 151\b", re.IGNORECASE), "151"),
    (re.compile(r"Scarlet & Violet Base Set", re.IGNORECASE), "Scarlet & Violet"),
    (re.compile(r"SM Base Set\b", re.IGNORECASE), "Sun & Moon"),
    (re.compile(r"\bSM Black Star Promos\b", re.IGNORECASE), "SM Black Star Promos"),
    (re.compile(r"\bSWSH Black Star Promos?\b", re.IGNORECASE), "SWSH Black Star Promos"),
    (re.compile(r"McDonald's(?:\s+(?:Collection|Promos?))?\s+2024", re.IGNORECASE), "McDonald's Promos 2024"),
    (re.compile(r"McDonald's(?:\s+(?:Collection|Promos?))?\s+2023", re.IGNORECASE), "McDonald's Promos 2023"),
    (re.compile(r"McDonald's(?:\s+(?:Collection|Promos?))?\s+(\d{4})", re.IGNORECASE), "McDonald's Collection {0}"),
    (re.compile(r"Mega Evolution Promo", re.IGNORECASE), "Mega Evolution Promo"),
    (re.compile(r"Scarlet & Violet Energies", re.IGNORECASE), "Scarlet & Violet Energies"),
    (re.compile(r"TCG Classic", re.IGNORECASE), "Celebrations: Classic Collection"),
    (re.compile(r"Battle Partners", re.IGNORECASE), "Battle Partners"),
    (re.compile(r"25th Anniversary Collection", re.IGNORECASE), "25th Anniversary Collection"),
    (re.compile(r"Dark Phantasm(?:a|al)", re.IGNORECASE), "Dark Phantasma"),
    (re.compile(r"Battle Region", re.IGNORECASE), "Battle Region"),
    (re.compile(r"Shiny Star V", re.IGNORECASE), "Shiny Star V"),
    (re.compile(r"Mega Evolutions?\b", re.IGNORECASE), "Mega Evolution"),
    (re.compile(r"HGSS Triumphant", re.IGNORECASE), "HS—Triumphant"),
    (re.compile(r"\bTriumphant\b", re.IGNORECASE), "HS—Triumphant"),
    (re.compile(r"Black Bolt", re.IGNORECASE), "Black Bolt"),
    (re.compile(r"VMAX Climax", re.IGNORECASE), "VMAX Climax"),
    (re.compile(r"Legendary Heartbeat", re.IGNORECASE), "Legendary Heartbeat"),
    (re.compile(r"GG End", re.IGNORECASE), "GG End"),
    (re.compile(r"Blue Sky Stream", re.IGNORECASE), "Blue Sky Stream"),
    (re.compile(r"Fusion Arts", re.IGNORECASE), "Fusion Arts"),
    (re.compile(r"Tag All Stars", re.IGNORECASE), "Tag All Stars"),
    (re.compile(r"\bSM12a\b", re.IGNORECASE), "Tag All Stars"),
    (re.compile(r"Incandescent Arcana", re.IGNORECASE), "Incandescent Arcana"),
    (re.compile(r"Ninja Spinner", re.IGNORECASE), "Ninja Spinner"),
    (re.compile(r"Tag Bolt", re.IGNORECASE), "Tag Bolt"),
    (re.compile(r"Nihil Zero", re.IGNORECASE), "Nihil Zero"),
    (re.compile(r"Star Birth", re.IGNORECASE), "Star Birth"),
    (re.compile(r"Amazing Volt Tackle", re.IGNORECASE), "Amazing Volt Tackle"),
    (re.compile(r"White Flare", re.IGNORECASE), "White Flare"),
    (re.compile(r"Pokemon Go(?:mon GO)?\s+Stamp", re.IGNORECASE), "Pokémon GO"),
    (re.compile(r"\bSword & Shield Promo\b", re.IGNORECASE), "SWSH Black Star Promos"),
    (re.compile(r"Holiday Promo", re.IGNORECASE), "Scarlet & Violet Black Star Promos"),
]


def _try_number_in_set(
    card_name: str,
    card_number: str,
    raw_number: str,
    set_candidates: list[str],
    title: str,
    conn: sqlite3.Connection,
) -> tuple[str | None, str | None]:
    for set_name in set_candidates:
        numbers = [card_number] if card_number == raw_number else [card_number, raw_number]
        placeholders = ",".join("?" * len(numbers))
        rows = conn.execute(
            f"SELECT id FROM cards WHERE number IN ({placeholders}) AND set_name = ?",
            (*numbers, set_name),
        ).fetchall()
        card_id = _pick_card_for_language(rows, title, conn)
        if card_id:
            return card_id, _detect_finish_from_title(title)
        if not rows:
            rows = conn.execute(
                "SELECT id FROM cards WHERE name_en = ? AND set_name = ?",
                (card_name, set_name),
            ).fetchall()
            card_id = _pick_card_for_language(rows, title, conn)
            if card_id:
                return card_id, _detect_finish_from_title(title)
    return None, None


def _match_card_from_title_name_set(
    title: str, conn: sqlite3.Connection, ptcgo_lookup: dict[str, list[str]] | None = None
) -> tuple[str | None, str | None]:
    """Parse 'CardName - SetName (condition) finish' titles.
    Returns (card_id, finish_hint)."""

    dd = _DOUBLE_DASH_RE.search(title)
    if dd:
        card_name = dd.group(1).strip()
        card_number = dd.group(2).lstrip("0") or "0"
        raw_number = dd.group(2)
        raw_set = dd.group(3).strip()
        set_candidates = _resolve_set_candidates(raw_set, ptcgo_lookup)
        result = _try_number_in_set(card_name, card_number, raw_number, set_candidates, title, conn)
        if result[0]:
            return result

    m = _DASH_TITLE_RE.search(title)
    if not m:
        return None, None
    card_name = m.group(1).strip()
    raw_set = m.group(2).strip()

    after_set = title.split(raw_set, 1)[-1]
    finish_hint = _detect_finish_from_title(after_set)
    _pick = (
        (lambda r: _pick_card_by_variant(r, title, finish_hint, conn))
        if finish_hint
        else (lambda r: _pick_card_for_language(r, title, conn))
    )

    for set_name in (raw_set, _normalize_set_name(raw_set)):
        rows = conn.execute(
            "SELECT id FROM cards WHERE name = ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
            (card_name, set_name),
        ).fetchall()
        card_id = _pick(rows)
        if card_id:
            return card_id, finish_hint or _detect_finish_from_title(after_set)
        if not rows:
            rows = conn.execute(
                "SELECT id FROM cards WHERE name LIKE ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
                (card_name.replace("e", "_") + "%", set_name),
            ).fetchall()
            exact = [r for r in rows if _strip_accents(r["id"], conn, card_name)]
            card_id = _pick(exact or rows)
            if card_id:
                return card_id, finish_hint or _detect_finish_from_title(after_set)
        rows = conn.execute(
            "SELECT id FROM cards WHERE name_en = ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
            (card_name, set_name),
        ).fetchall()
        card_id = _pick(rows)
        if card_id:
            return card_id, finish_hint or _detect_finish_from_title(after_set)

    num_in_set = _NUM_RE.search(raw_set)
    if num_in_set:
        set_part = raw_set[: num_in_set.start()].strip()
        card_number = num_in_set.group(1).lstrip("0") or "0"
        raw_number = num_in_set.group(1)
        set_candidates = _resolve_set_candidates(set_part, ptcgo_lookup)
        result = _try_number_in_set(card_name, card_number, raw_number, set_candidates, title, conn)
        if result[0]:
            return result

    alpha_num = _ALPHA_NUM_RE.search(raw_set)
    if alpha_num:
        set_part = raw_set[: alpha_num.start()].strip()
        card_number = alpha_num.group(1)
        set_candidates = _resolve_set_candidates(set_part, ptcgo_lookup)
        for set_name in set_candidates:
            rows = conn.execute(
                "SELECT id FROM cards WHERE number = ? AND set_name = ?",
                (card_number, set_name),
            ).fetchall()
            card_id = _pick_card_for_language(rows, title, conn)
            if card_id:
                return card_id, _detect_finish_from_title(title)

    return None, None


_NAME_SPLIT_RE = re.compile(
    r"\s+\d{2,3}\b|\s+(?:Holo|Reverse|Cosmos|Near Mint|NM|LP|MP|HP|Pokemon|Pokémon|Trick|Gem Pack|Promo|McDonald|STAMP|COSMOS|SPARKLE)",
    re.IGNORECASE,
)


def _strip_accents(card_id: str, conn: sqlite3.Connection, target_name: str) -> bool:
    """Check if a card's name matches after stripping accents."""
    import unicodedata

    row = conn.execute("SELECT name FROM cards WHERE id = ?", (card_id,)).fetchone()
    if not row:
        return False
    db_name = row["name"]
    normalized = unicodedata.normalize("NFD", db_name)
    stripped = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return stripped.lower() == target_name.lower()


def _match_card_from_title_alias(title: str, conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """Last-resort matcher: find a set via alias patterns and extract card name
    from the beginning of the title. Works for titles without card numbers or
    dash-format structure."""
    for alias_re, db_set_template in _TITLE_SET_ALIASES:
        am = alias_re.search(title)
        if not am:
            continue
        db_set = db_set_template.format(*am.groups()) if am.groups() else db_set_template
        pre_alias = title[: am.start()].strip().rstrip(" -")
        name_part = re.sub(r"[\(\[].*?[\)\]]", "", pre_alias).strip()
        name_part = re.sub(r"\s+\d{1,3}\s+P\s*$", "", name_part).strip()
        candidate = _NAME_SPLIT_RE.split(name_part, maxsplit=1)[0].strip()
        if not candidate or len(candidate) < 2:
            continue

        card_number = None
        raw_card_number = None
        search_area = title[: am.end()]
        num_m = re.search(r"\b(\d{1,3})\s+P\b", search_area)
        if num_m:
            card_number = num_m.group(1).lstrip("0") or "0"
        if not card_number:
            alpha_m = re.search(r"\b([A-Z]+\d{1,4})\s+(?:P\b|Holo)", search_area)
            if alpha_m:
                card_number = alpha_m.group(1)
        if not card_number:
            hash_m = re.search(r"#(\d{1,3})\b", search_area)
            if hash_m:
                card_number = hash_m.group(1).lstrip("0") or "0"
        if not card_number:
            num_slash_m = _NUM_RE.search(search_area)
            if num_slash_m:
                raw_card_number = num_slash_m.group(1)
                card_number = raw_card_number.lstrip("0") or "0"
        if not card_number:
            bare_m = re.search(r"\b(\d{1,4})\s*$", pre_alias)
            if bare_m:
                card_number = bare_m.group(1).lstrip("0") or "0"

        pkmn_pfx = re.match(r"^Pok[eé]mon\s+", candidate, re.IGNORECASE)
        if pkmn_pfx:
            candidate = candidate[pkmn_pfx.end() :]

        if card_number:
            rows = conn.execute(
                "SELECT id, name FROM cards WHERE number = ? AND set_name = ?",
                (card_number, db_set),
            ).fetchall()
            card_id = _pick_card_for_language(rows, title, conn)
            if card_id:
                matched_name = next((r["name"] for r in rows if r["id"] == card_id), "")
                if candidate.lower() in matched_name.lower() or matched_name.lower().startswith(candidate.lower()):
                    return card_id, _detect_finish_from_title(title)
            card_id = _fallback_by_set_id(card_number, raw_card_number or card_number, db_set, title, conn)
            if card_id:
                fb_row = conn.execute("SELECT name, name_en FROM cards WHERE id = ?", (card_id,)).fetchone()
                if fb_row:
                    cand_l = candidate.lower()
                    for col in ("name", "name_en"):
                        val = (fb_row[col] or "").lower()
                        if val and (cand_l in val or val.startswith(cand_l)):
                            return card_id, _detect_finish_from_title(title)

        def _verify_number(cid: str, _cn: str | None = card_number) -> bool:
            if not _cn or not cid:
                return True
            row = conn.execute("SELECT number FROM cards WHERE id = ?", (cid,)).fetchone()
            return not row or (row["number"].lstrip("0") or "0") == _cn

        rows = conn.execute(
            "SELECT id FROM cards WHERE name = ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
            (candidate, db_set),
        ).fetchall()
        card_id = _pick_card_for_language(rows, title, conn)
        if card_id and _verify_number(card_id):
            return card_id, _detect_finish_from_title(title)
        rows = conn.execute(
            "SELECT id FROM cards WHERE name_en = ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
            (candidate, db_set),
        ).fetchall()
        card_id = _pick_card_for_language(rows, title, conn)
        if card_id and _verify_number(card_id):
            return card_id, _detect_finish_from_title(title)
        for col in ("name", "name_en"):
            rows = conn.execute(
                f"SELECT id FROM cards WHERE {col} LIKE ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
                (candidate + "%", db_set),
            ).fetchall()
            card_id = _pick_card_for_language(rows, title, conn)
            if card_id and _verify_number(card_id):
                return card_id, _detect_finish_from_title(title)
    return None, None


_TYPO_MAP: dict[str, str] = {
    "Gyrados": "Gyarados",
    "Amphoras": "Ampharos",
    "Fighing": "Fighting",
    "Telepath Energy": "Telepath P Energy",
}

_FINISH_STRIP_RE = re.compile(
    r"\s+(?:Master\s*Ball|Pokeball|Poke\s*Ball|Masterball|Fire Energy|Water Energy|"
    r"Darkness Energy|Fighting Energy|Lightning Energy|Psychic Energy|Normal Energy|"
    r"Grass Energy|Metal Energy|Shattered|SPARKLE|COSMOS)\b",
    re.IGNORECASE,
)

_RARITY_SUFFIX_RE = re.compile(r"\s+(?:IR|SIR|SAR|AR|SR|RR|R|C|U|HR)\s*$")

_PSA_TITLE_RE = re.compile(r"^(.+?)\s+(?:IR|SIR|SAR|SR|HR)\s*-\s*(.+?)\s+Pok[eé]mon\s+TCG", re.IGNORECASE)

_NO_SET_DASH_RE = re.compile(r"^(.+?)\s+-\s+\(")

_RARITY_WORD_RE = re.compile(
    r"\s+(?:Common|Uncommon|Rare|Ultra Rare|Secret Rare|Illustration Rare|"
    r"Special Art Rare|Hyper Rare|Double Rare|Amazing Rare)\b",
    re.IGNORECASE,
)
_SET_CODE_TRAIL_RE = re.compile(r"\s+[A-Z]{2,5}:\s*$")
_YEAR_PREFIX_RE = re.compile(r"^\d{4}\s+(?:Pokemon\s+)?(?:Japan\s+)?", re.IGNORECASE)


def _clean_candidate(raw: str) -> str:
    """Strip trailing dashes, numbers, punctuation from a candidate name."""
    c = raw.strip().rstrip(" -#").strip()
    c = re.sub(r"\s+-\s+ex\s*$", "", c, flags=re.IGNORECASE).strip()
    c = re.sub(r"\s+#\d+\s*$", "", c).strip()
    return c


def _match_card_fallback(title: str, conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """Aggressive last-resort matcher: tries name-only lookups, typo correction,
    finish stripping, and PSA/Gem Pack-specific parsing."""

    psa_m = _PSA_TITLE_RE.match(title)
    if psa_m:
        card_name = psa_m.group(1).strip()
        raw_set = psa_m.group(2).strip()
        for name in _name_variants(card_name):
            for s in (raw_set, _normalize_set_name(raw_set)):
                for col in ("name", "name_en"):
                    rows = conn.execute(
                        f"SELECT id FROM cards WHERE {col} = ? AND set_name = ?",
                        (name, s),
                    ).fetchall()
                    card_id = _pick_card_for_language(rows, title, conn)
                    if card_id:
                        return card_id, _detect_finish_from_title(title)

    dash_m = re.match(r"^(.+?)\s+-\s+(.+?)(?:\s+\(|\s+Pok[eé]mon|\s+PSA|\s*$)", title)
    if dash_m:
        card_raw = re.sub(r"[\(\[].*?[\)\]]", "", dash_m.group(1)).strip()
        card_name = _clean_candidate(card_raw)
        raw_set = dash_m.group(2).strip()
        raw_set = re.sub(r"\s*\(.*", "", raw_set).strip()
        set_candidates = [raw_set, _normalize_set_name(raw_set)]
        for name in _name_variants(card_name):
            for s in set_candidates:
                for col in ("name", "name_en"):
                    rows = conn.execute(
                        f"SELECT id FROM cards WHERE {col} = ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
                        (name, s),
                    ).fetchall()
                    card_id = _pick_card_for_language(rows, title, conn)
                    if card_id:
                        return card_id, _detect_finish_from_title(title)
        for s in set_candidates:
            for col in ("name", "name_en"):
                rows = conn.execute(
                    f"SELECT id FROM cards WHERE {col} LIKE ? || '%' AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
                    (card_name, s),
                ).fetchall()
                card_id = _pick_card_for_language(rows, title, conn)
                if card_id:
                    return card_id, _detect_finish_from_title(title)

    for alias_re, db_set_template in _TITLE_SET_ALIASES:
        am = alias_re.search(title)
        if not am:
            continue
        db_set = db_set_template.format(*am.groups()) if am.groups() else db_set_template
        pre = title[: am.start()]
        pre = re.sub(r"[\(\[].*?[\)\]]", "", pre).strip()
        pre = _YEAR_PREFIX_RE.sub("", pre).strip()
        pre = _FINISH_STRIP_RE.sub("", pre).strip()
        pre = _RARITY_WORD_RE.sub("", pre).strip()
        pre = _SET_CODE_TRAIL_RE.sub("", pre).strip()
        pre = re.sub(r"\s+\d{1,4}\s*$", "", pre).strip()
        pre = re.sub(r"\s+S\d{1,2}[a-z]?\s*$", "", pre).strip()
        candidate = _clean_candidate(_NAME_SPLIT_RE.split(pre, maxsplit=1)[0])
        if not candidate or len(candidate) < 2 or candidate.isdigit():
            continue
        for name in _name_variants(candidate):
            for col in ("name", "name_en"):
                rows = conn.execute(
                    f"SELECT id FROM cards WHERE {col} = ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
                    (name, db_set),
                ).fetchall()
                card_id = _pick_card_for_language(rows, title, conn)
                if card_id:
                    return card_id, _detect_finish_from_title(title)
        for name in _name_variants(candidate):
            for col in ("name", "name_en"):
                rows = conn.execute(
                    f"SELECT id FROM cards WHERE {col} LIKE ? AND set_name = ? ORDER BY tcgplayer_price_market ASC NULLS LAST",
                    (name + "%", db_set),
                ).fetchall()
                card_id = _pick_card_for_language(rows, title, conn)
                if card_id:
                    return card_id, _detect_finish_from_title(title)
        post = title[am.end() :]
        post_num = re.search(r"\b(\d{1,4})\b", post)
        if post_num:
            card_num = post_num.group(1).lstrip("0") or "0"
            raw_num = post_num.group(1)
            for n in (card_num, raw_num):
                rows = conn.execute(
                    "SELECT id FROM cards WHERE number = ? AND set_name = ?",
                    (n, db_set),
                ).fetchall()
                card_id = _pick_card_for_language(rows, title, conn)
                if card_id:
                    return card_id, _detect_finish_from_title(title)

    num_m = _NUM_RE.search(title)
    if num_m:
        card_number = num_m.group(1).lstrip("0") or "0"
        raw_number = num_m.group(1)
        total = int(num_m.group(2))
        rows = conn.execute(
            "SELECT id, set_name, name, name_en FROM cards WHERE number IN (?, ?) ORDER BY LENGTH(set_name) DESC",
            (card_number, raw_number),
        ).fetchall()
        if rows and total > 0:
            title_l = title.lower()
            for r in rows:
                max_num = conn.execute(
                    "SELECT MAX(CAST(number AS INTEGER)) as mx FROM cards WHERE set_name = ?",
                    (r["set_name"],),
                ).fetchone()
                if max_num and max_num["mx"] and abs(max_num["mx"] - total) <= 5:
                    card_name = (r["name"] or "").lower()
                    card_name_en = (r["name_en"] or "").lower()
                    if (card_name and card_name in title_l) or (card_name_en and card_name_en in title_l):
                        return r["id"], _detect_finish_from_title(title)

    name_part = re.sub(r"[\(\[].*?[\)\]]", "", title).strip()
    name_part = _YEAR_PREFIX_RE.sub("", name_part).strip()
    name_part = re.sub(r"^Pok[eé]mon\s+", "", name_part, flags=re.IGNORECASE)
    candidate = _clean_candidate(_NAME_SPLIT_RE.split(name_part, maxsplit=1)[0])
    if candidate and len(candidate) >= 2 and not candidate.isdigit():
        for name in _name_variants(candidate):
            for col in ("name", "name_en"):
                rows = conn.execute(f"SELECT id FROM cards WHERE {col} = ?", (name,)).fetchall()
                card_id = _pick_card_for_language(rows, title, conn)
                if card_id:
                    return card_id, _detect_finish_from_title(title)
        for col in ("name", "name_en"):
            rows = conn.execute(
                f"SELECT id FROM cards WHERE {col} LIKE ? || '%'",
                (candidate,),
            ).fetchall()
            card_id = _pick_card_for_language(rows, title, conn)
            if card_id:
                return card_id, _detect_finish_from_title(title)

    return None, None


def _name_variants(name: str) -> list[str]:
    """Generate spelling variants for a card name."""
    variants = [name]
    corrected = _TYPO_MAP.get(name)
    if corrected:
        variants.append(corrected)
    for word, fix in _TYPO_MAP.items():
        if word in name:
            variants.append(name.replace(word, fix))
    stripped = _RARITY_SUFFIX_RE.sub("", name)
    if stripped != name:
        variants.append(stripped)
    if " Ex " in name or name.endswith(" Ex"):
        variants.append(name.replace(" Ex", " ex"))
    if name.endswith(" EX"):
        variants.append(name[:-3].strip() + " ex")
        variants.append(name[:-3].strip() + "-EX")
    # Basic energies are often listed without the "Basic" prefix
    # ("Lightning Energy" → DB name "Basic Lightning Energy")
    if name.endswith(" Energy") and not name.startswith("Basic "):
        variants.append("Basic " + name)
    return list(dict.fromkeys(variants))
