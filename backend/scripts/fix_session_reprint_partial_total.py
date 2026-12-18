#!/usr/bin/env python3
"""Replay the truncated-total reprint arbitration over already-identified sessions.

The identification pipeline now resolves identical-artwork reprint clusters from a
*clipped* OCR read of the printed set total -- "106/217" comes back as "06/21", and "21"
prefixes 217 (Ascended Heroes) but neither 132 (Mega Evolution) nor 167 (Twilight
Masquerade). Sessions identified before that fix kept whichever twin phash happened to
favour, or the earliest-released print the old fallback defaulted to.

Nothing needs re-scanning: each stored card already carries the OCR'd number/total and
every candidate's expected number/total, so the new rule replays exactly from the session
blob. For each card whose top match's total is positively contradicted, the twin set comes
from cards.db (identical phash *and* dhash, via verify_modern_matches.common.Catalog)
intersected with the candidates phash actually considered -- so a card is never promoted
that the visual search never saw. A swap happens only when exactly one cluster member is
compatible with the OCR'd total; any tie abstains.

Dry-run by default; --apply writes, --html writes a review page with the scan next to both
candidates. Idempotent: once swapped, the new top's total matches and the rule stops firing.

Usage (from backend/):
    python -m scripts.fix_session_reprint_partial_total
    python -m scripts.fix_session_reprint_partial_total --html /tmp/review.html
    python -m scripts.fix_session_reprint_partial_total --apply
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.services.identification.ocr_number_matching import (
    _ocr_number_fuzzy_match,
    ocr_total_prefix_match,
)
from scripts.fix_session_ascended_heroes_reprints import _swap_top_match
from scripts.verify_modern_matches.common import (
    Catalog,
    cards_connection,
    load_catalog,
    session_store_path,
)

METHOD = "set_total_partial(replayed)"
UPLOAD_ROOT = Path(__file__).resolve().parent.parent / "data"


@dataclass(frozen=True)
class Proposal:
    session_id: str
    index: int
    preview: str
    ocr_number: str | None
    ocr_total: str
    old_id: str
    old_label: str
    old_image: str | None
    new_id: str
    new_label: str
    new_image: str | None


def _digits(value: object) -> str:
    return re.sub(r"[^0-9]", "", str(value) if value is not None else "")


def _label(card: dict) -> str:
    return f"{card.get('name')} - {card.get('set_name')} {card.get('number')}/{card.get('set_printed_total')}"


def _total_compatible(ocr_total: str, printed_total: object) -> bool:
    """Does the OCR'd total fit this candidate -- exactly, fuzzily, or as a clipped prefix?"""
    total = _digits(printed_total)
    if not total:
        return False
    return _ocr_number_fuzzy_match(ocr_total, total) or ocr_total_prefix_match(ocr_total, total)


def evaluate(entry: dict, catalog: Catalog) -> tuple[dict, dict] | None:
    """Return (result, replacement_card) when the OCR'd total names exactly one twin."""
    result = entry.get("result") or {}
    top = result.get("top_match") or {}
    card = top.get("card") or {}
    sv = top.get("set_verification") or {}

    ocr_total = _digits(sv.get("ocr_total"))
    # Same preconditions as pipeline._resolve_cluster_by_partial_total.
    if len(ocr_total) < 2 or sv.get("total_matches") is not False:
        return None

    top_id = card.get("id")
    twin_ids = {t.id for t in catalog.twins_of(top_id)} if top_id else set()
    if not twin_ids:
        return None

    # Only candidates the visual search actually surfaced are eligible.
    contenders = [top]
    for alt in result.get("alternatives") or []:
        alt_card = alt.get("card") or {}
        if alt_card.get("id") in twin_ids:
            contenders.append(alt)
    if len(contenders) < 2:
        return None

    compatible = [c for c in contenders if _total_compatible(ocr_total, (c.get("card") or {}).get("set_printed_total"))]
    if len(compatible) != 1 or compatible[0] is top:
        return None
    return result, compatible[0]["card"]


def scan(store: sqlite3.Connection, catalog: Catalog, session_id: str | None) -> dict[str, list[Proposal]]:
    if session_id:
        rows = store.execute("SELECT id, data FROM session_store WHERE id=?", (session_id,)).fetchall()
    else:
        rows = store.execute("SELECT id, data FROM session_store").fetchall()

    proposals: dict[str, list[Proposal]] = {}
    for row in rows:
        try:
            session = json.loads(row["data"])
        except (json.JSONDecodeError, TypeError) as e:
            print(f"  ERROR parsing {row['id']}: {e}")
            continue
        for i, entry in enumerate(session.get("cards") or []):
            verdict = evaluate(entry, catalog)
            if verdict is None:
                continue
            result, new_card = verdict
            old_card = (result.get("top_match") or {}).get("card") or {}
            sv = (result.get("top_match") or {}).get("set_verification") or {}
            proposals.setdefault(row["id"], []).append(
                Proposal(
                    session_id=row["id"],
                    index=i + 1,
                    preview=entry.get("preview") or "",
                    ocr_number=sv.get("ocr_number"),
                    ocr_total=sv.get("ocr_total") or "",
                    old_id=old_card.get("id", ""),
                    old_label=_label(old_card),
                    old_image=old_card.get("image_url_small") or old_card.get("image_url_large"),
                    new_id=new_card.get("id", ""),
                    new_label=_label(new_card),
                    new_image=new_card.get("image_url_small") or new_card.get("image_url_large"),
                )
            )
    return proposals


