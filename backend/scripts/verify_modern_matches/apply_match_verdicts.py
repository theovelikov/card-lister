#!/usr/bin/env python3
"""Apply modern-match verdicts to sessions + inventory; stage eBay title pushes.

Generalizes ``fix_session_ascended_heroes_reprints.py`` from an auto-classifier to a
verdict-driven applier. Verdicts come from the OCR resolver and/or the vision fleet,
merged into one ``verdicts.jsonl`` (vision wins ties). Each verdict:

    {key, session_id, card_index, current_id, action, to_card_id, source, reason}
    action ∈ {remap, flag, confirm}

For every verdict it coordinates THREE write targets (idempotent, reversible):

  1. Session store  — swap top_match.card to the corrected card, push the prior pick
                      to alternatives, set verification flags. (reuses _swap_top_match)
  2. Inventory      — linked via listing.ebay_listing_id == inventory.ebay_item_id;
                      corrects card_name/set_name/card_number/finish + regenerates the
                      title from the configured template (update_row_match).
  3. eBay (STAGED)  — for confident remaps of generated (not hand-edited) titles, the
                      revise_listing call is written to pending_ebay_pushes.jsonl and
                      NOT sent. Run with --push (after review) to actually revise.

A JSONL ledger records every change for --revert. Default is --dry-run-safe: nothing
is written unless --apply is passed.

Usage:
    python -m scripts.verify_modern_matches.apply_match_verdicts --verdicts <f> --dry-run
    python -m scripts.verify_modern_matches.apply_match_verdicts --verdicts <f> --apply
    python -m scripts.verify_modern_matches.apply_match_verdicts --push          # send staged eBay revisions
    python -m scripts.verify_modern_matches.apply_match_verdicts --revert <ledger.jsonl>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db import inventory_db
from app.db.database import get_connection
from app.db.settings_db import get_ebay_export_settings
from app.models.card import Card, EbayExportSettings
from app.services.ebay_export import generate_title
from scripts.fix_session_ascended_heroes_reprints import (
    _swap_top_match,
    _unverified_set_verification,
)
from scripts.verify_modern_matches import common

REMAP_ACTIONS = {"remap", "remap_strong", "remap_medium"}
PENDING_EBAY_PATH = common.OUT_DIR / "pending_ebay_pushes.jsonl"
PENDING_MOVES_PATH = common.OUT_DIR / "pending_ebay_moves.jsonl"
PENDING_NEW_PATH = common.OUT_DIR / "pending_ebay_new_listings.jsonl"
REVIEW_PATH = common.OUT_DIR / "per_card_review.json"


def _title_template() -> str:
    s = get_ebay_export_settings()
    if s and s.get("title_template"):
        return s["title_template"]
    return EbayExportSettings().title_template


def _full_card(conn: sqlite3.Connection, cid: str) -> Card | None:
    row = conn.execute("SELECT * FROM cards WHERE id=?", (cid,)).fetchone()
    return Card.from_row(dict(row)) if row else None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def load_verdicts(path: Path) -> dict[tuple[str, int], dict]:
    """Load verdicts keyed by (session_id, card_index). A later line with the same
    key overrides an earlier one (so a merged file can list OCR then vision)."""
    out: dict[tuple[str, int], dict] = {}
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            v = json.loads(line)
            out[(v["session_id"], v["card_index"])] = v
    return out


def _storage_key(storage: dict | None) -> str | None:
    """inventory.storage_location == f'{locationLabel}-{position}'."""
    if not isinstance(storage, dict):
        return None
    label = storage.get("locationLabel")
    pos = storage.get("position")
    if label is None or pos is None:
        return None
    return f"{label}-{pos}"


def _norm_ws(s: str) -> str:
    return " ".join((s or "").split())


class Applier:
    def __init__(self, cards_conn: sqlite3.Connection, template: str, *, apply: bool):
        self.cards = cards_conn
        self.template = template
        self.apply = apply
        self.ledger: list[dict] = []
        self.pending_ebay: list[dict] = []  # title revisions (whole-listing remaps)
        self.pending_moves: list[dict] = []  # row -> existing listing
        self.pending_new: list[dict] = []  # row -> new listing (AddItem at push)
        self._staged_items: set[str] = set()
        self.remap_rows: list[dict] = []  # collected during the session pass
        self.review: dict[str, list] = defaultdict(list)  # manual-review buckets
        self.counts: Counter[str] = Counter()
        self.report: list[dict] = []

    # -- session side (swap top_match; collect remap rows for the inventory pass) --
    def apply_to_session(self, session_id: str, data: dict, verdicts: dict[tuple[str, int], dict]) -> bool:
        cards = data.get("cards", [])
        changed = False
        for (sid, idx), verdict in verdicts.items():
            if sid != session_id or not (0 <= idx < len(cards)):
                continue
            card = cards[idx]
            result = card.get("result") or {}
            top = result.get("top_match") or {}
            cur_id = (top.get("card") or {}).get("id")
            action = verdict["action"]
            target_id = verdict.get("to_card_id")
            is_flag = action == "flag"
            is_remap = action in REMAP_ACTIONS

            # Inventory work is keyed off the VERDICT (not live session state), so it
            # runs even when the session top_match was already swapped on a prior run.
            if is_remap:
                if not target_id:
                    self.counts["error_no_target"] += 1
                    continue
                self.remap_rows.append(
                    {
                        "key": verdict["key"],
                        "item_id": (card.get("listing") or {}).get("ebay_listing_id"),
                        "storage_key": _storage_key(card.get("storage")),
                        "from_id": verdict.get("current_id"),
                        "to_id": target_id,
                        "source": verdict.get("source"),
                        "band": verdict.get("band"),
                        "reason": verdict.get("reason"),
                        "confidence": verdict.get("confidence"),
                    }
                )

            # Session swap: only when not already swapped (idempotent).
            if cur_id != verdict.get("current_id"):
                self.counts["session_skip_stale"] += 1
                continue
            if action == "confirm":
                self.counts["confirm"] += 1
                continue

            new_card = _full_card(self.cards, target_id) if target_id else None
            if (is_remap or (is_flag and target_id)) and new_card is None:
                self.counts["error_missing_card"] += 1
                continue
            sv = top.get("set_verification")
            if is_remap:
                _swap_top_match(
                    result,
                    new_card.model_dump(),
                    needs_review=False,
                    set_verification=None,
                    method=f"verify_modern_{verdict.get('source', 'ocr')}",
                )
                if isinstance(card.get("listing"), dict):
                    card["listing"]["card"] = new_card.model_dump()
                self.counts["session_remap"] += 1
                changed = True
            elif is_flag and target_id:
                _swap_top_match(
                    result,
                    new_card.model_dump(),
                    needs_review=True,
                    set_verification=_unverified_set_verification(sv, new_card.model_dump()),
                    method=f"verify_modern_{verdict.get('source', 'ocr')}_flag",
                )
                if isinstance(card.get("listing"), dict):
                    card["listing"]["card"] = new_card.model_dump()
                self.counts["flag_swap"] += 1
                changed = True
            elif is_flag:  # flag in place — keep match, mark for review
                top["set_verification"] = _unverified_set_verification(sv, top.get("card") or {})
                result["needs_review"] = True
                self.counts["flag_keep"] += 1
                changed = True
        return changed

    # -- inventory side: per-physical-card, grouped by listing --------------
    def _ledger_inv(self, row, new_card, title_to_write, key):
        self.ledger.append(
            {
                "ts": _now(),
                "kind": "inventory",
                "row_id": row["id"],
                "ebay_item_id": row["ebay_item_id"],
                "old": {
                    "card_name": row.get("card_name"),
                    "set_name": row.get("set_name"),
                    "card_number": row.get("card_number"),
                    "finish": row.get("finish"),
                    "title": row.get("title"),
                    "image_url": row.get("image_url"),
                },
                "new": {
                    "card_name": new_card.display_name,
                    "set_name": new_card.display_set_name,
                    "card_number": new_card.number,
                    "title": title_to_write,
                },
                "key": key,
            }
        )

    def _rows_by_storage(self, storage_location: str) -> list[dict]:
        """All active inventory rows at a storage slot, across ANY listing — used to
        rescue cards whose session points at a now-ended/relisted item_id."""
        from app.db.inventory_db.connection import get_inventory_db

        with get_inventory_db() as conn:
            rows = conn.execute(
                "SELECT * FROM inventory WHERE storage_location=? AND status IN ('available','sold','shipped')",
                (storage_location,),
            ).fetchall()
            return [dict(r) for r in rows]

    def _resolve_row(self, rr: dict) -> dict | None:
        """Resolve a remap to the ONE current inventory row for its physical card.

        Tries the session's listing first; if that listing has no matching row
        (ended/relisted -> rows moved to a new item_id), falls back to a GLOBAL
        storage-location lookup. Records a manual-review bucket and returns None when
        it can't uniquely locate the card."""
        sk = rr["storage_key"]
        item = str(rr["item_id"])
        active = [
            r for r in inventory_db.get_locations_for_item(item) if r["status"] in ("available", "sold", "shipped")
        ]
        row = None
        if active and sk:
            exact = {r["storage_location"]: r for r in active}
            row = exact.get(sk) or {_norm_ws(r["storage_location"]): r for r in active}.get(_norm_ws(sk))
        if row is None and sk:
            # Global rescue: the card may sit under a relisted item_id now.
            cands = [r for r in self._rows_by_storage(sk) if (r.get("storage_location") or "") != "Missing SKU"]
            if len(cands) == 1:
                row = cands[0]
                if str(row["ebay_item_id"]) != item:
                    self.counts["rescued_relisted"] += 1
            elif len(cands) > 1:
                self.review["multi_storage_match"].append({"key": rr["key"], "storage_key": sk})
                self.counts["multi_storage_match"] += 1
                return None
        if row is None:
            self.review["row_not_found"].append({"key": rr["key"], "item_id": item, "storage_key": sk})
            self.counts["row_not_found"] += 1
            return None
        if (row.get("storage_location") or "") == "Missing SKU":
            self.review["missing_sku"].append({"key": rr["key"], "item_id": item})
            self.counts["missing_sku"] += 1
            return None
        return row

    def apply_inventory_grouped(self) -> None:
        """Resolve each remap to its current physical row (rescuing relisted cards),
        group by the row's ACTUAL listing, then: whole-listing mislabels are rewritten;
        misfiled single cards in multi-copy listings are MOVED out (to an existing
        listing or a staged new one), leaving the listing's genuine copies intact."""
        resolved_by_item: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
        seen_rows: set[int] = set()
        for rr in self.remap_rows:
            if not rr["item_id"]:
                self.counts["session_only"] += 1
                continue
            row = self._resolve_row(rr)
            if row is None:
                continue
            if row["id"] in seen_rows:
                self.review["multi_session_card_collision"].append({"key": rr["key"], "row_id": row["id"]})
                self.counts["multi_collision"] += 1
                continue
            seen_rows.add(row["id"])
            resolved_by_item[str(row["ebay_item_id"])].append((row, rr))

        for item_id, pairs in resolved_by_item.items():
            active = [
                r
                for r in inventory_db.get_locations_for_item(item_id)
                if r["status"] in ("available", "sold", "shipped")
            ]
            used = {row["id"] for row, _ in pairs}
            targets = {rr["to_id"] for _, rr in pairs}
            whole = bool(active) and used == {r["id"] for r in active} and len(targets) == 1
            if whole:
                self._apply_whole_listing(item_id, active, pairs[0][1])
            else:
                for row, rr in pairs:
                    self._move_one_row(item_id, row, rr)

    def _apply_whole_listing(self, item_id: str, active: list, rr: dict) -> None:
        """Every copy under the listing is the same mislabel -> rewrite the listing."""
        new_card = _full_card(self.cards, rr["to_id"])
        old_card = _full_card(self.cards, rr["from_id"])
        if new_card is None:
            return
        old_set = (old_card.display_set_name if old_card else "") or ""
        old_tokens = {
            t
            for t in (
                (old_card.number if old_card else None),
                f"{old_card.number}/{old_card.set_printed_total}" if old_card else None,
            )
            if t
        }
        rep = active[0]
        new_title = generate_title(new_card, rep.get("finish") or "", self.template, rep.get("condition") or "")
        any_generated = False
        for r in active:
            live = r.get("title") or ""
            generated = bool(live) and ((old_set and old_set in live) or any(tok in live for tok in old_tokens))
            any_generated = any_generated or generated
            title_to_write = new_title if generated else None
            self._ledger_inv(r, new_card, title_to_write, rr["key"])
            if self.apply:
                inventory_db.update_row_match(
                    r["id"],
                    card_name=new_card.display_name,
                    set_name=new_card.display_set_name,
                    card_number=new_card.number,
                    finish=None,
                    title=title_to_write,
                    image_url=new_card.image_url_large,
                )
        self.counts["whole_listing_rows"] += len(active)
        if any_generated and item_id not in self._staged_items:
            self._staged_items.add(item_id)
            self.pending_ebay.append(
                {
                    "item_id": item_id,
                    "old_title": rep.get("title") or "",
                    "new_title": new_title,
                    "key": rr["key"],
                    "to_card_id": new_card.id,
                    "reason": rr.get("reason", ""),
                }
            )
        self._report_row(rr, old_card, new_card, item_id, "REMAP_WHOLE_LISTING")

    def _move_one_row(self, source_item: str, row: dict, rr: dict) -> None:
        """A single misfiled card in a multi-copy listing -> move it out."""
        new_card = _full_card(self.cards, rr["to_id"])
        old_card = _full_card(self.cards, rr["from_id"])
        if new_card is None:
            return
        cond = row.get("condition") or ""
        finish = row.get("finish") or ""
        new_title = generate_title(new_card, finish, self.template, cond)
        target = inventory_db.search_existing_listing(
            new_card.display_name, new_card.display_set_name, cond, finish, new_card.number
        )
        old_match = {
            "card_name": row.get("card_name"),
            "set_name": row.get("set_name"),
            "card_number": row.get("card_number"),
            "finish": row.get("finish"),
            "title": row.get("title"),
            "image_url": row.get("image_url"),
        }

        if target and target != source_item:
            if inventory_db.location_exists(target, row["storage_location"]):
                self.review["slot_conflict"].append({"key": rr["key"], "row_id": row["id"], "target": target})
                self.counts["slot_conflict"] += 1
                return
            self.ledger.append(
                {
                    "ts": _now(),
                    "kind": "move",
                    "row_id": row["id"],
                    "old_item_id": source_item,
                    "new_item_id": target,
                    "old": old_match,
                    "new": {
                        "card_name": new_card.display_name,
                        "set_name": new_card.display_set_name,
                        "card_number": new_card.number,
                        "title": new_title,
                    },
                    "key": rr["key"],
                }
            )
            if self.apply:
                inventory_db.update_rows_item_id([row["id"]], target)
                inventory_db.update_row_match(
                    row["id"],
                    card_name=new_card.display_name,
                    set_name=new_card.display_set_name,
                    card_number=new_card.number,
                    finish=None,
                    title=new_title,
                    image_url=new_card.image_url_large,
                )
            self.pending_moves.append(
                {
                    "kind": "move",
                    "row_id": row["id"],
                    "storage_location": row["storage_location"],
                    "source_item_id": source_item,
                    "target_item_id": target,
                    "new_card_id": new_card.id,
                    "key": rr["key"],
                }
            )
            self.counts["move_existing"] += 1
            self._report_row(rr, old_card, new_card, target, "MOVE_EXISTING")
        else:
            # No correct listing exists -> stage a NEW listing; correct the row's
            # identity locally but keep it on the source listing until AddItem runs.
            self.ledger.append(
                {
                    "ts": _now(),
                    "kind": "new_listing",
                    "row_id": row["id"],
                    "source_item_id": source_item,
                    "new_item_id": None,
                    "old": old_match,
                    "new": {
                        "card_name": new_card.display_name,
                        "set_name": new_card.display_set_name,
                        "card_number": new_card.number,
                        "title": new_title,
                    },
                    "key": rr["key"],
                    "status": "pending",
                }
            )
            if self.apply:
                inventory_db.update_row_match(
                    row["id"],
                    card_name=new_card.display_name,
                    set_name=new_card.display_set_name,
                    card_number=new_card.number,
                    finish=None,
                    title=new_title,
                    image_url=new_card.image_url_large,
                )
            self.pending_new.append(
                {
                    "kind": "new_listing",
                    "row_id": row["id"],
                    "storage_location": row["storage_location"],
                    "source_item_id": source_item,
                    "new_card_id": new_card.id,
                    "condition": cond,
                    "finish": finish,
                    "image_url": new_card.image_url_large,
                    "key": rr["key"],
                    "status": "pending",
                }
            )
            self.counts["new_listing"] += 1
            self._report_row(rr, old_card, new_card, None, "NEW_LISTING")

    def _report_row(self, rr, old_card, new_card, dest_item, action):
        self.report.append(
            {
                "key": rr["key"],
                "action": action,
                "source": rr.get("source"),
                "band": rr.get("band"),
                "dest_item_id": dest_item,
                "from": {
                    "id": rr["from_id"],
                    "set": old_card.set_name if old_card else None,
                    "number": old_card.number if old_card else None,
                    "name": old_card.display_name if old_card else None,
                },
                "to": {
                    "id": new_card.id,
                    "set": new_card.set_name,
                    "number": new_card.number,
                    "name": new_card.display_name,
                },
                "reason": rr.get("reason"),
                "confidence": rr.get("confidence"),
            }
        )


