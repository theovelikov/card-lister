import sqlite3
import unicodedata
from contextlib import contextmanager

from app.config import DATA_DIR
from app.db import base

DB_DIR = DATA_DIR
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "cards.db"


def _strip_accents(text: str | None) -> str:
    if not text:
        return ""
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def get_connection() -> sqlite3.Connection:
    return base.connect(DB_PATH, create_parent=False, functions={"strip_accents": (1, _strip_accents)})


@contextmanager
def get_db():
    with base.transaction(get_connection) as conn:
        yield conn


def _migrate_add_column(conn: sqlite3.Connection, table: str, column: str, col_type: str):
    """Add a column if it doesn't already exist."""
    cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")


def _init_card_search_index(conn: sqlite3.Connection) -> None:
    """Create and populate the substring-search index once, then maintain it."""
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cards_fts'").fetchone()
    if not exists:
        conn.execute("""
            CREATE VIRTUAL TABLE cards_fts USING fts5(
                name, name_en, set_name, variant, number,
                content='cards', content_rowid='rowid', tokenize='trigram'
            )
        """)
        conn.execute("INSERT INTO cards_fts(cards_fts) VALUES ('rebuild')")

    conn.executescript("""
        CREATE TRIGGER IF NOT EXISTS cards_fts_insert AFTER INSERT ON cards BEGIN
            INSERT INTO cards_fts(rowid, name, name_en, set_name, variant, number)
            VALUES (new.rowid, new.name, new.name_en, new.set_name, new.variant, new.number);
        END;
        CREATE TRIGGER IF NOT EXISTS cards_fts_delete AFTER DELETE ON cards BEGIN
            INSERT INTO cards_fts(cards_fts, rowid, name, name_en, set_name, variant, number)
            VALUES ('delete', old.rowid, old.name, old.name_en, old.set_name, old.variant, old.number);
        END;
        DROP TRIGGER IF EXISTS cards_fts_update;
        CREATE TRIGGER cards_fts_update
        AFTER UPDATE OF name, name_en, set_name, variant, number ON cards BEGIN
            INSERT INTO cards_fts(cards_fts, rowid, name, name_en, set_name, variant, number)
            VALUES ('delete', old.rowid, old.name, old.name_en, old.set_name, old.variant, old.number);
            INSERT INTO cards_fts(rowid, name, name_en, set_name, variant, number)
            VALUES (new.rowid, new.name, new.name_en, new.set_name, new.variant, new.number);
        END;
    """)


