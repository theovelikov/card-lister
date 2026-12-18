"""Limitless TCG HTTP helpers shared by the card-DB build/backfill scripts.

Status-driven retry (429/503 -> exponential backoff) — intentionally NOT
app/services/retry.py, whose sync helper is exception-driven with linear
backoff and would change rate-limit behavior.
"""

import time

import requests

from scripts.cardbuild.image_hash import SESSION

LIMITLESS_BASE = "https://limitlesstcg.com"
LIMITLESS_CDN = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpc"


def limitless_get(
    url: str,
    max_retries: int = 3,
    *,
    timeout: int = 30,
    session: requests.Session | None = None,
) -> requests.Response:
    """GET with retry + exponential backoff for rate limiting."""
    sess = session or SESSION
    for attempt in range(max_retries):
        resp = sess.get(url, timeout=timeout)
        if resp.status_code == 429 or resp.status_code == 503:
            wait = 2 ** (attempt + 1)
            print(f"  Rate limited ({resp.status_code}), waiting {wait}s...")
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp
    resp.raise_for_status()
    return resp
