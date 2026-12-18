"""Tests for app.services.tcgplayer_churn — section churn aggregation.

All value math is driven by an injected ``price_lookup`` (a plain dict's
``.get``) and a fixed ``now``, so these tests never touch the bundled SKU
catalog CSVs or the wall clock.
"""

from datetime import UTC, datetime
from unittest.mock import patch

from app.db.tcgplayer_db import add_location, get_db, mark_sold
from app.services.tcgplayer_churn import SCORE_WEIGHTS, compute_section_stats

NOW = datetime(2026, 7, 13, 12, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _set_created_at(row_id: int, value: str) -> None:
    """Overwrite created_at directly (add_location uses CURRENT_TIMESTAMP)."""
    with get_db() as conn:
        conn.execute("UPDATE tcgplayer_inventory SET created_at = ? WHERE id = ?", (value, row_id))


def _mark_shipped(row_id: int) -> None:
    with get_db() as conn:
        conn.execute("UPDATE tcgplayer_inventory SET status = 'shipped' WHERE id = ?", (row_id,))


def _section(result: dict, name: str) -> dict:
    for s in result["sections"]:
        if s["section"] == name:
            return s
    raise AssertionError(f"section {name!r} not in result: {[s['section'] for s in result['sections']]}")


# ---------------------------------------------------------------------------
# Section grouping
# ---------------------------------------------------------------------------


def test_section_grouping_distinct_and_malformed_skipped(tcgplayer_db_path):
    add_location(tcgplayer_sku_id="A", storage_location="tcg1-16-1")
    add_location(tcgplayer_sku_id="A", storage_location="tcg1-160-1")
    # One dash only — not a valid section, must be skipped.
    add_location(tcgplayer_sku_id="A", storage_location="tcg1-5")

    result = compute_section_stats(price_lookup={"A": 0.10}.get, now=NOW)

    names = {s["section"] for s in result["sections"]}
    assert names == {"tcg1-16", "tcg1-160"}
    assert result["summary"]["section_count"] == 2
    # The malformed row is excluded entirely (2 available, not 3).
    assert result["summary"]["total_available"] == 2


# ---------------------------------------------------------------------------
# Unpriced cards excluded from value math but counted
# ---------------------------------------------------------------------------


def test_unpriced_excluded_from_value_but_counted(tcgplayer_db_path):
    add_location(tcgplayer_sku_id="P1", storage_location="tcg1-1-1")
    add_location(tcgplayer_sku_id="P2", storage_location="tcg1-1-2")
    add_location(tcgplayer_sku_id="U", storage_location="tcg1-1-3")  # no price

    prices = {"P1": 0.50, "P2": 1.50}
    result = compute_section_stats(price_lookup=prices.get, now=NOW)
    section = _section(result, "tcg1-1")

    assert section["available"] == 3
    assert section["unpriced_count"] == 1
    # Value math uses only the two priced cards: (0.50 + 1.50) / 2 = 1.00.
    assert section["avg_price"] == 1.00
    assert section["median_price"] == 1.00
    assert section["total_value"] == 2.00


# ---------------------------------------------------------------------------
# Cheap count / pct against threshold (inclusive boundary)
# ---------------------------------------------------------------------------


def test_cheap_count_inclusive_of_threshold(tcgplayer_db_path):
    add_location(tcgplayer_sku_id="C1", storage_location="tcg1-2-1")
    add_location(tcgplayer_sku_id="C2", storage_location="tcg1-2-2")
    add_location(tcgplayer_sku_id="C3", storage_location="tcg1-2-3")

    prices = {"C1": 0.10, "C2": 0.25, "C3": 0.30}
    result = compute_section_stats(threshold=0.25, price_lookup=prices.get, now=NOW)
    section = _section(result, "tcg1-2")

    # price == threshold counts as cheap (<=), so C1 and C2 qualify.
    assert section["cheap_count"] == 2
    assert section["cheap_pct"] == round(2 / 3 * 100, 1)


# ---------------------------------------------------------------------------
# Sell-through includes shipped
# ---------------------------------------------------------------------------


def test_sell_through_includes_shipped(tcgplayer_db_path):
    add_location(tcgplayer_sku_id="S", storage_location="tcg1-3-1")  # available
    sold_id = add_location(tcgplayer_sku_id="S", storage_location="tcg1-3-2")
    shipped_id = add_location(tcgplayer_sku_id="S", storage_location="tcg1-3-3")
    mark_sold(sold_id)
    mark_sold(shipped_id)
    _mark_shipped(shipped_id)

    result = compute_section_stats(price_lookup={"S": 0.10}.get, now=NOW)
    section = _section(result, "tcg1-3")

    assert section["available"] == 1
    # Both the sold and the shipped row count toward "sold".
    assert section["sold"] == 2
    assert section["sell_through_pct"] == round(2 / 3 * 100, 1)


# ---------------------------------------------------------------------------
# Never-sold staleness falls back to oldest created_at
# ---------------------------------------------------------------------------


def test_never_sold_staleness_uses_oldest_created_at(tcgplayer_db_path):
    old_id = add_location(tcgplayer_sku_id="N", storage_location="tcg1-7-1")
    new_id = add_location(tcgplayer_sku_id="N", storage_location="tcg1-7-2")
    # Naive UTC timestamps, as SQLite CURRENT_TIMESTAMP would produce.
    _set_created_at(old_id, "2026-06-13 12:00:00")  # 30 days before NOW
    _set_created_at(new_id, "2026-07-03 12:00:00")  # 10 days before NOW

    result = compute_section_stats(price_lookup={"N": 0.10}.get, now=NOW)
    section = _section(result, "tcg1-7")

    assert section["days_since_last_sale"] is None
    assert section["age_days"] == 30.0
    # stale = min(30, 90) / 90 * 100 = 33.33...
    assert section["score_components"]["stale"] == round(30 / 90 * 100, 1)


# ---------------------------------------------------------------------------
# Hand-computed weighted churn score
# ---------------------------------------------------------------------------


def test_hand_computed_churn_score(tcgplayer_db_path):
    # 4 available cards priced $0.20 (all cheap) + 1 sold card 45 days ago.
    for slot in range(1, 5):
        add_location(tcgplayer_sku_id="H", storage_location=f"tcg2-1-{slot}")
    sold_id = add_location(tcgplayer_sku_id="H", storage_location="tcg2-1-5")
    mark_sold(sold_id)
    with get_db() as conn:
        conn.execute(
            "UPDATE tcgplayer_inventory SET sold_at = ? WHERE id = ?",
            ("2026-05-29T12:00:00+00:00", sold_id),  # 45 days before NOW
        )

    result = compute_section_stats(threshold=0.25, price_lookup={"H": 0.20}.get, now=NOW)
    section = _section(result, "tcg2-1")

    # Components:
    #   cheap        = 4/4 * 100                 = 100
    #   value        = (1 - 0.20/1.00) * 100     =  80
    #   stale        = min(45, 90)/90 * 100      =  50
    #   sell_through = (1 - 1/5) * 100           =  80
    assert section["score_components"] == {
        "cheap": 100.0,
        "value": 80.0,
        "stale": 50.0,
        "sell_through": 80.0,
    }
    assert section["avg_price"] == 0.20
    assert section["median_price"] == 0.20
    assert section["cheap_count"] == 4
    assert section["cheap_pct"] == 100.0
    assert section["sell_through_pct"] == 20.0
    assert section["days_since_last_sale"] == 45.0

    expected = round(100 * 0.40 + 80 * 0.25 + 50 * 0.20 + 80 * 0.15)  # = 82
    assert section["churn_score"] == expected
    assert expected == 82


# ---------------------------------------------------------------------------
# All-sold section scores 0
# ---------------------------------------------------------------------------


def test_all_sold_section_scores_zero(tcgplayer_db_path):
    id1 = add_location(tcgplayer_sku_id="Z", storage_location="tcg3-1-1")
    id2 = add_location(tcgplayer_sku_id="Z", storage_location="tcg3-1-2")
    mark_sold(id1)
    mark_sold(id2)

    result = compute_section_stats(price_lookup={"Z": 0.10}.get, now=NOW)
    section = _section(result, "tcg3-1")

    assert section["available"] == 0
    assert section["churn_score"] == 0
    assert section["score_components"] == {
        "cheap": 0.0,
        "value": 0.0,
        "stale": 0.0,
        "sell_through": 0.0,
    }
    # No priced available cards -> value fields are None.
    assert section["avg_price"] is None
    assert section["median_price"] is None
    assert section["cheap_pct"] is None
    assert section["sell_through_pct"] == 100.0


# ---------------------------------------------------------------------------
# Summary totals + sort order
# ---------------------------------------------------------------------------


def test_summary_totals_and_sort_order(tcgplayer_db_path):
    # Section tcg1-1: 2 priced (one cheap, one not) + 1 unpriced available.
    add_location(tcgplayer_sku_id="a", storage_location="tcg1-1-1")
    add_location(tcgplayer_sku_id="b", storage_location="tcg1-1-2")
    add_location(tcgplayer_sku_id="u", storage_location="tcg1-1-3")
    # Section tcg1-2: 1 priced cheap card.
    add_location(tcgplayer_sku_id="c", storage_location="tcg1-2-1")

    prices = {"a": 0.10, "b": 2.00, "c": 0.05}
    result = compute_section_stats(threshold=0.25, price_lookup=prices.get, now=NOW)

    summary = result["summary"]
    assert summary["section_count"] == 2
    assert summary["total_available"] == 4
    assert summary["total_value"] == round(0.10 + 2.00 + 0.05, 2)
    assert summary["cheap_available"] == 2  # a (0.10) and c (0.05)
    assert summary["unpriced_available"] == 1

    # Sections come back sorted by churn score descending.
    scores = [s["churn_score"] for s in result["sections"]]
    assert scores == sorted(scores, reverse=True)

    assert result["threshold"] == 0.25
    assert result["weights"] == SCORE_WEIGHTS
    assert result["generated_at"] == NOW.isoformat()


# ---------------------------------------------------------------------------
# Router endpoint wiring
# ---------------------------------------------------------------------------


def test_section_stats_endpoint(app_client):
    canned = {
        "threshold": 0.5,
        "generated_at": "2026-07-13T12:00:00+00:00",
        "weights": SCORE_WEIGHTS,
        "summary": {
            "section_count": 2,
            "total_available": 5,
            "total_value": 1.23,
            "cheap_available": 3,
            "unpriced_available": 0,
        },
        "sections": [
            {"section": "tcg1-1", "churn_score": 90},
            {"section": "tcg1-2", "churn_score": 10},
        ],
    }
    with patch("app.routers.tcgplayer.compute_section_stats", return_value=canned) as mock_compute:
        resp = app_client.get("/api/tcgplayer/inventory/section-stats?threshold=0.5")

    assert resp.status_code == 200
    body = resp.json()
    assert [s["churn_score"] for s in body["sections"]] == [90, 10]
    mock_compute.assert_called_once_with(0.5)