def run_apply(args) -> None:
    verdicts = load_verdicts(args.verdicts)
    print(f"[verdicts] {len(verdicts)} loaded from {args.verdicts}")
    by_session: dict[str, dict] = defaultdict(dict)
    for (sid, idx), v in verdicts.items():
        by_session[sid][(sid, idx)] = v

    cards_conn = get_connection()
    store = sqlite3.connect(common.session_store_path(), timeout=30)
    store.row_factory = sqlite3.Row
    app = Applier(cards_conn, _title_template(), apply=args.apply)
    common.ensure_out_dir()
    try:
        sessions_changed = 0
        for sid, vmap in by_session.items():
            row = store.execute("SELECT data FROM session_store WHERE id=?", (sid,)).fetchone()
            if not row:
                app.counts["session_missing"] += 1
                continue
            try:
                data = json.loads(row["data"])
            except (json.JSONDecodeError, TypeError):
                app.counts["session_parse_error"] += 1
                continue
            if app.apply_to_session(sid, data, vmap):
                sessions_changed += 1
                if args.apply:
                    now = _now()
                    data["updatedAt"] = now
                    store.execute(
                        "UPDATE session_store SET data=?, updated_at=? WHERE id=?",
                        (json.dumps(data), now, sid),
                    )
        if args.apply:
            store.commit()

        # Per-physical-card inventory pass (writes gated internally by app.apply).
        app.apply_inventory_grouped()

        if args.apply:
            with open(PENDING_EBAY_PATH, "w") as fh:
                for p in app.pending_ebay:
                    fh.write(json.dumps(p) + "\n")
            with open(PENDING_MOVES_PATH, "w") as fh:
                for p in app.pending_moves:
                    fh.write(json.dumps(p) + "\n")
            with open(PENDING_NEW_PATH, "w") as fh:
                for p in app.pending_new:
                    fh.write(json.dumps(p) + "\n")
            with open(REVIEW_PATH, "w") as fh:
                json.dump({k: v for k, v in app.review.items()}, fh, indent=2)
            ledger_path = common.OUT_DIR / f"apply_ledger_{_now().replace(':', '').replace('-', '')[:15]}.jsonl"
            with open(ledger_path, "w") as fh:
                for entry in app.ledger:
                    fh.write(json.dumps(entry) + "\n")
            with open(common.OUT_DIR / "apply_report.json", "w") as fh:
                json.dump(app.report, fh, indent=2)
            print(f"[ledger] {len(app.ledger)} change(s) -> {ledger_path}")

        print(f"\n[summary] sessions changed: {sessions_changed}")
        for k, c in app.counts.most_common():
            print(f"    {k}: {c}")
        print("[staged for eBay — execute on push]")
        print(f"    title revisions (--push):        {len(app.pending_ebay)}")
        print(f"    row moves (--push-moves):        {len(app.pending_moves)}")
        print(f"    new listings (--push-new-listings): {len(app.pending_new)}")
        if app.review:
            print("[manual review buckets]")
            for k, v in app.review.items():
                print(f"    {k}: {len(v)}")
        if not args.apply:
            print("\n[dry-run] no writes. Re-run with --apply to write session+inventory and stage eBay.")
    finally:
        cards_conn.close()
        store.close()


