"""Ad report fetch — per-funding-model tasks and row merging.

eBay rejects multi-model report tasks (error 35124) and rejects the canonical
metric keys for COST_PER_CLICK (error 35122 — CPC only supports cpc_-prefixed
variants), so each model runs its own task and the parsed rows are merged
before hitting ``ad_metrics_daily`` (keyed on item_id+date — unmerged rows
from the second model would clobber the first).
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import UTC, datetime

from app.services import ebay_marketing
from app.services.ebay_marketing import (
    MarketingError,
    _merge_rows,
    _parse_report_tsv,
    fetch_ad_account_daily,
)

_START = datetime(2026, 6, 1, tzinfo=UTC)
_END = datetime(2026, 6, 30, tzinfo=UTC)


def test_merge_rows_sums_metrics_across_models():
    rows = [
        {"date": "2026-06-29", "impressions": 100, "clicks": 5, "ad_fees": 1.0, "sales": 2, "sale_amount": 10.0},
        {"date": "2026-06-29", "impressions": 40, "clicks": 1, "ad_fees": 0.5, "sales": 1, "sale_amount": 3.0},
        {"date": "2026-06-30", "impressions": 7},
    ]
    merged = {r["date"]: r for r in _merge_rows(rows, key_field="date")}
    assert len(merged) == 2
    assert merged["2026-06-29"]["impressions"] == 140
    assert merged["2026-06-29"]["ad_fees"] == 1.5
    assert merged["2026-06-29"]["sales"] == 3
    assert merged["2026-06-30"]["impressions"] == 7


def test_merge_rows_keeps_first_campaign_id():
    rows = [
        {"item_id": "111", "campaign_id": "cps-camp", "impressions": 9},
        {"item_id": "111", "campaign_id": "cpc-camp", "impressions": 3},
    ]
    (merged,) = _merge_rows(rows, key_field="item_id")
    assert merged["campaign_id"] == "cps-camp"
    assert merged["impressions"] == 12


def test_parse_report_tsv_maps_cpc_headers_to_canonical_keys():
    text = (
        "day\tcpc_impressions\tcpc_clicks\tcpc_ad_fees_payout_currency"
        "\tcpc_attributed_sales\tcpc_sale_amount_payout_currency\n"
        "Jun 29, 2026\t120\t4\tUSD 0.55\t1\tUSD 3.23\n"
    )
    (row,) = _parse_report_tsv(text)
    assert row == {
        "date": "2026-06-29",
        "impressions": 120,
        "clicks": 4,
        "ad_fees": 0.55,
        "sales": 1,
        "sale_amount": 3.23,
    }


async def test_cpc_failure_is_best_effort():
    async def _task(report_type, dims, start, end, funding_model):
        if funding_model == "COST_PER_CLICK":
            raise MarketingError("boom")
        return [{"date": "2026-06-29", "impressions": 10}]

    with patch.object(ebay_marketing, "_run_report_task", AsyncMock(side_effect=_task)):
        rows = await fetch_ad_account_daily(_START, _END)
    assert rows == [{"date": "2026-06-29", "impressions": 10}]


async def test_cps_failure_propagates():
    async def _task(report_type, dims, start, end, funding_model):
        if funding_model == "COST_PER_SALE":
            raise MarketingError("boom")
        return []

    with (
        patch.object(ebay_marketing, "_run_report_task", AsyncMock(side_effect=_task)),
        pytest.raises(MarketingError),
    ):
        await fetch_ad_account_daily(_START, _END)
