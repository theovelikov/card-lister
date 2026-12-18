"""
Analysis functions for the eBay inventory cache.

Duplicate title detection, broken title detection, and suggested fixes.
Operates on the cached data — never touches the eBay API directly.
"""

from __future__ import annotations

import re
from collections import defaultdict

from app.services.title_parsing import (
    BALL_STAMPS,
    CONDITIONS,
    FILLER_WORDS,
    NON_NAME_WORDS,
    REVERSE_STAMPS,
    extract_card_number,
    extract_condition,
    extract_finish,
    extract_finish_key,
    extract_language,
    extract_pokemon_name,
    extract_stamp,
    extract_variant,
    extract_year,
    normalize_language,
)


def _normalize_exact_title(title: str) -> str:
    """Comparison key for the exact matcher: casefold, collapse whitespace,
    strip eBay's trailing "(2)" relist counter. Nothing riskier — bracketed
    qualifiers like [JPN] must keep listings apart."""
    t = re.sub(r"\s+", " ", title.strip().casefold())
    return re.sub(r"\s\(\d+\)$", "", t)


def find_duplicate_titles(cache_data: dict, inventory_identity: dict[str, dict] | None = None) -> list[dict]:
    """Find items sharing the same (normalized) title.

    Returns groups sorted by count descending.
    """
    title_groups: dict[tuple, list[dict]] = defaultdict(list)
    for item in cache_data.get("items", []):
        title = _normalize_exact_title(item.get("title", ""))
        entry = (inventory_identity or {}).get(str(item.get("item_id", "")))
        identity, source = _identity_key(item, entry)
        trusted = _trusted_inventory_entry(item, entry, source)
        finish, _, f_conflict = _resolve_finish(item, trusted)
        condition, _, c_conflict = _resolve_condition(item, trusted)
        language = _resolve_language(item, entry)
        if title and source != "disputed" and not (f_conflict or c_conflict or language == "conflicting"):
            aspects = item.get("aspects") or {}
            explicit_identity = tuple(
                aspects.get(field, "").casefold() for field in ("Card Name", "Card Number", "Set")
            )
            key = (title, identity, explicit_identity, finish, condition, language, _printing_key(item))
            title_groups[key].append(item)

    duplicates = []
    for group_items in title_groups.values():
        if len(group_items) > 1:
            duplicates.append(
                {
                    "title": group_items[0].get("title", "").strip(),
                    "count": len(group_items),
                    "items": [_item_summary(it) for it in group_items],
                }
            )

    duplicates.sort(key=lambda d: d["count"], reverse=True)
    return duplicates


def _is_broken_title(item: dict) -> bool:
    """A title is broken if the card name is missing (starts with '- (')."""
    title = item.get("title", "").strip()
    return title.startswith(("- (", "-("))


def find_broken_titles(cache_data: dict) -> list[dict]:
    """Find cached items with broken titles and compute suggested fixes.

    Uses ItemSpecifics (aspects) to reconstruct what the title should be.
    """
    broken = []
    for item in cache_data.get("items", []):
        if not _is_broken_title(item):
            continue

        aspects = item.get("aspects", {})
        card_name = aspects.get("Card Name", "")
        set_name = aspects.get("Set", "")

        if not card_name:
            continue

        old_title = item.get("title", "").strip()
        suffix = old_title.lstrip("- ").strip() if old_title.startswith("-") else old_title

        if set_name:
            new_title = f"{card_name} - {set_name} {suffix}"
        else:
            new_title = f"{card_name} {suffix}"

        new_title = new_title.strip()
        if len(new_title) > 80:
            new_title = new_title[:77].rsplit(" ", 1)[0] + "..."

        broken.append(
            {
                "item_id": item.get("item_id", ""),
                "sku": item.get("sku", ""),
                "old_title": old_title,
                "new_title": new_title,
                "card_name": card_name,
                "set_name": set_name,
                "price": item.get("price", 0),
                "image_url": item.get("image_url", ""),
            }
        )

    return broken


# ---------------------------------------------------------------------------
# Fuzzy duplicate detection
# ---------------------------------------------------------------------------


def _aspects_card_key(item: dict) -> str | None:
    """Return a card identity key from eBay aspects, or None if key fields missing."""
    aspects = item.get("aspects", {})
    name = aspects.get("Card Name", "").strip()
    number = aspects.get("Card Number", "").strip()
    if not name or not number:
        return None
    set_name = aspects.get("Set", "").strip()
    return f"{name.lower()}|{set_name.lower()}|{number}"


_COND_ALIASES = {label: code for label, code in CONDITIONS}
# The valid short codes ("nm", "lp", …). Guards the eBay condition descriptor,
# which also carries non-grade values like "Graded" for slabs.
_KNOWN_CONDITION_CODES = frozenset(_COND_ALIASES.values())


def _normalize_condition_value(cond: str) -> str:
    """Normalize a condition string (DB or title) to its short code."""
    c = (cond or "").strip().lower()
    return _COND_ALIASES.get(c, c)


_ONE_WORD_BALL_RE = re.compile(r"\b(" + "|".join(s.replace(" ", "") for s in BALL_STAMPS if " " in s) + r")\b")
_BALL_SPLIT = {s.replace(" ", ""): s for s in BALL_STAMPS if " " in s}


def _normalize_finish_value(finish: str, *, number: str = "", name: str = "") -> str:
    """Normalize a finish string (DB or title) into a comparable key.

    DB finish values can carry title fragments ("Poke Ball Reverse Holo 150
    Colorless") — re-parsing through :func:`extract_finish` strips those.
    Also strips trailing digit junk, unifies one-word ball stamp spellings
    ("pokeball" -> "poke ball"), and snake_cases. Empty -> "normal".
    """
    raw = (finish or "").strip().replace("Poké", "Poke").replace("poké", "poke")
    prefix = re.fullmatch(r"(.+?)\s+normal", raw, re.IGNORECASE)
    if prefix:
        qualifier = prefix[1].strip()
        own_number = qualifier.isdigit() and number and _collector_number(qualifier) == _collector_number(number)
        female = qualifier.lower() == "f" and bool(re.fullmatch(r"nidoran\s*(?:♀|f|female)", name, re.IGNORECASE))
        if own_number or female:
            raw = "Normal"
    if re.fullmatch(r"non[- ]?holo(?:foil)?|normal", raw, re.IGNORECASE):
        return "normal"
    f = (extract_finish(raw) or raw).lower()
    f = re.sub(r"\s+\d+$", "", f)
    f = _ONE_WORD_BALL_RE.sub(lambda m: _BALL_SPLIT[m.group(1)], f)
    f = re.sub(r"\s+", "_", f.strip())
    return f or "normal"


