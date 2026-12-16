"""Protect the boundary between synthetic layout previews and financial reports."""
import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.weekly_reports.schemas import PreviewSnapshot

FIXTURES = Path(__file__).parent / "fixtures/weekly_reports"


@pytest.fixture
def report():
    return json.loads((FIXTURES / "monthly.json").read_text())


@pytest.mark.parametrize("name", ["standard", "monthly"])
def test_sample_contract_and_no_invented_benchmark(name):
    report = PreviewSnapshot.model_validate_json((FIXTURES / f"{name}.json").read_text())
    assert all(v.raw is None and v.status == "unavailable" for v in report.benchmark.values())
    assert report.metrics["annualized"].raw is None


@pytest.mark.parametrize("change", [
    {"data_status": "verified"}, {"provenance": {"series": "actual"}},
    {"report_date": "2026-11-20"}, {"monthly": []},
])
def test_rejects_misleading_preview(report, change):
    report.update(change)
    with pytest.raises(ValidationError):
        PreviewSnapshot.model_validate(report)


def test_rejects_mismatched_endpoint_and_unordered_dates(report):
    broken = deepcopy(report)
    broken["metrics"]["accumulated_nav"]["raw"] = "2.0"
    with pytest.raises(ValidationError, match="endpoint"):
        PreviewSnapshot.model_validate(broken)
    report["chart_points"].reverse()
    with pytest.raises(ValidationError, match="ordered"):
        PreviewSnapshot.model_validate(report)


def test_monthly_totals_compound_and_current_year_matches_summary(report):
    assert report["monthly"][0]["months"][0] is None  # Not a zero return.
    assert report["monthly"][-1]["months"][-1] is None  # Future month.
    for row in report["monthly"]:
        compounded = Decimal(1)
        for cell in row["months"]:
            if cell is not None:
                compounded *= 1 + Decimal(cell["raw"])
        assert abs(compounded - 1 - Decimal(row["total"]["raw"])) < Decimal("1e-24")
    assert abs(Decimal(report["monthly"][-1]["total"]["raw"]) - Decimal(report["metrics"]["ytd"]["raw"])) < Decimal("1e-24")
