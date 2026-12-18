from __future__ import annotations

from collections import Counter

from app.config import settings

LOCATION_MISSING = "Set your item location in Settings → Listings before publishing."
POLICIES_MISSING = (
    "Choose your shipping, payment and return policies in Settings → Business Policies before publishing."
)

_POLICY_FIELDS = (
    ("fulfillment_id", "ebay_fulfillment_policy_id", "fulfillment_policy_id"),
    ("payment_id", "ebay_payment_policy_id", "payment_policy_id"),
    ("return_id", "ebay_return_policy_id", "return_policy_id"),
)


class ListingSetupError(RuntimeError):
    pass


def _saved_settings() -> dict:
    from app.db.settings_db import get_ebay_export_settings

    return get_ebay_export_settings() or {}


def _cached_listings() -> dict[str, dict]:
    from app.services.ebay_inventory_cache.store import load_cache

    items = (load_cache() or {}).get("items", [])
    return {item["item_id"]: item for item in items if item.get("item_id")}


def _most_common(values: list[tuple[str, ...]]) -> tuple[str, ...] | None:
    counts = Counter(values)
    return counts.most_common(1)[0][0] if counts else None


def _text(value: object) -> str:
    return str(value or "").strip()


def item_location(location: str | None = None, postal_code: str | None = None) -> tuple[str, str]:
    saved = _saved_settings()
    candidates = [
        (_text(location), _text(postal_code)),
        (_text(settings.ebay_item_location), _text(settings.ebay_item_postal_code)),
        (_text(saved.get("item_location")), _text(saved.get("item_postal_code"))),
    ]
    for pair in candidates:
        if any(pair):
            return pair
    cached = [(_text(item.get("location")), _text(item.get("postal_code"))) for item in _cached_listings().values()]
    pair = _most_common([p for p in cached if any(p)])
    return (pair[0], pair[1]) if pair else ("", "")


def require_item_location(location: str | None = None, postal_code: str | None = None) -> tuple[str, str]:
    pair = item_location(location, postal_code)
    if not any(pair):
        raise ListingSetupError(LOCATION_MISSING)
    return pair


def seller_profiles() -> dict[str, str]:
    env = {key: _text(getattr(settings, attr)) for key, attr, _ in _POLICY_FIELDS}
    if all(env.values()):
        return env
    saved = _saved_settings()
    persisted = {key: _text(saved.get(name)) for key, _, name in _POLICY_FIELDS}
    if all(persisted.values()):
        return persisted
    cached = [
        tuple(_text((item.get("seller_profiles") or {}).get(key)) for key, _, _ in _POLICY_FIELDS)
        for item in _cached_listings().values()
    ]
    profile = _most_common([p for p in cached if all(p)])
    if profile is None:
        raise ListingSetupError(POLICIES_MISSING)
    return {key: value for (key, _, _), value in zip(_POLICY_FIELDS, profile, strict=True)}
