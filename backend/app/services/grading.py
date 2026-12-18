"""Single source of truth for detecting and parsing graded (PSA/BGS/CGC) cards.

Grading information is derived from an eBay inventory-cache item dict: its
``condition_id`` (2750 == graded), its ``aspects`` ("Professional Grader",
"Grade", "Graded"), and its ``title``. Centralizing the detection here lets the
price audit, listing health, and title-revision paths agree on what counts as
graded and on the parsed company/grade.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Matches "PSA 10", "BGS 9.5", "CGC 8" in a title. Group 1 = company, group 2 = grade.
_TITLE_GRADER_RE = re.compile(r"\b(PSA|BGS|CGC)\s+(\d+(?:\.\d+)?)\b", re.IGNORECASE)

# A grading-company name anywhere in the text, with no grade required.
_GRADING_COMPANIES_RE = re.compile(r"\bPSA\b|\bBGS\b|\bCGC\b", re.IGNORECASE)

# eBay's condition id for professionally graded cards.
_GRADED_CONDITION_ID = 2750


@dataclass(frozen=True)
class Grading:
    graded: bool
    company: str | None = None  # "PSA" | "BGS" | "CGC"
    grade: str | None = None  # "10", "9.5"


def _normalize_grade(raw: str | None) -> str | None:
    """Canonicalize a grade: "10.0" -> "10", "9.50" -> "9.5". None if unparseable."""
    if raw is None:
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(raw))
    if not m:
        return None
    value = float(m.group(0))
    if value.is_integer():
        return str(int(value))
    return f"{value:g}"


def _company_from_text(text: str | None) -> str | None:
    m = _GRADING_COMPANIES_RE.search(text or "")
    return m.group(0).upper() if m else None


def parse_grading(item: dict) -> Grading:
    """Detect grading from an eBay cache item (condition_id / aspects / title).

    Detection is the union of every signal the app historically used, so an item
    flagged graded by any one of them stays graded. Company/grade are read from
    the structured item specifics first, then from the title.
    """
    aspects = item.get("aspects") or {}
    title = item.get("title", "") or ""

    company = _company_from_text(aspects.get("Professional Grader") or aspects.get("Grading Company"))
    grade = _normalize_grade(aspects.get("Grade"))

    if company is None or grade is None:
        m = _TITLE_GRADER_RE.search(title)
        if m:
            company = company or m.group(1).upper()
            grade = grade or _normalize_grade(m.group(2))

    graded = (
        item.get("condition_id") == _GRADED_CONDITION_ID
        or str(aspects.get("Graded", "")).strip().lower() == "yes"
        or bool(_GRADING_COMPANIES_RE.search(title))
        or company is not None
    )

    return Grading(graded=graded, company=company, grade=grade)


def is_graded(item: dict) -> bool:
    """True when the eBay item is a graded slab (any detection signal)."""
    return parse_grading(item).graded
