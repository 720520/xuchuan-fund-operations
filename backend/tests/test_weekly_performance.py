"""Weekly NAV methodology, material changes and legacy plan compatibility."""

from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from app.weekly_reports.performance import calculate, evaluate
from app.weekly_reports.policy import Plan, Profile, WeeklyMethod
from conftest import nav_data
from pydantic import ValidationError
from test_publications import DAY, setup_plan

METHOD = WeeklyMethod(risk_free=D("2.75"))


def test_weekly_dates_holiday_and_annualization():
    # Includes a Thursday close, a full-week closure and an intraweek low.
    end = date(2026, 12, 18)
    days = [end - timedelta(weeks=i) for i in range(55, -1, -1) if i != 42]
    days[days.index(date(2026, 6, 19))] = date(2026, 6, 18)
    series = [(day, D("1.00")) for day in days]
    series[-2:] = [(days[-2], D("1.10")), (end, D("1.05"))]
    series.insert(-1, (date(2026, 12, 17), D(".50")))
    plan = Plan(frequency="daily", risk_free=9)
    detail = {}
    raw, matrix, dates = evaluate(series, plan, True, weekly=METHOD, evidence=detail)
    assert detail["observations"] == 55
    assert dates["week"] == "2026-12-11"
    assert dates["three_months"] == "2026-09-18"
    assert dates["six_months"] == "2026-06-18"
    assert dates["one_year"] == "2025-12-19"
    assert raw["week"] == (D("1.05") / D("1.10") - 1) * 100
    assert raw["drawdown_since"] == raw["week"]
    assert raw["annualized"] == (D("1.05") ** (D(52) / 55) - 1) * 100
    assert raw["sharpe"] == (raw["annualized"] - METHOD.risk_free) / raw["volatility"]
    assert matrix[-1]["total"]["display"] == "5.00%"
    assert detail["week"] == {"from_level": "1.10", "to_level": "1.05"}
    assert evaluate(series, plan, True)[0]["drawdown_since"] < -50
    calendar = METHOD.model_copy(update={"windows": "calendar"})
    assert evaluate(series, plan, True, weekly=calendar)[2]["one_year"] == "2025-12-12"


def test_early_annual_never_fabricates_full_year_or_sharpe():
    series = [(date(2026, 1, 16) + timedelta(weeks=i), D(1) + D(i) / 100) for i in range(48)]
    rule = WeeklyMethod(risk_free=2, early_annual=True)
    raw, _, _ = evaluate(series, Plan(), True, weekly=rule)
    assert "annualized" in raw and "sharpe" not in raw and raw["one_year"] is None
    assert "annualized" not in evaluate(series, Plan(short_annual=True), True, weekly=METHOD)[0]
    assert "annualized" not in evaluate(series[2:], Plan(), False, weekly=rule)[0]
    # No previous week. Never jump to a much older Friday.
    sparse = evaluate(series[:2] + series[-1:], Plan(), True, weekly=rule)[0]
    assert sparse["week"] is None and "annualized" not in sparse
    assert "sharpe" not in evaluate([(d, D(1)) for d, _ in series], Plan(), True, weekly=rule)[0]


def test_weekly_method_rejects_bad_settings_and_preserves_legacy_serialization():
    legacy = Profile(product_id="p", share_id="s")
    assert "weekly_method" not in legacy.model_dump(mode="json")
    for value in [dict(risk_free=-1), dict(risk_free=1, windows="other"), dict(early_annual=True)]:
        with pytest.raises(ValidationError):
            WeeklyMethod(**value)


def test_ex_date_reinvestment_and_validation():
    product = SimpleNamespace(id="p", manager_id="m", established_on="2025-06-26")
    profile = Profile(product_id="p", share_id="s", basis="unit", basis_note="test", weekly_method=METHOD)

    def row(day, unit, acc):
        return SimpleNamespace(id=day, valuation_date=day, unit_nav=D(unit),
                               accumulated_nav=D(acc), validation=[]), 1, False

    rows = [
        row("2025-06-26", "1", "1"), row("2025-12-19", "1.2097", "1.2097"),
        row("2025-12-24", "1.0800", "1.2684"), row("2026-12-11", "0.9698", "1.1582"),
        row("2026-12-18", "0.9636", "1.1520"), row("2026-12-21", "0.1234", "1.2345"),
    ]

    def calc(p):
        return calculate(None, product, "s", "2026-12-18", rows, Plan(profiles=[p]))

    assert "2025-12-24" in calc(profile)["issue"]
    p = Profile(**{**profile.model_dump(), "basis": "reinvest", "dividends": {"2025-12-24": "0.1884"}})
    result = calc(p)
    assert result["source"]["nav_date"] == "2026-12-18"
    assert result["windows"]["one_year"] == "2025-12-19"
    assert round(result["raw"]["since"], 2) == D("13.17")
    assert round(result["raw"]["one_year"], 2) == D("-6.45")
    assert round(result["raw"]["week"], 2) == D("-0.64")
    assert "annualized" not in result["raw"]  # sparse fixture
    assert result["problems"]


def test_single_summary_management_and_legacy_versions(env):
    _, client, ids = env
    base, p, config, data = setup_plan(env, missing=True)
    row = nav_data(p, value="0.91", day=DAY)
    assert client.post(base + "/nav", json={**row, "accumulated_nav": "1.01"}).status_code == 201
    profile = config["profiles"][0]
    profile.update(weekly_method={"risk_free": "2.75", "early_annual": True})
    assert client.put(base + "/publication-plan", json={"revision": 1, "config": config}).status_code == 200

    def preview(revision, mode):
        r = client.post(base + "/publication-preview", json={**data, "mode": mode, "revision": revision})
        assert r.status_code == 200, r.text
        return r.json()["publication"]

    blocked = preview(2, "classic")
    assert any("分红" in problem for problem in blocked["issues"])
    assert blocked["items"][0]["metrics"]["week"]["raw"] is None
    profile.update(basis="reinvest", dividends={DAY: "0.10"})
    assert client.put(base + "/publication-plan", json={"revision": 2, "config": config}).status_code == 200
    items = [preview(3, mode)["items"][0] for mode in ("classic", "summary", "management", "focus")]
    assert len({item["fingerprint"] for item in items}) == 1
    assert items[0]["method"]["policy"] == "weekly/1"
    assert items[0]["metrics"]["week"]["display"] == "1.00%"
    assert items[0]["metrics"]["annualized"]["display"] == "29.53%"
    assert items[0]["metrics"]["sharpe"]["display"] == "未满一年"
    assert "weekly_method" not in client.get(base + "/publication-plan?revision=1").json()["config"]["profiles"][0]
    profile["weekly_method"]["provisional"] = True
    assert client.put(base + "/publication-plan", json={"revision": 3, "config": config}).status_code == 200
    trial = preview(4, "summary")
    assert any("试算" in issue for issue in trial["issues"])
    assert "待复核" in trial["items"][0]["method"]["basis"]
    assert trial["items"][0]["metrics"]["week"]["display"] == "1.00%"
    assert trial["items"][0]["fingerprint"] != items[0]["fingerprint"]