def _db_resolved(inv_entry: dict | None, field: str, normalizer) -> str:
    """The sole normalized value of a multi-value DB field, or "" when
    absent or genuinely conflicting. Normalizing first keeps junk-suffix
    variants of the same value ("Reverse Holo" / "Reverse Holo 150") from
    reading as a conflict."""
    values = {normalizer(v) for v in (inv_entry or {}).get(field) or set()}
    if len(values) == 1:
        return next(iter(values))
    return ""


# Rarities that only exist as holofoil prints. A title naming one of these
# with no finish keyword (or a bogus "Normal") is still a holo card — without
# this, "Double Rare Holo" and "Double Rare Normal" of the same card land in
# different finish sub-groups. Grouping-local: extract_finish stays untouched
# because it also feeds listing creation and order sync.
_IMPLIED_HOLO_RARITIES = (
    "special illustration rare",
    "illustration rare",
    "double rare",
    "ultra rare",
    "hyper rare",
    "secret rare",
)


def _resolve_finish(item: dict, inv_entry: dict | None) -> tuple[str, str, bool]:
    """Resolve finish for detection; contradictory descriptions require review.

    Only the card's own number and Nidoran female qualifier are removable
    Normal prefixes. Legacy rarity-implied Holo remains a correction candidate.
    """
    title = item.get("title", "").replace("Poké", "Poke").replace("poké", "poke")
    aspects = {} if _aspects_contaminated(item) else item.get("aspects") or {}
    identity = inv_entry or {}
    number = identity.get("card_number") or aspects.get("Card Number") or extract_card_number(title) or ""
    name = identity.get("card_name") or aspects.get("Card Name") or ""

    def normalize(raw: str) -> str:
        return _normalize_finish_value(raw, number=number, name=name)

    db_values = {normalize(v) for v in identity.get("finishes", ()) if v}
    db_finish = next(iter(db_values)) if len(db_values) == 1 else ""
    aspect_raw = aspects.get("Finish", "")
    aspect_finish = normalize(aspect_raw) if aspect_raw else ""
    nonholo = bool(re.search(r"\bnon[- ]?holo(?:foil)?\b", title, re.IGNORECASE))
    title_raw = "Normal" if nonholo else extract_finish(title)
    implied = any(r in title.lower() for r in _IMPLIED_HOLO_RARITIES)
    if not title_raw and not implied and re.search(r"\bnormal\b", title, re.IGNORECASE):
        # Keep structured qualifiers such as a copyright/stamp prefix intact.
        title_raw = next(
            (raw for raw in (aspect_raw, db_finish.replace("_", " ")) if raw and normalize(raw).endswith("normal")),
            "Normal",
        )
    stamp = extract_stamp(title) if not title_raw else ""
    title_finish = normalize(title_raw) if title_raw else ""
    if title_finish and "stamped" in title.lower() and "stamped" not in title_finish:
        title_finish = f"stamped_{title_finish}"
    if stamp:
        stamp = normalize(stamp)
        title_finish = db_finish if db_finish.startswith(stamp) else stamp
    if title_finish:
        value, source = title_finish, "title"
    elif implied:
        value, source = "holo", "title"
    elif db_finish:
        value, source = db_finish, "db"
    elif aspect_finish:
        value, source = aspect_finish, "aspects"
    else:
        value, source = "normal", "default"
    corrected = any(
        normalize(raw) != _normalize_finish_value(raw) for raw in [aspect_raw, *identity.get("finishes", ())] if raw
    )
    conflicting = len(db_values) > 1 or any(v != value for v in [*db_values, aspect_finish] if v)
    conflicting |= value != "normal" and bool(re.search(r"\bnormal\b", title, re.IGNORECASE))
    if nonholo:
        conflicting |= bool(extract_finish(re.sub(r"\bnon[- ]?holo(?:foil)?\b", "", title, flags=re.IGNORECASE)))
    return value, source, conflicting or corrected


def _resolve_language(item: dict, inv_entry: dict | None) -> str:
    """Use explicit evidence only; blank imported rows do not establish English."""
    texts = [item.get("title", "")]
    if inv_entry and all(inv_entry.get(k) for k in ("card_name", "set_name", "card_number")):
        if "language" in inv_entry.get("identity_conflicts", ()):
            return "conflicting"
        texts.append(f"[{inv_entry.get('language', '')}]")
    if not _aspects_contaminated(item):
        texts.append(f"[{(item.get('aspects') or {}).get('Language', '')}]")
    values = set()
    for text in texts:
        # Parse markers independently, including multi-valued specifics.
        for token in re.findall(r"\[[a-zA-Z]+\]|\b[a-zA-Z]+\b", text):
            if language := extract_language(token):
                values.add(normalize_language(language))
    return next(iter(values)) if len(values) == 1 else "conflicting" if values else "unknown"


def _printing_key(item: dict) -> tuple:
    """Keep editions, copyright years, game and grading separate in every tier."""
    title = item.get("title", "").lower()
    aspects = item.get("aspects") or {}
    edition = tuple(re.findall(r"\b(?:1st edition|first edition|unlimited|shadowless)\b", title))
    years = tuple(sorted(set(re.findall(r"\b(?:19|20)\d{2}\b", title))))
    return edition, years, aspects.get("Game", "").casefold(), aspects.get("Graded", "").casefold()


