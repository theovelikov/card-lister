"""
TCGPlayer inventory database: tracks physical card storage locations
for cards exported to TCGPlayer.

Separate from the eBay inventory table (inventory_db.py).
Each row represents one physical card with its storage location and
the TCGPlayer SKU it was exported as.

Rows are status-updated (available → sold → shipped) or deleted via bulk-remove.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from contextlib import contextmanager, suppress
from datetime import UTC, datetime

from app.config import DATA_DIR
from app.db import base

TCGPLAYER_DB_PATH = DATA_DIR / "tcgplayer_inventory.db"


def _get_connection() -> sqlite3.Connection:
    return base.connect(TCGPLAYER_DB_PATH)


@contextmanager
def get_db():
    with base.transaction(_get_connection) as conn:
        yield conn


def init_tcgplayer_db() -> None:
    """Create TCGPlayer tables and indexes if they don't exist."""
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tcgplayer_inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tcgplayer_sku_id TEXT NOT NULL,
                card_name TEXT,
                set_name TEXT,
                card_number TEXT,
                condition TEXT,
                finish TEXT,
                storage_location TEXT NOT NULL,
                status TEXT DEFAULT 'available',
                sold_at TEXT,
                order_id TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tcg_sku ON tcgplayer_inventory(tcgplayer_sku_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tcg_status ON tcgplayer_inventory(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tcg_storage ON tcgplayer_inventory(storage_location)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tcg_card ON tcgplayer_inventory(card_name, set_name, condition, finish)"
        )

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tcgplayer_exports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                exported_at TEXT DEFAULT CURRENT_TIMESTAMP,
                card_count INTEGER,
                language TEXT DEFAULT 'en',
                UNIQUE(session_id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tcgplayer_export_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                export_id INTEGER REFERENCES tcgplayer_exports(id),
                inventory_id INTEGER,
                tcgplayer_sku_id TEXT,
                card_name TEXT,
                set_name TEXT,
                card_number TEXT,
                condition TEXT,
                finish TEXT,
                quantity INTEGER,
                price REAL,
                storage_location TEXT
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tcgplayer_pullsheet_uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
                filename TEXT,
                card_count INTEGER,
                total_matched INTEGER,
                total_unmatched INTEGER,
                order_ids TEXT,
                result_json TEXT
            )
        """)

        with suppress(Exception):
            conn.execute("ALTER TABLE tcgplayer_pullsheet_uploads ADD COLUMN result_json TEXT")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tcgplayer_removal_csvs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                csv_content TEXT NOT NULL,
                label TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                submitted_at TEXT
            )
        """)
        with suppress(Exception):
            conn.execute("ALTER TABLE tcgplayer_removal_csvs ADD COLUMN submitted_at TEXT")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tcgplayer_fulfillment_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL UNIQUE,
                status TEXT DEFAULT 'armed',
                orders_count INTEGER DEFAULT 0,
                imported_count INTEGER DEFAULT 0,
                slips_printed INTEGER DEFAULT 0,
                pull_sheet_printed INTEGER DEFAULT 0,
                error TEXT,
                result_json TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Added after launch: tracks whether the pull sheet has printed, so the
        # print survives the arming tab dying and never double-fires (claimed
        # atomically). Older DBs predate the column.
        with suppress(Exception):
            conn.execute("ALTER TABLE tcgplayer_fulfillment_runs ADD COLUMN pull_sheet_printed INTEGER DEFAULT 0")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tcg_fulfillment_status ON tcgplayer_fulfillment_runs(status)")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tcgplayer_orders (
                order_id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pulled',
                card_count INTEGER NOT NULL DEFAULT 0,
                pullsheet_upload_id INTEGER REFERENCES tcgplayer_pullsheet_uploads(id),
                imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
                shipped_at TEXT,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tcg_orders_status ON tcgplayer_orders(status)")
        # Backfill the ledger for pull sheets imported before orders became
        # first-class records. INSERT OR IGNORE preserves any shipped status.
        import json

        for upload in conn.execute(
            "SELECT id, imported_at, result_json FROM tcgplayer_pullsheet_uploads WHERE result_json IS NOT NULL"
        ).fetchall():
            try:
                result = json.loads(upload["result_json"] or "{}")
            except (json.JSONDecodeError, TypeError):
                continue
            counts: dict[str, int] = {}
            for item in result.get("items", []):
                for order in item.get("orders", []):
                    order_id = str(order.get("order_id", "")).strip()
                    if order_id:
                        counts[order_id] = counts.get(order_id, 0) + int(order.get("qty", 0) or 0)
            conn.executemany(
                "INSERT OR IGNORE INTO tcgplayer_orders "
                "(order_id, status, card_count, pullsheet_upload_id, imported_at, updated_at) "
                "VALUES (?, 'pulled', ?, ?, ?, ?)",
                [
                    (order_id, count, upload["id"], upload["imported_at"], upload["imported_at"])
                    for order_id, count in counts.items()
                ],
            )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tcgplayer_shipping_runs (
                run_id TEXT PRIMARY KEY,
                order_ids TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'armed',
                error TEXT,
                unconfirmed TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        with suppress(Exception):
            conn.execute("ALTER TABLE tcgplayer_shipping_runs ADD COLUMN unconfirmed TEXT")


# ---------------------------------------------------------------------------
# Inventory CRUD
# ---------------------------------------------------------------------------


def add_location(
    tcgplayer_sku_id: str,
    storage_location: str,
    card_name: str = "",
    set_name: str = "",
    card_number: str = "",
    condition: str = "",
    finish: str = "",
) -> int:
    """Insert a new physical card location. Returns the row id."""
    with get_db() as conn:
        cur = conn.execute(
            """INSERT INTO tcgplayer_inventory
               (tcgplayer_sku_id, card_name, set_name, card_number,
                condition, finish, storage_location)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (tcgplayer_sku_id, card_name, set_name, card_number, condition, finish, storage_location),
        )
        return cur.lastrowid  # type: ignore[return-value]


def location_exists(tcgplayer_sku_id: str, storage_location: str) -> bool:
    """Check if a specific location is already tracked for a SKU."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT 1 FROM tcgplayer_inventory WHERE tcgplayer_sku_id = ? AND storage_location = ? LIMIT 1",
            (tcgplayer_sku_id, storage_location),
        ).fetchone()
        return row is not None


def update_location_by_storage(
    storage_location: str,
    tcgplayer_sku_id: str,
    card_name: str = "",
    set_name: str = "",
    card_number: str = "",
    condition: str = "",
    finish: str = "",
) -> int | None:
    """Update an existing inventory row at this storage location.

    Returns the row id if found and updated, None otherwise.
    """
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM tcgplayer_inventory WHERE storage_location = ? LIMIT 1",
            (storage_location,),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE tcgplayer_inventory SET tcgplayer_sku_id = ?, "
            "card_name = ?, set_name = ?, card_number = ?, "
            "condition = ?, finish = ?, updated_at = ? WHERE id = ?",
            (tcgplayer_sku_id, card_name, set_name, card_number, condition, finish, now, row["id"]),
        )
        return row["id"]


