"""Listing-credit ledger, renewal schedule and pending-relist queue.

Backs the budget governor in ``app.services.listing_credits``. Three tables, all
in the inventory DB (DDL in ``db/inventory_db/connection.py``):

``listing_credit_ledger``
    One row per credit spent. Writes are ``INSERT OR IGNORE`` on ``dedupe_key``,
    which is what lets renewals be re-derived from every cache snapshot without
    double-counting. Dedupe alone is not enough for *derived* rows, though: it
    collapses a repeated claim but cannot withdraw a wrong one, so re-derivation
    also prunes (see :func:`prune_derived_renewals`).

``listing_renewal``
    Next-renewal instant per listing, so the guard job can ask "what renews in the
    next 36 hours" against an index instead of rescanning the cache JSON.

``pending_relist``
    Listings ended to dodge a renewal, awaiting a relist in a cycle with headroom.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from app.db.inventory_db import get_inventory_db

#: Ledger kinds. ``reconcile`` rows are anchors, not spends, and are excluded
#: from every usage total — see :func:`credits_in_cycle`.
SPEND_KINDS = ("publish", "relist", "create", "renewal")
RECONCILE_KIND = "reconcile"


# ---------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------


def record_credits(events: list[dict]) -> int:
    """Insert credit events, ignoring ``dedupe_key`` collisions. Returns rows written."""
    if not events:
        return 0
    written = 0
    with get_inventory_db() as conn:
        for e in events:
            detail = e.get("detail")
            if isinstance(detail, (dict, list)):
                detail = json.dumps(detail)
            cur = conn.execute(
                "INSERT OR IGNORE INTO listing_credit_ledger "
                "(cycle, occurred_at, occurred_date_pt, kind, item_id, sku, source, credits, dedupe_key, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    e["cycle"],
                    e["occurred_at"],
                    e["occurred_date_pt"],
                    e["kind"],
                    e.get("item_id"),
                    e.get("sku"),
                    e.get("source", "unknown"),
                    int(e.get("credits", 1)),
                    e["dedupe_key"],
                    detail,
                ),
            )
            written += cur.rowcount
    return written


def credits_in_cycle(cycle: str, *, after: str | None = None) -> int:
    """Total credits spent in a cycle, optionally only those after an ISO instant.

    ``after`` is how a manual reconcile anchor composes: everything at or before
    the anchor's timestamp is already inside eBay's own number, so only later
    events are added on top.
    """
    placeholders = ",".join("?" * len(SPEND_KINDS))
    sql = (
        f"SELECT COALESCE(SUM(credits), 0) AS n FROM listing_credit_ledger WHERE cycle = ? AND kind IN ({placeholders})"
    )
    params: list = [cycle, *SPEND_KINDS]
    if after:
        sql += " AND occurred_at > ?"
        params.append(after)
    with get_inventory_db() as conn:
        return int(conn.execute(sql, params).fetchone()["n"])


def credits_by_kind(cycle: str, *, after: str | None = None) -> dict[str, int]:
    """Credits spent in a cycle broken down by kind — the spend-mix chart."""
    placeholders = ",".join("?" * len(SPEND_KINDS))
    sql = f"SELECT kind, COALESCE(SUM(credits), 0) AS n FROM listing_credit_ledger WHERE cycle = ? AND kind IN ({placeholders})"
    params: list = [cycle, *SPEND_KINDS]
    if after:
        sql += " AND occurred_at > ?"
        params.append(after)
    sql += " GROUP BY kind"
    with get_inventory_db() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = dict.fromkeys(SPEND_KINDS, 0)
    out.update({r["kind"]: int(r["n"]) for r in rows})
    return out


def credits_by_day(cycle: str, *, after: str | None = None) -> list[dict]:
    """Per-Pacific-day spend for the burn-down chart, oldest first.

    ``after`` keeps only events past a reconcile anchor, as in :func:`credits_in_cycle`.
    """
    placeholders = ",".join("?" * len(SPEND_KINDS))
    params: list = [cycle, *SPEND_KINDS]
    after_sql = ""
    if after:
        after_sql = "AND occurred_at > ? "
        params.append(after)
    with get_inventory_db() as conn:
        rows = conn.execute(
            f"SELECT occurred_date_pt AS date, kind, COALESCE(SUM(credits), 0) AS n "
            f"FROM listing_credit_ledger WHERE cycle = ? AND kind IN ({placeholders}) {after_sql}"
            "GROUP BY occurred_date_pt, kind ORDER BY occurred_date_pt",
            params,
        ).fetchall()
    return [{"date": r["date"], "kind": r["kind"], "credits": int(r["n"])} for r in rows]


def credits_for_source(cycle: str, source_prefix: str) -> int:
    """Credits a single spender burned this cycle — e.g. the refresher's sub-budget."""
    placeholders = ",".join("?" * len(SPEND_KINDS))
    with get_inventory_db() as conn:
        row = conn.execute(
            f"SELECT COALESCE(SUM(credits), 0) AS n FROM listing_credit_ledger "
            f"WHERE cycle = ? AND kind IN ({placeholders}) AND source LIKE ?",
            (cycle, *SPEND_KINDS, f"{source_prefix}%"),
        ).fetchone()
    return int(row["n"])


