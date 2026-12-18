import sqlite3

from scripts import pull_new_sets
from scripts.cardbuild.normalize import _clean_product_name


def _product(pid: int, name: str, number: str) -> dict:
    return {
        "productId": pid,
        "name": name,
        "url": f"https://www.tcgplayer.com/product/{pid}/x",
        "extendedData": [{"name": "Number", "value": number}],
    }


def test_pin_collision_products_pins_each_shared_number_to_its_own_product(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE cards (id TEXT, name TEXT, number TEXT, set_id TEXT, set_name TEXT, "
        "language TEXT, tcgplayer_url TEXT)"
    )
    rows = [
        ("me55c-106", "Shining Celebi", "106"),
        ("me55c-106m", "M Gardevoir-EX", "106"),
        ("me55c-106p", "Palkia LV.X", "106"),
        ("me55c-4", "Charizard", "4"),
    ]
    conn.executemany(
        "INSERT INTO cards VALUES (?, ?, ?, 'me55c', '30th Celebration: Classic Collection', 'en', NULL)", rows
    )
    products = [
        _product(716205, "Shining Celebi", "106/105"),
        _product(716204, "M Gardevoir EX", "106/160"),
        _product(716203, "Palkia LV.X", "106/106"),
        _product(714372, "Charizard", "4/102"),
    ]
    monkeypatch.setattr(pull_new_sets, "find_group_id", lambda *_: 24837)
    monkeypatch.setattr(pull_new_sets, "fetch_group_products", lambda *_: products)

    pull_new_sets.pin_collision_products(conn, {"me55c"})

    urls = dict(conn.execute("SELECT id, tcgplayer_url FROM cards").fetchall())
    assert "/716205/" in urls["me55c-106"]
    assert "/716204/" in urls["me55c-106m"]
    assert "/716203/" in urls["me55c-106p"]
    assert urls["me55c-4"] is None  # unique number: the number index already resolves it


def test_clean_product_name_strips_rgb_suffix_but_keeps_bracket_names():
    assert _clean_product_name("Mew - R/RGB", "R") == "Mew"
    assert _clean_product_name("Lapras - 131/128", "131") == "Lapras"
    assert _clean_product_name("Unown [A]", "1") == "Unown [A]"
    assert _clean_product_name("Basic Darkness Energy - 015 (30th Celebration)", "015") == "Basic Darkness Energy"