def get_locations_for_sku(tcgplayer_sku_id: str) -> list[dict]:
    """Get all storage locations for a TCGPlayer SKU."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM tcgplayer_inventory WHERE tcgplayer_sku_id = ? ORDER BY id",
            (tcgplayer_sku_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_available_location(tcgplayer_sku_id: str) -> dict | None:
    """Get the first available location for a SKU (FIFO)."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM tcgplayer_inventory WHERE tcgplayer_sku_id = ? AND status = 'available' ORDER BY id LIMIT 1",
            (tcgplayer_sku_id,),
        ).fetchone()
        return dict(row) if row else None


def get_available_location_by_storage(storage_location: str) -> dict | None:
    """Get an available location by storage location (cross-channel glue).

    Used by the oversell guard to find the TCGplayer copy of a card that just
    sold on another channel so it can be staged for removal.
    """
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM tcgplayer_inventory WHERE storage_location = ? AND status = 'available' ORDER BY id LIMIT 1",
            (storage_location,),
        ).fetchone()
        return dict(row) if row else None


def _natural_sort_key(location: str) -> list:
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", location)]


def get_available_locations(tcgplayer_sku_id: str, limit: int) -> list[dict]:
    """Get the first N available locations for a SKU, ordered by natural storage location."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM tcgplayer_inventory WHERE tcgplayer_sku_id = ? AND status = 'available'",
            (tcgplayer_sku_id,),
        ).fetchall()
    result = [dict(r) for r in rows]
    result.sort(key=lambda r: _natural_sort_key(r["storage_location"]))
    return result[:limit]


def mark_sold(location_id: int, order_id: str = "") -> None:
    """Mark a location as sold."""
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        conn.execute(
            "UPDATE tcgplayer_inventory SET status = 'sold', sold_at = ?, order_id = ?, updated_at = ? WHERE id = ?",
            (now, order_id, now, location_id),
        )


def mark_sold_bulk(assignments: list[tuple[int, str]]) -> None:
    """Mark many locations sold in a single transaction.

    ``assignments`` is a list of ``(location_id, order_id)`` pairs. Batches all
    updates into one connection + commit instead of a fresh transaction per card,
    which is what made large pull-sheet imports slow.
    """
    if not assignments:
        return
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        conn.executemany(
            "UPDATE tcgplayer_inventory SET status = 'sold', sold_at = ?, order_id = ?, updated_at = ? WHERE id = ?",
            [(now, order_id, now, location_id) for location_id, order_id in assignments],
        )


def mark_available(location_id: int) -> None:
    """Revert a sold/shipped location back to available."""
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        conn.execute(
            "UPDATE tcgplayer_inventory SET status = 'available', "
            "sold_at = NULL, order_id = NULL, updated_at = ? WHERE id = ?",
            (now, location_id),
        )


def reassign_finish(
    location_ids: list[int],
    new_finish: str,
    new_sku_id: str,
) -> int:
    """Update finish and SKU for the given location IDs.

    Only updates rows with status='available'. Returns count updated.
    """
    if not location_ids:
        return 0
    now = datetime.now(UTC).isoformat()
    placeholders = ",".join("?" for _ in location_ids)
    with get_db() as conn:
        cur = conn.execute(
            f"UPDATE tcgplayer_inventory SET finish = ?, tcgplayer_sku_id = ?, "
            f"updated_at = ? WHERE id IN ({placeholders}) AND status = 'available'",
            [new_finish, new_sku_id, now, *location_ids],
        )
        return cur.rowcount


def delete_locations(location_ids: list[int]) -> int:
    """Delete inventory rows by ID (only available ones). Returns count deleted."""
    if not location_ids:
        return 0
    placeholders = ",".join("?" for _ in location_ids)
    with get_db() as conn:
        cur = conn.execute(
            f"DELETE FROM tcgplayer_inventory WHERE id IN ({placeholders}) AND status = 'available'",
            location_ids,
        )
        return cur.rowcount


def get_location_by_id(location_id: int) -> dict | None:
    """Get a single inventory row by id."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM tcgplayer_inventory WHERE id = ?",
            (location_id,),
        ).fetchone()
        return dict(row) if row else None


