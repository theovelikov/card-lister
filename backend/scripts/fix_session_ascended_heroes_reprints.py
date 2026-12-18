#!/usr/bin/env python3
"""Repair session cards mislabeled as "Ascended Heroes" (me2pt5) reprints.

Ascended Heroes (set_id ``me2pt5``) is a reprint set that reuses the *exact*
artwork of older sets — the Dragapult line (Dreepy/Drakloak/Dragapult ex),
Clefable, Munkidori and ~90 more. Perceptual hashing physically cannot tell a
reprint from its original (phash distance ~0); only the printed set number/total
can. When set-number OCR failed on a foil scan, the matcher silently committed
whichever twin landed marginally closer to the photo — usually the wrong one.

This script repairs already-saved sessions *conservatively and by evidence*. It
NEVER blindly flips me2pt5 -> original: many me2pt5 matches are genuine cards the
user really owns. For each session card matched to an me2pt5 card that has an
identical-art twin in another set, it re-derives the comparison from the stored
OCR (``set_verification.ocr_number`` / ``ocr_total``) — the stored
``expected_*`` is always me2pt5's own number, so it can't be trusted — and decides:

  A. REMAP (confident): OCR matches exactly one twin's number AND total, and does
     NOT match me2pt5's total (217). -> swap top_match to that twin, no review flag.
  B. LEAVE (genuine): OCR confirms me2pt5's own number+total. -> no change.
  C. FLAG (ambiguous): OCR absent / garbled / matches neither cleanly / multiple
     twins tie. -> default to the earliest-released print (the canonical original)
     AND mark set_verification.verified=False so it surfaces in the frontend
     "Set Mismatch" review filter. The prior me2pt5 match is preserved in
     ``alternatives`` so the choice is fully reversible.

Twin map is auto-discovered from cards.db (every me2pt5 card's same-name twins in
other sets within a phash threshold), not a hardcoded list, so the repair is
complete. ``KNOWN_TWINS`` below is only a test-time sanity anchor.

Mechanics (swap top_match/listing.card, preserve alternatives, persist) mirror
``scripts/fix_session_gempack_matches.py``.

Idempotent: once a card is remapped its id is no longer an me2pt5 id, so a second
run skips it; flagged-in-place cards re-flag to the same state.

Usage:
    python -m scripts.fix_session_ascended_heroes_reprints --dry-run
    python -m scripts.fix_session_ascended_heroes_reprints --session-id <id>
    python -m scripts.fix_session_ascended_heroes_reprints --user-id <uid>
    python -m scripts.fix_session_ascended_heroes_reprints            # writes all
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.database import DB_DIR, get_connection
from app.models.card import Card
from app.services.identification.ocr_number_matching import (
    _ocr_number_fuzzy_match,
    _ocr_number_strong_match,
)

REPRINT_SET_ID = "me2pt5"
# "Identical artwork" criterion — the same illustration reprinted across sets, where
# phash alone is up to a few bits off (set symbol/border) but dhash is ~0. Matches the
# 5 known sv6 pairs exactly (Dreepy phash=4/dhash=0, Dragapult ex phash=2/dhash=3).
IDENTICAL_PHASH_MAX = 6
IDENTICAL_DHASH_MAX = 4

# Test-time sanity anchor only — the runtime twin map is auto-discovered.
KNOWN_TWINS = {
    "me2pt5-158": "sv6-128",  # Dreepy
    "me2pt5-159": "sv6-129",  # Drakloak
    "me2pt5-160": "sv6-130",  # Dragapult ex
    "me2pt5-75": "sv6-79",  # Clefable
    "me2pt5-99": "sv6-95",  # Munkidori
}


@dataclass
class Twin:
    target_id: str
    set_id: str
    number: str
    set_printed_total: int | None
    release_date: str | None
    phash_dist: int
    dhash_dist: int


@dataclass
class MeEntry:
    me_id: str
    name: str
    number: str
    set_printed_total: int | None
    release_date: str | None
    twins: list[Twin]


@dataclass
class Decision:
    action: str  # "remap" | "leave" | "flag"
    target_id: str | None
    reason: str


def _hamming(a: str | None, b: str | None) -> int:
    if not a or not b:
        return 999
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except (ValueError, TypeError):
        return 999


def _release_key(date_str: str | None) -> str:
    """Earliest-print sort key; undated sets sort last."""
    return date_str or "9999"


def build_twin_map(
    cards_conn: sqlite3.Connection,
    phash_max: int = IDENTICAL_PHASH_MAX,
    dhash_max: int = IDENTICAL_DHASH_MAX,
) -> dict[str, MeEntry]:
    """For every me2pt5 EN card, find same-name *identical-artwork* twins in other
    sets — same illustration (phash within a few bits AND dhash ~0), so the printed
    set number/total is the only thing distinguishing them."""
    me_rows = cards_conn.execute(
        "SELECT id, name, number, set_printed_total, set_release_date, phash, dhash "
        "FROM cards WHERE set_id=? AND language='en' AND phash IS NOT NULL",
        (REPRINT_SET_ID,),
    ).fetchall()

    twin_map: dict[str, MeEntry] = {}
    for me in me_rows:
        candidates = cards_conn.execute(
            "SELECT id, set_id, number, set_printed_total, set_release_date, phash, dhash "
            "FROM cards WHERE language='en' AND set_id != ? AND phash IS NOT NULL "
            "AND strip_accents(lower(name)) = strip_accents(lower(?))",
            (REPRINT_SET_ID, me["name"]),
        ).fetchall()
        twins: list[Twin] = []
        for c in candidates:
            pd = _hamming(me["phash"], c["phash"])
            dd = _hamming(me["dhash"], c["dhash"])
            if pd <= phash_max and dd <= dhash_max:
                twins.append(
                    Twin(
                        target_id=c["id"],
                        set_id=c["set_id"],
                        number=c["number"],
                        set_printed_total=c["set_printed_total"],
                        release_date=c["set_release_date"],
                        phash_dist=pd,
                        dhash_dist=dd,
                    )
                )
        if twins:
            twins.sort(key=lambda t: (t.phash_dist, t.dhash_dist))
            twin_map[me["id"]] = MeEntry(
                me_id=me["id"],
                name=me["name"],
                number=me["number"],
                set_printed_total=me["set_printed_total"],
                release_date=me["set_release_date"],
                twins=twins,
            )
    return twin_map


def classify(entry: MeEntry, set_verification: dict | None) -> Decision:
    """Decide remap / leave / flag from the stored OCR evidence (conservative).

    The set *total* is the reliable fingerprint (me2pt5 = 217, twins differ), so it
    drives the decision; the card number is too easily misread on foils to trust alone.
    """
    sv = set_verification or {}
    ocr_num = sv.get("ocr_number")
    ocr_tot = sv.get("ocr_total")
    ocr_num = ocr_num.strip() if isinstance(ocr_num, str) and ocr_num.strip() else None
    ocr_tot = ocr_tot.strip() if isinstance(ocr_tot, str) and ocr_tot.strip() else None

    me_total = str(entry.set_printed_total) if entry.set_printed_total is not None else None
    # Evidence the physical card is genuinely me2pt5: the OCR number strong-matches
    # me2pt5's own number, OR the OCR total fuzzy-matches 217 (its set fingerprint —
    # fuzzy because foils garble it, e.g. "277"/"2174" -> 217).
    me_num_ok = bool(ocr_num and _ocr_number_strong_match(ocr_num, entry.number))
    me_tot_ok = bool(ocr_tot and me_total and _ocr_number_fuzzy_match(ocr_tot, me_total))
    points_me2pt5 = me_num_ok or me_tot_ok

    # Identical-art twins whose number AND total both strong-match the OCR.
    confident: list[Twin] = []
    for t in entry.twins:
        t_total = str(t.set_printed_total) if t.set_printed_total is not None else None
        t_num_ok = bool(ocr_num and _ocr_number_strong_match(ocr_num, t.number))
        t_tot_ok = bool(ocr_tot and t_total and _ocr_number_strong_match(ocr_tot, t_total))
        if t_num_ok and t_tot_ok:
            confident.append(t)

    # Case A — confident remap: exactly one twin fully matches the OCR and the evidence
    # does NOT also point to me2pt5. Strong, single-candidate, non-conflicting.
    if len(confident) == 1 and not points_me2pt5:
        t = confident[0]
        return Decision(
            "remap",
            t.target_id,
            f"ocr {ocr_num}/{ocr_tot} matches {t.target_id} {t.number}/{t.set_printed_total}, not me2pt5 {me_total}",
        )

    # Case B — genuine Ascended Heroes: the OCR points to me2pt5 (own number or total
    # 217) and no twin fully matches. Don't relabel a card the user really owns.
    if points_me2pt5 and not confident:
        sig = "number" if me_num_ok else "total"
        return Decision("leave", None, f"ocr {ocr_num or '-'}/{ocr_tot or '-'} {sig} -> me2pt5 (genuine)")

    # Case C — no usable OCR at all (the classic silent-foil mislabel the user hit):
    # default to the earliest-released identical-art print and flag for review.
    if not ocr_num and not ocr_tot:
        members: list[tuple[str, str]] = [(_release_key(entry.release_date), entry.me_id)]
        members.extend((_release_key(t.release_date), t.target_id) for t in entry.twins)
        members.sort()
        earliest_id = members[0][1]
        if earliest_id == entry.me_id:
            return Decision("flag", None, "no OCR; me2pt5 is earliest print — keep + flag")
        return Decision("flag", earliest_id, f"no OCR; default to earliest print {earliest_id} + flag")

    # Case D — OCR present but inconclusive (matches neither me2pt5 nor a twin cleanly).
    # We lack evidence to override the match, so don't swap (a wrong older-set label is
    # worse than the status quo) — flag in place so it surfaces in the Set Mismatch filter.
    return Decision("flag", None, f"inconclusive ocr {ocr_num or '-'}/{ocr_tot or '-'} — keep + flag")


def _serialize(cards_conn: sqlite3.Connection, card_id: str) -> dict | None:
    row = cards_conn.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
    if row is None:
        return None
    return Card.from_row(dict(row)).model_dump()


def _unverified_set_verification(sv: dict | None, target_card: dict) -> dict:
    """A set_verification with verified=False so the card lands in the frontend
    'Set Mismatch' filter (predicate: set_verification.verified === false)."""
    sv = sv or {}
    return {
        "ocr_number": sv.get("ocr_number"),
        "ocr_total": sv.get("ocr_total"),
        "expected_number": target_card.get("number", ""),
        "expected_total": target_card.get("set_printed_total"),
        "number_matches": None,
        "total_matches": None,
        "verified": False,
    }


def _swap_top_match(
    result: dict, new_card: dict, *, needs_review: bool, set_verification: dict | None, method: str
) -> None:
    """Replace top_match with new_card, preserving the prior pick in alternatives."""
    old_top = result.get("top_match") or {}
    result["top_match"] = {
        "card": new_card,
        "confidence": 100,
        "phash_distance": 0,
        "method": method,
        "set_verification": set_verification,
    }
    alts = result.get("alternatives") or []
    if old_top:
        alts = [old_top, *alts]
    target_id = new_card.get("id")
    seen: set = set()
    deduped = []
    for a in alts:
        aid = (a.get("card") or {}).get("id")
        if aid == target_id or aid in seen:
            continue
        seen.add(aid)
        deduped.append(a)
    result["alternatives"] = deduped[:6]
    result["needs_review"] = needs_review


def _apply(
    session: dict,
    twin_map: dict[str, MeEntry],
    cards_conn: sqlite3.Connection,
) -> tuple[int, int, int, list[str], dict[str, int]]:
    serialized_cache: dict[str, dict] = {}
    remapped = flagged = left = 0
    errors: list[str] = []
    counts = {"A": 0, "B": 0, "C": 0}

    def _serialize_cached(cid: str) -> dict | None:
        if cid not in serialized_cache:
            s = _serialize(cards_conn, cid)
            if s is None:
                return None
            serialized_cache[cid] = s
        return json.loads(json.dumps(serialized_cache[cid]))  # deep copy per card

    for card in session.get("cards", []):
        result = card.get("result") or {}
        top = result.get("top_match") or {}
        me_id = (top.get("card") or {}).get("id")
        entry = twin_map.get(me_id) if me_id else None
        if entry is None:
            continue

        sv = top.get("set_verification")
        decision = classify(entry, sv)
        name = (top.get("card") or {}).get("name") or entry.name

        if decision.action == "leave":
            counts["B"] += 1
            left += 1
            print(f"  LEAVE {me_id} {name!r}: {decision.reason}")
            continue

        if decision.action == "remap":
            new_card = _serialize_cached(decision.target_id)
            if new_card is None:
                errors.append(f"{me_id} -> {decision.target_id} (cards.db row missing)")
                continue
            _swap_top_match(
                result,
                new_card,
                needs_review=False,
                set_verification=None,
                method="manual_reprint_disambiguation",
            )
            listing = card.get("listing")
            if isinstance(listing, dict):
                listing["card"] = json.loads(json.dumps(new_card))
            counts["A"] += 1
            remapped += 1
            print(f"  REMAP {me_id} {name!r} -> {decision.target_id}: {decision.reason}")
            continue

        # decision.action == "flag"
        counts["C"] += 1
        flagged += 1
        if decision.target_id is None:
            # Keep me2pt5 as top but mark unverified so it surfaces in Set Mismatch.
            top["set_verification"] = _unverified_set_verification(sv, top.get("card") or {})
            result["needs_review"] = True
            print(f"  FLAG  {me_id} {name!r}: {decision.reason}")
        else:
            new_card = _serialize_cached(decision.target_id)
            if new_card is None:
                errors.append(f"{me_id} -> {decision.target_id} (cards.db row missing)")
                continue
            _swap_top_match(
                result,
                new_card,
                needs_review=True,
                set_verification=_unverified_set_verification(sv, new_card),
                method="manual_reprint_disambiguation",
            )
            listing = card.get("listing")
            if isinstance(listing, dict):
                listing["card"] = json.loads(json.dumps(new_card))
            print(f"  FLAG  {me_id} {name!r} -> {decision.target_id} (review): {decision.reason}")

    return remapped, flagged, left, errors, counts


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--session-id", help="repair a single session")
    ap.add_argument("--user-id", help="repair all sessions for one user")
    ap.add_argument("--dry-run", action="store_true", help="print proposed changes without writing")
    ap.add_argument("--phash-max", type=int, default=IDENTICAL_PHASH_MAX, help="max phash dist for identical-art twin")
    ap.add_argument("--dhash-max", type=int, default=IDENTICAL_DHASH_MAX, help="max dhash dist for identical-art twin")
    args = ap.parse_args()
    if args.dry_run:
        print("=== DRY RUN (no writes) ===")

    cards_conn = get_connection()
    store = sqlite3.connect(DB_DIR / "session_store.db", timeout=30)
    store.row_factory = sqlite3.Row
    try:
        twin_map = build_twin_map(cards_conn, phash_max=args.phash_max, dhash_max=args.dhash_max)
        print(
            f"[twins] {len(twin_map)} me2pt5 card(s) have identical-art twins (phash<={args.phash_max}, dhash<={args.dhash_max})"
        )

        if args.session_id:
            rows = store.execute("SELECT id, data FROM session_store WHERE id=?", (args.session_id,)).fetchall()
        elif args.user_id:
            rows = store.execute("SELECT id, data FROM session_store WHERE user_id=?", (args.user_id,)).fetchall()
        else:
            rows = store.execute("SELECT id, data FROM session_store").fetchall()
        # Only sessions that reference me2pt5 at all.
        rows = [r for r in rows if REPRINT_SET_ID in (r["data"] or "")]
        print(f"[scan] {len(rows)} session(s) reference {REPRINT_SET_ID}")

        tot = {"A": 0, "B": 0, "C": 0}
        sessions_changed = 0
        for r in rows:
            try:
                session = json.loads(r["data"])
            except (json.JSONDecodeError, TypeError) as e:
                print(f"  ERROR parsing {r['id']}: {e}")
                continue
            remapped, flagged, left, errors, counts = _apply(session, twin_map, cards_conn)
            for k in tot:
                tot[k] += counts[k]
            for e in errors:
                print(f"    ERROR: {e}")
            if remapped or flagged:
                print(f"[session {r['id']}] {remapped} remapped, {flagged} flagged, {left} genuine-left")
                sessions_changed += 1
                if not args.dry_run:
                    now = datetime.now(UTC).isoformat()
                    session["updatedAt"] = now
                    store.execute(
                        "UPDATE session_store SET data=?, updated_at=? WHERE id=?",
                        (json.dumps(session), now, r["id"]),
                    )

        if not args.dry_run and sessions_changed:
            store.commit()

        print(
            f"[summary] across {len(rows)} session(s): A(remap)={tot['A']} B(genuine)={tot['B']} C(flag)={tot['C']} "
            f"-> {sessions_changed} session(s) changed"
        )
        if args.dry_run:
            print("[dry-run] no writes performed")
        elif sessions_changed:
            print("[done] sessions written")
    finally:
        cards_conn.close()
        store.close()


if __name__ == "__main__":
    main()
