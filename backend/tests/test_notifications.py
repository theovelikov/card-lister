"""Focused coverage for durable notification delivery semantics."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pywebpush import WebPushException

from app.db.inventory_db import get_inventory_db
from app.services import notifications


@pytest.mark.asyncio
async def test_alert_inserts_notification(inventory_db_path):
    assert await notifications.send_alert("guard-warning", "Credits are running low") is True

    with get_inventory_db() as conn:
        row = conn.execute("SELECT key, level, title, body, read_at FROM notifications").fetchone()

    assert dict(row) == {
        "key": "guard-warning",
        "level": "warning",
        "title": "Card Lister",
        "body": "Credits are running low",
        "read_at": None,
    }


@pytest.mark.asyncio
async def test_alert_suppresses_same_key_during_cooldown(inventory_db_path):
    assert await notifications.send_alert("same-key", "first") is True
    assert await notifications.send_alert("same-key", "second") is False

    with get_inventory_db() as conn:
        rows = conn.execute("SELECT body FROM notifications").fetchall()

    assert [row["body"] for row in rows] == ["first"]


@pytest.mark.asyncio
async def test_gone_push_subscription_is_pruned(inventory_db_path, monkeypatch):
    notifications.upsert_subscription("https://push.example/gone", "public-key", "auth-secret", "pytest")

    def gone(**kwargs):
        raise WebPushException("gone", response=SimpleNamespace(status_code=410, text="gone"))

    monkeypatch.setattr(notifications, "webpush", gone)

    assert await notifications.send_alert("delivery-test", "Try every device") is True
    with get_inventory_db() as conn:
        count = conn.execute("SELECT COUNT(*) AS count FROM push_subscriptions").fetchone()["count"]
    assert count == 0
