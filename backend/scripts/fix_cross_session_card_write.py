"""Repair a session whose cards were written into another session's row.

An in-flight ingest poll that resolved after the user switched sessions merged
one drop's cards into the open session and the autosave persisted them there
(fixed in `useSessionIngestStatus` / `MERGE_SESSION_CARDS`). The damage looks
like this:

* the victim row keeps its own name, `ingest` block and `sessions[]`, but its
  `cards` are the other drop's -- so the review page, which groups cards by
  `card.sessionId`, renders nothing;
* the donor row ends up holding the same array, so both sessions show one
  drop's cards.

The scans on disk are the ground truth: a card's `preview` names the directory
its images live in, so a card belongs to whichever session owns that directory.
This re-homes each card to that session, drops cards that are the *other*
session's copy, and rewrites `sessions[0].cardIds` and the chaos-sort storage
labels to match.

Usage::

    python -m scripts.fix_cross_session_card_write <victim-id> <donor-id> [--apply]

Re-run `POST /session-store/{id}/ingest/start` afterwards to build placeholders
for the scans no card covers any more and identify them.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session_store_db import _build_summary, get_session_store
from app.services.storage_slots import storage_slot

USER_ID = "dev-user"

_PREVIEW_SESSION = re.compile(r"/uploads/sessions/[^/]+/([^/?]+)/")


def _preview_session(card: dict) -> str | None:
    """The session whose upload directory holds this card's scans."""
    for key in ("preview", "backPreview"):
        url = card.get(key)
        if not isinstance(url, str):
            continue
        match = _PREVIEW_SESSION.search(url)
        if match:
            return match.group(1)
    return None


def _rehome(session: dict, session_id: str) -> tuple[list[dict], list[dict]]:
    """Split a row's cards into the ones whose scans it owns and the rest."""
    mine: list[dict] = []
    foreign: list[dict] = []
    for card in session.get("cards", []):
        (mine if _preview_session(card) == session_id else foreign).append(card)
    return mine, foreign


def _repair(session: dict, session_id: str, cards: list[dict]) -> dict:
    """Put `cards` back under `session_id`, with matching ids and slot labels."""
    chaos = (session.get("ingest") or {}).get("chaosSort")
    cards.sort(key=lambda c: c.get("ingestFront", 0))
    for position, card in enumerate(cards):
        card["sessionId"] = session_id
        if chaos:
            card["storage"] = storage_slot(chaos["locationLabel"], position, chaos["startNumber"])

    session["cards"] = cards
    session["cardCount"] = len(cards)
    session["identifiedCount"] = sum(1 for c in cards if c.get("status") == "identified")
    upload_sessions = session.get("sessions") or []
    if upload_sessions:
        upload_sessions[0]["id"] = session_id
        upload_sessions[0]["cardIds"] = [c["id"] for c in cards]
    return session


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("victim", help="session whose cards were overwritten")
    parser.add_argument("donor", help="session whose cards were written into the victim")
    parser.add_argument("--user", default=USER_ID)
    parser.add_argument("--apply", action="store_true", help="write the repair (default: dry run)")
    args = parser.parse_args()

    store = get_session_store()
    rows = {}
    for session_id in (args.victim, args.donor):
        session = await store.get_session(args.user, session_id)
        if session is None:
            sys.exit(f"Session {session_id} not found")
        rows[session_id] = session

    # Every card either row holds, pooled, then handed back to the session whose
    # scan directory it points at. The donor's copy is a duplicate of the
    # victim's by card id, so dedupe on the way.
    pool: dict[str, dict] = {}
    for session in rows.values():
        for card in session.get("cards", []):
            pool.setdefault(card["id"], card)

    for session_id, session in rows.items():
        mine = [c for c in pool.values() if _preview_session(c) == session_id]
        before = len(session.get("cards", []))
        _repair(session, session_id, mine)
        print(
            f"{session_id} {session.get('name')!r}: {before} cards -> {len(mine)} "
            f"({session['identifiedCount']} identified)"
        )
        if not args.apply:
            continue
        status = "ready" if session["identifiedCount"] == len(mine) and mine else "identifying"
        await store.upsert_session(args.user, session, _build_summary(session), status)
        print(f"  written, status={status}")

    if not args.apply:
        print("\nDry run. Re-run with --apply to write.")


if __name__ == "__main__":
    asyncio.run(main())
