import atexit
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))


def _ensure_subprocess_readable_tmpdir() -> None:
    """Make sure temp files are readable by the ``tesseract`` OCR subprocess.

    Some sandboxes hand the test process a private ``$TMPDIR`` that spawned
    child processes cannot read. OCR shells out to the ``tesseract`` binary via
    ``pytesseract``, which stages its input image in ``$TMPDIR`` — when the
    child can't read it, every OCR call fails with a misleading
    ``UnicodeDecodeError`` (tesseract's "file not found" stderr contains the
    raw PNG bytes pytesseract then tries to decode as UTF-8).

    The probe must use tesseract itself: sandboxes can apply a stricter profile
    to an external binary (e.g. homebrew's tesseract) than to system tools like
    ``/bin/cat``, so cat reading the dir does not imply tesseract can. On normal
    machines and CI the current temp dir works, so this is a no-op; only when
    the probe fails do we redirect temp files to a readable directory.
    """
    try:
        from PIL import Image
    except ImportError:
        return

    def _tesseract_can_read_in(dirpath: str | None) -> bool:
        png = None
        try:
            with tempfile.NamedTemporaryFile(prefix="tessprobe_", suffix=".png", dir=dirpath, delete=False) as f:
                png = f.name
            Image.new("RGB", (32, 16), "white").save(png)
            return subprocess.run(["tesseract", png, "stdout", "--psm", "7"], capture_output=True).returncode == 0
        except (OSError, ValueError):
            return False
        finally:
            if png and os.path.exists(png):
                os.remove(png)

    try:
        if _tesseract_can_read_in(None):  # current $TMPDIR already works
            return
    except OSError:
        return

    for base in ("/tmp", "/var/tmp"):
        try:
            new_dir = os.path.join(base, f"pytest-tmp-{os.getuid()}")
            os.makedirs(new_dir, exist_ok=True)
            if _tesseract_can_read_in(new_dir):
                os.environ["TMPDIR"] = new_dir
                tempfile.tempdir = None  # force tempfile to re-read $TMPDIR
                return
        except OSError:
            continue


_ensure_subprocess_readable_tmpdir()


