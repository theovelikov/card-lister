"""Durable in-app notifications with best-effort Web Push delivery."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import threading
from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from app.config import settings
from app.db.inventory_db import get_inventory_db
from app.db.settings_db import get_setting, save_setting

logger = logging.getLogger(__name__)

_SENT_KEY = "notifications_last_sent"
_LEGACY_SENT_KEY = "telegram_alerts_last_sent"
_VAPID_PRIVATE_KEY = "web_push_vapid_private_key"
_VAPID_PUBLIC_KEY = "web_push_vapid_public_key"
_vapid_lock = threading.Lock()


def get_vapid_keys() -> tuple[str, str]:
    """Return the persisted private PEM and browser-ready public key."""
    private_key = get_setting(_VAPID_PRIVATE_KEY)
    public_key = get_setting(_VAPID_PUBLIC_KEY)
    if private_key and public_key:
        return private_key, public_key

    with _vapid_lock:
        private_key = get_setting(_VAPID_PRIVATE_KEY)
        public_key = get_setting(_VAPID_PUBLIC_KEY)
        if private_key and public_key:
            return private_key, public_key

        vapid = Vapid()
        vapid.generate_keys()
        private_key = vapid.private_pem().decode("ascii")
        raw_public_key = vapid.public_key.public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        public_key = base64.urlsafe_b64encode(raw_public_key).rstrip(b"=").decode("ascii")
        save_setting(_VAPID_PRIVATE_KEY, private_key)
        save_setting(_VAPID_PUBLIC_KEY, public_key)
        return private_key, public_key


def list_notifications(limit: int) -> dict:
    with get_inventory_db() as conn:
        rows = conn.execute(
            "SELECT id, key, level, title, body, created_at, read_at "
            "FROM notifications ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        unread = conn.execute("SELECT COUNT(*) AS count FROM notifications WHERE read_at IS NULL").fetchone()
    return {"notifications": [dict(row) for row in rows], "unread_count": int(unread["count"])}


def mark_notification_read(notification_id: int) -> bool:
    with get_inventory_db() as conn:
        result = conn.execute(
            "UPDATE notifications SET read_at = COALESCE(read_at, ?) WHERE id = ?",
            (datetime.now(UTC).isoformat(), notification_id),
        )
        return result.rowcount > 0


def mark_all_notifications_read() -> int:
    with get_inventory_db() as conn:
        result = conn.execute(
            "UPDATE notifications SET read_at = ? WHERE read_at IS NULL",
            (datetime.now(UTC).isoformat(),),
        )
        return result.rowcount


def upsert_subscription(endpoint: str, p256dh: str, auth: str, user_agent: str | None) -> None:
    now = datetime.now(UTC).isoformat()
    with get_inventory_db() as conn:
        conn.execute(
            "INSERT INTO push_subscriptions (endpoint, p256dh, auth, user_agent, created_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(endpoint) DO UPDATE SET "
            "p256dh = excluded.p256dh, auth = excluded.auth, user_agent = excluded.user_agent",
            (endpoint, p256dh, auth, user_agent, now),
        )


def delete_subscription(endpoint: str) -> bool:
    with get_inventory_db() as conn:
        return conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,)).rowcount > 0


def _subscriptions() -> list[dict]:
    with get_inventory_db() as conn:
        return [dict(row) for row in conn.execute("SELECT endpoint, p256dh, auth FROM push_subscriptions").fetchall()]


def _mark_push_success(endpoint: str) -> None:
    with get_inventory_db() as conn:
        conn.execute(
            "UPDATE push_subscriptions SET last_success_at = ? WHERE endpoint = ?",
            (datetime.now(UTC).isoformat(), endpoint),
        )


def _insert_if_due(
    key: str,
    level: str,
    title: str,
    body: str,
    now: datetime,
    cooldown_hours: float,
) -> int | None:
    """Atomically apply the cooldown and create its notification row."""
    with get_inventory_db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (_SENT_KEY,)).fetchone()
        if row is None:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (_LEGACY_SENT_KEY,)).fetchone()
        try:
            value = json.loads(row["value"] if row else "{}")
            sent = value if isinstance(value, dict) else {}
        except (ValueError, TypeError):
            sent = {}
        last = sent.get(key)
        if cooldown_hours > 0 and last:
            try:
                if now - datetime.fromisoformat(last) < timedelta(hours=cooldown_hours):
                    return None
            except (ValueError, TypeError):
                pass

        cursor = conn.execute(
            "INSERT INTO notifications (key, level, title, body, created_at) VALUES (?, ?, ?, ?, ?)",
            (key, level, title, body, now.isoformat()),
        )
        sent[key] = now.isoformat()
        conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (_SENT_KEY, json.dumps(sent), now.isoformat()),
        )
        return int(cursor.lastrowid)


def _push_one(subscription: dict, payload: str, private_key: str) -> None:
    endpoint = subscription["endpoint"]
    try:
        webpush(
            subscription_info={
                "endpoint": endpoint,
                "keys": {"p256dh": subscription["p256dh"], "auth": subscription["auth"]},
            },
            data=payload,
            vapid_private_key=Vapid.from_pem(private_key.encode("ascii")),
            vapid_claims={"sub": settings.vapid_subject},
            ttl=3600,
            timeout=10,
        )
        _mark_push_success(endpoint)
    except WebPushException as exc:
        status = exc.status_code
        if status in {404, 410}:
            delete_subscription(endpoint)
        else:
            logger.warning("Web Push failed for %s: %s", endpoint, exc)
    except Exception:
        logger.exception("Web Push failed for %s", endpoint)


async def send_alert(
    key: str,
    text: str,
    *,
    title: str = "Card Lister",
    level: str = "warning",
    cooldown_hours: float = 6.0,
) -> bool:
    """Store and push an alert unless its key is inside the cooldown window."""
    now = datetime.now(UTC)
    try:
        notification_id = await asyncio.to_thread(
            _insert_if_due,
            key,
            level,
            title,
            text,
            now,
            cooldown_hours,
        )
        if notification_id is None:
            return False

        subscriptions = await asyncio.to_thread(_subscriptions)
        if subscriptions:
            private_key, _ = await asyncio.to_thread(get_vapid_keys)
            payload = json.dumps(
                {"title": title, "body": text, "url": "/notifications", "tag": key, "id": notification_id}
            )
            await asyncio.gather(
                *(asyncio.to_thread(_push_one, subscription, payload, private_key) for subscription in subscriptions)
            )
        return True
    except Exception:
        logger.exception("Notification alert [%s] failed", key)
        return False