def mark_pending_move(location_ids: list[int]) -> int:
    """Stage rows for a TCG->eBay move: 'available' -> 'pending_move'.

    Pending rows are excluded from sellable counts (get_available_location[s],
    delete_locations all filter status='available') but are NOT yet removed —
    they stay recoverable until the move is confirmed or cancelled.
    Returns count updated.
    """
    if not location_ids:
        return 0
    now = datetime.now(UTC).isoformat()
    placeholders = ",".join("?" for _ in location_ids)
    with get_db() as conn:
        cur = conn.execute(
            f"UPDATE tcgplayer_inventory SET status = 'pending_move', updated_at = ? "
            f"WHERE id IN ({placeholders}) AND status = 'available'",
            [now, *location_ids],
        )
        return cur.rowcount


def unmark_pending_move(location_ids: list[int]) -> int:
    """Revert staged rows back to available (cancel a TCG->eBay move). Returns count."""
    if not location_ids:
        return 0
    now = datetime.now(UTC).isoformat()
    placeholders = ",".join("?" for _ in location_ids)
    with get_db() as conn:
        cur = conn.execute(
            f"UPDATE tcgplayer_inventory SET status = 'available', updated_at = ? "
            f"WHERE id IN ({placeholders}) AND status = 'pending_move'",
            [now, *location_ids],
        )
        return cur.rowcount


def delete_pending_move_locations(location_ids: list[int]) -> int:
    """Delete staged rows after a TCG->eBay move is confirmed (only 'pending_move'). Returns count."""
    if not location_ids:
        return 0
    placeholders = ",".join("?" for _ in location_ids)
    with get_db() as conn:
        cur = conn.execute(
            f"DELETE FROM tcgplayer_inventory WHERE id IN ({placeholders}) AND status = 'pending_move'",
            location_ids,
        )
        return cur.rowcount


