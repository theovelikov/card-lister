"""Connection, schema init, and migrations for the inventory database."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from app.config import DATA_DIR
from app.db import base

INVENTORY_DB_PATH = DATA_DIR / "inventory.db"


class DuplicateSlotError(Exception):
    """A new row would put a second available card in a storage slot already held
    by a different eBay listing — the silent double-count that false-ended relists
    and stale-label collisions create. Raised so callers surface it instead of
    quietly corrupting inventory."""

    def __init__(self, storage_location: str, existing_item_id: str, existing_row_id: int):
        self.storage_location = storage_location
        self.existing_item_id = existing_item_id
        self.existing_row_id = existing_row_id
        super().__init__(
            f"Storage slot '{storage_location}' is already used by an active card on "
            f"listing {existing_item_id} — refused to avoid a duplicate. "
            f"Clear or relabel that slot first."
        )


def _get_connection() -> sqlite3.Connection:
    return base.connect(INVENTORY_DB_PATH)


@contextmanager
def get_inventory_db():
    with base.transaction(_get_connection) as conn:
        yield conn


def init_inventory_db() -> None:
    """Create inventory table and indexes if they don't exist."""
    with get_inventory_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ebay_item_id TEXT,
                title TEXT DEFAULT '',
                card_name TEXT,
                set_name TEXT,
                card_number TEXT,
                condition TEXT,
                finish TEXT,
                storage_location TEXT NOT NULL,
                status TEXT DEFAULT 'available',
                sold_at TEXT,
                order_id TEXT,
                shipped_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Migrations
        cols = {row[1] for row in conn.execute("PRAGMA table_info(inventory)").fetchall()}
        # Add title column if missing
        if "title" not in cols:
            conn.execute("ALTER TABLE inventory ADD COLUMN title TEXT DEFAULT ''")
        # Drop price column (price lives on the eBay listing, not the physical card)
        if "price" in cols:
            conn.execute("""
                CREATE TABLE inventory_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ebay_item_id TEXT,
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
            conn.execute("""
                INSERT INTO inventory_new
                    (id, ebay_item_id, card_name, set_name, card_number,
                     condition, finish, storage_location, status,
                     sold_at, order_id, created_at, updated_at)
                SELECT id, ebay_item_id, card_name, set_name, card_number,
                       condition, finish, storage_location, status,
                       sold_at, order_id, created_at, updated_at
                FROM inventory
            """)
            conn.execute("DROP TABLE inventory")
            conn.execute("ALTER TABLE inventory_new RENAME TO inventory")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_inv_item ON inventory(ebay_item_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_inv_status ON inventory(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_inv_storage ON inventory(storage_location)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_inv_card ON inventory(card_name, set_name, condition, finish)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_inv_card_num "
            "ON inventory(card_name, set_name, card_number, condition, finish)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_inv_order ON inventory(order_id)")
        # Add image_url column for persisting listing photos
        if "image_url" not in cols:
            conn.execute("ALTER TABLE inventory ADD COLUMN image_url TEXT DEFAULT ''")
        # Add shipped_at column — the timestamp a sold copy transitioned to shipped.
        if "shipped_at" not in cols:
            conn.execute("ALTER TABLE inventory ADD COLUMN shipped_at TEXT")
            # Best-effort backfill: existing shipped rows didn't record a ship
            # time, so approximate it with their last-updated time (which was set
            # when they were marked shipped).
            conn.execute("UPDATE inventory SET shipped_at = updated_at WHERE status = 'shipped' AND shipped_at IS NULL")

        # Add language column so card-key matchers (check-existing, publish-time
        # existing-listing reuse) can't cross JA/EN listings that share
        # name/set/number. Backfill mirrors title_parsing.extract_language:
        # our own title builder emits [JPN]/[CH] tags, so titles are the one
        # reliable signal (cached aspects say "English" for all Pokémon).
        if "language" not in cols:
            conn.execute("ALTER TABLE inventory ADD COLUMN language TEXT DEFAULT 'en'")
            conn.execute(
                "UPDATE inventory SET language = 'ja' "
                "WHERE lower(title) LIKE '%[jpn]%' OR lower(title) LIKE '%[japanese]%'"
            )
            conn.execute(
                "UPDATE inventory SET language = 'ch' "
                "WHERE language = 'en' AND (lower(title) LIKE '%[ch]%' OR lower(title) LIKE '%chinese%')"
            )

        # Add use_catalog_images: this copy went out with the matched card's
        # catalog art instead of its own scans (a per-row choice made in Review).
        # Re-listing the row reads it back so the same pictures are used again.
        if "use_catalog_images" not in cols:
            conn.execute("ALTER TABLE inventory ADD COLUMN use_catalog_images INTEGER DEFAULT 0")

        # Migration: deduplicate and add unique constraint on
        # (ebay_item_id, storage_location).  "Missing SKU" is exempt
        # because multi-quantity listings without custom labels
        # legitimately share that sentinel value.
        _idx_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_inv_item_storage_uniq'"
        ).fetchone()
        if not _idx_exists:
            # Remove duplicate rows first (keep lowest id per pair)
            conn.execute("""
                DELETE FROM inventory
                WHERE storage_location != 'Missing SKU'
                  AND id NOT IN (
                      SELECT MIN(id) FROM inventory
                      WHERE storage_location != 'Missing SKU'
                      GROUP BY ebay_item_id, storage_location
                  )
            """)
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_inv_item_storage_uniq "
                "ON inventory(ebay_item_id, storage_location) "
                "WHERE storage_location != 'Missing SKU'"
            )

        # -- Orders tables --
        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ebay_order_id TEXT UNIQUE NOT NULL,
                status TEXT NOT NULL,
                buyer_name TEXT,
                total REAL,
                ship_to_name TEXT,
                ship_to_address1 TEXT DEFAULT '',
                ship_to_address2 TEXT DEFAULT '',
                ship_to_city TEXT,
                ship_to_state TEXT,
                ship_to_postal_code TEXT DEFAULT '',
                ship_to_country TEXT DEFAULT '',
                buyer_phone TEXT DEFAULT '',
                creation_date TEXT,
                synced_at TEXT,
                updated_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS order_line_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT NOT NULL,
                ebay_item_id TEXT NOT NULL,
                line_item_id TEXT,
                title TEXT,
                sku TEXT,
                quantity INTEGER DEFAULT 1,
                price REAL,
                FOREIGN KEY (order_id) REFERENCES orders(ebay_order_id)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_ebay_id ON orders(ebay_order_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_oli_order ON order_line_items(order_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)")

        # -- Order fees (Finances API transactions, per fee type) --
        conn.execute("""
            CREATE TABLE IF NOT EXISTS order_fees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT NOT NULL,
                line_item_id TEXT,
                fee_type TEXT NOT NULL,
                amount REAL NOT NULL,
                transaction_date TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_of_order ON order_fees(order_id)")

        # Migration: financial rollups on orders (from the Finances API).
        order_cols = {row[1] for row in conn.execute("PRAGMA table_info(orders)").fetchall()}
        for col in ("total_fees", "shipping_cost", "refund_total", "net_proceeds"):
            if col not in order_cols:
                conn.execute(f"ALTER TABLE orders ADD COLUMN {col} REAL")

        # Migration: full ship-to address on orders (was city/state only). Needed
        # to buy shipping labels in-app via the Logistics API and to print an
        # accurate address. Old rows backfill on the next order sync.
        for col in (
            "ship_to_address1",
            "ship_to_address2",
            "ship_to_postal_code",
            "ship_to_country",
            "buyer_phone",
        ):
            if col not in order_cols:
                conn.execute(f"ALTER TABLE orders ADD COLUMN {col} TEXT DEFAULT ''")

        # Migration: market-price-at-sale snapshot on line items (sold-vs-market
        # analytics). market_source records how the number was captured:
        # 'sale_sync' = snapshotted at order-sync time (trustworthy),
        # 'proxy_current' = backfilled later from today's market (approximate).
        oli_cols = {row[1] for row in conn.execute("PRAGMA table_info(order_line_items)").fetchall()}
        for col, decl in (
            ("market_price", "REAL"),
            ("target_price", "REAL"),
            ("market_source", "TEXT"),
            ("market_captured_at", "TEXT"),
        ):
            if col not in oli_cols:
                conn.execute(f"ALTER TABLE order_line_items ADD COLUMN {col} {decl}")

        # -- Shipping-insurance claims (lost or damaged packages) --
        # One row per order flagged as a claimable refund. Populated by
        # app.services.shipcover_claims from already-synced orders + finances
        # (refund_total > 0, a shipping label exists). ship_date + claim_path +
        # reason drive the filing deadline: 60 days on USPS, 90 on eBay Standard
        # Envelope, measured from the mailing date.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS shipcover_claims (
                order_id TEXT PRIMARY KEY,
                ship_date TEXT,
                est_delivery TEXT,
                window_open TEXT,
                deadline TEXT,
                tracking_number TEXT,
                carrier TEXT,
                delivery_status TEXT,
                recoverable_value REAL,
                refund_total REAL,
                label_cost REAL,
                claim_path TEXT,
                reason TEXT NOT NULL DEFAULT 'loss',
                buyer_name TEXT,
                status TEXT NOT NULL DEFAULT 'candidate',
                filed_at TEXT,
                payout_amount REAL,
                notes TEXT,
                synced_at TEXT,
                updated_at TEXT,
                FOREIGN KEY (order_id) REFERENCES orders(ebay_order_id)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_shipcover_deadline ON shipcover_claims(deadline)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_shipcover_status ON shipcover_claims(status)")
        # Migrations: label_cost (eBay-label signal) + claim_path (eSE-PIP vs ShipCover,
        # routed by tracking prefix — eSE uses a different claims portal entirely).
        sc_cols = {row[1] for row in conn.execute("PRAGMA table_info(shipcover_claims)").fetchall()}
        if "label_cost" not in sc_cols:
            conn.execute("ALTER TABLE shipcover_claims ADD COLUMN label_cost REAL")
        if "claim_path" not in sc_cols:
            conn.execute("ALTER TABLE shipcover_claims ADD COLUMN claim_path TEXT")
        # reason: loss vs damage. Damage is filable immediately and needs different
        # evidence, so it can't be folded into the status column.
        if "reason" not in sc_cols:
            conn.execute("ALTER TABLE shipcover_claims ADD COLUMN reason TEXT NOT NULL DEFAULT 'loss'")

        # -- Settings table (key-value store for persisted UI settings) --
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # -- Durable in-app notifications and Web Push devices --
        conn.execute("""
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT NOT NULL,
                level TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                read_at TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications(created_at DESC)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_notifications_unread ON notifications(read_at) WHERE read_at IS NULL"
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                endpoint TEXT PRIMARY KEY,
                p256dh TEXT NOT NULL,
                auth TEXT NOT NULL,
                user_agent TEXT,
                created_at TEXT NOT NULL,
                last_success_at TEXT
            )
        """)

        # -- Learned revise channel per listing --
        # eBay refuses Trading-API ReviseItem on Inventory-API-managed listings
        # ("not allowed for inventory items"), so every revise on those wastes a
        # Trading API call (against the daily quota) before falling back. We
        # remember the channel the first time we learn it and skip the doomed
        # ReviseItem on subsequent revises. Survives cache resyncs (the cache
        # rebuild can't carry per-item hints); a relist re-learns once.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS listing_channel (
                item_id TEXT PRIMARY KEY,
                channel TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # -- Listing performance metrics (daily time-series) --
        # One row per (listing, day): traffic from the Sell Analytics API
        # (impressions/views/ctr/conversion/sold) plus watchers + price/qty
        # snapshots from the Trading API / inventory cache.  Backfill rows
        # (from the 90-day traffic report) carry NULL watchers/price; the
        # daily sync fills those going forward.  COALESCE upserts keyed on
        # (item_id, date) so a partial sync never nulls out existing fields.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS listing_metrics_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL,
                date TEXT NOT NULL,
                impressions_search INTEGER,
                impressions_total INTEGER,
                views INTEGER,
                ctr REAL,
                conversion REAL,
                quantity_sold INTEGER,
                watchers INTEGER,
                price REAL,
                quantity_available INTEGER,
                source TEXT DEFAULT 'sync',
                synced_at TEXT,
                UNIQUE(item_id, date)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lmd_item ON listing_metrics_daily(item_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lmd_date ON listing_metrics_daily(date)")

        # -- Listing action log (Needs-Attention cooldown) --
        # One row per (listing, action) each time the user acts on a flagged
        # listing (reindex / drop_price / send_offer / optimize).  The Needs
        # Attention list hides a listing for a cooldown window after an action
        # so it doesn't immediately reappear before eBay metrics can change
        # (impressions/views take days to accrue after a reindex).
        conn.execute("""
            CREATE TABLE IF NOT EXISTS listing_action_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL,
                action TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lal_created ON listing_action_log(created_at)")

        # Migration: scheduled-window actions (markdown sales, future ad boosts)
        # run over a date range that starts *after* the action is logged, so a
        # fixed created_at+N attribution window closes before the promo is even
        # live.  window_end records the promo's real end; detail carries the
        # scheduled depth (e.g. markdown %) so effectiveness can report it.
        lal_cols = {row[1] for row in conn.execute("PRAGMA table_info(listing_action_log)").fetchall()}
        for col, decl in (("window_end", "TEXT"), ("detail", "REAL")):
            if col not in lal_cols:
                conn.execute(f"ALTER TABLE listing_action_log ADD COLUMN {col} {decl}")

        # -- Promoted Listings ad metrics (daily, from the Marketing API report) --
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ad_metrics_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL,
                campaign_id TEXT,
                date TEXT NOT NULL,
                impressions INTEGER,
                clicks INTEGER,
                ad_fees REAL,
                sales INTEGER,
                sale_amount REAL,
                synced_at TEXT,
                UNIQUE(item_id, date)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_amd_date ON ad_metrics_daily(date)")

        # Migration: per-listing rows are window-total snapshots (eBay can't
        # split listing_id by day) stamped at the window's end date. Without
        # the window bounds recorded they're indistinguishable from daily
        # points, which is how a 90-day lifetime dump once polluted a single
        # day's aggregates. Account sentinel rows keep these NULL.
        amd_cols = {row[1] for row in conn.execute("PRAGMA table_info(ad_metrics_daily)").fetchall()}
        for col in ("window_start", "window_end"):
            if col not in amd_cols:
                conn.execute(f"ALTER TABLE ad_metrics_daily ADD COLUMN {col} TEXT")

        # -- Campaign snapshots (daily Promoted Listings state) --
        # One row per campaign per day, written by campaign_watch. Diffing
        # consecutive snapshots detects rate/status changes made OUTSIDE the
        # app (Seller Hub) — e.g. the June 2026 rate cut to 3% that collapsed
        # promoted traffic and was invisible locally.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS campaign_snapshot (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_date TEXT NOT NULL,
                campaign_id TEXT NOT NULL,
                name TEXT,
                status TEXT,
                funding_model TEXT,
                bid_percentage REAL,
                listing_rates TEXT,
                listing_count INTEGER,
                created_at TEXT NOT NULL,
                UNIQUE(snapshot_date, campaign_id)
            )
        """)

        # -- Performance events (durable detections for chart annotations) --
        # Ad-rate/status changes from campaign_watch plus any future system
        # detections. dedupe_key keeps re-detections idempotent. Deliberately
        # separate from ad_rate_changes, which carries revert semantics for
        # app-made boosts only.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS performance_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_date TEXT NOT NULL,
                event_type TEXT NOT NULL,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                detail TEXT,
                dedupe_key TEXT UNIQUE,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pe_date ON performance_events(event_date)")

        # -- Ad rate changes (for one-click revert of slow-day ad boosts) --
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ad_rate_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL,
                campaign_id TEXT NOT NULL,
                old_bid_pct REAL,
                new_bid_pct REAL NOT NULL,
                created_at TEXT NOT NULL,
                reverted_at TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_arc_open ON ad_rate_changes(reverted_at)")

        # -- Channel moves (eBay <-> TCGplayer) --
        # One row per in-flight or completed cross-channel move. The single
        # source of truth for the confirm-gate: a TCG->eBay move stays
        # 'awaiting_confirmation' (TCG rows staged 'pending_move', eBay listing
        # NOT yet created) until the user confirms they uploaded the removal
        # CSV to the TCGplayer Seller Portal. Stores the generated CSV text so
        # it can be re-downloaded, and the per-card image URLs needed to
        # publish to eBay at confirm time. JSON columns hold list/dict payloads.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS channel_moves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                direction TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'awaiting_confirmation',
                storage_locations TEXT,
                tcg_row_ids TEXT,
                ebay_row_ids TEXT,
                add_csv TEXT,
                removal_csv TEXT,
                images TEXT,
                card_summary TEXT,
                language TEXT DEFAULT 'en',
                error TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                confirmed_at TEXT,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cm_status ON channel_moves(status)")

        # -- Unified cross-channel listing registry --
        # One row per (physical card, marketplace) telling us where a given
        # storage_location is currently listed and at what status/price. This is
        # the source of truth the cross-channel oversell guard reads: when a card
        # sells on one channel we look up every OTHER platform where the same
        # storage_location is still 'listed' and take it down there too, so the
        # one physical copy is never advertised in two places after it sells.
        #
        # storage_location is the cross-platform glue (already the stable key in
        # both the eBay `inventory` and `tcgplayer_inventory` tables). The
        # per-platform tables stay authoritative for their own channel's detail;
        # this table is the unified index, kept current by the adapters / order
        # sync and self-healed by rebuild_listings_projection().
        #
        # status: 'listed' (live, advertised) | 'pending' (staged move, not live)
        #         | 'sold' | 'ended'.  Only 'listed' occupies a sellable slot.
        # platform: 'ebay' | 'tcgplayer' | 'shopify'
        # platform_listing_id: ebay_item_id / tcgplayer_sku_id / shopify id / ...
        conn.execute("""
            CREATE TABLE IF NOT EXISTS listings (
                storage_location TEXT NOT NULL,
                platform TEXT NOT NULL,
                platform_listing_id TEXT,
                status TEXT NOT NULL DEFAULT 'listed',
                price REAL,
                listed_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (storage_location, platform)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_listings_platform ON listings(platform)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_listings_pid ON listings(platform_listing_id)")

        # -- Card Kingdom buylist queue --
        # A Card Kingdom buylist order is worth sending once, for everything at
        # hand, rather than per scan session: their minimums and the shipping
        # both reward one big submission. Cards picked in a session's preflight
        # land here and wait until the user exports the whole queue as one CSV.
        #
        # item_json is the listing item as Review built it (minus the base64
        # photos), so the queued card can be re-validated against the live
        # buylist at export time without needing its session to still exist.
        # queue_key identifies the physical copy (storage slot > SKU > card), so
        # re-queueing a session updates its rows instead of duplicating them.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cardkingdom_queue (
                queue_key TEXT PRIMARY KEY,
                card_id TEXT NOT NULL,
                card_name TEXT NOT NULL,
                edition TEXT NOT NULL,
                finish TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                storage_label TEXT,
                session_id TEXT,
                item_json TEXT NOT NULL,
                added_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ckq_session ON cardkingdom_queue(session_id)")

        # -- Card Kingdom sell orders --
        # Selling to Card Kingdom is two-phase, and deliberately so: their CSV
        # importer only reveals what it will actually take *after* the upload,
        # and their buy limits move daily. So an order is staged here with the
        # generated CSV and the exact slots it covers, and the eBay listings for
        # those slots are only taken down once the user confirms they submitted
        # it. A gap where a card is listed nowhere is safe; advertising a copy
        # that is already in a box bound for Seattle is not.
        #
        # storage_locations is a JSON list -- the cross-channel physical-copy
        # key, same as everywhere else. accepted_locations records the subset
        # actually confirmed, which can be smaller when Card Kingdom refuses
        # cards after the upload.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cardkingdom_sell_orders (
                order_id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'awaiting_confirmation',
                storage_locations TEXT NOT NULL,
                accepted_locations TEXT,
                csv_content TEXT NOT NULL,
                card_count INTEGER DEFAULT 0,
                line_count INTEGER DEFAULT 0,
                estimated_cash REAL,
                estimated_market REAL,
                takedown_json TEXT,
                error TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                confirmed_at TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ckso_status ON cardkingdom_sell_orders(status)")

        # -- Listing credit ledger --
        # eBay's free-listing allotment (11,000/month) is spent by publishes,
        # relists and — mostly — GTC 30-day auto-renewals, and no API reports how
        # much is left. One row per credit spent, so the month's usage can be
        # reconstructed locally. dedupe_key carries the exactly-once semantics:
        # renewals are *derived* from the active set on every sync, so the same
        # renewal is re-computed constantly and must collapse to one row.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS listing_credit_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cycle TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                occurred_date_pt TEXT NOT NULL,
                kind TEXT NOT NULL,
                item_id TEXT,
                sku TEXT,
                source TEXT NOT NULL,
                credits INTEGER NOT NULL DEFAULT 1,
                dedupe_key TEXT NOT NULL UNIQUE,
                detail TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lcl_cycle_date ON listing_credit_ledger(cycle, occurred_date_pt)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lcl_cycle_kind ON listing_credit_ledger(cycle, kind)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lcl_item ON listing_credit_ledger(item_id)")

        # -- Renewal schedule per listing --
        # The guard needs "what renews in the next 36 hours" on an index, several
        # times a day. Scanning the 13 MB inventory-cache JSON for that on every
        # tick is the wrong shape, and this also survives a cache clobber.
        # end_time is eBay's next scheduled end = the next renewal instant.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS listing_renewal (
                item_id TEXT PRIMARY KEY,
                start_time TEXT,
                end_time TEXT,
                quantity_sold INTEGER DEFAULT 0,
                price REAL,
                title TEXT,
                observed_at TEXT NOT NULL,
                source TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lr_end ON listing_renewal(end_time)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lr_start ON listing_renewal(start_time)")

        # -- Pending relists --
        # A listing ended to dodge a renewal is ended with mark_ended=False, so its
        # inventory rows stay bound to the now-dead item_id and relist-repair can
        # migrate them in one step. This table is that queue. Keyed on item_id, not
        # inventory row — a multi-copy listing costs one credit, not one per copy.
        # relist_deadline is RelistFixedPriceItem's 90-day window, after which the
        # listing can only come back as a fresh publish.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS pending_relist (
                item_id TEXT PRIMARY KEY,
                ended_at TEXT NOT NULL,
                ended_by TEXT NOT NULL,
                reason TEXT,
                start_time TEXT,
                end_time TEXT,
                title TEXT,
                price REAL,
                row_ids TEXT,
                relist_deadline TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                relisted_at TEXT,
                new_item_id TEXT,
                attempts INTEGER DEFAULT 0,
                last_error TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pr_status ON pending_relist(status, end_time)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pr_deadline ON pending_relist(status, relist_deadline)")

        # -- Virtual grader --
        # One row per grader analysis (app.db.grader_db). The AnalysisResult is
        # stored whole as JSON; item_id links eBay-sourced analyses to a listing.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS grader_analyses (
                id TEXT PRIMARY KEY,
                source TEXT,
                item_id TEXT,
                result_json TEXT,
                created_at TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_grader_item ON grader_analyses(item_id, created_at)")
        # PSA cert -> PSA's own scan URLs (JSON list; [] = PSA has none). Filled
        # from psacard.com cert pages, which are slow to read (paced, one at a time).
        conn.execute("""
            CREATE TABLE IF NOT EXISTS psa_cert_images (
                cert TEXT PRIMARY KEY,
                urls_json TEXT,
                fetched_at TEXT
            )
        """)
        # Slabbed PSA 9 listings scored for a regrade. status/actual_grade are
        # user-owned: re-scans refresh everything else but never those two.
        # scan_id = the regrade_scans job whose search last matched the listing.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS regrade_candidates (
                item_id TEXT PRIMARY KEY,
                analysis_id TEXT,
                title TEXT,
                listing_url TEXT,
                image_url TEXT,
                price REAL,
                shipping REAL,
                company TEXT,
                grade TEXT,
                p10 REAL,
                ev REAL,
                comps_json TEXT,
                summary_json TEXT,
                dead_reason TEXT,
                status TEXT NOT NULL DEFAULT 'new',
                actual_grade TEXT,
                analyzed_at TEXT,
                regrade_cost REAL,
                scan_id TEXT
            )
        """)
        # Migration: regrade_cost (the scan's resubmission cost, reused when a
        # line edit re-derives the candidate's EV without a new scan).
        rc_cols = {row[1] for row in conn.execute("PRAGMA table_info(regrade_candidates)").fetchall()}
        if "regrade_cost" not in rc_cols:
            conn.execute("ALTER TABLE regrade_candidates ADD COLUMN regrade_cost REAL")
        if "scan_id" not in rc_cols:
            conn.execute("ALTER TABLE regrade_candidates ADD COLUMN scan_id TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_regrade_scan ON regrade_candidates(scan_id)")
        # One row per regrade scan run, so the finder's "latest scan" view
        # survives a backend restart (the live progress is in-memory only).
        conn.execute("""
            CREATE TABLE IF NOT EXISTS regrade_scans (
                job_id TEXT PRIMARY KEY,
                query TEXT,
                started_at TEXT,
                finished_at TEXT,
                total INTEGER NOT NULL DEFAULT 0,
                done INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                error TEXT
            )
        """)
