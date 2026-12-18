import json
from unittest.mock import Mock, patch

from app.services import cardkingdom_buylist
from tests.conftest import _make_card, _make_listing_item


def _item(**overrides):
    card = _make_card(
        id="mtg-dmu-143-en",
        name="Shivan Devastator",
        number="143",
        collector_number_raw="143",
        set_id="dmu",
        set_name="Dominaria United",
        game="mtg",
        scryfall_id="printing-uuid",
    )
    return _make_listing_item(card=card, finish="Non-Foil", **overrides)


def _indexed(payload):
    """Wrap a raw pricelist payload the way _catalog() now returns it."""
    snapshot = cardkingdom_buylist.Snapshot(
        meta=payload["meta"], products=payload["data"], last_modified=None, fetched_at=0.0
    )
    return cardkingdom_buylist._build_catalog(snapshot)


def _catalog(qty=3):
    return {
        "meta": {"created_at": "2026-08-01 12:00:00"},
        "data": [
            {
                "id": 123,
                "scryfall_id": "printing-uuid",
                "name": "Shivan Devastator",
                "edition": "Dominaria United",
                "is_foil": "false",
                "price_buy": "2.50",
                "qty_buying": qty,
                "variation": "",
            }
        ],
    }


def test_exact_match_reports_price_and_available_quantity():
    with (
        patch.object(cardkingdom_buylist, "_catalog", return_value=_indexed(_catalog())),
        patch.object(cardkingdom_buylist, "_resolve_scryfall_cards", return_value={}),
    ):
        result = cardkingdom_buylist.validate([_item(quantity=2)])

    assert result["accepted_cards"] == 2
    assert result["estimated_total"] == 5
    assert result["results"][0]["status"] == "available"
    assert result["results"][0]["match_method"] == "scryfall_id"


def test_allocates_buying_limit_across_duplicate_items():
    with (
        patch.object(cardkingdom_buylist, "_catalog", return_value=_indexed(_catalog(qty=3))),
        patch.object(cardkingdom_buylist, "_resolve_scryfall_cards", return_value={}),
    ):
        result = cardkingdom_buylist.validate([_item(quantity=2), _item(quantity=2)])

    assert [row["accepted_quantity"] for row in result["results"]] == [2, 1]
    assert result["results"][1]["status"] == "partial"


def test_legacy_card_resolves_scryfall_id_from_the_card_db():
    """The local DB knows the printing UUID, so no Scryfall round trip happens."""
    item = _item()
    item.card.scryfall_id = None
    local = {("dmu", "143"): {"id": "printing-uuid", "name": "Shivan Devastator"}}

    with (
        patch.object(cardkingdom_buylist, "_resolve_from_card_db", return_value=local),
        patch("app.services.cardkingdom_buylist.requests.post") as post,
    ):
        resolved = cardkingdom_buylist._resolve_scryfall_cards([item])

    assert resolved == local
    post.assert_not_called()


def test_legacy_card_falls_back_to_scryfall_in_batches():
    item = _item()
    item.card.scryfall_id = None
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"data": [{"set": "dmu", "collector_number": "143", "id": "printing-uuid"}]}

    with (
        patch.object(cardkingdom_buylist, "_resolve_from_card_db", return_value={}),
        patch("app.services.cardkingdom_buylist.requests.post", return_value=response) as post,
    ):
        resolved = cardkingdom_buylist._resolve_scryfall_cards([item])

    assert resolved == {("dmu", "143"): {"id": "printing-uuid", "name": ""}}
    assert post.call_args.kwargs["json"]["identifiers"] == [{"set": "dmu", "collector_number": "143"}]


def test_card_db_resolution_reads_the_uuid_out_of_the_image_url():
    """Rows seeded before the scryfall_id column carry it in their image URL."""
    item = _item()
    item.card.scryfall_id = None
    row = {
        "id": "mtg-dmu-143-en",
        "name": "Shivan Devastator",
        "name_en": "Shivan Devastator",
        "scryfall_id": None,
        "image_url_large": ("https://cards.scryfall.io/large/front/1/f/1f5d274c-3a03-4f0d-97e8-7eef6508105d.jpg?123"),
        "image_url_small": None,
    }
    conn = Mock()
    conn.execute.return_value.fetchall.return_value = [row]

    with patch.object(cardkingdom_buylist, "get_connection", return_value=conn):
        resolved = cardkingdom_buylist._resolve_from_card_db([item])

    assert resolved == {("dmu", "143"): {"id": "1f5d274c-3a03-4f0d-97e8-7eef6508105d", "name": "Shivan Devastator"}}