def mark_shipped_by_orders(order_ids: list[str]) -> int:
    """Mark all sold inventory rows with the given order IDs as shipped.

    Returns the number of rows updated.
    """
    if not order_ids:
        return 0
    now = datetime.now(UTC).isoformat()
    placeholders = ",".join("?" for _ in order_ids)
    with get_db() as conn:
        cur = conn.execute(
            f"UPDATE tcgplayer_inventory SET status = 'shipped', updated_at = ? "
            f"WHERE status = 'sold' AND order_id IN ({placeholders})",
            [now, *order_ids],
        )
        conn.execute(
            f"UPDATE tcgplayer_orders SET status = 'shipped', shipped_at = COALESCE(shipped_at, ?), updated_at = ? "
            f"WHERE order_id IN ({placeholders})",
            [now, now, *order_ids],
        )
        return cur.rowcount


# ---------------------------------------------------------------------------
# Pull sheet upload history
# ---------------------------------------------------------------------------


def add_pullsheet_upload(
    filename: str,
    card_count: int,
    total_matched: int,
    total_unmatched: int,
    order_ids: list[str],
    result_json: str = "",
) -> int:
    """Record a pull sheet upload. Returns the row id."""
    import json

    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO tcgplayer_pullsheet_uploads "
            "(filename, card_count, total_matched, total_unmatched, order_ids, result_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (filename, card_count, total_matched, total_unmatched, json.dumps(order_ids), result_json),
        )
        return cur.lastrowid  # type: ignore[return-value]


def upsert_pullsheet_orders(upload_id: int, order_counts: dict[str, int]) -> None:
    """Create/update the order ledger from a successfully imported pull sheet."""
    if not order_counts:
        return
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        conn.executemany(
            "INSERT INTO tcgplayer_orders "
            "(order_id, status, card_count, pullsheet_upload_id, imported_at, updated_at) "
            "VALUES (?, 'pulled', ?, ?, ?, ?) "
            "ON CONFLICT(order_id) DO UPDATE SET card_count = excluded.card_count, "
            "pullsheet_upload_id = excluded.pullsheet_upload_id, updated_at = excluded.updated_at",
            [(order_id, count, upload_id, now, now) for order_id, count in order_counts.items()],
        )


def get_tcgplayer_orders(status: str | None = None) -> list[dict]:
    with get_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM tcgplayer_orders WHERE status = ? ORDER BY imported_at DESC", (status,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM tcgplayer_orders ORDER BY imported_at DESC").fetchall()
    return [dict(row) for row in rows]


def create_shipping_run(order_ids: list[str]) -> str:
    import json

    clean = sorted({order_id.strip() for order_id in order_ids if order_id.strip()})
    if not clean:
        raise ValueError("At least one order is required")
    run_id = str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        conn.execute(
            "UPDATE tcgplayer_shipping_runs SET status = 'error', error = 'Superseded by a newer run', updated_at = ? "
            "WHERE status IN ('armed', 'running')",
            (now,),
        )
        conn.execute(
            "INSERT INTO tcgplayer_shipping_runs (run_id, order_ids, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (run_id, json.dumps(clean), now, now),
        )
    return run_id


