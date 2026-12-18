import csv
import io

import pytest

from app.services.cardkingdom_export import MAX_CARDS, MAX_ROWS, export_csv
from tests.conftest import _make_card, _make_listing_item


def _mtg_card(**overrides):
    defaults = {
        "id": "mtg-neo-1-en",
        "name": "Shivan, Devastator",
        "name_en": "Shivan, Devastator",
        "number": "143",
        "set_id": "dmu",
        "set_name": "Dominaria United",
        "game": "mtg",
        "language": "en",
    }
    defaults.update(overrides)
    return _make_card(**defaults)


def _rows(items):
    return list(csv.DictReader(io.StringIO(export_csv(items)), fieldnames=["Title", "Edition", "Foil", "Qty"]))


@pytest.mark.parametrize("finish", ["Foil", "Etched"])
def test_foil_and_etched_export_as_foil(finish):
    rows = _rows([_make_listing_item(card=_mtg_card(), finish=finish)])
    assert rows[0]["Foil"] == "TRUE"


def _dfc_card(**overrides):
    defaults = {
        "id": "mtg-soi-49-en",
        "name": "Aberrant Researcher",
        "name_en": "Aberrant Researcher",
        "set_name": "Shadows Over Innistrad",
        "layout": "transform",
        "physical_name": "Aberrant Researcher // Perfected Form",
        "face_names": ["Aberrant Researcher", "Perfected Form"],
    }
    defaults.update(overrides)
    return _mtg_card(**defaults)


def test_double_faced_card_exports_front_face_name():
    # Card Kingdom carries DFCs but catalogs them by their front face, so the
    # combined name we list on eBay would miss their entry entirely.
    rows = _rows([_make_listing_item(card=_dfc_card())])
    assert rows[0]["Title"] == "Aberrant Researcher"


def test_double_faced_back_row_also_exports_front_face_name():
    back = _dfc_card(id="mtg-soi-49-en-b", name="Perfected Form", name_en="Perfected Form")
    rows = _rows([_make_listing_item(card=back)])
    assert rows[0]["Title"] == "Aberrant Researcher"


def test_double_faced_token_keeps_its_combined_product_name():
    # Token pairs come from TCGCSV, whose product name IS the combined form.
    token = _mtg_card(
        layout="double_faced_token",
        physical_name="Snake // Zombie Double-Sided Token",
        face_names=["Snake", "Zombie"],
    )
    rows = _rows([_make_listing_item(card=token)])
    assert rows[0]["Title"] == "Snake // Zombie Double-Sided Token"


def test_combines_same_printing_but_keeps_distinct_printings_separate():
    first = _mtg_card(id="printing-1")
    alternate = _mtg_card(id="printing-2", number="301")
    rows = _rows(
        [
            _make_listing_item(card=first, quantity=2),
            _make_listing_item(card=first, quantity=3),
            _make_listing_item(card=alternate, quantity=1),
        ]
    )

    assert [row["Qty"] for row in rows] == ["5", "1"]


def test_skips_non_english_cards_without_failing_the_export():
    # One Japanese card in a stack must not cost the rest of it their export.
    rows = _rows(
        [
            _make_listing_item(card=_mtg_card(language="ja")),
            _make_listing_item(card=_mtg_card(id="printing-en")),
        ]
    )
    assert [row["Qty"] for row in rows] == ["1"]


def test_item_language_override_skips_the_card():
    item = _make_listing_item(card=_mtg_card(), language="de")
    with pytest.raises(ValueError, match="all 1 of these are foreign"):
        export_csv([item])


def test_rejects_more_than_row_limit():
    items = [_make_listing_item(card=_mtg_card(id=f"printing-{index}")) for index in range(MAX_ROWS + 1)]
    with pytest.raises(ValueError, match=f"at most {MAX_ROWS} rows"):
        export_csv(items)


def test_rejects_more_than_card_limit():
    item = _make_listing_item(card=_mtg_card(), quantity=MAX_CARDS + 1)
    with pytest.raises(ValueError, match=f"at most {MAX_CARDS} cards"):
        export_csv([item])


def test_route_returns_csv_and_validation_errors(app_client):
    item = _make_listing_item(card=_mtg_card())
    response = app_client.post("/api/export/cardkingdom/csv", json={"items": [item.model_dump(mode="json")]})
    assert response.status_code == 200
    assert response.headers["content-disposition"] == "attachment; filename=cardkingdom_mtg_buylist.csv"
    assert response.text.startswith('"Shivan, Devastator",Dominaria United,FALSE,1')

    bad_item = _make_listing_item()
    response = app_client.post("/api/export/cardkingdom/csv", json={"items": [bad_item.model_dump(mode="json")]})
    assert response.status_code == 400
    assert "only supports Magic" in response.json()["detail"]
