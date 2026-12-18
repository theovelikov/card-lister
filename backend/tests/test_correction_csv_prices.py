"""Correction/removal CSV must carry a marketplace price on every row —
the Seller Portal rejects rows with a blank "TCG Marketplace Price"."""

import csv
import io
from unittest.mock import patch

from app.services import tcgplayer_export
from app.services.tcgplayer_export import generate_correction_csv


def _fake_sku_db(by_id):
    class _DB:
        pass

    db = _DB()
    db.by_id = by_id
    return db


def _rows(csv_text):
    return list(csv.DictReader(io.StringIO(csv_text)))


def _patched_dbs(en_by_id, ja_by_id=None):
    dbs = {"en": _fake_sku_db(en_by_id), "ja": _fake_sku_db(ja_by_id or {})}
    return patch.object(tcgplayer_export, "_get_sku_db", side_effect=lambda lang: dbs[lang])


def test_removal_row_uses_listing_price_first():
    catalog = {"S1": {"TCGplayer Id": "S1", "TCG Market Price": "0.23", "TCG Low Price": "0.01"}}
    with _patched_dbs(catalog):
        out = generate_correction_csv(
            [{"old_sku_id": "S1", "quantity": 2}],
            listing_prices={"S1": 1.99},
        )
    rows = _rows(out)
    assert rows[0]["TCG Marketplace Price"] == "1.99"
    assert rows[0]["Add to Quantity"] == "-2"


def test_removal_row_falls_back_to_catalog_prices():
    catalog = {
        "S1": {"TCGplayer Id": "S1", "TCG Marketplace Price": "0.50", "TCG Market Price": "0.23"},
        "S2": {"TCGplayer Id": "S2", "TCG Market Price": "0.23", "TCG Low Price": "0.01"},
        "S3": {"TCGplayer Id": "S3", "TCG Low Price": "0.05"},
        "S4": {"TCGplayer Id": "S4"},
    }
    with _patched_dbs(catalog):
        out = generate_correction_csv([{"old_sku_id": sku, "quantity": 1} for sku in ("S1", "S2", "S3", "S4")])
    prices = {r["TCGplayer Id"]: r["TCG Marketplace Price"] for r in _rows(out)}
    assert prices == {"S1": "0.50", "S2": "0.23", "S3": "0.05", "S4": "0.01"}


def test_sku_missing_from_language_catalog_uses_other_catalog():
    ja_catalog = {"JA1": {"TCGplayer Id": "JA1", "TCG Market Price": "0.30"}}
    with _patched_dbs({}, ja_catalog):
        out = generate_correction_csv([{"old_sku_id": "JA1", "quantity": 1}])
    rows = _rows(out)
    assert len(rows) == 1
    assert rows[0]["TCG Marketplace Price"] == "0.30"


def test_correction_pair_prices_both_rows():
    catalog = {
        "OLD": {"TCGplayer Id": "OLD", "TCG Market Price": "0.10"},
        "NEW": {"TCGplayer Id": "NEW", "TCG Market Price": "0.20"},
    }
    with _patched_dbs(catalog):
        out = generate_correction_csv([{"old_sku_id": "OLD", "new_sku_id": "NEW", "quantity": 3}])
    rows = _rows(out)
    by_sku = {r["TCGplayer Id"]: r for r in rows}
    assert by_sku["OLD"]["Add to Quantity"] == "-3"
    assert by_sku["OLD"]["TCG Marketplace Price"] == "0.10"
    assert by_sku["NEW"]["Add to Quantity"] == "3"
    assert by_sku["NEW"]["TCG Marketplace Price"] == "0.20"
