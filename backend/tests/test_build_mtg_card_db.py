"""Tests for the MTG card-DB builder (scripts/build_mtg_card_db.py).

Uses a committed Scryfall fixture — no network access.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.build_mtg_card_db import (
    _prices_payload,
    _safe_collector,
    _stream_objects_manual,
    build_rows,
    upsert_rows,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "mtg_scryfall_sample.json"


def _load_cards() -> list[dict]:
    return json.loads(FIXTURE.read_text())


def _by_name(cards: list[dict], name: str) -> dict:
    return next(c for c in cards if c["name"] == name)


class TestStreamingParser:
    def test_parses_fixture_array_chunked(self):
        raw = FIXTURE.read_bytes()
        # Feed in tiny chunks to exercise the incremental UTF-8 decoder and the
        # brace/string-state tracking across chunk boundaries.
        chunks = [raw[i : i + 5] for i in range(0, len(raw), 5)]
        out = list(_stream_objects_manual(iter(chunks)))
        assert len(out) == len(_load_cards())
        assert out == _load_cards()

    def test_handles_nested_and_escaped(self):
        arr = [{"a": {"b": '}{"', "c": [1, 2]}, "s": "star ★ and \\ slash"}, {"x": "y"}]
        raw = json.dumps(arr).encode("utf-8")
        chunks = [raw[i : i + 3] for i in range(0, len(raw), 3)]
        assert list(_stream_objects_manual(iter(chunks))) == arr


class TestSafeCollector:
    def test_star_suffix_distinct_from_plain(self):
        assert _safe_collector("1★") != _safe_collector("1")


class TestBuildRows:
    def test_single_face_id_convention(self):
        card = _by_name(_load_cards(), "Kor Outfitter")
        card = card if card["lang"] == "en" else _load_cards()[0]
        rows = build_rows(next(c for c in _load_cards() if c["id"] == "aaaa-1111"))
        assert len(rows) == 1
        r = rows[0]
        assert r["id"] == "mtg-zen-21-en"
        assert r["game"] == "mtg"
        assert r["set_id"] == "zen"
        assert r["number"] == "21"
        assert r["collector_number_raw"] == "21"
        assert r["language"] == "en"
        assert r["name_en"] == "Kor Outfitter"
        assert r["image_url_large"].endswith("zen21.jpg")

    def test_transform_indexes_both_faces(self):
        card = next(c for c in _load_cards() if c["id"] == "bbbb-2222")
        rows = build_rows(card)
        ids = {r["id"] for r in rows}
        assert ids == {"mtg-mid-50-en", "mtg-mid-50-en-b"}
        front = next(r for r in rows if r["id"] == "mtg-mid-50-en")
        back = next(r for r in rows if r["id"] == "mtg-mid-50-en-b")
        assert front["name"] == "Beloved Princess"
        assert back["name"] == "Cursed Beast"
        assert front["image_url_large"].endswith("mid50a.jpg")
        assert back["image_url_large"].endswith("mid50b.jpg")
        # Both faces share the card's collector number and prices.
        assert back["collector_number_raw"] == "50"
        assert front["number"] == back["number"] == "50"
        # ...and the physical product's combined name, so a scan of either side
        # lists and titles the same card ("Front // Back").
        assert front["physical_name"] == back["physical_name"] == "Beloved Princess // Cursed Beast"
        assert json.loads(front["face_names_json"]) == ["Beloved Princess", "Cursed Beast"]
        assert json.loads(back["face_names_json"]) == ["Beloved Princess", "Cursed Beast"]

    def test_art_series_gets_no_combined_name(self):
        # Both art-series faces carry the SAME name; joining them would produce
        # "Fell Beast's Shriek // Fell Beast's Shriek".
        card = json.loads(json.dumps(next(c for c in _load_cards() if c["id"] == "bbbb-2222")))
        card["layout"] = "art_series"
        card["name"] = "Beloved Princess"
        for face in card["card_faces"]:
            face["name"] = "Beloved Princess"
        rows = build_rows(card)
        assert len(rows) == 2
        assert all(r.get("physical_name") is None for r in rows)

    def test_double_faced_token_left_to_token_pairs(self):
        # mtg_token_pairs owns physical_name on these rows (TCGCSV product names).
        card = json.loads(json.dumps(next(c for c in _load_cards() if c["id"] == "bbbb-2222")))
        card["layout"] = "double_faced_token"
        rows = build_rows(card)
        assert len(rows) == 2
        assert all(r.get("physical_name") is None for r in rows)

    def test_face_type_lines_only_when_both_present(self):
        card = json.loads(json.dumps(next(c for c in _load_cards() if c["id"] == "bbbb-2222")))
        card["card_faces"][0]["type_line"] = "Creature — Human"
        rows = build_rows(card)
        assert all("face_type_lines_json" not in r for r in rows)
        card["card_faces"][1]["type_line"] = "Creature — Werewolf"
        rows = build_rows(card)
        assert all(json.loads(r["face_type_lines_json"]) == ["Creature — Human", "Creature — Werewolf"] for r in rows)

    def test_the_list_composite_number(self):
        card = next(c for c in _load_cards() if c["id"] == "cccc-3333")
        rows = build_rows(card)
        assert len(rows) == 1
        r = rows[0]
        assert r["id"] == "mtg-plst-DOM-207-en"
        assert r["collector_number_raw"] == "DOM-207"
        assert r["number"] == "DOM-207"

    def test_missing_image_flagged_bad(self):
        card = next(c for c in _load_cards() if c["id"] == "dddd-4444")
        rows = build_rows(card)
        assert len(rows) == 1
        r = rows[0]
        assert r["id"] == "mtg-zen-21-ja"
        assert r["language"] == "ja"
        assert r["bad_image"] is True  # image_status 'missing' → no download/hash
        assert r["name"] == "コーの装具役"  # printed (localized) name
        assert r["name_en"] == "Kor Outfitter"

    def test_missing_set_or_collector_returns_empty(self):
        assert build_rows({"set": "", "collector_number": "1", "lang": "en"}) == []
        assert build_rows({"set": "mid", "collector_number": "", "lang": "en"}) == []

    def test_stores_mtg_type_line(self):
        card = next(c for c in _load_cards() if c["id"] == "aaaa-1111").copy()
        card["type_line"] = "Creature — Kor Soldier"
        assert build_rows(card)[0]["type_line"] == "Creature — Kor Soldier"


class TestPricesPayload:
    def test_maps_usd_variants(self):
        card = next(c for c in _load_cards() if c["id"] == "aaaa-1111")
        subtypes, headline = _prices_payload(card)
        assert subtypes["Non-Foil"]["market"] == 0.13
        assert subtypes["Non-Foil"]["product_id"] == 33347
        assert subtypes["Foil"]["market"] == 1.69
        assert "Etched" not in subtypes
        assert headline == 0.13

    def test_etched_uses_etched_product_id(self):
        card = next(c for c in _load_cards() if c["id"] == "eeee-5555")
        subtypes, headline = _prices_payload(card)
        assert subtypes["Etched"]["market"] == 12.34
        assert subtypes["Etched"]["product_id"] == 700001
        assert "Non-Foil" not in subtypes
        assert headline == 12.34


class TestUpsert:
    def test_upsert_idempotent(self, mem_db):
        card = next(c for c in _load_cards() if c["id"] == "aaaa-1111")
        rows = build_rows(card)
        rows[0].update(phash="c1ecad726387abcd")

        upsert_rows(mem_db, rows)
        upsert_rows(mem_db, rows)  # re-run: ON CONFLICT, no duplicate

        got = mem_db.execute(
            "SELECT id, game, phash, tcgplayer_price_market FROM cards WHERE id=?", ("mtg-zen-21-en",)
        ).fetchall()
        assert len(got) == 1
        assert got[0]["game"] == "mtg"
        assert got[0]["phash"] == "c1ecad726387abcd"

    def test_upsert_preserves_hash_on_offline_rerun(self, mem_db):
        card = next(c for c in _load_cards() if c["id"] == "aaaa-1111")
        rows = build_rows(card)
        rows[0].update(phash="deadbeefdeadbeef")
        upsert_rows(mem_db, rows)

        # A re-run that couldn't download the image (no phash) must not wipe it.
        rows2 = build_rows(card)
        rows2[0]["phash"] = None
        upsert_rows(mem_db, rows2)

        row = mem_db.execute("SELECT phash FROM cards WHERE id=?", ("mtg-zen-21-en",)).fetchone()
        assert row["phash"] == "deadbeefdeadbeef"
