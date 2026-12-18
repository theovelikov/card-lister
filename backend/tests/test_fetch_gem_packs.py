"""Unit tests for the Gem Pack seeder's number, id, and artwork invariants.

No network: the mik roster is faked, since what is under test is how the seeder
reasons about a roster, not the API.
"""

from scripts.cardbuild.mik import MikCard, printed_number, series_sizes
from scripts.fetch_gem_packs import HASH_COLUMNS, assign_stable_ids, repoint_image


def _roster(*specs: tuple[str, int]) -> list[MikCard]:
    """Build a roster from (sub-series prefix, size) pairs, e.g. ("07", 7)."""
    return [
        MikCard(
            card_index=f"{prefix}{i:02d}",
            name_zh="占位",
            rarity="●",
            card_type="Pokemon",
            subtypes=("Basic",),
            yoren_code=None,
            name_en=None,
        )
        for prefix, size in specs
        for i in range(1, size + 1)
    ]


def _insert(conn, card_id: str, number: str, **overrides) -> None:
    row = {
        "id": card_id,
        "name": "Relicanth",
        "number": number,
        "set_id": "CBB4C",
        "set_name": "Gem Pack Vol. 4",
        "language": "ch",
        "image_url_small": "https://example.test/old.png",
        "image_url_large": "https://example.test/old.png",
        **{col: "ffffffffffffffff" for col in HASH_COLUMNS},
        **overrides,
    }
    conn.execute(
        f"INSERT INTO cards ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
        list(row.values()),
    )
    conn.commit()


def test_printed_number_derives_the_series_denominator():
    roster = _roster(("07", 7), ("10", 4), ("18", 6))
    sizes = series_sizes(roster)

    assert printed_number("0702", sizes) == "0702/07"
    assert printed_number("1001", sizes) == "1001/04"
    assert printed_number("1801", sizes) == "1801/06"


def test_assign_stable_ids_reuses_the_db_id_and_allocates_for_new_numbers(mem_db):
    _insert(mem_db, "ch-CBB4C-044", "0702/07")
    _insert(mem_db, "ch-CBB4C-196", "2807/07")

    roster = [{"number": "0702/07"}, {"number": "2808/07"}]
    allocated = assign_stable_ids(mem_db, "CBB4C", roster)

    assert roster[0]["id"] == "ch-CBB4C-044"
    assert roster[1]["id"] == "ch-CBB4C-197"
    assert allocated == [("2808/07", "ch-CBB4C-197")]


def test_repoint_clears_hashes_and_cached_png_only_when_the_url_moves(mem_db, tmp_path):
    _insert(mem_db, "ch-CBB4C-044", "0702/07")
    png = tmp_path / "ch-CBB4C-044.png"
    png.write_bytes(b"stale art")

    assert repoint_image(mem_db, "ch-CBB4C-044", "https://example.test/old.png", tmp_path) is False
    assert png.exists()
    row = mem_db.execute("SELECT * FROM cards WHERE id = 'ch-CBB4C-044'").fetchone()
    assert all(row[col] == "ffffffffffffffff" for col in HASH_COLUMNS)

    assert repoint_image(mem_db, "ch-CBB4C-044", "https://example.test/new.png", tmp_path) is True
    assert not png.exists()
    row = mem_db.execute("SELECT * FROM cards WHERE id = 'ch-CBB4C-044'").fetchone()
    assert all(row[col] is None for col in HASH_COLUMNS)
    assert row["image_url_large"] == "https://example.test/new.png"
    assert row["image_url_small"] == "https://example.test/new.png"
