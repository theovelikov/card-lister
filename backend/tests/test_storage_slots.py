"""Slot numbering for follow-up drops into an already-scanned subfolder.

Regression cover for Box5-28: a second drop restarted its numbering over slots
1..153 that were already published, so three cards were refused at publish time
for occupying a slot another live listing owned.
"""

from app.services.storage_slots import next_offset, storage_slot


def _card(label: str | None, position: int | None) -> dict:
    if label is None:
        return {"id": "c"}
    return {"id": "c", "storage": {"locationLabel": label, "position": position}}


class TestNextOffset:
    def test_empty_session_starts_at_slot_one(self):
        assert storage_slot("Box5-28", next_offset([], "Box5-28"))["position"] == 1

    def test_continues_past_the_highest_slot_handed_out(self):
        existing = [_card("Box5-28", n) for n in range(1, 154)]
        assert storage_slot("Box5-28", next_offset(existing, "Box5-28"))["position"] == 154

    def test_deleted_cards_do_not_free_their_numbers(self):
        # Reviewing away card #150 must not let the next drop re-mint 150 -- that
        # number may already be a published listing's SKU.
        existing = [_card("Box5-28", n) for n in range(1, 154) if n != 150]
        assert next_offset(existing, "Box5-28") == 153

    def test_ignores_slots_belonging_to_other_labels(self):
        existing = [_card("Box8-13", 400), _card("Box5-28", 12)]
        assert next_offset(existing, "Box5-28") == 12

    def test_tolerates_cards_with_no_slot(self):
        existing = [_card(None, None), _card("Box5-28", None), _card("Box5-28", 7)]
        assert next_offset(existing, "Box5-28") == 7
