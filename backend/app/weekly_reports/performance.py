"""One return engine for individual sheets, dashboards, comparison and review."""

import itertools
from bisect import bisect_right
from calendar import monthrange
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, localcontext
from decimal import Decimal as D
from hashlib import sha256

from .models import ReportIndex
from .policy import current_plan

FREQUENCY = {"daily": (252, "日频", 12), "weekly": (52, "周频", 14), "monthly": (12, "月频", 45)}
HORIZONS = ("week", "mtd", "qtd", "month", "three_months", "six_months", "ytd", "one_year", "since")
HUNDRED = D(100)


def shift(day, months):
    year, m = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, m + 1, min(day.day, monthrange(year, m + 1)[1]))


def period_ends(series, mode):
    periods = {}
    for day, level in series:
        period = (
            day if mode == "daily" else day.isocalendar()[:2] if mode == "weekly" else (day.year, day.month)
        )
        periods[period] = (day, level)
    return list(periods.values())


def sample(series, mode):
    result = period_ends(series, mode)
    if result and result[0] != series[0]:
        result.insert(0, series[0])
    return result


def value(raw, missing="区间不足", suffix="%"):
    if raw is None:
        return {"raw": None, "display": missing, "status": "unavailable", "reason": missing}
    rounded = raw.quantize(D(".01"), rounding=ROUND_HALF_UP)
    return {"raw": str(raw), "display": f"{rounded if rounded else D(0):.2f}{suffix}", "status": "observed"}


def drawdown(levels):
    peak, worst = None, D(0)
    for level in levels:
        peak = max(level, peak or level)
        worst = min(worst, level / peak - 1)
    return HUNDRED * worst


