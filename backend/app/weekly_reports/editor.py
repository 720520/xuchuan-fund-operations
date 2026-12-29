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
from .performance import calculate, interval_start
from .metrics import metric_values, validate_bindings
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


def initial_content(product, manager, template, *, session=None, share_id=None):
    if session is not None:
        from .policy import current_plan
        plan = current_plan(session, product.manager_id)
        profile = next((p for p in plan.profiles if p.share_id == share_id and p.product_id == product.id), None)
        if profile:
            rows=[("管理机构",manager.name,"托管机构",profile.custodian or product.custodian_name),
                  ("风险等级",profile.risk,"开放日",profile.opening),
                  ("存续期限",profile.term,"锁定期",profile.lock),
                  ("基金承担费率",profile.fees,"投资者承担费率",profile.investor_fees),
                  ("业绩报酬",profile.incentive,"投资范围",profile.universe)]
            return EditorialContent(title=product.name,template=template,
                strategy_text=profile.strategy or product.strategy or "",feature_text=profile.positioning,
                terms=[EditableTerm(left_label=a,left_value=b or "待补充",right_label=c,right_value=d or "待补充")
                       for a,b,c,d in rows])
    return EditorialContent(title=product.name, template=template, strategy_text=product.strategy or "",
        terms=[EditableTerm(left_label="管理机构", left_value=manager.name, right_label="托管机构", right_value=product.custodian_name or "待补充")])


def build_snapshot(session, product, share_id, report_date, content, *, plan=None, start_date=None, overview=False):
    if start_date and plan is None:
        from .policy import current_plan
        plan = current_plan(session, product.manager_id)
    share, rows, fingerprint = observations(session, product, share_id, report_date)
    valid = [(r, rev) for r, rev, reversal in rows if not reversal and not r.validation and Decimal(r.unit_nav) > 0]
    last = valid[-1][0] if valid else None
    result = calculate(session, product, share_id, report_date, rows, plan, start_date=start_date)
    # The latest NAV and its review refer to the cutoff, independently of the
    # performance window. A short interval must never change those values.
    actual = result.get("source", {}).get("start")
    if start_date and not actual:
        profile = next((p for p in plan.profiles if p.share_id == share_id), None)
        actual = interval_start(product, profile, rows, start_date)
    chart_rows = rows
    if start_date or (overview and actual):
        chart_rows = [row for row in rows if actual and row[0].valuation_date >= actual]
    warnings = result.get("problems", [result.get("issue", "未设置收益口径，收益指标待核定。")])
    if not last:
        warnings.append("所选份额在截止日前没有可用净值。")
    elif last.valuation_date != report_date:
        warnings.append(f"报告日期{report_date}；最近可用净值为{last.valuation_date}，未将旧值标为当日净值。")
    if any(rev or r.validation or r.unit_nav <= 0 for r, _, rev in chart_rows):
        warnings.append("存在撤销或校验异常净值；曲线保留断点，须在净值页核对。")
    if not product.established_on:
        warnings.append("产品成立日期未补齐。")
    validate_bindings(session, product.manager_id, content.canvas)
    metrics, metrics_fingerprint = metric_values(session, product, share_id, report_date, rows, result=result)
    for key, metric in metrics.items():
        if key.startswith('custom_') and metric['review_status'] != 'verified':
            warnings.append(f"{metric['label']}：{metric['reason']}")
    points = [{"date": r.valuation_date, "value": (str(r.accumulated_nav) if not rev and not r.validation and r.unit_nav > 0 and r.accumulated_nav and r.accumulated_nav > 0 else None)} for r, _, rev in chart_rows]
    if not any(p["value"] for p in points):
        warnings.append("累计净值来源不足，暂不绘制曲线。")
    return {
        **({"actual_start": actual} if start_date or overview else {}),
        **({"levels": result.get("levels")} if overview else {}),
        "schema_version": "weekly-draft/1", "data_status": "unverified_draft", "template_version": "1.1",
        "template": content.template, "brand_name": session.get(Manager, product.manager_id).name,
        "product": {"name": product.name, "short_name": product.name, "code": product.code, "share_label": share.name,
                    "inception_date": product.established_on or "待补充", "strategy": product.strategy or "待补充"},
        "report_date": report_date, "nav_date": last.valuation_date if last else None,
        "notice": "内部核对草稿 · 收益指标及产品文案未经核定，不作为正式业绩材料。",
        "metrics": metrics, "benchmark": result.get("benchmark") or {key: unavailable("基准未绑定") for key in ["week", "three_months", "six_months", "ytd", "one_year", "since", "drawdown_ytd", "drawdown_since"]},
        "chart_title": "累计净值 · 已存档来源", "chart_points": points, "monthly": result.get("monthly", []),
        "benchmark_name": result.get("benchmark_name", ""), "comparison": result.get("comparison", []),
        "excess": result.get("excess", {}), "method": result.get("source"),
        "strategy_text": content.strategy_text, "feature_text": content.feature_text,
        "terms": [t.model_dump() for t in content.terms], "editorial": content.model_dump(),
        "warnings": warnings, "provenance": {"series": "effective_nav", "fingerprint": fingerprint,
            "product_id": product.id, "share_id": share_id, "source_count": str(len(rows)), "metrics_fingerprint": metrics_fingerprint},
        "sources": [{"date": r.valuation_date, "record_id": r.id, "document_id": r.document_id,
                     "revision": rev, "reversal": reverse, "validation": r.validation} for r, rev, reverse in rows],
    }


def apply_editorial(snapshot, content):
    return {**snapshot, "template": content.template, "editorial": content.model_dump(),
            "strategy_text": content.strategy_text, "feature_text": content.feature_text,
            "terms": [t.model_dump() for t in content.terms]}