def _restore_match(row_id: int, old: dict) -> None:
    inventory_db.update_row_match(
        row_id,
        card_name=old.get("card_name") or "",
        set_name=old.get("set_name") or "",
        card_number=old.get("card_number") or "",
        finish=old.get("finish"),
        title=old.get("title"),
        image_url=old.get("image_url"),
    )


def run_revert(args) -> None:
    """Restore inventory rows from a ledger (session alternatives already preserve
    the prior match for manual session revert).

    The buggy whole-listing apply wrote ONE ledger entry per row PER verdict, so a
    row touched by N verdicts has N entries whose ``old`` drifts to already-corrupted
    values. We must restore the EARLIEST ``old`` per row_id (first occurrence in
    chronological file order). Dispatches on ledger ``kind``.
    """
    with open(args.revert) as f:
        entries = [json.loads(l) for l in f if l.strip()]
    first_old: dict[int, dict] = {}  # row_id -> earliest old (inventory restores)
    move_back: list[dict] = []  # rows to reassign back to a prior listing
    for e in entries:
        kind = e.get("kind")
        if kind == "inventory":
            first_old.setdefault(e["row_id"], e["old"])
        elif kind == "move" or kind == "new_listing":
            move_back.append(e)
            first_old.setdefault(e["row_id"], e["old"])

    print(
        f"[revert] {len(first_old)} row(s) to restore, {len(move_back)} reassign(s) "
        f"(earliest-old-per-row) from {args.revert}"
    )
    if not args.apply:
        print("[revert] dry-run (pass --apply to write)")
        return

    # Reassign moved/new-listing rows back to their source listing first.
    for e in move_back:
        old_item = e.get("old_item_id") or e.get("source_item_id")
        if old_item:
            inventory_db.update_rows_item_id([e["row_id"]], old_item)
        if e.get("kind") == "new_listing" and e.get("new_item_id"):
            print(
                f"[revert] NOTE: new eBay listing {e['new_item_id']} for row {e['row_id']} "
                "must be ended manually on eBay."
            )
    # Restore each row's denormalized match to its earliest pre-run value.
    for row_id, old in first_old.items():
        _restore_match(row_id, old)
    print(f"[revert] done — restored {len(first_old)} row(s)")