def get_shipping_run(run_id: str | None = None) -> dict | None:
    import json

    with get_db() as conn:
        if run_id:
            row = conn.execute("SELECT * FROM tcgplayer_shipping_runs WHERE run_id = ?", (run_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM tcgplayer_shipping_runs WHERE status IN ('armed', 'running') ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
    if not row:
        return None
    result = dict(row)
    result["order_ids"] = json.loads(result["order_ids"])
    try:
        result["unconfirmed"] = json.loads(result.get("unconfirmed") or "[]")
    except (json.JSONDecodeError, TypeError):
        result["unconfirmed"] = []
    return result


def update_shipping_run(run_id: str, status: str, error: str | None = None) -> bool:
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE tcgplayer_shipping_runs SET status = ?, error = ?, updated_at = ? WHERE run_id = ?",
            (status, error, now, run_id),
        )
        return cur.rowcount > 0


def complete_shipping_run(run_id: str, unconfirmed: list[str] | None = None) -> int:
    """Close out a run, marking shipped only the orders the extension shipped.

    `unconfirmed` are orders the extension could not find on the portal's
    Ready-to-Ship page, so it never clicked Mark as Shipped for them. Absence is
    NOT proof of shipment — the row may simply not have rendered — so these stay
    'pulled' and are recorded for the app to raise with the operator. Shipping
    them on a guess silently falsifies inventory.
    """
    import json

    run = get_shipping_run(run_id)
    if not run:
        return -1
    known = set(run["order_ids"])
    skipped = {order_id.strip() for order_id in (unconfirmed or []) if order_id.strip() and order_id in known}
    shipped = sorted(known - skipped)
    updated = mark_shipped_by_orders(shipped)
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        if shipped:
            placeholders = ",".join("?" for _ in shipped)
            conn.execute(
                f"UPDATE tcgplayer_orders SET status = 'shipped', shipped_at = ?, updated_at = ? "
                f"WHERE order_id IN ({placeholders})",
                [now, now, *shipped],
            )
        conn.execute(
            "UPDATE tcgplayer_shipping_runs SET unconfirmed = ? WHERE run_id = ?",
            (json.dumps(sorted(skipped)), run_id),
        )
    update_shipping_run(run_id, "done")
    return updated


def get_pullsheet_uploads() -> list[dict]:
    """List all pull sheet uploads, newest first."""
    import json

    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, imported_at, filename, card_count, total_matched, "
            "total_unmatched, order_ids "
            "FROM tcgplayer_pullsheet_uploads ORDER BY imported_at DESC"
        ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        try:
            d["order_ids"] = json.loads(d["order_ids"]) if d["order_ids"] else []
        except (json.JSONDecodeError, TypeError):
            d["order_ids"] = []
        result.append(d)
    return result


def get_pullsheet_upload_result(upload_id: int) -> dict | None:
    """Get the full result JSON for a specific pull sheet upload."""
    import json

    with get_db() as conn:
        row = conn.execute(
            "SELECT result_json FROM tcgplayer_pullsheet_uploads WHERE id = ?",
            (upload_id,),
        ).fetchone()
    if not row or not row["result_json"]:
        return None
    return json.loads(row["result_json"])


def find_pullsheet_uploads_by_order_ids(order_ids: list[str]) -> list[dict]:
    """Return prior uploads containing any requested order ID, newest first."""
    import json

    wanted = {oid.strip() for oid in order_ids if oid.strip()}
    if not wanted:
        return []
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, imported_at, filename, order_ids, result_json FROM tcgplayer_pullsheet_uploads ORDER BY id DESC"
        ).fetchall()
    matches = []
    for row in rows:
        try:
            existing = set(json.loads(row["order_ids"] or "[]"))
        except (json.JSONDecodeError, TypeError):
            continue
        overlap = sorted(wanted & existing)
        if overlap:
            item = dict(row)
            item["order_ids"] = sorted(existing)
            item["overlap"] = overlap
            matches.append(item)
    return matches


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def get_inventory_by_sku(
    location_prefixes: list[str] | None = None,
) -> list[dict]:
    """Get inventory grouped by TCGPlayer SKU.

    Returns a list of SKU groups, each with storage locations nested. When
    ``location_prefixes`` is given, only rows whose storage location starts with
    one of the prefixes are included (the sections' rows are OR'd together).
    """
    with get_db() as conn:
        prefixes = [p for p in (location_prefixes or []) if p]
        if prefixes:
            where = " OR ".join(["storage_location LIKE ?"] * len(prefixes))
            rows = conn.execute(
                f"SELECT * FROM tcgplayer_inventory WHERE {where} ORDER BY tcgplayer_sku_id, id",
                tuple(p + "%" for p in prefixes),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM tcgplayer_inventory ORDER BY tcgplayer_sku_id, id").fetchall()

    skus: dict[str, dict] = {}
    for row in rows:
        r = dict(row)
        sku_id = r["tcgplayer_sku_id"] or "unknown"

        if sku_id not in skus:
            skus[sku_id] = {
                "tcgplayer_sku_id": r["tcgplayer_sku_id"],
                "card_name": r["card_name"],
                "set_name": r["set_name"],
                "card_number": r["card_number"],
                "condition": r["condition"],
                "finish": r["finish"],
                "locations": [],
                "available_count": 0,
                "sold_count": 0,
                "pending_count": 0,
            }

        skus[sku_id]["locations"].append(
            {
                "id": r["id"],
                "storage_location": r["storage_location"],
                "status": r["status"],
                "sold_at": r["sold_at"],
                "order_id": r["order_id"],
            }
        )

        if r["status"] == "available":
            skus[sku_id]["available_count"] += 1
        elif r["status"] == "sold":
            skus[sku_id]["sold_count"] += 1
        elif r["status"] == "pending_move":
            skus[sku_id]["pending_count"] += 1

    return list(skus.values())


def get_location_sections() -> list[str]:
    """Return distinct storage location sections (e.g. 'tcg1-5'), sorted numerically."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT "
            "substr(storage_location, 1, "
            "  instr(substr(storage_location, instr(storage_location, '-') + 1), '-') "
            "  + instr(storage_location, '-') - 1"
            ") AS section "
            "FROM tcgplayer_inventory "
            "WHERE storage_location LIKE '%-%-%'"
        ).fetchall()
    sections = [r["section"] for r in rows]
    sections.sort(key=lambda s: [int(p) if p.isdigit() else p for p in __import__("re").split(r"(\d+)", s)])
    return sections


def get_all_locations(status: str | None = None) -> list[dict]:
    """Get all inventory rows, optionally filtered by status."""
    with get_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM tcgplayer_inventory WHERE status = ? ORDER BY id",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM tcgplayer_inventory ORDER BY id").fetchall()
        return [dict(r) for r in rows]


def get_locations_by_set(set_name: str, status: str | None = "available") -> list[dict]:
    """Get inventory rows for a given set_name, optionally filtered by status.

    set_name is matched exactly (the DB stores e.g. "151" literally).
    """
    with get_db() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM tcgplayer_inventory WHERE set_name = ? AND status = ? ORDER BY id",
                (set_name, status),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tcgplayer_inventory WHERE set_name = ? ORDER BY id",
                (set_name,),
            ).fetchall()
        return [dict(r) for r in rows]


def search_locations(query: str, limit: int = 40, available_only: bool = True) -> list[dict]:
    where, params = base.term_filters(query, ["card_name", "set_name", "card_number", "storage_location"])
    if not where:
        return []
    if available_only:
        where.append("status = 'available'")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT 'tcg:' || tcgplayer_sku_id AS key, tcgplayer_sku_id, "
            "  MAX(card_name) AS card_name, MAX(set_name) AS set_name, MAX(card_number) AS card_number, "
            "  MAX(condition) AS condition, MAX(finish) AS finish, COUNT(*) AS available_count, "
            "  GROUP_CONCAT(storage_location, '|') AS storage_locations "
            "FROM tcgplayer_inventory "
            f"WHERE {' AND '.join(where)} "
            "GROUP BY tcgplayer_sku_id "
            "ORDER BY card_name COLLATE NOCASE "
            "LIMIT ?",
            (*params, limit),
        ).fetchall()
    results = []
    for r in rows:
        row = dict(r)
        row["storage_locations"] = base.distinct_locations(row["storage_locations"])
        results.append(row)
    return results


def count_by_status() -> dict[str, int]:
    """Count inventory rows by status."""
    with get_db() as conn:
        rows = conn.execute("SELECT status, COUNT(*) as cnt FROM tcgplayer_inventory GROUP BY status").fetchall()
        return {r["status"]: r["cnt"] for r in rows}


def total_count() -> int:
    """Total number of inventory rows."""
    with get_db() as conn:
        row = conn.execute("SELECT COUNT(*) as cnt FROM tcgplayer_inventory").fetchone()
        return row["cnt"] if row else 0


def export_all() -> list[dict]:
    """Full dump of inventory table for backup."""
    return get_all_locations()


# ---------------------------------------------------------------------------
# Export log CRUD
# ---------------------------------------------------------------------------


def upsert_export(
    session_id: str,
    card_count: int,
    language: str = "en",
) -> int:
    """Create or replace an export record for a session. Returns export id."""
    with get_db() as conn:
        # Delete old export items if re-exporting
        existing = conn.execute(
            "SELECT id FROM tcgplayer_exports WHERE session_id = ?",
            (session_id,),
        ).fetchone()

        if existing:
            export_id = existing["id"]
            conn.execute(
                "DELETE FROM tcgplayer_export_items WHERE export_id = ?",
                (export_id,),
            )
            now = datetime.now(UTC).isoformat()
            conn.execute(
                "UPDATE tcgplayer_exports SET exported_at = ?, card_count = ?, language = ? WHERE id = ?",
                (now, card_count, language, export_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO tcgplayer_exports (session_id, card_count, language) VALUES (?, ?, ?)",
                (session_id, card_count, language),
            )
            export_id = cur.lastrowid

        return export_id  # type: ignore[return-value]


def add_export_item(
    export_id: int,
    tcgplayer_sku_id: str,
    card_name: str = "",
    set_name: str = "",
    card_number: str = "",
    condition: str = "",
    finish: str = "",
    quantity: int = 1,
    price: float | None = None,
    storage_location: str = "",
    inventory_id: int | None = None,
) -> int:
    """Add an item to an export record. Returns row id."""
    with get_db() as conn:
        cur = conn.execute(
            """INSERT INTO tcgplayer_export_items
               (export_id, inventory_id, tcgplayer_sku_id, card_name,
                set_name, card_number, condition, finish,
                quantity, price, storage_location)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                export_id,
                inventory_id,
                tcgplayer_sku_id,
                card_name,
                set_name,
                card_number,
                condition,
                finish,
                quantity,
                price,
                storage_location,
            ),
        )
        return cur.lastrowid  # type: ignore[return-value]


