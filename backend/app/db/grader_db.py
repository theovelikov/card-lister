"""Virtual grader persistence (inventory DB).

``grader_analyses`` stores each ``AnalysisResult`` whole as JSON (the lines
endpoint loads, edits, recomputes and re-saves it). ``regrade_candidates`` holds
scanned PSA 9 listings; ``status`` and ``actual_grade`` belong to the user and
survive every re-scan upsert, and ``scan_id`` names the scan whose search last
matched the listing. ``regrade_scans`` records each scan run. ``psa_cert_images``
caches PSA's scan URLs per cert. Tables are created in ``init_inventory_db``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from app.db.inventory_db import get_inventory_db
from app.models.grader import AnalysisResult, RegradeScanStatus

CandidateSort = Literal["ev", "p10", "price", "newest"]

# Columns a scan (re)writes. status / actual_grade are deliberately absent.
_CANDIDATE_COLS = (
    "analysis_id",
    "title",
    "listing_url",
    "image_url",
    "price",
    "shipping",
    "company",
    "grade",
    "p10",
    "ev",
    "comps_json",
    "summary_json",
    "dead_reason",
    "analyzed_at",
    "regrade_cost",
    "scan_id",
)

_SORT_SQL: dict[CandidateSort, str] = {
    "ev": "ev IS NULL, ev DESC",
    "p10": "p10 IS NULL, p10 DESC",
    "price": "COALESCE(price, 0) + COALESCE(shipping, 0) ASC",
    "newest": "analyzed_at DESC",
}


class _Unset(Enum):
    """Sentinel so update_candidate can tell "leave alone" from "set to NULL"."""

    UNSET = "unset"


_UNSET = _Unset.UNSET


def save_analysis(result: AnalysisResult) -> None:
    """Insert or replace an analysis row."""
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO grader_analyses (id, source, item_id, result_json, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (result.id, result.source, result.item_id, result.model_dump_json(), result.created_at),
        )


def get_analysis(analysis_id: str) -> AnalysisResult | None:
    with get_inventory_db() as conn:
        row = conn.execute("SELECT result_json FROM grader_analyses WHERE id = ?", (analysis_id,)).fetchone()
    return AnalysisResult.model_validate_json(row["result_json"]) if row else None


def find_analysis_by_item(item_id: str) -> AnalysisResult | None:
    """Most recent analysis of an eBay listing, if any."""
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT result_json FROM grader_analyses WHERE item_id = ? ORDER BY created_at DESC LIMIT 1",
            (item_id,),
        ).fetchone()
    return AnalysisResult.model_validate_json(row["result_json"]) if row else None


def upsert_candidate(candidate: dict[str, Any]) -> None:
    """Insert or refresh a regrade candidate keyed on ``item_id``.

    Only the scan-owned columns in ``_CANDIDATE_COLS`` are written; an existing
    row keeps its user-set ``status`` and ``actual_grade``, and its ``scan_id``
    when the new one is None (a rescan refreshing a listing its search didn't match).
    """
    cols = ", ".join(_CANDIDATE_COLS)
    marks = ", ".join("?" for _ in _CANDIDATE_COLS)
    updates = ", ".join(
        f"{c} = COALESCE(excluded.{c}, {c})" if c == "scan_id" else f"{c} = excluded.{c}" for c in _CANDIDATE_COLS
    )
    with get_inventory_db() as conn:
        conn.execute(
            f"INSERT INTO regrade_candidates (item_id, {cols}) VALUES (?, {marks}) "
            f"ON CONFLICT(item_id) DO UPDATE SET {updates}",
            (candidate["item_id"], *(candidate.get(c) for c in _CANDIDATE_COLS)),
        )


def get_candidate(item_id: str) -> dict[str, Any] | None:
    with get_inventory_db() as conn:
        row = conn.execute("SELECT * FROM regrade_candidates WHERE item_id = ?", (item_id,)).fetchone()
    return dict(row) if row else None


def list_candidates(sort: CandidateSort = "ev", include_dismissed: bool = False) -> list[dict[str, Any]]:
    """Candidate rows as dicts (JSON columns left as raw strings)."""
    where = "" if include_dismissed else "WHERE status != 'dismissed'"
    with get_inventory_db() as conn:
        rows = conn.execute(f"SELECT * FROM regrade_candidates {where} ORDER BY {_SORT_SQL[sort]}").fetchall()
    return [dict(r) for r in rows]


def update_candidate(
    item_id: str, *, status: str | None = None, actual_grade: str | None | Literal[_Unset.UNSET] = _UNSET
) -> dict[str, Any] | None:
    """Set the user-owned fields. ``actual_grade=None`` clears it; omit it to leave it.

    Returns the updated row, or ``None`` when the item isn't a candidate."""
    sets: list[str] = []
    params: list[Any] = []
    if status is not None:
        sets.append("status = ?")
        params.append(status)
    if actual_grade is not _UNSET:
        sets.append("actual_grade = ?")
        params.append(actual_grade)
    with get_inventory_db() as conn:
        if sets:
            conn.execute(f"UPDATE regrade_candidates SET {', '.join(sets)} WHERE item_id = ?", (*params, item_id))
        row = conn.execute("SELECT * FROM regrade_candidates WHERE item_id = ?", (item_id,)).fetchone()
    return dict(row) if row else None


def open_candidate_ids() -> set[str]:
    """Candidates still in play (not dismissed or bought): a rescan refreshes these too."""
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT item_id FROM regrade_candidates WHERE status = 'new'").fetchall()
    return {r["item_id"] for r in rows}


def analyzed_item_ids() -> set[str]:
    """Items already scanned (so a non-rescan pass can skip them)."""
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT item_id FROM regrade_candidates").fetchall()
    return {r["item_id"] for r in rows}


def stamp_scan(scan_id: str, item_ids: list[str]) -> None:
    """Mark the existing candidates among ``item_ids`` as matched by scan ``scan_id``."""
    with get_inventory_db() as conn:
        conn.executemany(
            "UPDATE regrade_candidates SET scan_id = ? WHERE item_id = ?", [(scan_id, i) for i in item_ids]
        )


def save_scan(status: RegradeScanStatus) -> None:
    """Insert or refresh a scan run's row from its status."""
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO regrade_scans "
            "(job_id, query, started_at, finished_at, total, done, failed, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                status.job_id,
                status.query,
                status.started_at,
                status.finished_at,
                status.total,
                status.done,
                status.failed,
                status.error,
            ),
        )


def latest_scan() -> RegradeScanStatus | None:
    """The most recently started scan run as a (not running) status, or None if none ever ran."""
    with get_inventory_db() as conn:
        row = conn.execute("SELECT * FROM regrade_scans ORDER BY started_at DESC LIMIT 1").fetchone()
    return RegradeScanStatus.model_validate(dict(row)) if row else None


def get_psa_cert_images(cert: str) -> tuple[list[str], datetime] | None:
    """Cached PSA scan URLs for a cert and when they were fetched, or None if never asked."""
    with get_inventory_db() as conn:
        row = conn.execute("SELECT urls_json, fetched_at FROM psa_cert_images WHERE cert = ?", (cert,)).fetchone()
    if row is None:
        return None
    return json.loads(row["urls_json"]), datetime.fromisoformat(row["fetched_at"])


def save_psa_cert_images(cert: str, urls: list[str], fetched_at: datetime | None = None) -> None:
    """Cache PSA's answer for a cert (``[]`` = PSA has no scans of it)."""
    when = fetched_at or datetime.now(UTC)
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO psa_cert_images (cert, urls_json, fetched_at) VALUES (?, ?, ?)",
            (cert, json.dumps(urls), when.isoformat()),
        )
