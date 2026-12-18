"""Removal-CSV submission handshake: the extension confirms the Seller Portal
accepted a removal, and confirmed CSVs stop being offered."""

from app.db.tcgplayer_db import (
    get_latest_removal_csv,
    mark_removal_csv_submitted,
    save_removal_csv,
)


def test_latest_skips_submitted(tcgplayer_db_path):
    first = save_removal_csv("csv-a", label="first")
    second = save_removal_csv("csv-b", label="second")

    latest = get_latest_removal_csv()
    assert latest["id"] == second

    assert mark_removal_csv_submitted(second) is True
    latest = get_latest_removal_csv()
    assert latest["id"] == first

    assert mark_removal_csv_submitted(first) is True
    assert get_latest_removal_csv() is None
    # still retrievable for audit when unsubmitted_only is off
    assert get_latest_removal_csv(unsubmitted_only=False)["id"] == second


def test_mark_submitted_idempotent_and_missing(tcgplayer_db_path):
    csv_id = save_removal_csv("csv-a")
    assert mark_removal_csv_submitted(csv_id) is True
    assert mark_removal_csv_submitted(csv_id) is False  # already confirmed
    assert mark_removal_csv_submitted(99999) is False  # unknown id
    record = get_latest_removal_csv(unsubmitted_only=False)
    assert record["submitted_at"] is not None


def test_endpoints(app_client, tcgplayer_db_path):
    csv_id = save_removal_csv("h1,h2\n1,2\n", label="Removed 2 cards")

    resp = app_client.get("/api/tcgplayer/removal-csv/latest")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == csv_id
    assert body["csv"].startswith("h1,h2")

    resp = app_client.post(f"/api/tcgplayer/removal-csv/{csv_id}/submitted")
    assert resp.status_code == 200

    # consumed: no longer offered, and re-confirming 404s
    assert app_client.get("/api/tcgplayer/removal-csv/latest").status_code == 404
    assert app_client.post(f"/api/tcgplayer/removal-csv/{csv_id}/submitted").status_code == 404
