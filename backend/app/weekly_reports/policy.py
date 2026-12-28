"""Report-specific, versioned share terms. No changes to the trading/product masters."""

import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from openpyxl import load_workbook
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import select

from ..models import Product, ShareClass
from .canvas import CanvasNode
from .models import ReportIndex, ReportPlan, ReportSchedule
from .schemas import ReportModel


class Weight(ReportModel):
    index_id: str = Field(min_length=1, max_length=36)
    percent: Decimal = Field(gt=0, le=100, decimal_places=4)


class WeeklyMethod(ReportModel):
    """Explicit per-share conventions. Absent on existing calendar-based plans."""

    windows: Literal["weeks", "calendar"] = "weeks"
    risk_free: Decimal = Field(ge=0, le=100, decimal_places=5)
    early_annual: bool = False
    provisional: bool = False


class Profile(ReportModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    product_id: str = Field(min_length=1, max_length=36)
    share_id: str = Field(min_length=1, max_length=36)
    layout: Literal["classic", "focus"] = "classic"
    active: bool = True
    highlight: bool = True
    alias: str = Field("", max_length=60)
    category: str = Field("", max_length=80)
    volatility: str = Field("", max_length=20)
    risk: str = Field("", max_length=50)
    custodian: str = Field("", max_length=160)
    opening: str = Field("", max_length=200)
    term: str = Field("", max_length=160)
    lock: str = Field("", max_length=200)
    fees: str = Field("", max_length=500)
    investor_fees: str = Field("", max_length=500)
    incentive: str = Field("", max_length=400)
    universe: str = Field("", max_length=500)
    confirmation: str = Field("", max_length=300)
    strategy: str = Field("", max_length=3500)
    positioning: str = Field("", max_length=1200)
    analysis: str = Field("", max_length=1800)
    selection: str = Field("", max_length=800)
    notice: str = Field("", max_length=1500)
    basis: Literal["pending", "unit", "reinvest"] = "pending"
    basis_note: str = Field("", max_length=500)
    # Keep legacy plan and publication fingerprints stable.
    weekly_method: WeeklyMethod | None = Field(default=None, exclude_if=lambda v: v is None)
    start: date | None = None
    calendar: Literal["domestic", "exact"] = "domestic"
    splits: dict[date, Decimal] = Field(default_factory=dict, max_length=200)
    dividends: dict[date, Decimal] = Field(default_factory=dict, max_length=500)
    benchmark: list[Weight] = Field(default_factory=list, max_length=8)
    benchmark_name: str = Field("", max_length=80)
    chart: Literal["nav", "compare", "excess"] = "nav"

    @model_validator(mode="after")
    def valid(self):
        if self.basis != "pending" and not self.basis_note.strip():
            raise ValueError("请记录份额收益口径和分红核定依据")
        if any(not x.is_finite() or not Decimal("0.000001") <= x <= 1000000 for x in self.splits.values()):
            raise ValueError("每份原份额折算份数必须为有效正数")
        if self.splits and self.basis != "reinvest":
            raise ValueError("存在拆分时请选择按分红与拆分事件计算")
        if self.dividends and self.basis != "reinvest":
            raise ValueError("有分红记录时请选择除息日再投资")
        if any(
            not x.is_finite() or not Decimal("0.0000000001") <= x <= 1000000 for x in self.dividends.values()
        ):
            raise ValueError("每份分红额必须为有效正数")
        if self.benchmark and (
            len({w.index_id for w in self.benchmark}) != len(self.benchmark)
            or sum(w.percent for w in self.benchmark) != 100
        ):
            raise ValueError("基准不可重复，权重之和须为100%")
        if not self.benchmark and self.chart != "nav":
            raise ValueError("对比和超额曲线需要先绑定基准")
        return self


class Plan(ReportModel):
    brand: str = Field("", max_length=100)
    logo: str = Field("", max_length=400000)
    primary: str = Field("#406fc1", pattern="^#[a-fA-F0-9]{6}$")
    accent: str = Field("#eb832f", pattern="^#[a-fA-F0-9]{6}$")
    intro: str = Field("", max_length=1800)
    disclaimer: str = Field("", max_length=1500)
    profiles: list[Profile] = Field(default_factory=list, max_length=50)
    frequency: Literal["daily", "weekly", "monthly"] = "weekly"
    risk_free: Decimal = Field(default=Decimal(0), ge=0, le=100, decimal_places=5)
    short_annual: bool = False
    enabled: bool = False
    weekday: int = Field(default=4, ge=0, le=6)
    clock: str = Field(default="18:30", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    summary: bool = True
    singles: bool = True
    oversight: bool = False
    font: Literal["sans", "serif"] = "sans"

    @model_validator(mode="after")
    def validate_plan(self):
        if self.logo:
            CanvasNode(id="brand", kind="image", src=self.logo, x=0, y=0, width=80, height=80)
        if len({p.share_id for p in self.profiles}) != len(self.profiles):
            raise ValueError("同一份额只能配置一次")
        if self.enabled and (
            not any(p.active for p in self.profiles) or not (self.summary or self.singles or self.oversight)
        ):
            raise ValueError("自动生成必须选择份额和要生成的报表")
        return self


def current_plan(session, manager_id, revision=None):
    if revision is None:
        schedule = session.get(ReportSchedule, manager_id)
        revision = schedule.revision if schedule else 0
    if not revision:
        return Plan()
    key = ("report_plan", manager_id, revision)
    if key not in session.info:
        row = session.get(ReportPlan, (manager_id, revision))
        if not row:
            raise HTTPException(409, "未找到报表配置版本")
        session.info[key] = Plan.model_validate(row.config)
    return session.info[key]


def check_plan(session, manager_id, plan):
    shares = dict(
        session.execute(
            select(ShareClass.id, Product.id)
            .join(Product, Product.id == ShareClass.product_id)
            .where(Product.manager_id == manager_id, Product.lifecycle_status != "archived")
        ).all()
    )
    indices = set(session.scalars(select(ReportIndex.id).where(ReportIndex.manager_id == manager_id)))
    for p in plan.profiles:
        if shares.get(p.share_id) != p.product_id or any(i.index_id not in indices for i in p.benchmark):
            raise HTTPException(422, "份额不存在、已归档或基准不属于当前管理人")


def parse_series(blob, filename):
    if not blob or len(blob) > 2_000_000:
        raise HTTPException(422, "基准文件须为 2 MB 以内的 CSV 或 XLSX")
    book = None
    try:
        if filename.lower().endswith(".xlsx"):
            with ZipFile(io.BytesIO(blob)) as z:
                if len(z.infolist()) > 250 or sum(x.file_size for x in z.infolist()) > 16000000:
                    raise ValueError()
            book = load_workbook(io.BytesIO(blob), read_only=True, data_only=False, keep_links=False)
            sheet = book.active
            sheet.reset_dimensions()
            rows = sheet.iter_rows(max_col=2, values_only=True)
        elif filename.lower().endswith(".csv"):
            rows = csv.reader(io.StringIO(blob.decode("utf-8-sig")))
        else:
            raise ValueError()
        points = {}
        for n, row in enumerate(rows, 1):
            if n > 15001:
                raise ValueError()
            if not row or all(v in ("", None) for v in row):
                continue
            day, value = row
            if n == 1 and str(day).strip().lower() in ("日期", "date", "交易日期"):
                continue
            if isinstance(day, datetime):
                day = day.date()
            key = date.fromisoformat(str(day).strip().replace("/", "-")).isoformat()
            if key in points:
                raise HTTPException(422, f"基准文件有重复日期 {key}")
            value = Decimal(str(value).strip())
            if not value.is_finite() or not Decimal("1e-10") <= value <= Decimal("1e15"):
                raise ValueError()
            points[key] = str(value)
        if len(points) < 2:
            raise ValueError()
        return dict(sorted(points.items()))
    except HTTPException:
        raise
    except (
        ValueError,
        InvalidOperation,
        BadZipFile,
        KeyError,
        TypeError,
        OSError,
        AttributeError,
        SyntaxError,
    ):
        raise HTTPException(
            422, "请使用两列数据，第一列日期 YYYY-MM-DD，第二列正数点位，最多 15000 条"
        ) from None
    finally:
        if book:
            book.close()