def _resolve_condition(item: dict, inv_entry: dict | None) -> tuple[str, str, bool]:
    """Resolve an item's condition. Same contract as :func:`_resolve_finish`;
    the default is ``nm`` (unmarked listings are near mint far more often
    than not, but callers downgrade group confidence when defaulted).

    Trust order is title > ``resolved_condition`` > db > default.
    ``resolved_condition`` is the eBay condition descriptor the cache
    enrichment already resolved for every item — a real signal, so preferring
    it over the blanket ``nm`` guess stops a graded-in-title listing from
    grouping with an unmarked one purely because both defaulted.
    """
    title_cond = extract_condition(item.get("title", ""))
    db_cond = _db_resolved(inv_entry, "conditions", _normalize_condition_value)
    ebay_cond = _normalize_condition_value(item.get("resolved_condition") or "")
    db_conflict = len({_normalize_condition_value(v) for v in (inv_entry or {}).get("conditions", ())}) > 1
    if title_cond:
        # Explicit title condition wins the key, same as finish.
        return (
            title_cond,
            "title",
            db_conflict
            or bool(db_cond and db_cond != title_cond)
            or bool(ebay_cond in _KNOWN_CONDITION_CODES and ebay_cond != title_cond),
        )
    ebay_cond = _normalize_condition_value(item.get("resolved_condition") or "")
    if ebay_cond and ebay_cond in _KNOWN_CONDITION_CODES:
        return ebay_cond, "ebay", db_conflict or bool(db_cond and db_cond != ebay_cond)
    if db_cond:
        return db_cond, "db", False
    return "nm", "default", db_conflict


def _norm_identity_name(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", "", (name or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _identity_set_tokens(set_name: str) -> frozenset[str]:
    """Comparable set tokens from a full set-name string (DB or aspects).

    Token-based so "Scarlet & Violet" (DB) and "Scarlet Violet" (aspects)
    compare equal; digit tokens are kept — they distinguish sets like "151".
    """
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (set_name or "").lower())
    return frozenset(t for t in cleaned.split() if len(t) > 1 or t.isdigit())


def _identity_set_key(set_name: str) -> str:
    return ",".join(sorted(_identity_set_tokens(set_name)))


# Era prefixes and boilerplate that appear in verbose set spellings ("SV:
# Scarlet & Violet 151") but carry no set identity of their own. Deliberately
# excludes "mega"/"evolution"/"promo" — those distinguish real sets.
_GENERIC_SET_TOKENS = frozenset(
    {
        "pokemon",
        "tcg",
        "card",
        "cards",
        "sv",
        "swsh",
        "sm",
        "xy",
        "bw",
        "me",
        "scarlet",
        "violet",
        "sword",
        "shield",
        "sun",
        "moon",
    }
)

# Set-code tokens like "swsh10", "sv3pt5", "me02", "s10b" — an era prefix
# followed by digits. They ride along in verbose spellings ("SWSH10: Astral
# Radiance") without naming the set.
_ERA_CODE_RE = re.compile(r"^(?:sv|swsh|sm|xy|bw|me|s)\d+[a-z0-9]*$")


def _strip_generic_set_tokens(tokens: frozenset[str]) -> frozenset[str]:
    return frozenset(t for t in tokens if t not in _GENERIC_SET_TOKENS and not _ERA_CODE_RE.match(t))


def _expand_set_era(tokens: frozenset[str]) -> frozenset[str]:
    eras = {
        "swsh": ("sword", "shield"),
        "sv": ("scarlet", "violet"),
        "sm": ("sun", "moon"),
        "bw": ("black", "white"),
        "me": ("mega", "evolution"),
    }
    return frozenset(word for token in tokens for word in eras.get(token, (token,)))


def _set_key_compatible(ra: frozenset[str], rb: frozenset[str]) -> bool:
    """Whether two identity-key set-token sets name the same set.

    Different identity sources spell the same set differently (DB "151" vs
    aspects "SV: Scarlet & Violet 151"), so exact equality is too strict.
    With ``S(x)`` = the distinctive tokens (era prefixes, era codes, and
    boilerplate stripped):

    - equal raw sets always match (everything grouped under exact keys today
      keeps grouping);
    - two distinctive spellings match only when their stripped tokens are
      EQUAL — "SWSH10: Astral Radiance" matches "Astral Radiance", while
      subset-shaped pairs ("Scarlet & Violet Energies" inside "Mega Evolution
      Energies") and single-shared-word pairs (Hidden/Shining Fates) stay
      apart;
    - two era-base names (stripped empty) match on any raw overlap;
    - era-base vs distinctive never match — "Scarlet & Violet" is not "…151",
      and a bare "SV" member can't bridge two clusters.
    """
    if not ra or not rb:
        return False
    if ra == rb:
        return True
    sa = _strip_generic_set_tokens(ra)
    sb = _strip_generic_set_tokens(rb)
    if sa and sb:
        if "promo" in sa or "promos" in sa:
            return _expand_set_era(ra) == _expand_set_era(rb)
        return sa == sb
    if not sa and not sb:
        return bool(ra & rb)
    return False


def _title_tokens_excluding_name(title: str, card_name: str) -> frozenset[str]:
    """Set-ish tokens from a title, excluding a KNOWN card name's words.

    Unlike :func:`_extract_set_tokens` this doesn't depend on
    ``extract_pokemon_name`` — delimiter-less titles make that extractor
    swallow the set words along with the name, which would blind the
    contaminated-aspects guard.
    """
    cleaned = re.sub(r"\b\d{1,4}\s*/\s*\d{1,4}\b", "", title)
    cleaned = re.sub(r"\(.*?\)", "", cleaned)
    cleaned = re.sub(r"[^a-z0-9\s]", "", cleaned.lower())
    skip = _NON_NAME_WORDS | _FILLER_WORDS | _ENERGY_TYPES | _PACKAGING_WORDS | set(card_name.split())
    return frozenset(t for t in cleaned.split() if t not in skip and len(t) > 1 and not t.isdigit())