async def run_push(args) -> None:
    from app.services.ebay_trading_revise import revise_listing

    with open(PENDING_EBAY_PATH) as f:
        pending = [json.loads(l) for l in f if l.strip()]
    print(f"[push] {len(pending)} staged eBay revision(s)")
    if not args.apply:
        for p in pending[:20]:
            print(f"  {p['item_id']}: {p['old_title']!r} -> {p['new_title']!r}")
        print("[push] dry-run (pass --apply to actually revise on eBay)")
        return
    sem = asyncio.Semaphore(5)
    applied = errors = 0

    async def _one(p):
        nonlocal applied, errors
        async with sem:
            try:
                res = await revise_listing(p["item_id"], title=p["new_title"])
                if res.get("status") == "revised":
                    applied += 1
                else:
                    errors += 1
                    print(f"  ERR {p['item_id']}: {res.get('error')}")
            except Exception as e:
                errors += 1
                print(f"  ERR {p['item_id']}: {e}")

    await asyncio.gather(*[_one(p) for p in pending])
    print(f"[push] applied={applied} errors={errors}")


async def run_push_moves(args) -> None:
    """Sync eBay quantities for listings whose copy-count changed from row moves.
    Local reassignment already happened at --apply; recompute each affected listing's
    available count and revise it (source decremented, target incremented)."""
    from app.services.ebay_trading_revise import revise_listing

    moves = []
    if PENDING_MOVES_PATH.exists():
        with open(PENDING_MOVES_PATH) as f:
            moves = [json.loads(l) for l in f if l.strip()]
    affected: set[str] = set()
    for m in moves:
        affected.add(m["source_item_id"])
        affected.add(m["target_item_id"])
    plan = [(it, inventory_db.count_available_for_listing(it)) for it in sorted(affected)]
    print(f"[push-moves] {len(moves)} move(s) across {len(affected)} listing(s)")
    if not args.apply:
        for it, q in plan:
            print(f"  {it}: set available quantity -> {q}")
        print("[push-moves] dry-run (pass --apply to revise quantities on eBay)")
        return
    sem = asyncio.Semaphore(5)
    ok = err = 0

    async def _one(it, q):
        nonlocal ok, err
        async with sem:
            try:
                res = await revise_listing(it, quantity=q)
                ok += 1 if res.get("status") == "revised" else 0
                if res.get("status") != "revised":
                    err += 1
                    print(f"  ERR {it}: {res.get('error')}")
            except Exception as e:
                err += 1
                print(f"  ERR {it}: {e}")

    await asyncio.gather(*[_one(it, q) for it, q in plan])
    print(f"[push-moves] revised={ok} errors={err}")