def ledger_page(cycle: str, *, kind: str | None = None, limit: int = 200, offset: int = 0) -> list[dict]:
    """A page of raw ledger rows, newest first. Paginated — this grows 10k+ rows a month."""
    sql = "SELECT * FROM listing_credit_ledger WHERE cycle = ?"
    params: list = [cycle]
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY occurred_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with get_inventory_db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def prune_derived_renewals(cycle: str, keep_keys: set[str], item_ids: list[str]) -> int:
    """Delete derived renewal rows for ``item_ids`` in ``cycle`` that aren't in ``keep_keys``.

    A derived row is a *claim* about when a listing renewed, not a recorded event,
    so re-deriving must be able to withdraw a claim as well as add one. Without
    this, a corrected anchor writes its new boundary alongside the old one and the
    cycle is charged twice for one renewal — which is exactly what a 30-day
    fallback did to 990 listings before the renewal step was fixed to monthly.

    Scoped hard on purpose: only ``source='derived'`` rows, only for listings the
    caller just re-derived from a live snapshot. A real spend (publish, relist) and
    a listing absent from the current active set are both left alone, so a stale or
    partial snapshot can under-prune but never erase history it cannot verify.
    """
    if not item_ids:
        return 0
    removed = 0
    with get_inventory_db() as conn:
        for chunk_start in range(0, len(item_ids), 400):
            chunk = item_ids[chunk_start : chunk_start + 400]
            rows = conn.execute(
                f"SELECT id, dedupe_key FROM listing_credit_ledger "
                f"WHERE cycle = ? AND kind = 'renewal' AND source = 'derived' "
                f"AND item_id IN ({','.join('?' * len(chunk))})",
                (cycle, *chunk),
            ).fetchall()
            doomed = [r["id"] for r in rows if r["dedupe_key"] not in keep_keys]
            for id_start in range(0, len(doomed), 400):
                ids = doomed[id_start : id_start + 400]
                cur = conn.execute(
                    f"DELETE FROM listing_credit_ledger WHERE id IN ({','.join('?' * len(ids))})",
                    ids,
                )
                removed += cur.rowcount
    return removed


# ---------------------------------------------------------------------------
# Reconcile anchors
# ---------------------------------------------------------------------------


def set_reconcile_anchor(cycle: str, reported: int, note: str | None = None) -> dict:
    """Record what Seller Hub says has been used, as of now.

    Stored as a ledger row rather than a setting so the history stays auditable —
    each anchor supersedes the last, and the drift between successive anchors is
    the accuracy measurement for the derived count.
    """
    # Must match services.listing_credits.cycle.utc_iso exactly: the anchor filter
    # compares occurred_at as a string (SQLite has no datetime type), and 'Z'
    # sorts after '+00:00' at the same instant, so a divergent format here would
    # silently misfile events either side of the anchor.
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    detail = json.dumps({"reported": reported, "note": note})
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO listing_credit_ledger "
            "(cycle, occurred_at, occurred_date_pt, kind, source, credits, dedupe_key, detail) "
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
            (cycle, now, now[:10], RECONCILE_KIND, "manual", f"reconcile:{cycle}:{now}", detail),
        )
    return {"cycle": cycle, "reported": reported, "as_of": now, "note": note}