def get_exports() -> list[dict]:
    """List all export records, newest first."""
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM tcgplayer_exports ORDER BY exported_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_export_items(export_id: int) -> list[dict]:
    """Get all items for a specific export."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM tcgplayer_export_items WHERE export_id = ? ORDER BY id",
            (export_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_latest_export_prices() -> dict[str, float]:
    """Map each SKU to its most recently exported listing price.

    Walks exports oldest-first so later exports overwrite earlier ones; items
    without a price are skipped. This is the best available record of what the
    seller actually listed each SKU at.
    """
    with get_db() as conn:
        rows = conn.execute(
            """SELECT i.tcgplayer_sku_id, i.price
               FROM tcgplayer_export_items i
               JOIN tcgplayer_exports e ON e.id = i.export_id
               WHERE i.price IS NOT NULL AND i.tcgplayer_sku_id != ''
               ORDER BY e.exported_at ASC, i.id ASC"""
        ).fetchall()
    return {r["tcgplayer_sku_id"]: r["price"] for r in rows}


# ---------------------------------------------------------------------------
# Removal CSV log
# ---------------------------------------------------------------------------


def save_removal_csv(csv_content: str, label: str = "") -> int:
    """Persist a generated removal/correction CSV so the browser extension can
    fetch it. Returns the row id."""
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO tcgplayer_removal_csvs (csv_content, label) VALUES (?, ?)",
            (csv_content, label),
        )
        return cur.lastrowid  # type: ignore[return-value]


def get_latest_removal_csv(unsubmitted_only: bool = True) -> dict | None:
    """Most recent removal CSV, or None.

    By default only returns CSVs not yet confirmed as submitted to the Seller
    Portal, so the extension stops offering a removal the user already pushed.
    """
    query = "SELECT * FROM tcgplayer_removal_csvs"
    if unsubmitted_only:
        query += " WHERE submitted_at IS NULL"
    query += " ORDER BY id DESC LIMIT 1"
    with get_db() as conn:
        row = conn.execute(query).fetchone()
    if row is None:
        return None
    return dict(row)


def mark_removal_csv_submitted(csv_id: int) -> bool:
    """Record that a removal CSV was submitted in the Seller Portal (the
    extension saw the portal's success confirmation). Returns False if the id
    doesn't exist or was already marked."""
    now = datetime.now(UTC).isoformat()
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE tcgplayer_removal_csvs SET submitted_at = ? WHERE id = ? AND submitted_at IS NULL",
            (now, csv_id),
        )
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Fulfillment runs (one-button order fulfillment handshake)
# ---------------------------------------------------------------------------
#
# Mirrors the removal-CSV handshake: the app arms a run, the browser extension
# polls for the active run, drives the Seller Portal Orders page, posts the
# captured pull-sheet CSV back, then marks the run done.
#
# Status flow: armed -> (running) -> imported -> done  (or -> error).

