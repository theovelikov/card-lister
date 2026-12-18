"""Listing health scoring: benchmarks, diagnosis, and score components."""

from __future__ import annotations

import re

from app.models.card import Card
from app.services.condition_resolution import _resolve_condition, actual_condition, title_condition_verdict
from app.services.ebay_export import build_aspects
from app.services.grading import is_graded
from app.services.title_parsing import extract_condition

# Performance benchmarks (research-derived). CTR/conversion are percentages,
# matching the eBay traffic report's units.
PERF_BENCHMARKS = {
    "ctr_good": 3.0,
    "ctr_problem": 1.0,
    "conv_good": 5.0,
    "conv_problem": 1.0,
    "impressions_min": 50,  # below this over the window => visibility problem
    "impressions_healthy": 200,  # saturates the impressions score component
}

# Minimum-evidence gates: don't diagnose a problem the data can't support yet.
# Without these every new/low-traffic listing trips a flag and the Needs
# Attention list degenerates into "all of my listings".
MIN_EVIDENCE = {
    "visibility_age_days": 14,  # listing must be live this long before low impressions count
    "ctr_impressions": 100,  # CTR is noise below this many impressions
    "conversion_views": 10,  # conversion is noise below this many views
    "watcher_min": 2,  # a single watcher isn't a signal
    "watcher_age_days": 21,  # watchers need time to convert on their own first
}


def benchmarks_for(*, is_graded: bool, price: float | None) -> dict:
    """Segment-adjusted funnel benchmarks.

    A $500 graded slab legitimately takes months to sell, so judging it by the
    same CTR/conversion bar as a $3 common mis-flags it as broken. Relax the
    cutoffs for graded/high-value singles; tighten them for cheap commons that
    should move fast.
    """
    b = dict(PERF_BENCHMARKS)
    p = price or 0.0
    if is_graded or p >= 50:
        b["impressions_min"] = 25
        b["ctr_problem"] = 0.6
        b["conv_problem"] = 0.4
        b["conv_good"] = 3.0
    elif p < 5:
        b["impressions_min"] = 75
        b["ctr_problem"] = 1.3
        b["conv_problem"] = 1.5
    return b


# diagnosis -> the one-click action the Performance tab should surface.
DIAGNOSIS_ACTION = {
    "VISIBILITY_PROBLEM": "reindex",
    "CLICK_PROBLEM": "optimize",
    "CONVERSION_PROBLEM": "drop_price",
    "WATCHER_NO_BUY": "send_offer",
    "HEALTHY": "none",
    "NO_DATA": "none",
}


def classify_diagnosis(m: dict | None, benchmarks: dict | None = None, age_days: int | None = None) -> str:
    """Map a listing's latest traffic snapshot to a diagnosis code.

    ``m`` is a row from ``metrics_db.get_latest_per_item`` (a trailing-window
    snapshot) or ``None`` when no traffic has been synced for the listing.
    ``benchmarks`` is a segment-adjusted profile from ``benchmarks_for`` (falls
    back to the global defaults). ``age_days`` is days since the listing went
    live (``None`` when unknown — age gates are skipped, preserving the old
    behaviour for callers without listing context).

    Each check only fires once the ``MIN_EVIDENCE`` gate for it is met; a
    listing that hasn't accrued enough data for a given judgment falls through
    to the next check instead of being flagged on noise.
    """
    b = benchmarks or PERF_BENCHMARKS
    if not m:
        return "NO_DATA"

    impressions = m.get("impressions_total") or 0
    views = m.get("views") or 0
    watchers = m.get("watchers") or 0
    sold = m.get("quantity_sold") or 0

    if impressions == 0 and views == 0 and watchers == 0:
        return "NO_DATA"
    if impressions < b["impressions_min"]:
        if age_days is not None and age_days < MIN_EVIDENCE["visibility_age_days"]:
            return "NO_DATA"  # too new to expect impressions yet
        return "VISIBILITY_PROBLEM"

    if impressions >= MIN_EVIDENCE["ctr_impressions"]:
        ctr = m.get("ctr")
        if ctr is None:
            ctr = (views / impressions * 100) if impressions else 0
        if ctr < b["ctr_problem"]:
            return "CLICK_PROBLEM"

    # Good visibility + click-through. Now look at the bottom of the funnel.
    if (
        watchers >= MIN_EVIDENCE["watcher_min"]
        and sold == 0
        and (age_days is None or age_days >= MIN_EVIDENCE["watcher_age_days"])
    ):
        return "WATCHER_NO_BUY"

    if views >= MIN_EVIDENCE["conversion_views"]:
        conversion = m.get("conversion")
        if conversion is None:
            conversion = (sold / views * 100) if views else 0
        if sold == 0 and conversion < b["conv_problem"]:
            return "CONVERSION_PROBLEM"

    return "HEALTHY"


