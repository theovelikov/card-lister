from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.services import dev_mode
from app.services.notifications import send_alert

logger = logging.getLogger(__name__)

SETTINGS_KEY = "store_closing"
_MAX_SNAPSHOT_AGE = timedelta(hours=1)
_CALL_LIMIT_MARKER = "call usage limit"


def load_state() -> dict:
    from app.db.settings_db import get_setting

    raw = get_setting(SETTINGS_KEY)
    return json.loads(raw) if raw else {}


def save_state(state: dict) -> None:
    from app.db.settings_db import save_setting

    save_setting(SETTINGS_KEY, json.dumps(state))


def close_now(now: datetime) -> Literal["moved", "closing"] | None:
    if not dev_mode.is_enabled():
        return None
    state = load_state()
    if not state.get("close_at") or state.get("finished_at"):
        return None
    if now >= datetime.fromisoformat(state["close_at"]):
        return "closing"
    state["close_at"] = now.isoformat()
    state["closed_early_for_fees"] = True
    save_state(state)
    return "moved"


def _snapshot_age(cache: dict | None, now: datetime) -> timedelta | None:
    fetched = ((cache or {}).get("metadata") or {}).get("fetched_at")
    if not fetched:
        return None
    return now - datetime.fromtimestamp(fetched, UTC)


def listings_to_end(cache: dict | None) -> list[dict]:
    items = [i for i in (cache or {}).get("items", []) if i.get("item_id")]
    return sorted(items, key=lambda i: (not i.get("end_time"), i.get("end_time") or ""))


async def _fresh_snapshot(now: datetime) -> dict | None:
    from app.services.ebay_inventory_cache import fetch_and_cache_inventory, load_cache

    cache = await asyncio.to_thread(load_cache)
    age = _snapshot_age(cache, now)
    if age is None or age > _MAX_SNAPSHOT_AGE:
        await fetch_and_cache_inventory()
        cache = await asyncio.to_thread(load_cache)
    return cache


async def end_all(listings: list[dict]) -> dict:
    from app.services.ebay_trading_cache_sync import _remove_cache_item
    from app.services.ebay_trading_listings import end_listing
    from app.services.ebay_trading_revise import _is_already_ended_error

    sem = asyncio.Semaphore(4)
    stop = asyncio.Event()
    counts = {"ended": 0, "errors": 0, "call_limited": False}

    async def _end_one(item_id: str) -> None:
        async with sem:
            if stop.is_set():
                return
            try:
                result = await end_listing(item_id, mark_ended=False)
            except Exception as e:
                result = {"status": "error", "error": str(e)}
            error = result.get("error") or ""
            if result.get("status") == "ended":
                counts["ended"] += 1
            elif _is_already_ended_error(error):
                _remove_cache_item(item_id)
                counts["ended"] += 1
            elif _CALL_LIMIT_MARKER in error.lower():
                counts["call_limited"] = True
                stop.set()
            else:
                counts["errors"] += 1
                logger.warning("Store closing could not end %s: %s", item_id, error)

    await asyncio.gather(*[_end_one(i["item_id"]) for i in listings])
    return counts


async def run_store_closing(now: datetime | None = None) -> dict | None:
    if not dev_mode.is_enabled():
        return None
    now = now or datetime.now(UTC)
    state = await asyncio.to_thread(load_state)
    close_at = state.get("close_at")
    if not close_at or state.get("finished_at") or now < datetime.fromisoformat(close_at):
        return None

    if "last_tick" in state:
        from app.services.ebay_inventory_cache import load_cache

        cache = await asyncio.to_thread(load_cache)
    else:
        cache = await _fresh_snapshot(now)
    listings = listings_to_end(cache)
    tick = {"ran_at": now.isoformat(), "active": len(listings), "ended": 0, "errors": 0, "call_limited": False}

    if not listings:
        from app.services.ebay_inventory_cache.active_set import refresh_active_ids

        listings = [{"item_id": item_id} for item_id in sorted(await refresh_active_ids())]
        tick["active"] = len(listings)
        if not listings:
            state["finished_at"] = now.isoformat()

    if listings:
        tick.update(await end_all(listings))
        logger.info("Store closing: ended %d of %d listings", tick["ended"], len(listings))

    state["ended_total"] = state.get("ended_total", 0) + tick["ended"]
    state["last_tick"] = tick
    await asyncio.to_thread(save_state, state)

    if state.get("finished_at"):
        await send_alert(
            "store-closed",
            f"eBay store closed: eBay reports 0 active listings ({state['ended_total']} ended).",
            level="info",
        )
    elif tick["errors"]:
        await send_alert(
            "store-closing-errors",
            f"Store closing: {tick['errors']} listings failed to end this pass; retrying in 15 minutes.",
        )
    return tick


async def store_closing_loop(check_interval_minutes: float = 15.0) -> None:
    await asyncio.sleep(240)
    while True:
        try:
            await run_store_closing()
        except Exception as e:
            logger.exception("Store closing tick failed")
            await send_alert("store-closing-crash", f"Store closing tick crashed: {e!r}")
        await asyncio.sleep(check_interval_minutes * 60)