async def run_push_new_listings(args) -> None:
    """Create the staged new eBay listings (AddItem), then do the deferred local
    reassignment of each row to its real item_id and decrement the source listing."""
    from app.models.card import EbayListingItem
    from app.services.ebay_inventory import bulk_publish
    from app.services.ebay_trading_revise import revise_listing

    pend = []
    if PENDING_NEW_PATH.exists():
        with open(PENDING_NEW_PATH) as f:
            pend = [json.loads(l) for l in f if l.strip()]
    todo = [p for p in pend if p.get("status") == "pending"]
    print(f"[push-new-listings] {len(todo)} new listing(s) to create")
    if not args.apply:
        cc = get_connection()
        for p in todo:
            c = _full_card(cc, p["new_card_id"])
            print(
                f"  row {p['row_id']} -> NEW listing {c.display_name} {c.display_set_name} "
                f"{c.card_number} {p['condition']}/{p['finish']} @ {p['storage_location']}"
            )
        cc.close()
        print("[push-new-listings] dry-run (pass --apply to create listings on eBay)")
        return

    settings_dict = get_ebay_export_settings() or {}
    export_settings = EbayExportSettings(**settings_dict) if settings_dict else EbayExportSettings()
    cards_conn = get_connection()
    sources: set[str] = set()
    created = err = 0
    for p in todo:
        card = _full_card(cards_conn, p["new_card_id"])
        if card is None:
            err += 1
            continue
        item = EbayListingItem(
            card=card,
            condition=p["condition"],
            finish=p["finish"],
            quantity=1,
            custom_label=p["storage_location"],
            image_urls=[p["image_url"]] if p.get("image_url") else None,
        )
        try:
            res = await bulk_publish([item], export_settings, "en")
            results = res.get("results") or []
            new_id = results[0].get("listing_id") if results else None
            if not new_id:
                err += 1
                print(f"  ERR row {p['row_id']}: no listing_id ({res})")
                continue
            inventory_db.update_rows_item_id([p["row_id"]], new_id)
            sources.add(p["source_item_id"])
            p["status"] = "pushed"
            p["new_item_id"] = new_id
            created += 1
        except Exception as e:
            err += 1
            print(f"  ERR row {p['row_id']}: {e}")
    cards_conn.close()
    # Decrement source listings (rows left them).
    for src in sorted(sources):
        try:
            await revise_listing(src, quantity=inventory_db.count_available_for_listing(src))
        except Exception as e:
            print(f"  ERR source {src} requantify: {e}")
    with open(PENDING_NEW_PATH, "w") as fh:
        for p in pend:
            fh.write(json.dumps(p) + "\n")
    print(f"[push-new-listings] created={created} errors={err}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verdicts", type=Path, default=common.VERDICTS_PATH)
    ap.add_argument("--apply", action="store_true", help="write changes (default is dry-run)")
    ap.add_argument("--dry-run", action="store_true", help="explicit no-op preview (default)")
    ap.add_argument("--push", action="store_true", help="send the staged eBay title revisions")
    ap.add_argument("--push-moves", action="store_true", help="sync eBay quantities for moved rows")
    ap.add_argument("--push-new-listings", action="store_true", help="create staged new eBay listings")
    ap.add_argument("--revert", type=Path, help="restore inventory from a ledger file")
    args = ap.parse_args()

    if args.revert:
        run_revert(args)
    elif args.push:
        asyncio.run(run_push(args))
    elif args.push_moves:
        asyncio.run(run_push_moves(args))
    elif args.push_new_listings:
        asyncio.run(run_push_new_listings(args))
    else:
        run_apply(args)


if __name__ == "__main__":
    main()