def compute_performance_score(metrics: dict | None, age_days: int | None, benchmarks: dict | None = None) -> dict:
    """Engagement (market-response) score + diagnosis for a listing.

    Returns ``{performance_score, diagnosis, recommended_action, perf_signals}``.
    ``performance_score`` is ``None`` when there's no traffic data yet.
    ``benchmarks`` is a segment-adjusted profile from ``benchmarks_for``.
    ``age_days`` is ``None`` when the listing start time is unknown.
    """
    b = benchmarks or PERF_BENCHMARKS
    diagnosis = classify_diagnosis(metrics, b, age_days)
    action = DIAGNOSIS_ACTION.get(diagnosis, "none")

    signals = {
        "impressions": (metrics or {}).get("impressions_total"),
        "views": (metrics or {}).get("views"),
        "ctr": (metrics or {}).get("ctr"),
        "conversion": (metrics or {}).get("conversion"),
        "watchers": (metrics or {}).get("watchers"),
        "quantity_sold": (metrics or {}).get("quantity_sold"),
    }

    if not metrics or diagnosis == "NO_DATA":
        return {
            "performance_score": None,
            "diagnosis": diagnosis,
            "recommended_action": action,
            "perf_signals": signals,
        }

    impressions = metrics.get("impressions_total") or 0
    views = metrics.get("views") or 0
    ctr = metrics.get("ctr")
    if ctr is None:
        ctr = (views / impressions * 100) if impressions else 0
    conversion = metrics.get("conversion")
    if conversion is None:
        sold = metrics.get("quantity_sold") or 0
        conversion = (sold / views * 100) if views else 0

    ctr_component = min(ctr / b["ctr_good"], 1.0) * 100
    conv_component = min(conversion / b["conv_good"], 1.0) * 100
    impr_component = min(impressions / b["impressions_healthy"], 1.0) * 100
    score = 0.4 * ctr_component + 0.4 * conv_component + 0.2 * impr_component

    return {
        "performance_score": round(score),
        "diagnosis": diagnosis,
        "recommended_action": action,
        "perf_signals": signals,
    }


REQUIRED_ASPECTS = {"Game", "Card Name", "Card Number", "Set", "Language", "Manufacturer", "Finish", "Graded"}
RECOMMENDED_ASPECTS = {"Rarity", "Year Manufactured", "Type", "Card Type", "HP", "Artist", "Supertype", "Series"}
ALL_ASPECTS = REQUIRED_ASPECTS | RECOMMENDED_ASPECTS


def _score_age(age_days: int) -> float:
    if age_days <= 30:
        return 100.0
    if age_days >= 120:
        return 0.0
    return max(0.0, 100.0 - ((age_days - 30) / 90.0) * 100.0)


def _score_specifics(listing_aspects: dict, card: Card | None) -> tuple[float, int, int]:
    if card is None:
        filled = len(listing_aspects)
        expected = len(ALL_ASPECTS)
        return (filled / expected) * 100.0, filled, expected

    ideal = build_aspects(card, listing_aspects.get("Finish", "Normal"))
    expected = len(ideal)
    filled = 0
    for key in ideal:
        if listing_aspects.get(key):
            filled += 1
    return (filled / expected * 100.0) if expected > 0 else 100.0, filled, expected


# Buyer-irrelevant filler that wastes the 80-char title and reads as spam.
# Nobody searches "L@@K"/"WOW" — every such char is a wasted keyword slot.
_FLUFF_RE = re.compile(
    r"(L@@K|\bWOW\b|\bMUST[ -]?SEE\b|\bHTF\b|\bSUPER\s+RARE\b|\bRARE!+|!{2,}|\*{2,})",
    re.IGNORECASE,
)


def _detect_title_fluff(title: str) -> list[str]:
    """Distinct fluff tokens found in the title (for the ``title_fluff`` issue)."""
    if not title:
        return []
    found: list[str] = []
    for m in _FLUFF_RE.finditer(title):
        token = m.group(0).strip()
        if token and token not in found:
            found.append(token)
    return found


def _score_title(title: str, card: Card | None) -> float:
    if not title:
        return 0.0
    if title.startswith("- ("):
        return 0.0

    length = len(title)
    if length >= 60:
        score = 40.0
    elif length >= 40:
        score = 20.0 + (length - 40) / 20.0 * 20.0
    else:
        score = length / 40.0 * 20.0

    # Reward front-loading: the first ~40 chars are what buyers see on mobile and
    # what Best Match weights most. Full credit for a keyword in the head, partial
    # credit if it's present but buried later in the title.
    head = title[:40].lower()
    lower = title.lower()
    if card:
        present = [v for v in (card.display_name, card.card_number, card.display_set_name, card.rarity) if v]
        if present:
            credit = 0.0
            for val in present:
                v = val.lower()
                if v in head:
                    credit += 1.0
                elif v in lower:
                    credit += 0.6
            score += (credit / len(present)) * 60.0
    else:
        score += 30.0

    # Penalise spammy filler.
    score -= min(len(_detect_title_fluff(title)) * 8.0, 24.0)

    return max(0.0, min(score, 100.0))