def _aspects_contaminated(item: dict) -> bool:
    """Whether this listing's eBay aspects were cloned from a different card.

    A title whose set words are entirely disjoint from the aspect ``Set`` means
    the item specifics came from a donor listing (see
    ``scripts/fix_contaminated_aspects.py``). ≥2 title tokens are required so a
    single stray word can't disqualify legitimate aspects; real set names in
    titles carry several.

    Shared by :func:`_identity_key` (which rejects the aspect identity) and
    :func:`_resolve_finish` (which must not borrow a donor's ``Finish``).
    Aspects with no usable card name are treated as uncontaminated — there is
    nothing to compare the title against, and the finish may still be genuine.
    """
    aspects = item.get("aspects") or {}
    a_name = _norm_identity_name(aspects.get("Card Name", ""))
    if not a_name:
        return False
    t_toks = _title_tokens_excluding_name(item.get("title", ""), a_name)
    a_toks = _set_tokens_from_str((aspects.get("Set") or "").strip())
    return len(t_toks) >= 2 and bool(a_toks) and not (t_toks & a_toks)


def _identity_key(item: dict, inv_entry: dict | None) -> tuple[str | None, str]:
    """Card-identity bucket key + source (``internal``/``aspects``/``title``).

    Trust order: consistent inventory-DB rows, then eBay aspects (guarded
    against stale donor aspects — see fix_contaminated_aspects.py), then title
    parsing. All sources normalize to the same ``name|set-tokens|number`` shape
    so listings bucket together regardless of which source keyed them.

    A listing whose stocked rows name a different collector number than its own
    title gets no key at all, source ``disputed``: we do not know which card
    ships from it, and combining is destructive.
    """
    title = item.get("title", "")
    t_number = _collector_number(extract_card_number(title))
    aspects = item.get("aspects") or {}
    if " - " in title:
        title_name = _norm_identity_name(re.sub(r"^pokemon\s+", "", title.split(" - ", 1)[0], flags=re.IGNORECASE))
        for raw_name in ((inv_entry or {}).get("card_name", ""), aspects.get("Card Name", "")):
            if raw_name and title_name != _norm_identity_name(raw_name):
                return None, "disputed"
    if inv_entry and inv_entry.get("identity_conflicts"):
        return None, "disputed"
    if inv_entry:
        name = _norm_identity_name(inv_entry.get("card_name", ""))
        set_name = inv_entry.get("set_name", "")
        number = _collector_number(inv_entry.get("card_number", ""))
        if number and t_number and number != t_number:
            return None, "disputed"
        if name and set_name and number:
            a_name = _norm_identity_name(aspects.get("Card Name", ""))
            a_number = _collector_number(aspects.get("Card Number", ""))
            a_set = _identity_set_tokens(aspects.get("Set", ""))
            db_set = _identity_set_tokens(set_name)
            if (
                (a_name and a_name != name)
                or (a_number and a_number != number)
                or (a_set and db_set and not _set_key_compatible(a_set, db_set))
            ):
                return None, "disputed"
        if name and _identity_set_key(set_name) and number:
            # DB rows can be misfiled (reprint-twin mismatches, catch-all set
            # pollution). Distrust the DB identity when the listing title
            # names a conflicting card number or a disjoint set.
            t_num = _collector_number(extract_card_number(title))
            t_toks = _title_tokens_excluding_name(title, name)
            d_toks = _set_tokens_from_str(set_name)
            num_conflict = bool(t_num) and t_num != number
            set_conflict = len(t_toks) >= 2 and bool(d_toks) and not (t_toks & d_toks)
            if not num_conflict and not set_conflict:
                return f"{name}|{_identity_set_key(set_name)}|{number}", "internal"
            if num_conflict or set_conflict:
                # Do not replace contradictory inventory evidence with a
                # more convenient aspect/title identity.
                return None, "disputed"

    aspects = item.get("aspects") or {}
    a_name = _norm_identity_name(aspects.get("Card Name", ""))
    a_number = _collector_number(aspects.get("Card Number", ""))
    if a_name and a_number:
        if t_number and t_number != a_number and not _aspects_contaminated(item):
            return None, "disputed"
        a_set = (aspects.get("Set") or "").strip()
        if _identity_set_key(a_set) and not _aspects_contaminated(item):
            return f"{a_name}|{_identity_set_key(a_set)}|{a_number}", "aspects"

    name = extract_pokemon_name(title)
    if name and (variant := extract_variant(title)):
        name = f"{name} {variant}"
    number = _collector_number(extract_card_number(title))
    if name and number:
        set_toks = ",".join(sorted(_extract_set_tokens(title) - {"jpn", "ja", "eng", "en"}))
        # Without set words the key would collapse same-number cards across
        # sets; leave those items to the tier-2 heuristics instead.
        if set_toks:
            return f"{_norm_identity_name(name)}|{set_toks}|{number}", "title"
    return None, ""


def _trusted_inventory_entry(item: dict, entry: dict | None, source: str) -> dict | None:
    """Retain stocked attributes when only a native set key required fallback.

    Blank or unrelated inventory rows still cannot supply finish/condition.
    A complete alternative source must agree on the stocked name and number.
    """
    if source == "internal":
        return entry
    if not entry or source not in ("aspects", "title"):
        return None
    if not all(entry.get(field) for field in ("card_name", "card_number", "set_name")):
        return None
    if _identity_set_key(entry["set_name"]):
        return None
    key, _ = _identity_key(item, entry)
    if key:
        name, _, number = key.split("|")
        if name == _norm_identity_name(entry["card_name"]) and number == _collector_number(entry["card_number"]):
            return entry
    return None