# How long an armed/running run stays pickable before it is considered stale,
# matching the removal handshake's 2h window so an old run isn't picked up
# indefinitely.
FULFILLMENT_RUN_TTL_SECONDS = 2 * 60 * 60

# States that still block a fresh arm (an in-flight run the extension may act on).
_ACTIVE_RUN_STATUSES = ("armed", "running", "imported")


def create_fulfillment_run() -> str:
    """Arm a new fulfillment run and return its run_id.

    Superseding rule: any existing active run (armed/running/imported) is marked
    'error' ("superseded by newer run") so only the newest armed run is ever
    picked up. Arming is a deliberate user action, so the latest request wins.
    """
    run_id = uuid.uuid4().hex
    placeholders = ",".join("?" for _ in _ACTIVE_RUN_STATUSES)
    with get_db() as conn:
        conn.execute(
            f"UPDATE tcgplayer_fulfillment_runs SET status = 'error', "
            f"error = 'superseded by newer run', updated_at = CURRENT_TIMESTAMP "
            f"WHERE status IN ({placeholders})",
            _ACTIVE_RUN_STATUSES,
        )
        conn.execute(
            "INSERT INTO tcgplayer_fulfillment_runs (run_id, status) VALUES (?, 'armed')",
            (run_id,),
        )
    return run_id


