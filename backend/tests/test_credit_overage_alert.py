from unittest.mock import patch

from app.db.inventory_db import get_inventory_db
from app.services.listing_credits.guard_job import alert_on_overage
from app.services.listing_credits.settings import CreditSettings


async def _alert_with_used(used: int) -> None:
    status = {"cycle": "2026-11", "used": used, "projected_renewals_remaining": 0}
    with (
        patch("app.services.listing_credits.guard_job.load_settings", return_value=CreditSettings(cap=11_000)),
        patch("app.services.listing_credits.guard_job.credit_status", return_value=status),
    ):
        await alert_on_overage()


async def test_overage_alerts_once_per_new_usage_count(inventory_db_path):
    await _alert_with_used(11_040)
    await _alert_with_used(11_040)
    await _alert_with_used(11_052)
    await _alert_with_used(10_990)

    with get_inventory_db() as conn:
        bodies = [row["body"] for row in conn.execute("SELECT body FROM notifications ORDER BY id")]

    assert len(bodies) == 2
    assert "11040 / 11000" in bodies[0]
    assert "11052 / 11000" in bodies[1]