def _pricelist_response(status_code=200, last_modified="Mon, 03 Aug 2026 23:54:47 GMT"):
    response = Mock()
    response.status_code = status_code
    response.headers = {"Last-Modified": last_modified}
    response.raise_for_status.return_value = None
    response.json.return_value = _catalog()
    return response


def test_catalog_reuses_the_disk_snapshot_after_a_restart(tmp_path):
    """A fresh process must not re-download the 67 MB pricelist."""
    with (
        patch.object(cardkingdom_buylist, "CACHE_PATH", tmp_path / "pricelist.json"),
        patch.object(cardkingdom_buylist, "_cache", None),
        patch("app.services.cardkingdom_buylist.requests.get", return_value=_pricelist_response()) as get,
    ):
        cardkingdom_buylist._catalog()
        assert get.call_count == 1

        # Same disk cache, empty in-process cache: the restart case.
        cardkingdom_buylist._cache = None
        catalog = cardkingdom_buylist._catalog()

    assert get.call_count == 1
    assert catalog.by_scryfall[("printing-uuid", False)]


def test_stale_snapshot_revalidates_conditionally(tmp_path):
    """Past the TTL we ask with If-Modified-Since; a 304 keeps the cached list."""
    cache_path = tmp_path / "pricelist.json"
    with (
        patch.object(cardkingdom_buylist, "CACHE_PATH", cache_path),
        patch.object(cardkingdom_buylist, "_cache", None),
        patch("app.services.cardkingdom_buylist.requests.get", return_value=_pricelist_response()),
    ):
        cardkingdom_buylist._catalog()

    with patch.object(cardkingdom_buylist, "CACHE_PATH", cache_path):
        stale = cardkingdom_buylist._load_snapshot()
        stale.fetched_at = 0.0
        cardkingdom_buylist._save_snapshot(stale)

        not_modified = _pricelist_response(status_code=304)
        not_modified.json.side_effect = AssertionError("a 304 body must not be parsed")
        with (
            patch.object(cardkingdom_buylist, "_cache", None),
            patch("app.services.cardkingdom_buylist.requests.get", return_value=not_modified) as get,
        ):
            catalog = cardkingdom_buylist._catalog()

    assert get.call_args.kwargs["headers"]["If-Modified-Since"] == "Mon, 03 Aug 2026 23:54:47 GMT"
    assert catalog.by_scryfall[("printing-uuid", False)]


def test_legacy_pickle_cache_is_deleted_without_being_loaded(tmp_path):
    cache_path = tmp_path / "cardkingdom_pricelist.json"
    legacy = tmp_path / "cardkingdom_pricelist.pkl"
    legacy.write_bytes(b"cos\nsystem\n(S'touch pwned'\ntR.")
    with (
        patch.object(cardkingdom_buylist, "CACHE_PATH", cache_path),
        patch("pickle.load", side_effect=AssertionError("pickle must never be loaded")),
    ):
        assert cardkingdom_buylist._load_snapshot() is None
    assert not legacy.exists()


def test_snapshot_cache_is_plain_json(tmp_path):
    cache_path = tmp_path / "cardkingdom_pricelist.json"
    snapshot = cardkingdom_buylist.Snapshot(
        meta={"created_at": "x"}, products=_catalog()["data"], last_modified="Mon", fetched_at=12.5
    )
    with patch.object(cardkingdom_buylist, "CACHE_PATH", cache_path):
        cardkingdom_buylist._save_snapshot(snapshot)
        assert json.loads(cache_path.read_text())["products"][0]["id"] == 123
        assert cardkingdom_buylist._load_snapshot() == snapshot
        cache_path.write_text("not json")
        assert cardkingdom_buylist._load_snapshot() is None