def _catalog_has_cards(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return conn.execute("SELECT 1 FROM cards LIMIT 1").fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _isolate_data_dir() -> None:
    data_dir = Path(tempfile.mkdtemp(prefix="cardlister-test-data-"))
    atexit.register(shutil.rmtree, data_dir, ignore_errors=True)
    repo_cards = BACKEND_DIR / "data" / "cards.db"
    if _catalog_has_cards(repo_cards):
        (data_dir / "cards.db").symlink_to(repo_cards)
    os.environ["CARDLISTER_DATA_DIR"] = str(data_dir)


_isolate_data_dir()

from app.db.database import DB_PATH, init_db
from app.models.card import Card, EbayExportSettings, EbayListing, EbayListingItem

SCANS_DIR = Path(__file__).resolve().parent / "fixtures" / "scans"
ITERATIONS = int(os.environ.get("IDENTIFICATION_ITERATIONS", "1"))


def pytest_collection_modifyitems(config, items):
    if _catalog_has_cards(DB_PATH):
        return
    skip = pytest.mark.skip(reason=f"needs the card database at {DB_PATH}")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session", autouse=True)
def initialized_databases():
    from app.db.inventory_db import init_inventory_db
    from app.db.tcgplayer_db import init_tcgplayer_db

    init_db()
    init_inventory_db()
    init_tcgplayer_db()


@pytest.fixture(scope="session")
def identifier():
    if not _catalog_has_cards(DB_PATH):
        pytest.skip(f"Card database not found or empty at {DB_PATH}. Run build_card_db.py first.")
    init_db()
    from app.services.identification import CardIdentifier

    inst = CardIdentifier.get_instance()
    yield inst
    from app.services.identification import _strategy_pool

    _strategy_pool.shutdown(wait=False, cancel_futures=True)
    CardIdentifier.reset()


# ---------------------------------------------------------------------------
# Shared fixtures for unit / router tests (no real DB required)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def no_psa_web_lookups(monkeypatch):
    """No test drives a real Chrome to psacard.com; PSA tests opt back in with a mocked ``psa_web``."""
    from app.config import settings

    monkeypatch.setattr(settings, "psa_web_lookups", False)


@pytest.fixture(autouse=True)
def isolated_dev_mode(monkeypatch, tmp_path):
    from app.services import dev_mode

    monkeypatch.setattr(dev_mode, "STATE_PATH", tmp_path / "dev_mode.json")
    monkeypatch.setattr(dev_mode, "_persisted", True)
    monkeypatch.delenv("CARDLISTER_DEV_MODE", raising=False)


@pytest.fixture(autouse=True)
def isolated_ebay_broker(monkeypatch, tmp_path):
    from app.services import ebay_broker

    monkeypatch.setattr(ebay_broker, "CONFIG_CACHE_PATH", tmp_path / "site_config.json")
    monkeypatch.setattr(ebay_broker, "_fetch_site_config", lambda: None)
    monkeypatch.delenv("CARDLISTER_EBAY_BROKER_URL", raising=False)


@pytest.fixture(autouse=True)
def card_db_present(monkeypatch):
    from app.services import card_db_install

    monkeypatch.setattr(card_db_install, "has_cards", lambda: True)


@pytest.fixture
def mem_db():
    """In-memory SQLite with the full cards schema, mimicking init_db()."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")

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
            retreat_cost INTEGER,
            set_release_date TEXT,
            dhash TEXT,
            dhash_r TEXT,
            dhash_g TEXT,
            dhash_b TEXT,
            hue_phash TEXT,
            set_ptcgo_code TEXT,
            language TEXT DEFAULT 'en',
            set_symbol_url TEXT,
            name_en TEXT,
            variant TEXT,
            game TEXT NOT NULL DEFAULT 'pokemon',
            finishes_json TEXT,
            collector_number_raw TEXT,
            frame TEXT,
            border_color TEXT,
            promo_types_json TEXT,
            layout TEXT,
            illustration_id TEXT,
            oracle_id TEXT,
            scryfall_id TEXT,
            type_line TEXT,
            physical_name TEXT,
            physical_collector_number TEXT,
            face_names_json TEXT,
            face_type_lines_json TEXT,
            face_collector_numbers_json TEXT,
            paired_card_id TEXT,
            token_products_json TEXT,
            tcgplayer_product_id INTEGER,
            tcgplayer_etched_product_id INTEGER
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_name ON cards(name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_number_set_name ON cards(number, set_name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_set_name ON cards(set_name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_name_en_set_name ON cards(name_en, set_name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_set_id ON cards(set_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_phash ON cards(phash)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_language ON cards(language)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS set_price_cache (
            set_id TEXT PRIMARY KEY,
            updated_at TEXT NOT NULL
        )
    """)
    conn.commit()
    yield conn
    conn.close()


def _make_card(**overrides) -> Card:
    """Create a Card model instance with sensible defaults."""
    defaults = dict(
        id="test-card-1",
        name="Pikachu",
        number="25",
        set_id="base1",
        set_name="Base Set",
        set_series="Base",
        set_printed_total=102,
        rarity="Common",
        supertype="Pokémon",
        subtypes=["Basic"],
        hp="60",
        types=["Lightning"],
        artist="Mitsuhiro Arita",
        image_url_small="https://images.pokemontcg.io/base1/25.png",
        image_url_large="https://images.pokemontcg.io/base1/25_hires.png",
        language="en",
    )
    defaults.update(overrides)
    return Card(**defaults)


def _make_settings(**overrides) -> EbayExportSettings:
    """Create an EbayExportSettings instance with defaults."""
    defaults = dict(round_to_99=False)
    defaults.update(overrides)
    return EbayExportSettings(**defaults)


def _make_ebay_listing(**overrides) -> EbayListing:
    """Create an EbayListing instance with defaults."""
    defaults = dict(
        title="Pikachu Base Set NM",
        price=12.99,
        condition="Near Mint or Better",
        item_url="https://www.ebay.com/itm/123",
    )
    defaults.update(overrides)
    return EbayListing(**defaults)


