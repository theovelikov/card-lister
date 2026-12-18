"""Regression: a verify-review title rewrite must also push corrected item
specifics.

The contamination bug: the approve endpoint rewrote a listing's title to the
correct card but left the eBay Set/Card Number specifics describing the OLD card.
That stale (Set, Card Number) then collided with the old card's real listing in
the combine-duplicates "Aspect Match" grouper. The fix makes both title-push
paths (rewrite, photo_retitle) send corrected aspects with the title.
"""

from __future__ import annotations

import asyncio

import app.routers.verify_review as vr
from app.routers.verify_review import ApproveReq, approve


def _run(coro):
    # asyncio.run, not get_event_loop(): the latter breaks when an async test
    # earlier in the session left no current loop on the main thread.
    return asyncio.run(coro)


def test_rewrite_pushes_corrected_specifics(monkeypatch, mem_db):
    captured: dict = {}
    mem_db.execute(
        "INSERT INTO cards (id, name, number, set_id, set_name) VALUES (?, ?, ?, ?, ?)",
        ("sv8pt5-104", "Ciphermaniac's Codebreaking", "104", "sv8pt5", "Prismatic Evolutions"),
    )
    monkeypatch.setattr("app.db.database.get_connection", lambda: mem_db)

    push = {
        "item_id": "206000000106",
        "new_title": "Ciphermaniac's Codebreaking - Prismatic Evolutions (NM) Reverse Holo 104/131",
        "key": "k1",
        "to_card_id": "sv8pt5-104",
    }

    monkeypatch.setattr(vr, "_already", lambda key: None)
    monkeypatch.setattr(vr, "_record", lambda entry: None)
    monkeypatch.setattr(vr, "_load", lambda p: [push] if p is vr.PUSHES else [])
    # Stand in for the aspect builder so the test doesn't depend on the live cache.
    monkeypatch.setattr(
        vr,
        "_aspects_for_card",
        lambda item_id, card, finish: {"Set": "Prismatic Evolutions", "Card Number": "104"},
    )

    async def fake_get_item(item_id):
        return {"title": push["new_title"] if captured.get("revised") else "old title"}

    async def fake_revise_listing(item_id, **kwargs):
        captured["item_id"] = item_id
        captured["kwargs"] = kwargs
        captured["revised"] = True
        return {"status": "revised"}

    monkeypatch.setattr("app.services.ebay_trading_read.get_item", fake_get_item)
    monkeypatch.setattr("app.services.ebay_trading_revise.revise_listing", fake_revise_listing)

    result = _run(approve(ApproveReq(key="k1", item_id="206000000106", action="rewrite")))

    assert result["status"] in ("approved", "warning")
    # The core invariant: specifics were sent, and they describe the NEW card.
    assert captured["kwargs"].get("item_specifics") == {"Set": "Prismatic Evolutions", "Card Number": "104"}
    assert captured["kwargs"].get("title") == push["new_title"]
