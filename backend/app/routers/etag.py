from __future__ import annotations

import hashlib
import json

from fastapi import Request, Response


def _dumps(payload: dict) -> bytes:
    return json.dumps(payload, default=str, separators=(",", ":")).encode()


def etag_json_response(request: Request, payload: dict, *, unhashed: frozenset[str] = frozenset()) -> Response:
    body = _dumps(payload)
    hashed = _dumps({k: v for k, v in payload.items() if k not in unhashed}) if unhashed else body
    etag = f'W/"{hashlib.sha256(hashed).hexdigest()[:32]}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)
