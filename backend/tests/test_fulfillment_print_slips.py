import base64

import pytest

MINIMAL_PDF = b"%PDF-1.4 minimal"


@pytest.fixture
def armed_run(tcgplayer_db_path):
    from app.db.tcgplayer_db import create_fulfillment_run

    return create_fulfillment_run()


def test_handing_over_slips_closes_the_run_as_not_printed(app_client, armed_run):
    from app.db.tcgplayer_db import get_fulfillment_run

    resp = app_client.post(
        f"/api/tcgplayer/fulfillment-run/{armed_run}/print-slips",
        json={"pdf_base64": base64.b64encode(MINIMAL_PDF).decode()},
    )

    assert resp.status_code == 200
    run = get_fulfillment_run(armed_run)
    assert run["status"] == "done"
    assert run["slips_printed"] == 0


def test_unknown_run_is_404(app_client, tcgplayer_db_path):
    resp = app_client.post(
        "/api/tcgplayer/fulfillment-run/does-not-exist/print-slips",
        json={"pdf_base64": base64.b64encode(MINIMAL_PDF).decode()},
    )
    assert resp.status_code == 404
