"""Editable prose is separate from frozen, server-owned financial observations."""
from datetime import date
from decimal import Decimal
from typing import Literal
import hashlib
import json

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import select

from .schemas import ReportModel
from .canvas import CanvasLayout
from ..models import EffectiveNav, NavRecord, ShareClass, Manager

Section = Literal["information", "performance", "monthly", "chart", "strategy", "terms"]
SECTIONS = ["information", "performance", "monthly", "chart", "strategy", "terms"]


class EditableTerm(ReportModel):
    left_label: str = Field(max_length=40)
    left_value: str = Field(max_length=1000)
    right_label: str = Field(max_length=40)
    right_value: str = Field(max_length=1000)


class EditorialContent(ReportModel):
    layout_mode: Literal["template", "canvas"] = "template"
    canvas: CanvasLayout | None = None
    title: str = Field(min_length=1, max_length=200)
    template: Literal["standard", "monthly"] = "standard"
    strategy_text: str = Field(default="", max_length=8000)
    feature_text: str = Field(default="", max_length=2000)
    terms: list[EditableTerm] = Field(default_factory=list, max_length=12)
    section_order: list[Section] = Field(default_factory=lambda: SECTIONS.copy())
    hidden_sections: list[Section] = Field(default_factory=list)

    @model_validator(mode="after")
    def order(self):
        if self.layout_mode == "canvas" and self.canvas is None:
            raise ValueError("自由画布缺少页面布局")
        if not self.title.strip() or sorted(self.section_order) != sorted(SECTIONS):
            raise ValueError("标题不可为空；模块顺序须完整且不重复")
        if "information" in self.hidden_sections or len(set(self.hidden_sections)) != len(self.hidden_sections):
            raise ValueError("产品信息不可隐藏，隐藏模块不能重复")
        return self


class CreateDraft(ReportModel):
    product_id: str
    share_id: str
    report_date: date
    template: Literal["standard", "monthly"] = "standard"
    canvas: CanvasLayout | None = None
    request_id: str | None = Field(default=None, pattern=r'^[a-f0-9-]{36}$')


class RevisionRequest(ReportModel):
    revision: int = Field(ge=1)


class SaveDraft(RevisionRequest):
    content: EditorialContent


def unavailable(reason="收益口径、分红及基准尚未核定"):
    return {"raw": None, "display": "待核定", "status": "unavailable", "reason": reason}


def observations(session, product, share_id, report_date):
    share = session.get(ShareClass, share_id)
    if not share or share.product_id != product.id or share.manager_id != product.manager_id:
        raise HTTPException(422, "请选择该产品实际存在的份额，不能自动以总份额替代")
    rows = session.execute(select(NavRecord, EffectiveNav.revision, EffectiveNav.reversal).join(
        EffectiveNav, EffectiveNav.record_id == NavRecord.id).where(
        NavRecord.manager_id == product.manager_id, NavRecord.product_id == product.id,
        EffectiveNav.share_id == share_id, EffectiveNav.valuation_date <= report_date,
    ).order_by(NavRecord.valuation_date)).all()
    if len(rows) > 15000:
        raise HTTPException(422, "净值历史超过本轮导出上限，请联系管理员处理")
    fingerprint = hashlib.sha256(json.dumps([(r.id, rev, reversed_) for r, rev, reversed_ in rows]).encode()).hexdigest()
    return share, rows, fingerprint


def initial_content(product, manager, template):
    return EditorialContent(title=product.name, template=template, strategy_text=product.strategy or "",
        terms=[EditableTerm(left_label="管理机构", left_value=manager.name, right_label="托管机构", right_value=product.custodian_name or "待补充")])


def build_snapshot(session, product, share_id, report_date, content):
    share, rows, fingerprint = observations(session, product, share_id, report_date)
    valid = [(r, rev) for r, rev, reversal in rows if not reversal and not r.validation and Decimal(r.unit_nav) > 0]
    last = valid[-1][0] if valid else None
    warnings = ["收益口径、分红/复权与基准未核定；本报告仅供内部核对。"]
    if not last:
        warnings.append("所选份额在截止日前没有可用净值。")
    elif last.valuation_date != report_date:
        warnings.append(f"报告日期{report_date}；最近可用净值为{last.valuation_date}，未将旧值标为当日净值。")
    if len(valid) != len(rows):
        warnings.append("存在撤销或校验异常净值；曲线保留断点，须在净值页核对。")
    if not product.established_on:
        warnings.append("产品成立日期未补齐。")
    metrics = {key: unavailable() for key in ["week", "three_months", "six_months", "ytd", "one_year", "since", "drawdown_ytd", "drawdown_since", "annualized", "sharpe"]}
    def raw_value(v):
        if v is None or not Decimal(v).is_finite() or Decimal(v) <= 0:
            return unavailable("来源未提供有效数值")
        return {"raw": str(v), "display": f"{Decimal(v):.4f}", "status": "observed"}
    metrics["unit_nav"] = raw_value(last.unit_nav if last else None)
    metrics["accumulated_nav"] = raw_value(last.accumulated_nav if last else None)
    points = [{"date": r.valuation_date, "value": (str(r.accumulated_nav) if not rev and not r.validation and r.unit_nav > 0 and r.accumulated_nav and r.accumulated_nav > 0 else None)} for r, _, rev in rows]
    if not any(p["value"] for p in points):
        warnings.append("累计净值来源不足，暂不绘制曲线。")
    return {
        "schema_version": "weekly-draft/1", "data_status": "unverified_draft", "template_version": "1.1",
        "template": content.template, "brand_name": session.get(Manager, product.manager_id).name,
        "product": {"name": product.name, "short_name": product.name, "code": product.code, "share_label": share.name,
                    "inception_date": product.established_on or "待补充", "strategy": product.strategy or "待补充"},
        "report_date": report_date, "nav_date": last.valuation_date if last else None,
        "notice": "内部核对草稿 · 收益指标及产品文案未经核定，不作为正式业绩材料。",
        "metrics": metrics, "benchmark": {key: unavailable("基准未绑定") for key in ["week", "three_months", "six_months", "ytd", "one_year", "since", "drawdown_ytd", "drawdown_since"]},
        "chart_title": "累计净值 · 已存档来源", "chart_points": points, "monthly": [],
        "strategy_text": content.strategy_text, "feature_text": content.feature_text,
        "terms": [t.model_dump() for t in content.terms], "editorial": content.model_dump(),
        "warnings": warnings, "provenance": {"series": "effective_nav", "fingerprint": fingerprint,
            "product_id": product.id, "share_id": share_id, "source_count": str(len(rows))},
        "sources": [{"date": r.valuation_date, "record_id": r.id, "document_id": r.document_id,
                     "revision": rev, "reversal": reverse, "validation": r.validation} for r, rev, reverse in rows],
    }


def apply_editorial(snapshot, content):
    return {**snapshot, "template": content.template, "editorial": content.model_dump(),
            "strategy_text": content.strategy_text, "feature_text": content.feature_text,
            "terms": [t.model_dump() for t in content.terms]}