def apply(store: sqlite3.Connection, catalog: Catalog, session_ids: list[str]) -> int:
    changed = 0
    for session_id in session_ids:
        row = store.execute("SELECT data FROM session_store WHERE id=?", (session_id,)).fetchone()
        if row is None:
            continue
        session = json.loads(row["data"])
        touched = 0
        for entry in session.get("cards") or []:
            verdict = evaluate(entry, catalog)
            if verdict is None:
                continue
            result, new_card = verdict
            sv = (result.get("top_match") or {}).get("set_verification") or {}
            # The read was clipped, so this is a recovered resolution rather than a clean
            # verification: keep verified=False so the card stays in the review queue.
            _swap_top_match(
                result,
                new_card,
                needs_review=True,
                set_verification={
                    "ocr_number": sv.get("ocr_number"),
                    "ocr_total": sv.get("ocr_total"),
                    "expected_number": new_card.get("number", ""),
                    "expected_total": new_card.get("set_printed_total"),
                    "number_matches": None,
                    "total_matches": None,
                    "verified": False,
                },
                method=METHOD,
            )
            listing = entry.get("listing")
            if isinstance(listing, dict) and listing.get("card"):
                listing["card"] = json.loads(json.dumps(new_card))
            touched += 1
        if touched:
            now = datetime.now(UTC).isoformat()
            session["updatedAt"] = now
            store.execute(
                "UPDATE session_store SET data=?, updated_at=? WHERE id=?",
                (json.dumps(session), now, session_id),
            )
            changed += touched
    store.commit()
    return changed


def write_html(proposals: dict[str, list[Proposal]], path: Path) -> None:
    def img(src: str | None, alt: str) -> str:
        if not src:
            return f'<div class="ph">{html.escape(alt)}</div>'
        return f'<img src="{html.escape(src)}" alt="{html.escape(alt)}">'

    def scan_src(preview: str) -> str | None:
        """The page opens from the filesystem, so /uploads/... needs a real file URL."""
        if not preview.startswith("/uploads/"):
            return preview or None
        local = UPLOAD_ROOT / preview.lstrip("/")
        return local.resolve().as_uri() if local.is_file() else None

    rows = []
    for session_id, items in sorted(proposals.items()):
        for p in items:
            rows.append(
                f"<tr><td><code>{html.escape(session_id)}</code><br>#{p.index}"
                f'<br><span class="ocr">OCR {html.escape(str(p.ocr_number))}/{html.escape(p.ocr_total)}</span></td>'
                f"<td>{img(scan_src(p.preview), 'scan')}</td>"
                f"<td>{img(p.old_image, p.old_id)}<div>{html.escape(p.old_label)}</div></td>"
                f"<td>{img(p.new_image, p.new_id)}<div>{html.escape(p.new_label)}</div></td></tr>"
            )
    total = sum(len(v) for v in proposals.values())
    path.write_text(
        "<meta charset='utf-8'><title>Reprint partial-total review</title>"
        "<style>body{font:14px system-ui;background:#111;color:#eee;padding:24px}"
        "table{border-collapse:collapse}td{border-bottom:1px solid #333;padding:10px;vertical-align:top}"
        "img{width:150px;border-radius:6px;display:block}.ph{width:150px;height:209px;background:#222;"
        "border-radius:6px;display:grid;place-items:center;color:#666}.ocr{color:#f90}"
        "th{text-align:left;padding:10px;color:#888}</style>"
        f"<h1>{total} proposed re-matches</h1>"
        "<table><tr><th>where</th><th>scan</th><th>current match</th><th>proposed match</th></tr>"
        + "".join(rows)
        + "</table>",
        encoding="utf-8",
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--session-id", help="restrict to a single session")
    ap.add_argument("--apply", action="store_true", help="write the swaps (default: report only)")
    ap.add_argument("--html", type=Path, help="write a visual review page to this path")
    args = ap.parse_args()

    cards_conn = cards_connection()
    store = sqlite3.connect(session_store_path(), timeout=30)
    store.row_factory = sqlite3.Row
    try:
        catalog = load_catalog(cards_conn)
        proposals = scan(store, catalog, args.session_id)
        total = sum(len(v) for v in proposals.values())
        for session_id, items in sorted(proposals.items()):
            print(f"[{session_id}]")
            for p in items:
                print(f"  #{p.index:<4} ocr {p.ocr_number}/{p.ocr_total}  {p.old_label}  ->  {p.new_label}")
        print(f"\n[summary] {total} card(s) across {len(proposals)} session(s)")

        if args.html:
            write_html(proposals, args.html)
            print(f"[html] wrote {args.html}")

        if not args.apply:
            print("[dry-run] no writes performed; pass --apply to write")
            return 0
        changed = apply(store, catalog, list(proposals))
        print(f"[applied] {changed} card(s) updated")
    finally:
        store.close()
        cards_conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
