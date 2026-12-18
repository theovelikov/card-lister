"""Tests for the Card Kingdom buylist queue (app.db.cardkingdom_queue_db)."""

from app.db import cardkingdom_queue_db as queue


def _item(**overrides):
    item = {
        "card": {"id": "mtg-dmu-143-en", "name": "Shivan, Devastator", "set_name": "Dominaria United"},
        "finish": "Non-Foil",
        "quantity": 1,
        "custom_label": "MTG1-9",
        "storage": {"locationLabel": "MTG1", "position": 9},
        "source_session_id": "session-a",
    }
    item.update(overrides)
    return item


def test_queues_a_card_with_the_fields_the_buylist_export_needs(inventory_db_path):
    queue.add_items([_item()])

    (row,) = queue.list_items()
    assert row["card_name"] == "Shivan, Devastator"
    assert row["edition"] == "Dominaria United"
    assert row["finish"] == "Non-Foil"
    assert row["storage_label"] == "MTG1 #9"
    assert row["session_id"] == "session-a"
    assert row["item"]["card"]["id"] == "mtg-dmu-143-en"


def test_requeueing_the_same_slot_updates_it_rather_than_duplicating(inventory_db_path):
    queue.add_items([_item()])
    result = queue.add_items([_item(quantity=3)])

    assert result == {"added": 0, "updated": 1, "total": 1}
    (row,) = queue.list_items()
    assert row["quantity"] == 3


def test_cards_without_a_storage_slot_key_on_their_sku(inventory_db_path):
    queue.add_items([_item(storage=None)])
    queue.add_items([_item(storage=None, quantity=2)])

    (row,) = queue.list_items()
    assert row["queue_key"] == "sku:MTG1-9"
    assert row["storage_label"] is None
    assert row["quantity"] == 2


def test_cards_with_neither_slot_nor_sku_key_on_the_card_itself(inventory_db_path):
    queue.add_items([_item(storage=None, custom_label=None)])

    (row,) = queue.list_items()
    assert row["queue_key"] == "card:session-a:mtg-dmu-143-en:Non-Foil"


def test_queued_rows_drop_the_base64_photos(inventory_db_path):
    queue.add_items(
        [_item(front_image_b64="data:image/jpeg;base64,AAAA", back_image_b64="data:image/jpeg;base64,BBBB")]
    )

    (row,) = queue.list_items()
    assert "front_image_b64" not in row["item"]
    assert "back_image_b64" not in row["item"]


def test_removing_nothing_is_a_no_op(inventory_db_path):
    queue.add_items([_item()])

    assert queue.remove_items([]) == 0
    assert queue.count() == 1


class TestQueueEndpoints:
    """The queue over HTTP — what the Review preflight and queue page call."""

    def test_add_list_remove_round_trip(self, app_client, inventory_db_path):
        payload = {"items": [_item(), _item(storage={"locationLabel": "MTG1", "position": 10})]}
        added = app_client.post("/api/export/cardkingdom/queue", json=payload)
        assert added.status_code == 200
        assert added.json()["total"] == 2

        listed = app_client.get("/api/export/cardkingdom/queue").json()
        assert listed["count"] == 2
        assert listed["total_quantity"] == 2
        assert [row["storage_label"] for row in listed["items"]] == ["MTG1 #9", "MTG1 #10"]

        removed = app_client.post("/api/export/cardkingdom/queue/remove", json={"keys": ["slot:MTG1#10"]})
        assert removed.json() == {"removed": 1, "count": 1}

        cleared = app_client.delete("/api/export/cardkingdom/queue")
        assert cleared.json() == {"removed": 1, "count": 0}
        assert app_client.get("/api/export/cardkingdom/queue").json()["items"] == []

    def test_queueing_nothing_is_rejected(self, app_client, inventory_db_path):
        assert app_client.post("/api/export/cardkingdom/queue", json={"items": []}).status_code == 400