def latest_reconcile_anchor(cycle: str) -> dict | None:
    """The most recent anchor for a cycle, or ``None`` if it was never reconciled."""
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT occurred_at, detail FROM listing_credit_ledger "
            "WHERE cycle = ? AND kind = ? ORDER BY occurred_at DESC LIMIT 1",
            (cycle, RECONCILE_KIND),
        ).fetchone()
    if not row:
        return None
    try:
        detail = json.loads(row["detail"] or "{}")
    except (json.JSONDecodeError, TypeError):
        detail = {}
    return {"reported": int(detail.get("reported", 0)), "as_of": row["occurred_at"], "note": detail.get("note")}


# ---------------------------------------------------------------------------
# Renewal schedule
# ---------------------------------------------------------------------------


def upsert_renewals(rows: list[dict]) -> int:
    """Refresh the per-listing renewal schedule. Returns rows touched."""
    if not rows:
        return 0
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.executemany(
            "INSERT INTO listing_renewal "
            "(item_id, start_time, end_time, quantity_sold, price, title, observed_at, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(item_id) DO UPDATE SET "
            "start_time = excluded.start_time, end_time = excluded.end_time, "
            "quantity_sold = excluded.quantity_sold, price = excluded.price, "
            "title = excluded.title, observed_at = excluded.observed_at, source = excluded.source",
            [
                (
                    r["item_id"],
                    r.get("start_time"),
                    r.get("end_time"),
                    int(r.get("quantity_sold") or 0),
                    r.get("price"),
                    r.get("title"),
                    now,
                    r.get("source", "sync"),
                )
                for r in rows
                if r.get("item_id")
            ],
        )
    return len(rows)


