import type { CSSProperties, ReactNode } from "react";
import type { Edition, EditionItem as Item } from "./publication-model";
import "./publication.css";

const cell = (p: Item, k: string) =>
  p.actual_start !== undefined && p.metrics[k]?.raw == null ? "—" : p.metrics[k]?.display || "—";
const actualRange = (p: Item) => p.actual_start && p.nav_date
  ? fmt(p.actual_start) + " 至 " + fmt(p.nav_date) : "区间内暂无有效净值";
const label = (p: Item) => p.profile.alias;
const share = (p: Item) => p.product.share_label;
const fmt = (s: string) => s.replaceAll("-", "/");
const weekly = [
  ["week", "近一周"],
  ["month", "近一月"],
  ["three_months", "近三月"],
  ["six_months", "近半年"],
  ["ytd", "今年以来"],
  ["one_year", "近一年"],
  ["since", "成立以来"],
  ["drawdown_ytd", "今年以来最大回撤"],
  ["drawdown_since", "成立以来最大回撤"],
];

const primaryPeriod = {
  weekly: ["week", "近一周"],
  monthly: ["mtd", "本月以来"],
  quarterly: ["qtd", "本季以来"],
  annual: ["ytd", "今年以来"],
};
function Title({ children }: { children: ReactNode }) {
  return <h2 className="rp-title">{children}</h2>;
}
function NavChart({ item: p, small = false }: { item: Item; small?: boolean }) {
  const mode = p.profile.chart,
    nav = mode === "nav";
  const values = nav
    ? p.chart_points.map((x) => ({ d: x.date, v: x.value == null ? null : Number(x.value), b: null }))
    : p.comparison.map((x) => ({
        d: x.date,
        v: Number(mode === "excess" ? x.excess : x.fund),
        b: mode === "compare" ? Number(x.index) : null,
      }));
  const nums = values.flatMap((x) => [x.v, x.b]).filter((n): n is number => n !== null && Number.isFinite(n));
  if (!nums.length) return <div className="rp-empty">{nav ? "缺少累计净值" : "请核对收益口径与基准覆盖区间"}</div>;
  const W = small ? 822 : 1196,
    H = small ? 360 : 462;
  const lo = nums.reduce((a, b) => Math.min(a, b)),
    hi = nums.reduce((a, b) => Math.max(a, b)),
    pad = (hi - lo) * 0.1 || Math.max(0.01, Math.abs(lo) * 0.03);
  const low = lo - pad,
    high = hi + pad,
    y = (n: number) => H - 76 - ((n - low) / (high - low)) * (H - 97);
  const first = Date.parse(values[0].d),
    span = Date.parse(values.at(-1)!.d) - first;
  const x = (i: number) => (span ? 92 + ((Date.parse(values[i].d) - first) / span) * (W - 124) : W / 2);
  const steps = Math.min(values.length, small ? 7 : 11),
    ticks = [0];
  if (steps > 1) {
    for (let i = 1; i < steps - 1; i++) {
      const k = values.findIndex((_, j) => x(j) >= 92 + (i * (W - 124)) / (steps - 1));
      if (k > 0 && x(k) - x(ticks.at(-1)!) > 79 && x(values.length - 1) - x(k) > 79) ticks.push(k);
    }
    ticks.push(values.length - 1);
  }
  const line = (key: "b" | "v", color: string) => {
    let move = true,
      path = "";
    const isolated: ReactNode[] = [];
    values.forEach((point, i) => {
      const n = point[key];
      if (n === null) {
        move = true;
        return;
      }
      if (move && values[i + 1]?.[key] == null)
        isolated.push(<circle key={i} cx={x(i)} cy={y(n)} r="4" fill={color} />);
      path += (move ? "M" : "L") + x(i).toFixed(2) + " " + y(n).toFixed(2) + " ";
      move = false;
    });
    return (
      <>
        <path
          d={path}
          fill="none"
          stroke={color}
          strokeWidth={small ? 3.4 : 4}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        {isolated}
      </>
    );
  };
  return (
    <figure className="rp-figure">
      <figcaption>
        {label(p)} · {nav ? "累计净值" : mode === "compare" ? "区间累计收益" : "累计超额收益"}
        {mode === "compare" && (
          <small>
            <span style={{ color: "var(--blue)" }}>━━ 产品</span>　
            <span style={{ color: "var(--orange)" }}>━━ {p.benchmark_name}</span>
          </small>
        )}
      </figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="业绩曲线">
        {Array.from({ length: 7 }, (_, i) => {
          const v = low + ((high - low) * i) / 6;
          return (
            <g key={i}>
              <line x1="92" x2={W - 25} y1={y(v)} y2={y(v)} stroke="#dbe2ea" strokeWidth="1.4" />
              <text x="78" y={y(v) + 6} textAnchor="end">
                {v.toFixed(nav ? (high - low < 0.05 ? 4 : 2) : 1)}
                {nav ? "" : "%"}
              </text>
            </g>
          );
        })}
        {ticks.map((i) => (
          <text key={i} textAnchor="end" transform={`translate(${x(i) + 8} ${H - 52}) rotate(-34)`}>
            {fmt(values[i].d)}
          </text>
        ))}
        {mode === "compare" && line("b", "var(--orange)")}
        {line("v", "var(--blue)")}
      </svg>
    </figure>
  );
}