def _make_listing_item(**overrides) -> EbayListingItem:
    """Create an EbayListingItem instance with defaults."""
    card = overrides.pop("card", None) or _make_card()
    defaults = dict(
        card=card,
        condition="NM",
        finish="Normal",
        quantity=1,
    )
    defaults.update(overrides)
    return EbayListingItem(**defaults)


@pytest.fixture
def card_factory():
    """Factory fixture for Card model instances."""
    return _make_card


@pytest.fixture
def settings_factory():
    """Factory fixture for EbayExportSettings instances."""
    return _make_settings


@pytest.fixture
def ebay_listing_factory():
    """Factory fixture for EbayListing instances."""
    return _make_ebay_listing


@pytest.fixture
def listing_item_factory():
    """Factory fixture for EbayListingItem instances."""
    return _make_listing_item


@pytest.fixture
def app_client():
    """FastAPI TestClient with lifespan disabled (no real card DB needed)."""
    from fastapi.testclient import TestClient

    from app.main import app

    # Patch lifespan-dependent singletons
    with patch("app.routers.identify.CardIdentifier") as mock_ci:
        mock_instance = MagicMock()
        mock_ci.get_instance.return_value = mock_instance
        with TestClient(app, raise_server_exceptions=False) as client:
            client._mock_identifier = mock_instance
            yield client


@pytest.fixture
def inventory_db_path(tmp_path):
    """Provide an isolated inventory DB for tests.

    Patches ``INVENTORY_DB_PATH`` so ``init_inventory_db()`` and all
    CRUD helpers write to a temp directory instead of ``data/``.
    """
    db_path = tmp_path / "inventory.db"
    with patch("app.db.inventory_db.connection.INVENTORY_DB_PATH", db_path):
        from app.db.inventory_db import init_inventory_db

        init_inventory_db()
        yield db_path


@pytest.fixture
def cardkingdom_card_db(mem_db):
    """In-memory catalog with two Magic printings and one Pokemon card.

    Shared by the Card Kingdom offer and sell tests; the plain helpers that go
    with it live in tests/cardkingdom_helpers.py.
    """
    from unittest.mock import patch

    from tests.cardkingdom_helpers import CARDS, KeepOpenConnection

    for card_id, name, number, set_id, set_name, language, game, scryfall_id, market in CARDS:
        prices = json.dumps({"Non-Foil": {"market": market}, "Foil": {"market": market * 4}})
        mem_db.execute(
            """INSERT INTO cards (id, name, number, set_id, set_name, language, game,
                                  scryfall_id, tcgplayer_price_market, tcgplayer_prices_json,
                                  collector_number_raw)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (card_id, name, number, set_id, set_name, language, game, scryfall_id, market, prices, number),
        )
    mem_db.commit()

    # get_connection()'s callers close the handle; keep the in-memory DB alive.
    with patch("app.services.cardkingdom_offers.get_card_connection", lambda: KeepOpenConnection(mem_db)):
        yield mem_db


@pytest.fixture
def tcgplayer_db_path(tmp_path):
    """Provide an isolated TCGPlayer inventory DB for tests."""
    db_path = tmp_path / "tcgplayer_inventory.db"
    with patch("app.db.tcgplayer_db.TCGPLAYER_DB_PATH", db_path):
        from app.db.tcgplayer_db import init_tcgplayer_db

        init_tcgplayer_db()
        yield db_path


@pytest.fixture
def mock_ebay_connected():
    """Patch eBay auth to appear connected with a valid token."""
    auth_status = {
        "connected": True,
        "sandbox": True,
        "username": "testuser",
        "expires_at": "2099-01-01T00:00:00Z",
        "token_lifetime": 7200,
        "expires_in_seconds": 7200,
        "has_refresh_token": True,
    }
    with (
        patch("app.services.ebay_auth.get_auth_status", return_value=auth_status),
        # app.routers.export does `from app.services.ebay_auth import get_auth_status`,
        # so its module-local reference must be patched separately. Locally a real
        # persisted eBay token hides this; in CI there is none.
        patch("app.routers.export.get_auth_status", return_value=auth_status),
        patch("app.services.ebay_auth.get_user_token", return_value="fake-token"),
    ):
        yield