def init_db():
    """Create the cards table if it doesn't exist and run migrations."""
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cards (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                number TEXT NOT NULL,
                set_id TEXT NOT NULL,
                set_name TEXT NOT NULL,
                set_series TEXT,
                set_printed_total INTEGER,
                set_total INTEGER,
                rarity TEXT,
                supertype TEXT,
                subtypes TEXT,
                hp TEXT,
                types TEXT,
                artist TEXT,
                flavor_text TEXT,
                evolves_from TEXT,
                image_url_small TEXT,
                image_url_large TEXT,
                phash TEXT,
                phash_r TEXT,
                phash_g TEXT,
                phash_b TEXT,
                set_symbol_phash TEXT,
                tcgplayer_url TEXT,
                tcgplayer_price_market REAL,
                tcgplayer_price_low REAL,
                tcgplayer_price_mid REAL,
                tcgplayer_price_high REAL,
                tcgplayer_prices_json TEXT,
                tcgplayer_updated_at TEXT,
                national_pokedex_numbers TEXT,
                legalities TEXT,
                rules TEXT,
                attacks_json TEXT,
                weaknesses_json TEXT,
                resistances_json TEXT,
                retreat_cost INTEGER
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_name ON cards(name)
        """)
        # Card matching is dominated by exact collector-number/set lookups.
        # Without these indexes, every aspect-audit candidate scans the entire
        # catalog (currently 500k+ rows) many times.
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_number_set_name ON cards(number, set_name)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_set_name ON cards(set_name)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_set_id ON cards(set_id)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_phash ON cards(phash)
        """)

        _migrate_add_column(conn, "cards", "tcgplayer_updated_at", "TEXT")
        _migrate_add_column(conn, "cards", "set_symbol_phash", "TEXT")
        _migrate_add_column(conn, "cards", "set_release_date", "TEXT")
        _migrate_add_column(conn, "cards", "dhash", "TEXT")
        _migrate_add_column(conn, "cards", "dhash_r", "TEXT")
        _migrate_add_column(conn, "cards", "dhash_g", "TEXT")
        _migrate_add_column(conn, "cards", "dhash_b", "TEXT")
        _migrate_add_column(conn, "cards", "hue_phash", "TEXT")
        _migrate_add_column(conn, "cards", "set_ptcgo_code", "TEXT")
        _migrate_add_column(conn, "cards", "language", "TEXT DEFAULT 'en'")
        _migrate_add_column(conn, "cards", "set_symbol_url", "TEXT")
        _migrate_add_column(conn, "cards", "name_en", "TEXT")
        _migrate_add_column(conn, "cards", "variant", "TEXT")
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_name_en_set_name ON cards(name_en, set_name)
        """)
        conn.execute("UPDATE cards SET language = 'en' WHERE language IS NULL")
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_language ON cards(language)
        """)
        # (set_id, language) is how price enrichment reads a set. With only the
        # single-column indexes the planner chose idx_cards_language — matching
        # ~500k rows — and each per-set read scanned most of the table, which is
        # what made a session's first price refresh take tens of seconds.
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_set_id_language ON cards(set_id, language)
        """)

        # --- Multi-game support (Magic: The Gathering, additive to Pokemon) ---
        # Every existing row is Pokemon; the NOT NULL default backfills them.
        _migrate_add_column(conn, "cards", "game", "TEXT NOT NULL DEFAULT 'pokemon'")
        conn.execute("UPDATE cards SET game = 'pokemon' WHERE game IS NULL")
        # MTG-specific columns (left NULL for Pokemon rows).
        _migrate_add_column(conn, "cards", "finishes_json", "TEXT")
        _migrate_add_column(conn, "cards", "collector_number_raw", "TEXT")
        _migrate_add_column(conn, "cards", "frame", "TEXT")
        _migrate_add_column(conn, "cards", "border_color", "TEXT")
        _migrate_add_column(conn, "cards", "promo_types_json", "TEXT")
        _migrate_add_column(conn, "cards", "layout", "TEXT")
        _migrate_add_column(conn, "cards", "illustration_id", "TEXT")
        _migrate_add_column(conn, "cards", "oracle_id", "TEXT")
        _migrate_add_column(conn, "cards", "scryfall_id", "TEXT")
        _migrate_add_column(conn, "cards", "type_line", "TEXT")
        _migrate_add_column(conn, "cards", "physical_name", "TEXT")
        _migrate_add_column(conn, "cards", "physical_collector_number", "TEXT")
        _migrate_add_column(conn, "cards", "face_names_json", "TEXT")
        _migrate_add_column(conn, "cards", "face_type_lines_json", "TEXT")
        _migrate_add_column(conn, "cards", "face_collector_numbers_json", "TEXT")
        _migrate_add_column(conn, "cards", "paired_card_id", "TEXT")
        _migrate_add_column(conn, "cards", "token_products_json", "TEXT")
        _migrate_add_column(conn, "cards", "tcgplayer_product_id", "INTEGER")
        _migrate_add_column(conn, "cards", "tcgplayer_etched_product_id", "INTEGER")
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_game ON cards(game)
        """)
        # How a printing finds its siblings in other languages — the English
        # printing is the only one Scryfall prices, so every foreign row is
        # matched back to it on (set, collector number). Without this the
        # planner falls back to idx_cards_set_id and rescans the set per row.
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_cards_set_id_collector_language
            ON cards(set_id, collector_number_raw, language)
        """)
        _init_card_search_index(conn)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS set_price_cache (
                set_id TEXT PRIMARY KEY,
                updated_at TEXT NOT NULL
            )
        """)

        # --- One-time migrations (tracked to avoid re-running) ---
        conn.execute("""
            CREATE TABLE IF NOT EXISTS migrations (
                name TEXT PRIMARY KEY
            )
        """)

        # Fix Cosmos Holo variant keys: the old code stored "(Cosmos Holo)"
        # products with subtype key "Holofoil" instead of "Cosmos Holofoil".
        # Clear the price cache so sets are re-fetched with the corrected
        # _extract_variant_prefix logic.
        if not conn.execute("SELECT 1 FROM migrations WHERE name = 'fix_cosmos_holo_price_cache'").fetchone():
            conn.execute("DELETE FROM set_price_cache")
            conn.execute("INSERT INTO migrations (name) VALUES ('fix_cosmos_holo_price_cache')")

        # Ensure tcgplayer_prices_json includes product_id for each variant
        # so TCGPlayer CSV exports can populate the TCGplayer Id column.
        if not conn.execute("SELECT 1 FROM migrations WHERE name = 'add_product_id_to_prices'").fetchone():
            conn.execute("DELETE FROM set_price_cache")
            conn.execute("INSERT INTO migrations (name) VALUES ('add_product_id_to_prices')")

        # Fix card-number variant prefixes: the old code extracted "(46)" etc.
        # as variant prefixes, producing subtype keys like "46 Normal".
        if not conn.execute("SELECT 1 FROM migrations WHERE name = 'fix_card_number_variant_prefix'").fetchone():
            conn.execute("DELETE FROM set_price_cache")
            conn.execute("INSERT INTO migrations (name) VALUES ('fix_card_number_variant_prefix')")


def card_count() -> int:
    with get_db() as conn:
        row = conn.execute("SELECT COUNT(*) as cnt FROM cards").fetchone()
        return row["cnt"] if row else 0


def backfill_set_release_dates() -> int:
    """Fetch set release dates from GitHub and backfill any NULL values.

    Returns the number of cards updated, or 0 if none needed updating.
    """
    with get_db() as conn:
        needs_backfill = conn.execute("SELECT COUNT(*) as cnt FROM cards WHERE set_release_date IS NULL").fetchone()[
            "cnt"
        ]
        if needs_backfill == 0:
            return 0

    import requests

    resp = requests.get(
        "https://raw.githubusercontent.com/PokemonTCG/pokemon-tcg-data/master/sets/en.json",
        timeout=15,
    )
    resp.raise_for_status()
    sets = resp.json()

    release_map: dict[str, str] = {}
    for s in sets:
        if s.get("id") and s.get("releaseDate"):
            release_map[s["id"]] = s["releaseDate"]

    updated = 0
    with get_db() as conn:
        for set_id, release_date in release_map.items():
            cur = conn.execute(
                "UPDATE cards SET set_release_date = ? WHERE set_id = ? AND set_release_date IS NULL",
                (release_date, set_id),
            )
            updated += cur.rowcount
    return updated