def _merge_compatible_identity_groups(
    identity_groups: dict[str, list[tuple[dict, str]]],
) -> dict[str, list[tuple[dict, str]]]:
    """Union tier-1 buckets that share name+number and compatible set tokens.

    Buckets are keyed ``name|set-tokens|number`` per identity source, so the
    same card can land in several buckets when sources spell the set
    differently. Connected components over :func:`_set_key_compatible` run
    only along containment chains, so a verbose spelling absorbs
    abbreviations of itself without bridging unrelated sets.
    """
    by_card: dict[tuple[str, str], list[str]] = defaultdict(list)
    for key in identity_groups:
        name, _toks, number = key.split("|")
        by_card[(name, number)].append(key)

    merged: dict[str, list[tuple[dict, str]]] = {}
    for keys in by_card.values():
        if len(keys) == 1:
            merged[keys[0]] = identity_groups[keys[0]]
            continue
        tokens = {k: frozenset(t for t in k.split("|")[1].split(",") if t) for k in keys}
        parent = {k: k for k in keys}

        def _find(k: str, parent: dict[str, str] = parent) -> str:
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        for i, a in enumerate(keys):
            for b in keys[i + 1 :]:
                if _set_key_compatible(tokens[a], tokens[b]):
                    ra, rb = _find(a), _find(b)
                    if ra != rb:
                        parent[rb] = ra

        components: dict[str, list[str]] = defaultdict(list)
        for k in keys:
            components[_find(k)].append(k)
        for comp_keys in components.values():
            members: list[tuple[dict, str]] = []
            for k in sorted(comp_keys):
                members.extend(identity_groups[k])
            merged["+".join(sorted(comp_keys))] = members
    return merged


def _split_price_incompatible(items: list[dict]) -> list[list[dict]]:
    """Greedily split a group into price-compatible clusters (see
    :func:`_prices_compatible`)."""
    clusters: list[list[dict]] = []
    for it in sorted(items, key=lambda x: x.get("price") or 0):
        for cluster in clusters:
            if all(_prices_compatible(it, other) for other in cluster):
                cluster.append(it)
                break
        else:
            clusters.append([it])
    return clusters


# Legacy aliases — import from app.services.title_parsing
_extract_card_number = extract_card_number
_extract_pokemon_name = extract_pokemon_name
_extract_stamp = extract_stamp
_extract_variant = extract_variant
_extract_language = extract_language
_extract_year = extract_year
_FILLER_WORDS = FILLER_WORDS
_NON_NAME_WORDS = NON_NAME_WORDS
_CONDITIONS = CONDITIONS
_BALL_STAMPS = BALL_STAMPS
_REVERSE_STAMPS = REVERSE_STAMPS


def _split_conflicting_numbers(cluster: list[dict]) -> list[list[dict]]:
    nums: dict[str, str | None] = {}
    for item in cluster:
        nums[item["item_id"]] = _extract_card_number(item.get("title", ""))

    numbered = [it for it in cluster if nums[it["item_id"]] is not None]
    promo_no_num = [it for it in cluster if nums[it["item_id"]] is None and "promo" in it.get("title", "").lower()]
    if numbered and promo_no_num:
        rest = [it for it in cluster if nums[it["item_id"]] is None and "promo" not in it.get("title", "").lower()]
        result = []
        main = numbered + rest
        if len(main) >= 2:
            result.append(main)
        if len(promo_no_num) >= 2:
            result.append(promo_no_num)
        return result

    unique_nums = {n for n in nums.values() if n is not None}
    if len(unique_nums) <= 1:
        return [cluster]

    by_num: dict[str, list[dict]] = defaultdict(list)
    for item in cluster:
        key = nums[item["item_id"]] or "__none__"
        by_num[key].append(item)

    return [sub for sub in by_num.values() if len(sub) >= 2]


_ENERGY_TYPES = frozenset(
    {
        "fire",
        "water",
        "grass",
        "lightning",
        "psychic",
        "fighting",
        "darkness",
        "metal",
        "fairy",
        "dragon",
        "colorless",
        "energy",
    }
)

_PACKAGING_WORDS = frozenset({"booster", "bundle", "supporter"})


def _extract_set_tokens(title: str) -> frozenset[str]:
    """Extract set-name tokens from a title (words that aren't the Pokemon name,
    filler, or finish indicators).  Used for grouping same-card listings."""
    cleaned = re.sub(r"\b\d{1,4}\s*/\s*\d{1,4}\b", "", title)  # remove card #
    cleaned = re.sub(r"\(.*?\)", "", cleaned)  # remove parentheticals like (NM)
    cleaned = re.sub(r"[^a-z0-9\s]", "", cleaned.lower())
    tokens = cleaned.split()
    pokemon = _extract_pokemon_name(title)
    base_skip = (
        _NON_NAME_WORDS
        | _FILLER_WORDS
        | _ENERGY_TYPES
        | _PACKAGING_WORDS
        | {"holographic", "holofoil", "jpn", "ja", "eng", "en"}
    )
    pokemon_words = frozenset(pokemon.split()) if pokemon else frozenset()
    skip = base_skip | pokemon_words
    result = frozenset(t for t in tokens if t not in skip and len(t) > 1 and not t.isdigit())
    if len(result) == 1:
        token = next(iter(result))
        if token not in _GENERIC_SET_TOKENS and re.search(rf"\b{re.escape(token.upper())}\b", title):
            from app.services.card_matching.set_resolution import resolve_set_from_title

            if canonical := resolve_set_from_title(title):
                return _identity_set_tokens(canonical)
    return result


def _normalize_title_tokens(title: str) -> set[str]:
    """Extract meaningful tokens from a title, stripping filler words."""
    cleaned = re.sub(r"\b\d{1,4}\s*/\s*\d{1,4}\b", "", title)
    cleaned = re.sub(r"[^a-z0-9\s]", "", cleaned.lower())
    tokens = cleaned.split()
    return {t for t in tokens if t not in _FILLER_WORDS and len(t) > 1 and not (t.isdigit() and len(t) <= 2)}


def _jaccard_similarity(a: set, b: set) -> float:
    """Jaccard similarity between two sets."""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _prices_compatible(a: dict, b: dict, max_ratio: float = 1.4) -> bool:
    """Return False if two items have prices that differ by more than *max_ratio*.

    Listings intentionally priced far apart are likely different cards (or
    intentionally separate) even when titles match.
    """
    pa = a.get("price") or 0
    pb = b.get("price") or 0
    if pa <= 0 or pb <= 0:
        return True
    lo, hi = (pa, pb) if pa <= pb else (pb, pa)
    return hi / lo <= max_ratio