def test_multiple_products_for_same_printing_are_ambiguous():
    catalog = _catalog()
    catalog["data"].append({**catalog["data"][0], "id": 456, "variation": "Alternate Art"})
    with (
        patch.object(cardkingdom_buylist, "_catalog", return_value=_indexed(catalog)),
        patch.object(cardkingdom_buylist, "_resolve_scryfall_cards", return_value={}),
    ):
        result = cardkingdom_buylist.validate([_item()])

    assert result["accepted_cards"] == 0
    assert result["results"][0]["status"] == "ambiguous"


def test_double_sided_token_uses_exact_paired_product_name():
    item = _item()
    item.card.layout = "double_faced_token"
    item.card.name = "Dinosaur Token"
    item.card.name_en = "Dinosaur Token"
    catalog = _catalog(qty=10)
    catalog["data"] = [
        {**catalog["data"][0], "id": 1, "name": "Dinosaur Token // Dragon Token"},
        {**catalog["data"][0], "id": 2, "name": "Dinosaur Token // Soldier Token"},
    ]
    resolved = {("dmu", "143"): {"id": "printing-uuid", "name": "Dinosaur Token // Dragon Token"}}
    with (
        patch.object(cardkingdom_buylist, "_catalog", return_value=_indexed(catalog)),
        patch.object(cardkingdom_buylist, "_resolve_scryfall_cards", return_value=resolved),
    ):
        result = cardkingdom_buylist.validate([item])

    row = result["results"][0]
    assert row["status"] == "available"
    assert row["cardkingdom_name"] == "Dinosaur Token // Dragon Token"


def test_double_faced_card_name_fallback_uses_the_front_face():
    # Card Kingdom buys DFCs but catalogs them as "Aberrant Researcher", never
    # "Aberrant Researcher // Perfected Form" — and a back-face match must not
    # go looking for "Perfected Form" either.
    item = _item()
    item.card.layout = "transform"
    item.card.name = "Perfected Form"
    item.card.name_en = "Perfected Form"
    item.card.physical_name = "Aberrant Researcher // Perfected Form"
    item.card.face_names = ["Aberrant Researcher", "Perfected Form"]
    item.card.scryfall_id = None
    catalog = _catalog(qty=10)
    catalog["data"][0].update({"scryfall_id": None, "name": "Aberrant Researcher"})
    with (
        patch.object(cardkingdom_buylist, "_catalog", return_value=_indexed(catalog)),
        patch.object(cardkingdom_buylist, "_resolve_scryfall_cards", return_value={}),
    ):
        result = cardkingdom_buylist.validate([item])

    row = result["results"][0]
    assert row["status"] == "available"
    assert row["cardkingdom_name"] == "Aberrant Researcher"


def test_double_sided_token_does_not_match_a_buylisted_single_face():
    item = _item()
    item.card.layout = "double_faced_token"
    item.card.name = "Dinosaur Token"
    item.card.name_en = "Dinosaur Token"
    item.card.scryfall_id = None
    catalog = _catalog(qty=10)
    catalog["data"][0].update({"scryfall_id": "different-printing", "name": "Dinosaur Token"})
    resolved = {("dmu", "143"): {"id": "paired-printing", "name": "Dinosaur Token // Dragon Token"}}
    with (
        patch.object(cardkingdom_buylist, "_catalog", return_value=_indexed(catalog)),
        patch.object(cardkingdom_buylist, "_resolve_scryfall_cards", return_value=resolved),
    ):
        result = cardkingdom_buylist.validate([item])

    assert result["results"][0]["status"] == "unmatched"
    assert result["accepted_cards"] == 0


def test_non_english_printing_is_a_skip_not_a_failure():
    # Card Kingdom buys English only, so a Japanese copy has no product to look
    # up; it lands in the preflight's skipped tab instead of killing the run.
    with (
        patch.object(cardkingdom_buylist, "_catalog", return_value=_indexed(_catalog())),
        patch.object(cardkingdom_buylist, "_resolve_scryfall_cards", return_value={}),
    ):
        result = cardkingdom_buylist.validate([_item(language="ja"), _item(quantity=2)])

    assert [row["status"] for row in result["results"]] == ["non_english", "available"]
    assert result["accepted_cards"] == 2