def renewals_between(end_from: str, end_to: str, *, limit: int = 5000) -> list[dict]:
    """Listings whose next renewal falls in ``[end_from, end_to)``, soonest first."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM listing_renewal WHERE end_time >= ? AND end_time < ? ORDER BY end_time LIMIT ?",
            (end_from, end_to, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def drop_renewals(item_ids: list[str]) -> int:
    """Forget listings that are no longer live (ended, sold out)."""
    if not item_ids:
        return 0
    with get_inventory_db() as conn:
        cur = conn.executemany("DELETE FROM listing_renewal WHERE item_id = ?", [(i,) for i in item_ids])
        return cur.rowcount


# ---------------------------------------------------------------------------
# Pending relists
# ---------------------------------------------------------------------------


def add_pending_relists(rows: list[dict]) -> int:
    """Queue ended listings for relisting in a later cycle. Returns rows written."""
    if not rows:
        return 0
    written = 0
    with get_inventory_db() as conn:
        for r in rows:
            row_ids = r.get("row_ids")
            if isinstance(row_ids, (list, tuple)):
                row_ids = json.dumps(list(row_ids))
            cur = conn.execute(
                "INSERT OR IGNORE INTO pending_relist "
                "(item_id, ended_at, ended_by, reason, start_time, end_time, title, price, "
                " row_ids, relist_deadline, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')",
                (
                    r["item_id"],
                    r["ended_at"],
                    r.get("ended_by", "credit_guard"),
                    r.get("reason"),
                    r.get("start_time"),
                    r.get("end_time"),
                    r.get("title"),
                    r.get("price"),
                    row_ids,
                    r.get("relist_deadline"),
                ),
            )
            written += cur.rowcount
    return written


def pending_relists(*, status: str = "pending", limit: int = 1000) -> list[dict]:
    """The relist queue, oldest-ended first."""
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT * FROM pending_relist WHERE status = ? ORDER BY ended_at LIMIT ?",
            (status, limit),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["row_ids"] = json.loads(d["row_ids"]) if d.get("row_ids") else []
        except (json.JSONDecodeError, TypeError):
            d["row_ids"] = []
        out.append(d)
    return out


def pending_relist_counts() -> dict[str, int]:
    """Queue size by status — drives the UI badge and the expiry warning."""
    with get_inventory_db() as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS n FROM pending_relist GROUP BY status").fetchall()
    return {r["status"]: int(r["n"]) for r in rows}


def guard_ends_since(since_iso: str) -> int:
    """Listings the guard has ended since ``since_iso``, whatever became of them.

    Backs ``max_ends_per_cycle``, which bounds the guard's blast radius over a
    whole cycle rather than a single run. A row that was later relisted still
    counts: the listing was taken down and its history reset either way.
    """
    with get_inventory_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM pending_relist WHERE ended_by = 'credit_guard' AND ended_at >= ?",
            (since_iso,),
        ).fetchone()
    return int(row["n"])


def pending_relist_sources() -> list[dict]:
    """Which subsystem queued the waiting rows, newest first.

    ``ended_by`` is the only provenance the table carries, and it is what answers
    "where did these come from" when a few hundred rows appear overnight.
    """
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT ended_by, COUNT(*) AS n, MAX(ended_at) AS latest_ended_at "
            "FROM pending_relist WHERE status = 'pending' "
            "GROUP BY ended_by ORDER BY latest_ended_at DESC"
        ).fetchall()
    return [{"ended_by": r["ended_by"], "count": int(r["n"]), "latest_ended_at": r["latest_ended_at"]} for r in rows]


def mark_relisted(item_id: str, new_item_id: str) -> None:
    """Record a successful relist and take the row out of the queue."""
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE pending_relist SET status = 'relisted', relisted_at = ?, new_item_id = ?, last_error = NULL "
            "WHERE item_id = ?",
            (now, new_item_id, item_id),
        )


def close_settled_relists() -> dict[str, int]:
    """Close queued relists whose cards no longer sit on the ended listing.

    A relist that eBay accepted but the app never heard back from (a timeout),
    or a card brought back by another path, leaves the queue row pending while
    its inventory rows already point at the live listing. Relisting it again
    only earns "Listing violates the Duplicate Listing policy", forever. Rows
    whose copies all sold or ended are closed too: there is nothing to relist.
    Queue rows without row ids are left alone, since nothing can be checked.
    """
    now = datetime.now(UTC).isoformat()
    moved = gone = 0
    with get_inventory_db() as conn:
        queued = conn.execute("SELECT item_id, row_ids FROM pending_relist WHERE status = 'pending'").fetchall()
        for q in queued:
            try:
                row_ids = [int(i) for i in json.loads(q["row_ids"] or "[]")]
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
            if not row_ids:
                continue
            placeholders = ",".join("?" * len(row_ids))
            live = conn.execute(
                f"SELECT ebay_item_id FROM inventory WHERE id IN ({placeholders}) AND status = 'available'",
                row_ids,
            ).fetchall()
            homes = {r["ebay_item_id"] for r in live}
            if q["item_id"] in homes:
                continue
            if homes - {None, ""}:
                new_item_id = sorted(homes - {None, ""})[0]
                conn.execute(
                    "UPDATE pending_relist SET status = 'relisted', relisted_at = ?, new_item_id = ?, "
                    "last_error = NULL WHERE item_id = ?",
                    (now, new_item_id, q["item_id"]),
                )
                moved += 1
            elif not homes:
                conn.execute(
                    "UPDATE pending_relist SET status = 'dropped', last_error = 'no available copies left' "
                    "WHERE item_id = ?",
                    (q["item_id"],),
                )
                gone += 1
    return {"already_live": moved, "no_stock": gone}


def mark_relist_failed(item_id: str, error: str) -> None:
    """Record a failed relist attempt, leaving the row queued for a retry."""
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE pending_relist SET attempts = attempts + 1, last_error = ? WHERE item_id = ?",
            (error[:500], item_id),
        )


def expire_pending_relists(as_of_iso: str) -> int:
    """Flip queue rows past RelistFixedPriceItem's 90-day window to ``expired``.

    Those listings can still come back, but only as a fresh publish — the cheap
    one-step relist path is gone, so the count needs to be surfaced, not swallowed.
    """
    with get_inventory_db() as conn:
        cur = conn.execute(
            "UPDATE pending_relist SET status = 'expired' "
            "WHERE status = 'pending' AND relist_deadline IS NOT NULL AND relist_deadline < ?",
            (as_of_iso,),
        )
        return cur.rowcount