def _score_photos(image_urls: list[str] | None) -> float:
    count = len(image_urls) if image_urls else 0
    if count >= 4:
        return 100.0
    if count >= 2:
        return 66.0
    if count == 1:
        return 33.0
    return 0.0


def _score_price(price_info: dict | None) -> tuple[float, dict | None]:
    """Price-alignment component (0-100) + an optional ``price_high`` issue.

    ``price_info`` is a row from the cached price audit
    (``target_price``/``difference``/``direction``).  Returns a neutral 50 when
    the listing isn't matched/priced, so the score is unchanged from the old
    placeholder for unmatched cards.  Overpriced listings are penalised in
    proportion to how far over the (condition-adjusted) market target they sit —
    research ranks above-comp pricing as the top sell-through suppressor.
    """
    if not price_info or price_info.get("target_price") is None:
        return 50.0, None

    direction = price_info.get("direction")
    if direction in ("correct", "underpriced"):
        return 100.0, None

    target = price_info.get("target_price") or 0.0
    difference = price_info.get("difference")  # ebay_price - target_price
    if direction == "overpriced" and target > 0 and difference:
        pct_over = difference / target * 100
        score = max(0.0, 100.0 - pct_over * 4.0)
        severity = "high" if pct_over >= 25 else ("medium" if pct_over >= 10 else "low")
        issue = {
            "type": "price_high",
            "detail": f"~{round(pct_over)}% over market (target ${target:.2f})",
            "severity": severity,
        }
        return score, issue

    return 50.0, None


# Graded detection lives in app.services.grading (single source of truth).
_is_graded_listing = is_graded


def resolve_display_condition(item: dict, inv_lookup: dict[str, dict]) -> str:
    """Condition code (NM/LP/MP/HP/DMG) for raw cards, or "Graded" for slabs."""
    if _is_graded_listing(item):
        return "Graded"
    return _resolve_condition(item, inv_lookup)


def compute_health_score(
    item: dict,
    card: Card | None,
    age_days: int,
    inv_lookup: dict[str, dict] | None = None,
    price_info: dict | None = None,
) -> dict:
    listing_aspects = item.get("aspects") or {}
    image_urls = item.get("image_urls") or ([item["image_url"]] if item.get("image_url") else [])
    title = item.get("title", "")
    is_graded = _is_graded_listing(item)

    age_score = _score_age(age_days)
    specifics_score, aspects_filled, aspects_expected = _score_specifics(listing_aspects, card)
    title_score = _score_title(title, card)
    photo_score = _score_photos(image_urls)
    price_score, price_issue = _score_price(price_info)

    weighted = age_score * 0.30 + specifics_score * 0.25 + title_score * 0.20 + photo_score * 0.15 + price_score * 0.10

    issues = []
    if price_issue:
        issues.append(price_issue)
    if specifics_score < 80:
        missing = aspects_expected - aspects_filled
        issues.append(
            {
                "type": "missing_specifics",
                "detail": f"{missing} item specific{'s' if missing != 1 else ''} missing",
                "severity": "high" if missing > 3 else "medium",
            }
        )
    if not is_graded and title_score < 50:
        if title.startswith("- ("):
            issues.append({"type": "title_broken", "detail": "Broken title format", "severity": "high"})
        elif len(title) < 40:
            issues.append(
                {
                    "type": "title_short",
                    "detail": f"Title only {len(title)} chars (aim for 60-80)",
                    "severity": "medium",
                }
            )
        else:
            issues.append({"type": "title_weak", "detail": "Title missing key search terms", "severity": "medium"})
    if not is_graded:
        fluff = _detect_title_fluff(title)
        if fluff:
            issues.append(
                {
                    "type": "title_fluff",
                    "detail": f"Remove filler: {', '.join(fluff[:3])}",
                    "severity": "medium",
                }
            )
    if photo_score <= 33:
        issues.append({"type": "single_photo", "detail": "Only 1 photo", "severity": "low"})
    if age_days >= 90:
        issues.append({"type": "stale", "detail": f"Listed {age_days} days ago", "severity": "high"})
    elif age_days >= 60:
        issues.append(
            {"type": "aging", "detail": f"Listed {age_days} days ago — consider re-indexing", "severity": "medium"}
        )

    condition_mismatch = False
    if not is_graded and inv_lookup is not None:
        title_cond = extract_condition(title).upper()
        # Inventory DB is authoritative for HP vs DMG (the eBay descriptor can't tell them apart).
        if title_condition_verdict(title_cond, item, inv_lookup) is False:
            actual = actual_condition(item, inv_lookup)
            condition_mismatch = True
            issues.append(
                {
                    "type": "condition_mismatch",
                    "detail": f"Title says {title_cond} but card is {actual}",
                    "severity": "high",
                }
            )

    return {
        "health_score": round(weighted),
        "issues": issues,
        "aspects_filled": aspects_filled,
        "aspects_expected": aspects_expected,
        "photo_count": len(image_urls),
        "has_fix_available": card is not None
        and (specifics_score < 100 or (not is_graded and title_score < 80) or condition_mismatch),
    }