function Information({ p }: { p: Item }) {
  const cells = [
    ["产品名称", p.product.name],
    ["成立日期", p.product.inception_date],
    ["策略分类", p.profile.category],
    ["年化收益率", cell(p, "annualized"), "annualized"],
    ["夏普比率", cell(p, "sharpe"), "sharpe"],
    ["单位净值", cell(p, "unit_nav"), "unit_nav"],
    ["累计净值", cell(p, "accumulated_nav"), "accumulated_nav"],
  ];
  return (
    <section>
      <Title>产品信息</Title>
      <table className="rp-info">
        <thead>
          <tr>
            {cells.map(([k]) => (
              <th key={k}>{k}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            {cells.map(([k, v, metric]) => (
              <td key={k} data-rp-share={metric ? p.share_id : undefined} data-rp-key={metric}>{v}</td>
            ))}
          </tr>
        </tbody>
      </table>
    </section>
  );
}

function Performance({ p, period }: { p: Item; period: Edition["period"] }) {
  const periods = p.actual_start !== undefined
    ? [["since", "区间收益"], ["drawdown_since", "区间最大回撤"]]
    : [
    primaryPeriod[period],
    ...weekly.filter(([k]) => k !== "week" && k !== primaryPeriod[period][0]),
  ].map(([k, title]) => [
    k,
    p.method && p.method.start !== p.product.inception_date ? title.replace("成立以来", "起算以来") : title,
  ]);
  return (
    <section>
      <Title>收益指标{p.method ? `（${p.method.frequency}）` : ""}</Title>
      <table className={p.actual_start !== undefined ? "rp-interval" : "rp-performance"}>
        <thead>
          <tr>
            <th>收益指标</th>
            {periods.map(([k, title]) => (
              <th key={k}>{title}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <th>{label(p)}</th>
            {periods.map(([k]) => (
              <td key={k} data-rp-share={p.share_id} data-rp-key={k}>{cell(p, k)}</td>
            ))}
          </tr>
          {p.benchmark_name && (
            <>
              <tr>
                <th>{p.benchmark_name}</th>
                {periods.map(([k]) => (
                  <td key={k}>{p.benchmark[k]?.display || "—"}</td>
                ))}
              </tr>
              <tr>
                <th>超额收益</th>
                {periods.map(([k]) => (
                  <td key={k}>{p.excess[k]?.display || "—"}</td>
                ))}
              </tr>
            </>
          )}
        </tbody>
      </table>
    </section>
  );
}

function Terms({ p, manager }: { p: Item; manager: string }) {
  const t = p.profile;
  const rows = [
    ["管理机构", manager, "托管 / 外包机构", t.custodian],
    ["风险等级", t.risk, "开放日", t.opening],
    ["存续期限", t.term, "锁定期", t.lock],
    ["基金承担费率", t.fees, "投资者承担费率", t.investor_fees],
    ["业绩报酬", t.incentive, "投资范围", t.universe],
  ];
  return (
    <section className="rp-terms">
      <h3>
        {p.product.name} · {share(p)} 份额
      </h3>
      <table>
        <tbody>
          {rows.map(([a, b, c, d]) => (
            <tr key={a}>
              <th>{a}</th>
              <td>{b || "待补充"}</td>
              <th>{c}</th>
              <td>{d || "待补充"}</td>
            </tr>
          ))}
          {t.confirmation && (
            <tr>
              <th>确认规则</th>
              <td colSpan={3}>{t.confirmation}</td>
            </tr>
          )}
        </tbody>
      </table>
    </section>
  );
}

function Focus({ p, period }: { p: Item; period: Edition["period"] }) {
  return (
    <div className="rp-focus">
      <div>
        <Title>持仓分析</Title>
        <p>{p.profile.analysis || "待补充持仓分析"}</p>
        <p>
          <strong>产品定位　</strong>
          {p.profile.positioning || "待补充"}
        </p>
      </div>
      <div>
        <Title>{label(p)}业绩</Title>
        <table>
          <tbody>
            <tr>
              <th>成立日期</th>
              <td>{p.product.inception_date}</td>
            </tr>
            <tr>
              <th>{p.actual_start !== undefined ? "实际区间" : "报告日期"}</th>
              <td>{p.actual_start !== undefined ? actualRange(p) : fmt(p.report_date)}</td>
            </tr>
            <tr>
              <th>{label(p)}</th>
              <td>收益指标</td>
            </tr>
            {[
              ["accumulated_nav", "累计净值"],
              p.actual_start !== undefined ? ["since", "区间收益"] : primaryPeriod[period],
              ["annualized", "年化收益率"],
              ["drawdown_since", "最大回撤"],
              ["sharpe", "夏普比率"],
            ].map(([key, name]) => (
              <tr key={key}>
                <th>{name}</th>
                <td data-rp-share={p.share_id} data-rp-key={key}>{cell(p, key)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <Title>品种选择标准</Title>
        <p>{p.profile.selection || "待补充"}</p>
      </div>
    </div>
  );
}

function Summary({ edition: e }: { edition: Edition }) {
  const internal = e.layout === "management";
  const keys = internal
    ? ["net_assets", "total_shares", "week", "month", "ytd", "volatility", "drawdown_ytd", "calmar"]
    : [
        "unit_nav",
        "accumulated_nav",
        "week",
        "six_months",
        "one_year",
        "since",
        "annualized",
        "drawdown_since",
        "sharpe",
      ];
  const names = internal
    ? ["资产净值", "总份额", "近一周", "近一月", "今年以来", "年化波动", "年内回撤", "卡玛"]
    : ["单位净值", "累计净值", "近一周", "近半年", "近一年", "累计收益", "年化收益", "最大回撤", "夏普"];
  const periodColumn = primaryPeriod[e.period];
  if (e.start_date) {
    keys.splice(2, keys.length, "since", "annualized", "drawdown_since", "sharpe");
    names.splice(2, names.length, "区间收益", "年化收益", "最大回撤", "夏普");
    if (internal) {
      keys.push("volatility", "calmar");
      names.push("年化波动", "卡玛");
    }
  } else if (!keys.includes(periodColumn[0])) {
    keys[2] = periodColumn[0];
    names[2] = periodColumn[1];
  }
  return (
    <>
      <Title>{internal ? "管理层监测 · 按份额列示" : "产品信息"}</Title>
      <table className={internal ? "rp-summary rp-oversight" : "rp-summary"}>
        <thead>
          <tr>
            <th>产品 / 份额</th>
            <th>{e.start_date ? "实际区间" : internal ? "净值日" : "波动分组"}</th>
            <th>策略分类</th>
            {names.map((n) => (
              <th key={n}>{n}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {e.items.map((p) => (
            <tr key={p.share_id}>
              <th>
                {label(p)} · {share(p)}
              </th>
              <td className={e.start_date ? "rp-actual" : ""}>
                {e.start_date ? actualRange(p) : internal ? p.nav_date : p.profile.volatility || "—"}
              </td>
              <td>{p.profile.category}</td>
              {keys.map((k) => (
                <td key={k} data-rp-share={p.share_id} data-rp-key={k}>{cell(p, k)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {internal ? (
        <>
          <Title>数据检查</Title>
          <p>{[...e.waits, ...e.issues].join("\n") || "各份额本期数据已齐备，请核对统计区间和来源。"}</p>
          <Title>统计区间与基准</Title>
          {e.items.map((p) => (
            <p key={p.share_id}>
              {label(p)} · {share(p)}　{e.start_date ? actualRange(p) : (p.method?.start || "待核定") + " 至 " + (p.nav_date || "待补")}　{p.method?.basis}　
              {p.benchmark_name || "未绑定基准"}
            </p>
          ))}
        </>
      ) : (
        <>
          {e.items
            .filter((p) => p.profile.highlight)
            .map((p) => (
              <section className="rp-highlight" key={p.share_id}>
                <Title>
                  {label(p)} · {share(p)} 份额
                </Title>
                <div>
                  <NavChart item={p} small />
                  <p>{p.profile.strategy || "待补充策略介绍"}</p>
                </div>
              </section>
            ))}
          <Title>公司简介</Title>
          <p>{e.intro || "待补充"}</p>
        </>
      )}
    </>
  );
}

export function PublicationDocument({ edition: e, day }: { edition: Edition; day: string }) {
  const p = e.items[0],
    multi = e.layout === "summary" || e.layout === "management",
    focus = e.layout === "focus";
  const heading = multi
    ? e.brand + (e.layout === "summary" ? "产品" : "管理") + e.period_label
    : focus
      ? e.manager
      : p.product.name;
  const cutoffs = [...new Set(e.items.map((it) => it.nav_date || "缺失"))];
  return (
    <article
      data-report-root
      className={`rp-sheet rp-${e.font}`}
      style={{ "--blue": e.primary, "--orange": e.accent } as CSSProperties}
    >
      <header>
        <div className="rp-logo">{e.logo ? <img src={e.logo} alt="机构标识" /> : e.brand.slice(0, 1)}</div>
        <div className="rp-heading">
          <h1 style={{ fontSize: heading.length > 22 ? 33 : 41 }}>{heading}</h1>
          {!multi && (
            <small>
              {focus ? p.product.name : e.brand}　·　{share(p)} 份额　/　{e.period_label}
              {e.start_date && "　·　实际区间 " + actualRange(p)}
            </small>
          )}
        </div>
        <div className="rp-date">
          {e.start_date ? fmt(e.start_date) + " 至 " + fmt(day) : "报告日期　" + fmt(day)}
          <small>{e.sample ? "演示样张 · 合成数据" : "内部核对 · 请勿外发"}</small>
        </div>
      </header>
      <main>
        {multi ? (
          <Summary edition={e} />
        ) : (
          <>
            {focus ? (
              <Focus p={p} period={e.period} />
            ) : (
              <>
                <Information p={p} />
                <Performance p={p} period={e.period} />
              </>
            )}
            <section>
              <Title>业绩曲线</Title>
              <NavChart item={p} />
            </section>
            {!e.start_date && e.period !== "weekly" && (
              <section>
                <Title>月度收益 · 截至报告期末</Title>
                <table className="rp-month">
                  <thead>
                    <tr>
                      <th>年份</th>
                      {Array.from({ length: 12 }, (_, i) => (
                        <th key={i}>{i + 1}月</th>
                      ))}
                      <th>年内</th>
                    </tr>
                  </thead>
                  <tbody>
                    {p.monthly.map((row) => (
                      <tr key={row.year}>
                        <th>{row.year}</th>
                        {row.months.map((m, i) => (
                          <td key={i}>{m?.display || "—"}</td>
                        ))}
                        <td>{row.total.display}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
            {!focus && (
              <>
                <Title>策略介绍</Title>
                <p>{p.profile.strategy || "待补充策略介绍"}</p>
              </>
            )}
            <Terms p={p} manager={e.manager} />
          </>
        )}
      </main>
      <footer>
        <div>
          净值截至 {cutoffs.join(" / ")}
          {!multi &&
            p.method &&
            `　·　${e.start_date ? "区间起点" : "业绩起算"} ${p.method.start}　·　${p.method.basis}　·　${p.method.frequency}　·　无风险年利率 ${p.method.risk_free}%`}
        </div>
        <strong>声明　</strong>
        {!multi && p.profile.notice && p.profile.notice + "　"}
        {e.disclaimer || "仅供内部复核，产品条款以生效合同及核定资料为准。"}
        {e.sample && "　本页使用合成数据，仅作版式演示。"}
        {e.issues.length + e.waits.length > 0 && "　存在待核对事项，详情见报表中心。"}
      </footer>
    </article>
  );
}
