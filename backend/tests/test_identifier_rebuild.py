"""Regression tests for atomic CardIdentifier index rebuilds.

A non-atomic rebuild (clearing the live index in place) previously let a
concurrent identify() observe a half-built index and throw — freezing scanned
cards as status="error".  These tests pin the atomic-swap behaviour without
loading the real 60MB card DB (load_from_db is stubbed).
"""

from __future__ import annotations

from app.services.identification import CardIdentifier
from app.services.identification.hash_index import HashIndex


def test_rebuild_swaps_a_fresh_index_without_in_place_mutation(monkeypatch):
    """rebuild() keeps the same singleton but swaps in a brand-new, fully-built
    index object — it must NOT clear/mutate the old index in place (which is what
    an in-flight identify() could read mid-rebuild)."""

    def fake_load(self, excluded_set_ids=None):
        # Simulate a fresh build populating its own (new) collections.
        self.card_hashes = {"sentinel": id(self)}

    monkeypatch.setattr(HashIndex, "load_from_db", fake_load)

    CardIdentifier.reset()
    try:
        inst = CardIdentifier.get_instance()
        old_index = inst._index
        old_hashes = old_index.card_hashes

        inst2 = CardIdentifier.rebuild()

        assert inst2 is inst, "rebuild must reuse the singleton instance"
        assert inst2._index is not old_index, "rebuild must swap in a new index object"
        assert old_index.card_hashes is old_hashes, "old index must not be mutated in place"
    finally:
        CardIdentifier.reset()


def test_load_from_db_rebinds_collections_rather_than_clearing(monkeypatch):
    """load_from_db must rebind self.* to freshly-built dicts (so a reader holding
    the old dict never sees it emptied), not call .clear() on the live ones."""
    rows: list = []  # no rows → empty index, but the rebind still happens

    class _FakeConn:
        def execute(self, *_a, **_k):
            class _Cur:
                def fetchall(self_inner):
                    return rows

            return _Cur()

        def close(self):
            pass

    monkeypatch.setattr("app.services.identification.hash_index.get_connection", lambda: _FakeConn())

    idx = HashIndex()
    first_bk_trees = idx.bk_trees
    first_hashes = idx.card_hashes

    idx.load_from_db(excluded_set_ids=frozenset())

    assert idx.bk_trees is not first_bk_trees, "bk_trees must be rebound, not cleared in place"
    assert idx.card_hashes is not first_hashes, "card_hashes must be rebound, not cleared in place"
