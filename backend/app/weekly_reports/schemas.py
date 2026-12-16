"""Phase-one rendering contract. Financial calculation is deliberately upstream."""
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReportModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DisplayValue(ReportModel):
    raw: str | None
    display: str
    status: Literal["demo", "unavailable"]
    reason: str | None = None


class ReportProduct(ReportModel):
    name: str
    short_name: str
    code: str
    share_label: str
    inception_date: str
    strategy: str


class ChartPoint(ReportModel):
    date: date
    value: str


class MonthlyRow(ReportModel):
    year: int
    months: list[DisplayValue | None] = Field(min_length=12, max_length=12)
    total: DisplayValue


class TermRow(ReportModel):
    left_label: str
    left_value: str
    right_label: str
    right_value: str


class PreviewSnapshot(ReportModel):
    schema_version: Literal["weekly-preview/1"]
    data_status: Literal["layout_demo"]
    template: Literal["standard", "monthly"]
    product: ReportProduct
    report_date: date
    nav_date: date
    notice: str
    metrics: dict[str, DisplayValue]
    benchmark: dict[str, DisplayValue]
    chart_title: str
    chart_points: list[ChartPoint] = Field(min_length=2)
    monthly: list[MonthlyRow] = Field(default_factory=list)
    strategy_text: str
    feature_text: str | None = None
    terms: list[TermRow]
    provenance: dict[str, str]

    @model_validator(mode="after")
    def check_preview(self):
        required = {"unit_nav", "accumulated_nav", "annualized", "sharpe", "week", "three_months",
                    "six_months", "ytd", "one_year", "since", "drawdown_ytd", "drawdown_since"}
        if not required.issubset(self.metrics):
            raise ValueError(f"missing metrics: {sorted(required - self.metrics.keys())}")
        if not required.difference({"unit_nav", "accumulated_nav", "annualized", "sharpe"}).issubset(self.benchmark):
            raise ValueError("benchmark display fields missing")
        dates = [point.date for point in self.chart_points]
        if self.nav_date > self.report_date:
            raise ValueError("NAV date cannot exceed report date")
        if dates != sorted(set(dates)) or dates[-1] != self.nav_date:
            raise ValueError("chart dates must be unique, ordered and end at nav_date")
        if any(not Decimal(p.value).is_finite() or Decimal(p.value) <= 0 for p in self.chart_points):
            raise ValueError("chart values must be positive finite decimals")
        if Decimal(self.chart_points[-1].value) != Decimal(self.metrics["accumulated_nav"].raw or "NaN"):
            raise ValueError("chart endpoint does not match accumulated NAV")
        if self.template == "monthly" and not self.monthly:
            raise ValueError("monthly template needs month rows")
        if not self.notice or self.provenance.get("series") != "synthetic":
            raise ValueError("phase-one samples must be explicitly synthetic")
        return self