def evaluate(series, plan, complete, *, weekly=None, evidence=None):
    mode = "weekly" if weekly else plan.frequency
    per_year, _, tolerance = FREQUENCY[mode]
    dates = [d for d, _ in series]
    start, end = dates[0], dates[-1]
    values = [v for _, v in series]
    ends = period_ends(series, mode)
    freq = ends if ends[0] == series[0] else [series[0], *ends]
    if evidence is not None:
        evidence["observations"] = len(ends)
    young = end < shift(start, 12)
    metrics, windows = {}, {}

    def anchor(day, max_age=tolerance):
        i = bisect_right(dates, day) - 1
        return i if i >= 0 and (day - dates[i]).days <= max_age else None

    def change(i, j):
        return (values[j] / values[i] - 1) * HUNDRED if i is not None and j is not None and j > i else None

    def anchored(day):
        i = anchor(day)
        if i is None and day < start and complete:
            return 0
        return i

    ytd = anchored(date(end.year - 1, 12, 31))
    q_start = date(end.year, (end.month - 1) // 3 * 3 + 1, 1)
    boundaries = {
        "mtd": anchored(end.replace(day=1) - timedelta(days=1)),
        "qtd": anchored(q_start - timedelta(days=1)),
        "week": anchor(end - timedelta(days=7), 6),
        "month": anchor(shift(end, -1)),
        "three_months": anchor(shift(end, -3)),
        "six_months": anchor(shift(end, -6)),
        "one_year": anchor(shift(end, -12)),
        "ytd": ytd,
        "since": 0 if complete else None,
    }
    if weekly and weekly.windows == "weeks":
        # Match the last available observation of the target ISO week.
        # A holiday Friday can end on Thursday. Do not count backwards by
        # number of rows, which drifts by one week after full-week closures.
        for key, count in (("week", 1), ("three_months", 13), ("six_months", 26), ("one_year", 52)):
            sunday = end - timedelta(days=count * 7 + end.weekday() - 6)
            boundaries[key] = None if key == "one_year" and young else anchor(sunday, 6)
    for key, i in boundaries.items():
        metrics[key] = change(i, len(series) - 1)
        if metrics[key] is not None:
            windows[key] = dates[i].isoformat()
            if evidence is not None:
                evidence[key] = {"from_level": str(values[i]), "to_level": str(values[-1])}
    metrics["drawdown_since"] = drawdown(v for _, v in freq) if complete and len(freq) > 1 else None
    if ytd is not None and ytd < len(series) - 1:
        metrics["drawdown_ytd"] = drawdown(v for _, v in sample(series[ytd:], mode))
        if weekly:
            windows["drawdown_ytd"] = dates[ytd].isoformat()
    elapsed = (end - start).days
    allow_early = weekly.early_annual if weekly else plan.short_annual
    if weekly:
        # First observation is the base, not an extra week when the first
        # week also contains another valuation. Count partial weeks once.
        rates = [b[1] / a[1] - 1 for a, b in itertools.pairwise([series[0], *ends])]
        continuous = all((b - a).days <= tolerance for a, b in itertools.pairwise(dates))
    else:
        rates = [b[1] / a[1] - 1 for a, b in itertools.pairwise(freq)]
        continuous = all((b[0] - a[0]).days <= tolerance for a, b in itertools.pairwise(freq))
    if complete and elapsed >= 7 and (not young or allow_early) and (not weekly or continuous):
        exponent = D(52) / len(rates) if weekly else D(365) / elapsed
        annual = ((values[-1] / values[0]) ** exponent - 1) * HUNDRED
        if abs(annual) < D("1e12"):
            metrics["annualized"] = annual
            if metrics["drawdown_since"]:
                metrics["calmar"] = annual / abs(metrics["drawdown_since"])
    if complete and len(rates) >= 2 and continuous:
        mean = sum(rates) / len(rates)
        divisor = len(rates) if weekly else len(rates) - 1
        sd = (sum((r - mean) ** 2 for r in rates) / divisor).sqrt()
        metrics["volatility"] = sd * D(per_year).sqrt() * HUNDRED
        if weekly:
            if not young and sd > D("1e-20") and "annualized" in metrics:
                metrics["sharpe"] = (metrics["annualized"] - weekly.risk_free) / metrics["volatility"]
        elif sd > D("1e-20") and (not young or plan.short_annual):
            rf = (1 + D(plan.risk_free) / HUNDRED) ** (D(1) / per_year) - 1
            metrics["sharpe"] = (mean - rf) / sd * D(per_year).sqrt()
    matrix = []
    for year in range(start.year, end.year + 1):
        months = []
        for m in range(1, 13):
            first = date(year, m, 1)
            last = date(year, m, monthrange(year, m)[1])
            if last < start or first > end:
                months.append(None)
                continue
            i = 0 if first <= start and complete else anchor(first - timedelta(days=1))
            months.append(value(change(i, anchor(min(last, end)))))
        i = 0 if year == start.year and complete else anchor(date(year - 1, 12, 31))
        matrix.append(
            {"year": year, "months": months, "total": value(change(i, anchor(min(date(year, 12, 31), end))))}
        )
    return metrics, matrix, windows


def comparison(session, product, profile, series):
    # Buy and hold, normalized on the first product observation. No look-ahead.
    if not profile.benchmark:
        return "", []
    benchmarks = []
    for w in profile.benchmark:
        cache = session.info.setdefault("publication_indices", {})
        if w.index_id not in cache:
            cache[w.index_id] = session.get(ReportIndex, w.index_id)
        index = cache[w.index_id]
        if not index or index.manager_id != product.manager_id:
            return "基准不可用", []
        # Compare only identical observation dates. Carrying a stale index forward
        # can otherwise create a spurious zero return at a missing boundary.
        prices = [D(index.points[str(d)]) if str(d) in index.points else None for d, _ in series]
        if any(x is None for x in prices):
            return profile.benchmark_name or index.name, []
        benchmarks.append((index.name, [v / prices[0] * w.percent / HUNDRED for v in prices]))
    name = profile.benchmark_name or " + ".join(i[0] for i in benchmarks)
    return name, [(d, sum(b[1][i] for b in benchmarks)) for i, (d, _) in enumerate(series)]


def performance_start(product, profile):
    return (profile and profile.start) or (
        date.fromisoformat(product.established_on) if product.established_on else None
    )


def interval_start(product, profile, rows, requested):
    """Rows are ordered and already bounded by the cutoff. Never backfill the start."""
    origin = performance_start(product, profile)
    floor = max(requested, origin or requested).isoformat()
    return next(
        (
            r.valuation_date
            for r, _, reversal in rows
            if r.valuation_date >= floor and not reversal and not r.validation and r.unit_nav > 0
        ),
        None,
    )


def calculate(session, product, share_id, report_date, rows, plan=None, *, start_date=None):
    plan = plan or current_plan(session, product.manager_id)
    profile = next((p for p in plan.profiles if p.share_id == share_id and p.product_id == product.id), None)
    if not profile or profile.basis == "pending":
        return {}
    weekly = profile.weekly_method
    _, label, tolerance = FREQUENCY["weekly" if weekly else plan.frequency]
    origin = performance_start(product, profile)
    if start_date:
        actual = interval_start(product, profile, rows, start_date)
        if not actual or actual > report_date:
            return {"issue": "自选区间内没有可用净值"}
        origin = date.fromisoformat(actual)
    eligible = [
        (date.fromisoformat(r.valuation_date), r, v, rev)
        for r, v, rev in rows
        if r.valuation_date <= report_date and (not origin or r.valuation_date >= origin.isoformat())
    ]
    if any(row[0] >= nxt[0] for row, nxt in itertools.pairwise(eligible)):
        return {"issue": "有效净值日期重复或倒序，请核对"}
    if not eligible:
        return {"issue": "业绩起算日后无有效净值"}
    if any(rev or r.validation or r.unit_nav <= 0 for _, r, _, rev in eligible):
        return {"issue": "业绩区间存在撤销或校验异常，待核对"}
    start, end = eligible[0][0], eligible[-1][0]
    if (date.fromisoformat(report_date) - end).days > tolerance:
        return {"issue": "净值日期距离报告日过远"}
    dividends = {d: x for d, x in profile.dividends.items() if d <= end and (not origin or d >= origin)}
    splits = {d: x for d, x in profile.splits.items() if d <= end and (not origin or d >= origin)}
    if start_date:
        # The base is already ex-dividend / post-split. Only later events accrue.
        dividends.pop(start, None)
        splits.pop(start, None)
    events = dividends.keys() | splits.keys()
    if not events <= {d for d, *_ in eligible} or start in events:
        return {"issue": "分红或拆分日缺少当日或前序单位净值"}
    if weekly:
        # Changes in the two NAV columns are evidence to check, never an
        # instruction to silently create a dividend or split.
        for (_, before, *_), (day, row, *_) in itertools.pairwise(eligible):
            if day in splits:
                continue
            if not before.accumulated_nav or not row.accumulated_nav:
                return {"issue": f"{day} 缺少本期或前期累计净值，无法核对分红"}
            change = (row.accumulated_nav - row.unit_nav) - (before.accumulated_nav - before.unit_nav)
            if abs(change - dividends.get(day, D(0))) > D("0.0001"):
                return {"issue": f"{day} 累计与单位净值差额的变化与分红记录不符，请核对分红或拆分"}
    with localcontext() as ctx:
        ctx.prec = 42
        factor, series = D(1), []
        for day, row, _, _ in eligible:
            if day in events:
                factor *= splits.get(day, D(1)) + dividends.get(day, D(0)) / row.unit_nav
            series.append((day, row.unit_nav * factor))
        complete = start == origin
        evidence = {}
        raw, matrix, windows = evaluate(
            series, plan, complete, weekly=weekly, evidence=evidence if weekly else None
        )
        name, b = comparison(session, product, profile, series)
        benchmark = evaluate(b, plan, complete, weekly=weekly)[0] if b else {}
        compared = []
        if b:
            for (day, p), (_, ref) in zip(series, b):
                base = p / series[0][1]
                compared.append(
                    {
                        "date": day.isoformat(),
                        "fund": str((base - 1) * 100),
                        "index": str((ref - 1) * 100),
                        "excess": str((base - ref) * 100),
                    }
                )
        problems = []
        if not complete:
            problems.append("缺少业绩起算日净值，成立以来指标不可用")
        if len(series) < 2:
            problems.append("收益计算至少需要两期有效净值")
        if profile.benchmark and not b:
            problems.append("基准与净值日期未完全匹配，请补齐同日点位")
        if any((after[0] - before[0]).days > tolerance for before, after in itertools.pairwise(series)):
            problems.append("净值采样存在较长间隔，请核实缺口及回撤")
        basis = "除息日按单位净值再投资" if profile.basis == "reinvest" else "已核定无分红的单位净值"
        if splits:
            basis = "按原份额折算，现金分红按除息日再投资"
        if weekly and weekly.provisional:
            problems.append("周报参数为试算值，请在份额资料复核起算日、分红与无风险利率")
            basis = "试算待复核 · " + ("单位净值" if profile.basis == "unit" else basis)
        source = {
            "kind": "calculated",
            "report_date": report_date,
            "nav_date": end.isoformat(),
            "start": start.isoformat(),
            "frequency": label,
            "basis": basis,
            "policy": "performance/1",
            "risk_free": str(plan.risk_free),
            "short_annual": plan.short_annual,
            "note": profile.basis_note,
            "splits": {str(d): str(x) for d, x in splits.items()},
            "dividends": {str(d): str(x) for d, x in dividends.items()},
            "series": sha256(repr([(r.id, v) for _, r, v, _ in eligible]).encode()).hexdigest(),
        }
        # Reviews track the actual observations. The requested date is kept on
        # the job and publication, so equal inputs retain any prior rejection.
        if weekly:
            source.update(
                policy="weekly/1",
                windows=weekly.windows,
                observations=evidence.pop("observations"),
                provisional=weekly.provisional,
                risk_free=str(weekly.risk_free),
                short_annual=weekly.early_annual,
            )
        return {
            "raw": raw,
            # Only a different effective interval needs its own review history.
            "review_start": start.isoformat()
            if start_date and start != performance_start(product, profile)
            else None,
            "levels": [str(series[0][1]), str(series[-1][1])],
            "evidence": evidence,
            "source": source,
            "benchmark_name": name,
            "monthly": matrix,
            "windows": windows,
            "comparison": compared,
            "problems": problems,
            "young": end < shift(start, 12),
            "benchmark": {
                k: value(benchmark.get(k), "区间不足" if b else "缺基准" if name else "未绑定")
                for k in (*HORIZONS, "drawdown_ytd", "drawdown_since")
            },
            "excess": {
                k: value(
                    raw[k] - benchmark[k] if raw.get(k) is not None and benchmark.get(k) is not None else None
                )
                for k in HORIZONS
            },
        }
