from starlette.requests import Request

from app.routers.etag import etag_json_response


def _request(etag: str | None = None) -> Request:
    headers = [(b"if-none-match", etag.encode())] if etag else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


def test_unhashed_field_change_still_answers_not_modified():
    unhashed = frozenset({"age_seconds"})
    first = etag_json_response(_request(), {"items": [1, 2], "age_seconds": 5}, unhashed=unhashed)
    etag = first.headers["etag"]

    later = etag_json_response(_request(etag), {"items": [1, 2], "age_seconds": 65}, unhashed=unhashed)
    changed = etag_json_response(_request(etag), {"items": [1, 3], "age_seconds": 65}, unhashed=unhashed)

    assert first.status_code == 200
    assert b'"age_seconds":5' in first.body
    assert later.status_code == 304
    assert changed.status_code == 200
    assert changed.headers["etag"] != etag
