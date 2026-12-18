"""Tests for app.db.database (init_db, migrations, get_db, card_count)."""

from __future__ import annotations

import sqlite3
from unittest.mock import patch

import pytest

from app.db.database import _migrate_add_column, card_count, get_db, init_db

# ---------- init_db ----------


def test_init_db_creates_tables(tmp_path):
    test_db = tmp_path / "test.db"
    with patch("app.db.database.DB_PATH", test_db):
        init_db()

    conn = sqlite3.connect(str(test_db))
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    assert "cards" in tables
    assert "set_price_cache" in tables
    conn.close()


def test_init_db_creates_indexes(tmp_path):
    test_db = tmp_path / "test.db"
    with patch("app.db.database.DB_PATH", test_db):
        init_db()

    conn = sqlite3.connect(str(test_db))
    indexes = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()]
    assert "idx_cards_name" in indexes
    assert "idx_cards_number_set_name" in indexes
    assert "idx_cards_set_name" in indexes
    assert "idx_cards_name_en_set_name" in indexes
    assert "idx_cards_set_id" in indexes
    assert "idx_cards_phash" in indexes
    assert "idx_cards_language" in indexes
    conn.close()


def test_init_db_idempotent(tmp_path):
    test_db = tmp_path / "test.db"
    with patch("app.db.database.DB_PATH", test_db):
        init_db()
        # Insert a test row
        conn = sqlite3.connect(str(test_db))
        conn.execute(
            "INSERT INTO cards (id, name, number, set_id, set_name) "
            "VALUES ('test-1', 'Pikachu', '25', 'base1', 'Base Set')"
        )
        conn.commit()
        conn.close()

        # Run init_db again -- should NOT destroy existing data
        init_db()

    conn = sqlite3.connect(str(test_db))
    row = conn.execute("SELECT COUNT(*) FROM cards").fetchone()
    assert row[0] == 1
    conn.close()


def test_init_db_migration_columns(tmp_path):
    """init_db should add all migration columns (e.g. language, set_ptcgo_code)."""
    test_db = tmp_path / "test.db"
    with patch("app.db.database.DB_PATH", test_db):
        init_db()

    conn = sqlite3.connect(str(test_db))
    cols = {row[1] for row in conn.execute("PRAGMA table_info(cards)").fetchall()}
    assert "language" in cols
    assert "set_ptcgo_code" in cols
    assert "set_release_date" in cols
    assert "dhash" in cols
    assert "name_en" in cols
    assert "variant" in cols
    assert "set_symbol_url" in cols
    conn.close()


# ---------- _migrate_add_column ----------


def test_migrate_add_column_adds_new_column():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE test_table (id TEXT PRIMARY KEY, name TEXT)")

    _migrate_add_column(conn, "test_table", "new_col", "TEXT")

    cols = {row[1] for row in conn.execute("PRAGMA table_info(test_table)").fetchall()}
    assert "new_col" in cols
    conn.close()


def test_migrate_add_column_existing_is_noop():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE test_table (id TEXT PRIMARY KEY, name TEXT)")

    # Should not raise, even though 'name' already exists
    _migrate_add_column(conn, "test_table", "name", "TEXT")

    cols = [row[1] for row in conn.execute("PRAGMA table_info(test_table)").fetchall()]
    # name should still only appear once
    assert cols.count("name") == 1
    conn.close()


# ---------- get_db ----------


def test_get_db_commits(tmp_path):
    test_db = tmp_path / "test.db"
    with patch("app.db.database.DB_PATH", test_db):
        init_db()

        with get_db() as conn:
            conn.execute(
                "INSERT INTO cards (id, name, number, set_id, set_name) "
                "VALUES ('test-1', 'Pikachu', '25', 'base1', 'Base Set')"
            )

    # Data should be persisted after the context manager exits
    verify_conn = sqlite3.connect(str(test_db))
    row = verify_conn.execute("SELECT COUNT(*) FROM cards").fetchone()
    assert row[0] == 1
    verify_conn.close()


def test_get_db_rollback_on_error(tmp_path):
    test_db = tmp_path / "test.db"
    with patch("app.db.database.DB_PATH", test_db):
        init_db()

        with pytest.raises(ValueError), get_db() as conn:
            conn.execute(
                "INSERT INTO cards (id, name, number, set_id, set_name) "
                "VALUES ('test-1', 'Pikachu', '25', 'base1', 'Base Set')"
            )
            raise ValueError("Simulated error")

    # Data should NOT be persisted due to rollback
    verify_conn = sqlite3.connect(str(test_db))
    row = verify_conn.execute("SELECT COUNT(*) FROM cards").fetchone()
    assert row[0] == 0
    verify_conn.close()


# ---------- card_count ----------


def test_card_count_correct(tmp_path):
    test_db = tmp_path / "test.db"
    with patch("app.db.database.DB_PATH", test_db):
        init_db()

        with get_db() as conn:
            for i in range(5):
                conn.execute(
                    "INSERT INTO cards (id, name, number, set_id, set_name) "
                    f"VALUES ('test-{i}', 'Card{i}', '{i}', 'base1', 'Base Set')"
                )

        assert card_count() == 5


def test_card_count_empty(tmp_path):
    test_db = tmp_path / "test.db"
    with patch("app.db.database.DB_PATH", test_db):
        init_db()
        assert card_count() == 0