def _cluster_by_similarity(
    items: list[dict],
    threshold: float,
    *,
    exclude_tokens: set[str] | None = None,
) -> list[list[dict]]:
    """Cluster items by title token similarity (greedy single-linkage)."""
    token_cache: dict[str, set[str]] = {}
    for it in items:
        tokens = _normalize_title_tokens(it.get("title", ""))
        if exclude_tokens:
            tokens -= exclude_tokens
        token_cache[it["item_id"]] = tokens

    assigned: set[str] = set()
    clusters: list[list[dict]] = []
    for i, item in enumerate(items):
        if item["item_id"] in assigned:
            continue
        cluster = [item]
        assigned.add(item["item_id"])
        for j in range(i + 1, len(items)):
            other = items[j]
            if other["item_id"] in assigned:
                continue
            sim = _jaccard_similarity(
                token_cache[item["item_id"]],
                token_cache[other["item_id"]],
            )
            if sim >= threshold and _prices_compatible(item, other):
                cluster.append(other)
                assigned.add(other["item_id"])
        clusters.append(cluster)
    return clusters


def _item_summary(item: dict) -> dict:
    """Extract the fields needed for a duplicate-group item entry."""
    from app.services.listing_health import resolve_display_condition

    return {
        "sku": item.get("sku", ""),
        "item_id": item.get("item_id", ""),
        "title": item.get("title", "").strip(),
        "quantity": item.get("quantity", 0),
        "price": item.get("price", 0),
        "image_url": item.get("image_url", ""),
        "condition": resolve_display_condition(item, {}),
    }


