"""Deterministic synthetic layout fixtures; NOT a production performance engine."""
import json
import math
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from app.weekly_reports.schemas import PreviewSnapshot

ROOT = Path(__file__).resolve().parents[2]
END = date(2026, 11, 27)


def value(number, percent=True):
    return {"raw": str(number), "display": f"{number * 100:.2f}" if percent else f"{number:.4f}", "status": "demo"}


def series(start, terminal):
    days = (END - start).days
    result = []
    for i in range(days + 1):
        t = i / days
        # Calendar-day fixtures, deliberately unlike any real product history.
        nav = math.exp(math.log(terminal) * t + .10 * math.sin(t * math.pi * 4) + .035 * math.sin(t * math.pi * 14))
        result.append({"date": (start + timedelta(days=i)).isoformat(), "value": f"{nav:.8f}"})
    return result


def snapshot(monthly=False):
    start = date(2025, 6, 27) if monthly else date(2023, 1, 13)
    points = series(start, 1.172 if monthly else 1.248)
    def nav_at(day):
        return Decimal(points[max(0, min((day - start).days, len(points) - 1))]["value"])
    last = nav_at(END)
    def ret(day):
        return last / nav_at(day) - 1
    def dd(day):
        peak, worst = nav_at(day), Decimal(0)
        for p in points:
            if p["date"] < day.isoformat():
                continue
            n = Decimal(p["value"])
            peak = max(peak, n)
            worst = min(worst, n / peak - 1)
        return worst
    boundaries = {"week": END - timedelta(days=7), "three_months": date(2026, 8, 27),
                  "six_months": date(2026, 5, 27), "ytd": date(2025, 12, 31),
                  "one_year": date(2025, 11, 27), "since": start}
    metrics = {key: value(ret(day)) for key, day in boundaries.items()}
    metrics.update(drawdown_ytd=value(dd(date(2025, 12, 31))), drawdown_since=value(dd(start)))
    # No actual benchmark, risk-free assumptions or annualized methodology implied.
    benchmark = {key: {"raw": None, "display": "待接入", "status": "unavailable", "reason": "尚未接入核定指数序列"} for key in metrics}
    metrics.update(unit_nav=value(last, False), accumulated_nav=value(last, False),
                   annualized={"raw": None, "display": "待核定", "status": "unavailable"},
                   sharpe={"raw": None, "display": "待核定", "status": "unavailable"})
    rows = []
    if monthly:
        for year in range(start.year, END.year + 1):
            months, compounded = [], Decimal(1)
            for month in range(1, 13):
                first = date(year, month, 1)
                following = date(year + (month == 12), month % 12 + 1, 1)
                last_day = min(following - timedelta(days=1), END)
                if first > END or last_day < start:
                    months.append(None)
                    continue
                r = nav_at(last_day) / nav_at(max(first - timedelta(days=1), start)) - 1
                months.append(value(r))
                compounded *= 1 + r
            rows.append({"year": year, "months": months, "total": value(compounded - 1)})
    short = "美提斯2号" if monthly else "天乙1号"
    strategy = ("本基金通过量化多因子模型与CTA策略构建组合，投资标的主要包括股指期货与商品期货，各品种交易模型相互独立。\n根据宏观模型进行长周期预测，结合量价模型判断入场时机，通过因子打分权重进行动态仓位管理。" if monthly else
                "以手工高频跨期套利与中低频品种套利组合作为策略基础，结合波段交易管理组合敞口。国内商品期货涉及有色、能化及农产品板块，兼顾品种流动性与机构参与程度。\n根据市场变化调整策略权重，结合仓位管理控制波动。以上为历史周报文案摘要，具体策略及适用版本待业务核定。")
    pairs = [
        ("管理机构", "上海吉余私募基金管理有限公司", "托管 / 外包", "中信证券"),
        ("风险等级", "R4（待核定）", "开放日", "每周二、四" if monthly else "每周三"),
        ("存续时间", "10年" if monthly else "15年", "锁定安排", "开放式（按原图记载，待核定）"),
        ("基金承担费率", "管理费 1.50% / 年\n托管外包费 0.04% / 年", "投资者承担费率", "申购费 1%\n" + ("赎回费 1.25%（持有6个月以上减免）" if monthly else "赎回费 1%（持有3个月以上减免）")),
        ("业绩报酬", "25%" if monthly else "20%", "投资范围", "国内期货交易所期货及期权"),
    ]
    report = {
        "schema_version": "weekly-preview/1", "data_status": "layout_demo", "template": "monthly" if monthly else "standard",
        "product": {"name": f"吉余{short}私募证券投资基金", "short_name": short, "code": "SAYB79" if monthly else "SVH342",
                    "share_label": "B份额 · 参考原图，待核定", "inception_date": "2025-06-26" if monthly else "2022-04-11", "strategy": "股指贵金属量化CTA" if monthly else "复合CTA"},
        "report_date": str(END), "nav_date": str(END),
        "notice": "净值、收益和曲线为合成数据；产品资料参考历史图片，未经业务核定。",
        "metrics": metrics, "benchmark": benchmark, "chart_title": f"{short} · 演示累计净值", "chart_points": points, "monthly": rows,
        "strategy_text": strategy, "feature_text": "策略覆盖股指与贵金属品种；此处验证可选特点模块，具体交易范围以核定文件为准。" if monthly else None,
        "terms": [dict(zip(("left_label", "left_value", "right_label", "right_value"), row)) for row in pairs],
        "provenance": {"series": "synthetic", "static_information": "用户历史周报图片，仅作版式参考；尚未核定", "generator": "scripts/weekly_reports/make_fixtures.py", "calculation": "仅合成序列的排版夹具，不作正式收益计算实现"},
    }
    return PreviewSnapshot.model_validate(report).model_dump(mode="json")


if __name__ == "__main__":
    target = ROOT / "backend/tests/fixtures/weekly_reports"
    target.mkdir(parents=True, exist_ok=True)
    for name, monthly in [("standard", False), ("monthly", True)]:
        (target / f"{name}.json").write_text(json.dumps(snapshot(monthly), ensure_ascii=False, indent=2) + "\n")
    print(f"Validated synthetic snapshots: {target}")