def get_fulfillment_run(run_id: str) -> dict | None:
    """Fetch a single fulfillment run by run_id, or None."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM tcgplayer_fulfillment_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    return dict(row) if row else None


def get_active_fulfillment_run(ttl_seconds: int = FULFILLMENT_RUN_TTL_SECONDS) -> dict | None:
    """Most recent run still actionable (armed/running) and within the TTL.

    This is what the extension polls; stale runs older than ``ttl_seconds`` are
    ignored so an abandoned arm isn't fulfilled hours later.
    """
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM tcgplayer_fulfillment_runs "
            "WHERE status IN ('armed', 'running') "
            "AND created_at >= datetime('now', ?) "
            "ORDER BY id DESC LIMIT 1",
            (f"-{int(ttl_seconds)} seconds",),
        ).fetchone()
    return dict(row) if row else None


def get_latest_fulfillment_run(ttl_seconds: int = FULFILLMENT_RUN_TTL_SECONDS) -> dict | None:
    """Most recent run of ANY status within the TTL, or None.

    Unlike ``get_active_fulfillment_run`` (armed/running only), this includes
    'done' runs so the app can reconcile a completed run's pull-sheet print
    after the arming tab was reloaded, discarded, or navigated away — the tab
    that armed the run may be long gone by the time it finishes.
    """
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM tcgplayer_fulfillment_runs WHERE created_at >= datetime('now', ?) ORDER BY id DESC LIMIT 1",
            (f"-{int(ttl_seconds)} seconds",),
        ).fetchone()
    return dict(row) if row else None


def claim_pull_sheet_print(run_id: str) -> bool:
    """Atomically claim the right to print a run's pull sheet.

    Returns True to exactly one caller (which then prints); every later caller
    gets False. This is the cross-tab lock that keeps the pull sheet from
    printing twice when both the live poll and a mount-time reconcile — possibly
    in different tabs — see the same completed run.
    """
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE tcgplayer_fulfillment_runs SET pull_sheet_printed = 1, "
            "updated_at = CURRENT_TIMESTAMP WHERE run_id = ? AND pull_sheet_printed = 0",
            (run_id,),
        )
        return cur.rowcount > 0


def release_pull_sheet_print(run_id: str) -> bool:
    """Undo a claim so the pull sheet can be reprinted after a failed print."""
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE tcgplayer_fulfillment_runs SET pull_sheet_printed = 0, "
            "updated_at = CURRENT_TIMESTAMP WHERE run_id = ?",
            (run_id,),
        )
        return cur.rowcount > 0


def update_fulfillment_run_status(run_id: str, status: str, error: str | None = None) -> bool:
    """Set a run's status (and optional error message). Returns False if unknown."""
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE tcgplayer_fulfillment_runs SET status = ?, error = ?, "
            "updated_at = CURRENT_TIMESTAMP WHERE run_id = ?",
            (status, error, run_id),
        )
        return cur.rowcount > 0


def record_fulfillment_run_import(
    run_id: str,
    orders_count: int,
    imported_count: int,
    result_json: str,
) -> bool:
    """Store the pull-sheet import summary on a run and mark it 'imported'.

    Returns False if the run_id doesn't exist.
    """
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE tcgplayer_fulfillment_runs SET status = 'imported', "
            "orders_count = ?, imported_count = ?, result_json = ?, error = NULL, "
            "updated_at = CURRENT_TIMESTAMP WHERE run_id = ?",
            (orders_count, imported_count, result_json, run_id),
        )
        return cur.rowcount > 0


def complete_fulfillment_run(run_id: str, slips_printed: bool) -> bool:
    """Mark a run 'done', recording whether packing slips printed.

    Returns False if the run_id doesn't exist.
    """
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE tcgplayer_fulfillment_runs SET status = 'done', "
            "slips_printed = ?, updated_at = CURRENT_TIMESTAMP WHERE run_id = ?",
            (1 if slips_printed else 0, run_id),
        )
        return cur.rowcount > 0