def find_fuzzy_duplicates(
    cache_data: dict,
    inventory_identity: dict[str, dict] | None = None,
    *,
    include_same_titles: bool = False,
) -> list[dict]:
    """Find items that represent the same card but have different titles.

    ``inventory_identity`` is the :func:`identity_by_listing` map — when
    provided, DB card identity/finish/condition outrank title parsing.

    Returns groups with ``match_type`` of ``internal`` (all members identified
    from inventory-DB rows), ``aspects`` (structured-data match) or
    ``title_fuzzy`` (heuristic title match), plus a ``confidence`` of ``high``
    (every member's finish + condition came from a real source, no
    DB-vs-title contradictions) or ``medium`` (something was defaulted or
    contradicted — worth eyeballing before combining).
    ``include_same_titles`` lets the combine flow build complete identity
    groups before assigning the API's exact/fuzzy labels.
    """
    items = cache_data.get("items", [])
    inv = inventory_identity or {}

    def _inv_entry(item: dict) -> dict | None:
        return inv.get(str(item.get("item_id") or ""))

    # item_id -> identity-key source, filled by the tier-1 bucketing loop.
    source_by_id: dict[str, str] = {}
    res_cache: dict[str, tuple[str, str, bool, bool]] = {}
    finish_source_by_id: dict[str, str] = {}

    def _resolution(item: dict) -> tuple[str, str, bool, bool]:
        """(finish, condition, any_defaulted, any_contradicted) per item."""
        iid = item.get("item_id", "")
        if iid not in res_cache:
            entry = _trusted_inventory_entry(item, _inv_entry(item), source_by_id.get(iid, ""))
            finish, f_src, f_conflict = _resolve_finish(item, entry)
            cond, c_src, c_conflict = _resolve_condition(item, entry)
            finish_source_by_id[iid] = f_src
            res_cache[iid] = (
                finish,
                cond,
                f_src == "default" or c_src == "default" or _resolve_language(item, _inv_entry(item)) == "unknown",
                f_conflict or c_conflict,
            )
        return res_cache[iid]

    def _preferred_primary(cluster: list[dict]) -> str:
        """The member that should survive the combine.

        Combining ends every listing but one, so the survivor's title and
        aspects become the only description buyers see. Prefer the listing that
        names its finish in the title over one whose finish had to come from
        aspects — otherwise a bare TCGplayer-export title ("… Common TCG")
        outbids a properly-titled "Cracked Ice Holo" listing purely on price
        and we keep the junk description. Ties fall to the deeper stock (more
        quantity absorbed in place) and then the higher price.
        """
        best = max(
            cluster,
            key=lambda it: (
                finish_source_by_id.get(it.get("item_id", "")) == "title",
                it.get("quantity") or 0,
                it.get("price") or 0,
            ),
        )
        return best.get("item_id", "")

    def _group_confidence(group_items: list[dict]) -> str:
        for it in group_items:
            _, _, defaulted, conflicted = _resolution(it)
            if defaulted or conflicted:
                return "medium"
        return "high"

    # --- Tier 1: identity-key grouping (DB rows > aspects > title) ---
    identity_groups: dict[str, list[tuple[dict, str]]] = defaultdict(list)
    # Items eligible for the tier-2 title heuristics: anything without a
    # trusted structured identity (no valid aspect key, or aspects rejected as
    # contaminated). Aspect/internal-keyed items stay out of tier 2 — same
    # shield against title-lookalike reprints the old code had.
    tier2_candidates: list[dict] = []

    for item in items:
        key, source = _identity_key(item, _inv_entry(item))
        source_by_id[item.get("item_id", "")] = source
        if source == "disputed" or _resolve_language(item, _inv_entry(item)) == "conflicting":
            continue
        if key:
            identity_groups[key].append((item, source))
        if source in ("", "title"):
            tier2_candidates.append(item)

    results: list[dict] = []

    for key, members in _merge_compatible_identity_groups(identity_groups).items():
        if len(members) < 2:
            continue
        sub_groups: dict[str, list[dict]] = defaultdict(list)
        meta: dict[str, dict] = {}
        for it, id_source in members:
            finish, cond, defaulted, conflicted = _resolution(it)
            title = it.get("title", "")
            sub_key = (
                f"{finish}|{_resolve_language(it, _inv_entry(it))}|{_printing_key(it)}|{cond}|{_extract_variant(title)}"
            )
            sub_groups[sub_key].append(it)
            meta[it["item_id"]] = {
                "id_source": id_source,
                "defaulted": defaulted,
                "conflicted": conflicted,
            }

        for sub_items in sub_groups.values():
            if len(sub_items) < 2:
                continue
            infos = [meta[it["item_id"]] for it in sub_items]
            confidence = "high"
            if any(i["defaulted"] or i["conflicted"] for i in infos):
                confidence = "medium"
            sources = {i["id_source"] for i in infos}
            if sources == {"internal"}:
                match_type = "internal"
            elif "title" not in sources:
                match_type = "aspects"
            else:
                match_type = "title_fuzzy"

            # High-confidence identity matches skip the price gate (a wide
            # price spread is surfaced for review, not suppressed); everything
            # else keeps it.
            if confidence == "high" and match_type in ("internal", "aspects"):
                clusters = [sub_items]
            else:
                clusters = _split_price_incompatible(sub_items)
            for cluster in clusters:
                if len(cluster) < 2:
                    continue
                titles = {it.get("title", "").strip() for it in cluster}
                if len(titles) <= 1 and not include_same_titles:
                    continue
                if len({_normalize_exact_title(it.get("title", "")) for it in cluster}) == 1 and any(
                    _resolution(it)[3] for it in cluster
                ):
                    continue
                results.append(
                    {
                        "match_type": match_type,
                        "confidence": confidence,
                        "card_key": key,
                        "count": len(cluster),
                        "titles": sorted(titles),
                        "preferred_primary": _preferred_primary(cluster),
                        "items": [_item_summary(it) for it in cluster],
                    }
                )

    # --- Tier 2: Title-based fuzzy matching for items without a trusted
    # structured identity, minus anything tier 1 already matched ---
    tier1_matched_ids = {it["item_id"] for r in results for it in r["items"]}
    leftover = [it for it in tier2_candidates if it["item_id"] not in tier1_matched_ids]

    # Tier 2a: Group by extracted card number (X/Y format)
    number_groups: dict[str, list[dict]] = defaultdict(list)
    no_number_items: list[dict] = []
    tier2_matched_ids: set[str] = set()

    for item in leftover:
        title = item.get("title", "").strip()
        num = _extract_card_number(title)
        if num:
            # Sub-group by finish type so Holo and Reverse Holo
            # of the same card aren't grouped together.
            finish, cond, _, _ = _resolution(item)
            variant = _extract_variant(title)
            lang = _resolve_language(item, _inv_entry(item))
            year = _printing_key(item)
            number_groups[f"{num}|{finish}|{variant}|{lang}|{year}|{cond}|{sorted(_extract_set_tokens(title))}"].append(
                item
            )
        else:
            no_number_items.append(item)

    for _num, group_items in number_groups.items():
        if len(group_items) < 2:
            continue
        by_name: dict[str | None, list[dict]] = defaultdict(list)
        for it in group_items:
            pokemon = _extract_pokemon_name(it.get("title", ""))
            by_name[pokemon].append(it)

        for pokemon_name, name_items in by_name.items():
            if len(name_items) < 2:
                continue
            if pokemon_name is not None:
                titles = {it.get("title", "").strip() for it in name_items}
                if len(titles) <= 1:
                    continue
                for it in name_items:
                    tier2_matched_ids.add(it["item_id"])
                results.append(
                    {
                        "match_type": "title_fuzzy",
                        "confidence": _group_confidence(name_items),
                        "card_key": None,
                        "count": len(name_items),
                        "titles": sorted(titles),
                        "items": [_item_summary(it) for it in name_items],
                    }
                )
            else:
                clustered = _cluster_by_similarity(name_items, threshold=0.4)
                for cluster in clustered:
                    if len(cluster) < 2:
                        continue
                    titles = {it.get("title", "").strip() for it in cluster}
                    if len(titles) <= 1:
                        continue
                    for it in cluster:
                        tier2_matched_ids.add(it["item_id"])
                    results.append(
                        {
                            "match_type": "title_fuzzy",
                            "confidence": _group_confidence(cluster),
                            "card_key": None,
                            "count": len(cluster),
                            "titles": sorted(titles),
                            "items": [_item_summary(it) for it in cluster],
                        }
                    )

    # Tier 2b: For ALL unmatched items (including those with card numbers
    # that were alone in their tier 2a group),
    # group by (pokemon_name, finish, set_tokens) then cluster by similarity.
    # This catches titles like "Flareon - Prismatic Evolutions (NM) Reverse Holo 130"
    # that lack the X/Y card number format.
    remaining = [it for it in leftover if it["item_id"] not in tier2_matched_ids]
    name_finish_groups: dict[str, list[dict]] = defaultdict(list)
    for item in remaining:
        title = item.get("title", "").strip()
        pokemon = _extract_pokemon_name(title)
        if not pokemon:
            continue
        finish, cond, _, _ = _resolution(item)
        variant = _extract_variant(title)
        lang = _resolve_language(item, _inv_entry(item))
        year = _printing_key(item)
        set_toks = ",".join(sorted(_extract_set_tokens(title)))
        group_key = f"{pokemon}|{finish}|{variant}|{lang}|{year}|{cond}|{set_toks}"
        name_finish_groups[group_key].append(item)

    for _key, group_items in name_finish_groups.items():
        if len(group_items) < 2:
            continue
        pokemon_tokens = set(_key.split("|")[0].split())
        clustered = _cluster_by_similarity(
            group_items,
            threshold=0.4,
            exclude_tokens=pokemon_tokens,
        )
        for cluster in clustered:
            for sub in _split_conflicting_numbers(cluster):
                if len(sub) < 2:
                    continue
                titles = {it.get("title", "").strip() for it in sub}
                if len(titles) <= 1:
                    continue
                results.append(
                    {
                        "match_type": "title_fuzzy",
                        "confidence": _group_confidence(sub),
                        "card_key": None,
                        "count": len(sub),
                        "titles": sorted(titles),
                        "items": [_item_summary(it) for it in sub],
                    }
                )

    results.sort(key=lambda d: d["count"], reverse=True)
    return results


# ---------------------------------------------------------------------------
# Orphan repair: reassign inventory rows whose eBay listing was ended
# ---------------------------------------------------------------------------


_BAD_SKUS = frozenset({"", "missing sku"})


def _norm_sku(sku: str | None) -> str:
    """Normalize a SKU / storage_location for equality comparison."""
    return " ".join((sku or "").strip().lower().split())


