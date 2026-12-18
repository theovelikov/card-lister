from __future__ import annotations

from urllib.parse import urlsplit

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LOOPBACK_ORIGIN_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _normalize(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def is_trusted_origin(
    origin: str, own_origin: str, cors_origins: list[str], tailnet_host: str, *, desktop: bool = False
) -> bool:
    normalized = _normalize(origin)
    if normalized == _normalize(own_origin):
        return True
    if desktop:
        return False
    trusted = {_normalize(entry) for entry in cors_origins}
    if "*" in trusted or normalized in trusted:
        return True
    try:
        parts = urlsplit(normalized)
        hostname = parts.hostname
    except ValueError:
        return False
    if not hostname:
        return False
    if parts.scheme == "chrome-extension":
        return True
    if parts.scheme == "http" and hostname in _LOOPBACK_ORIGIN_HOSTS:
        return True
    tailnet = tailnet_host.strip().lower()
    return bool(tailnet) and parts.scheme in ("https", "http") and hostname == tailnet