def _norm_card_name(name: str | None) -> str:
    """Normalize a pokemon name, stripping a leading 'pokemon' token.

    ``extract_pokemon_name`` only trims trailing filler, so titles that lead
    with "Pokemon X" yield "pokemon x" — normalize so they compare equal to "x".
    """
    tokens = (name or "").split()
    if tokens and tokens[0] == "pokemon":
        tokens = tokens[1:]
    return " ".join(tokens)


def _collector_number(raw: str | None) -> str:
    """Reduce a card number to its comparable collector (numerator) form.

    Accepts ``"043/086"`` (title) or ``"043"`` (aspects) and returns ``"43"``;
    non-numeric numbers like ``"TG12"`` are lowercased/stripped. Empty when absent.
    """
    if not raw:
        return ""
    head = raw.strip().lower().split("/")[0].strip()
    return str(int(head)) if head.isdigit() else head


def _set_tokens_from_str(set_name: str | None) -> frozenset[str]:
    """Tokenize a set-name string (from aspects or DB) into comparable tokens."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (set_name or "").lower())
    return frozenset(t for t in cleaned.split() if len(t) > 1 and not t.isdigit())


def _candidate_number(item: dict) -> str:
    aspects = item.get("aspects") or {}
    return _collector_number(aspects.get("Card Number") or _extract_card_number(item.get("title", "")))


def _candidate_set_tokens(item: dict) -> frozenset[str]:
    aspects = item.get("aspects") or {}
    set_name = (aspects.get("Set") or "").strip()
    return _set_tokens_from_str(set_name) if set_name else _extract_set_tokens(item.get("title", ""))


def find_orphan_reassignments(
    cache_data: dict,
    local_titles: dict[str, str],
    orphan_meta: dict[str, dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Find inventory rows pointing to ended listings and match them to active ones.

    Matching is tiered to avoid both false positives (merging different cards)
    and false negatives (missing a refreshed listing):

    1. **SKU/storage match** — when a listing is refreshed it gets a new item_id
       but keeps its SKU. If an orphan's ``storage_location`` equals an active
       listing's ``sku`` *and the pokemon name agrees*, reassign deterministically.
    2. **Structured identity** — require the same collector number AND set (and
       finish), so reprints of the same Pokemon in a different set never merge.

    Args:
        cache_data: The eBay inventory cache (has active listings).
        local_titles: ``{ebay_item_id: title}`` from the local inventory DB.
        orphan_meta: optional ``{item_id: {storage_locations, db_row_ids,
            card_number, set_name, finish}}`` from the local DB — enables Tier 1
            and reliable identity when titles are messy.

    Returns ``(reassignments, unmatched)``.
    """
    orphan_meta = orphan_meta or {}
    items = cache_data.get("items", [])
    active_ids = {item.get("item_id", "") for item in items if item.get("item_id")}

    orphans = {iid: title for iid, title in local_titles.items() if iid and iid not in active_ids}
    if not orphans:
        return [], []

    active_by_sku: dict[str, list[dict]] = defaultdict(list)
    active_by_key: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        sku = _norm_sku(item.get("sku"))
        if sku and sku not in _BAD_SKUS and not sku.startswith("pkmn-"):
            active_by_sku[sku].append(item)
        pokemon = _extract_pokemon_name(item.get("title", "").strip())
        if pokemon:
            active_by_key[f"{_norm_card_name(pokemon)}|{extract_finish_key(item.get('title', ''))}"].append(item)

    def _unmatched(old_id: str, title: str) -> dict:
        entry = {"ebay_item_id": old_id, "title": title}
        if old_id in orphan_meta:
            entry["db_row_ids"] = orphan_meta[old_id].get("db_row_ids", [])
        return entry

    def _matched(old_id: str, title: str, cand: dict, *, match_type: str, similarity: float) -> dict:
        return {
            "old_item_id": old_id,
            "new_item_id": cand["item_id"],
            "old_title": title,
            "new_title": cand.get("title", ""),
            "similarity": round(similarity, 3),
            "match_type": match_type,
        }

    reassignments: list[dict] = []
    unmatched: list[dict] = []
    for old_id, orphan_title in orphans.items():
        meta = orphan_meta.get(old_id, {})
        orphan_name = _norm_card_name(_extract_pokemon_name(orphan_title))

        # --- Tier 1: SKU / storage_location match (deterministic), name-gated ---
        sku_match = None
        for loc in (_norm_sku(s) for s in meta.get("storage_locations", [])):
            if loc in _BAD_SKUS or loc.startswith("pkmn-"):
                continue
            for cand in active_by_sku.get(loc, []):
                cand_name = _norm_card_name(_extract_pokemon_name(cand.get("title", "")))
                if orphan_name and cand_name == orphan_name:
                    sku_match = cand
                    break
            if sku_match:
                break
        if sku_match is not None:
            reassignments.append(_matched(old_id, orphan_title, sku_match, match_type="sku", similarity=1.0))
            continue

        # --- Tier 2: structured identity (number + set + finish) ---
        if not orphan_title or not orphan_name:
            unmatched.append(_unmatched(old_id, orphan_title))
            continue

        finish = extract_finish_key(orphan_title)
        orphan_number = _collector_number(meta.get("card_number") or _extract_card_number(orphan_title))
        orphan_set = _set_tokens_from_str(meta.get("set_name")) or _extract_set_tokens(orphan_title)

        best_match = None
        best_sim = 0.0
        # Require a determinable number + set; otherwise we cannot confirm the
        # card identity and must not merge (this blocks cross-set reprints).
        if orphan_number and orphan_set:
            for cand in active_by_key.get(f"{orphan_name}|{finish}", []):
                if _candidate_number(cand) != orphan_number:
                    continue
                if not (_candidate_set_tokens(cand) & orphan_set):
                    continue
                sim = _jaccard_similarity(
                    _normalize_title_tokens(orphan_title), _normalize_title_tokens(cand.get("title", ""))
                )
                if best_match is None or sim > best_sim:
                    best_sim = sim
                    best_match = cand

        if best_match is not None:
            reassignments.append(_matched(old_id, orphan_title, best_match, match_type="identity", similarity=best_sim))
        else:
            unmatched.append(_unmatched(old_id, orphan_title))

    return reassignments, unmatched
