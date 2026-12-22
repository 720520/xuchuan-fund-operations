import { PublicationDocument } from "./PublicationDocument";
import { CanvasDocument } from "./CanvasDocument";
import { CartesianGrid, Line, LineChart, XAxis, YAxis } from "recharts";
import { Children, isValidElement, useSyncExternalStore } from "react";
import type { DisplayValue, PreviewSnapshot } from "./types";

const performanceColumns = [
  ["week", "近一周"], ["three_months", "近三月"], ["six_months", "近半年"],
  ["ytd", "今年以来"], ["one_year", "近一年"], ["since", "成立以来"],
  ["drawdown_ytd", "今年以来\n最大回撤"], ["drawdown_since", "成立以来\n最大回撤"],
];

function Value({ value, nav = false }: { value?: DisplayValue; nav?: boolean }) {
  if (!value) throw new Error("Missing display value");
  return <span data-metric-value={value.raw ?? "unavailable"} className={`${nav ? "nav-value " : ""}${value.status === "unavailable" ? "unavailable" : ""}`}>
    {value.display}
  </span>;
}

function SectionTitle({ number, children, note }: { number: string; children: React.ReactNode; note?: string }) {
  return <div className="section-title"><span className="section-number">{number}</span><h2>{children}</h2>{note && <span className="section-note">{note}</span>}</div>;
}

function ReportBody({ report, children }: { report: PreviewSnapshot; children: React.ReactNode }) {
  const sections = Children.toArray(children).filter(isValidElement<{ "data-section"?: string }>);
  const order = report.editorial?.section_order || ["information", "performance", "monthly", "chart", "strategy", "terms"];
  const hidden: string[] = report.editorial?.hidden_sections || [];
  return <main className="report-body">{sections.filter(s => !hidden.includes(s.props["data-section"] || "chart")).sort((a, b) => order.indexOf((a.props["data-section"] || "chart") as typeof order[number]) - order.indexOf((b.props["data-section"] || "chart") as typeof order[number]))}</main>;
}

function NavChart({ report }: { report: PreviewSnapshot }) {
  const printMode = useSyncExternalStore(
    callback => { const media = matchMedia("print"); media.addEventListener("change", callback); return () => media.removeEventListener("change", callback); },
    () => matchMedia("print").matches,
  );
  const data = report.chart_points.map(p => ({ date: p.date, value: p.value === null ? null : Number(p.value) }));
  const values = data.map(p => p.value).filter((v): v is number => v !== null);
  const demo = report.data_status === "layout_demo";
  const bottom = Math.floor((Math.min(...(values.length ? values : [1])) - .025) * 20) / 20;
  const top = Math.ceil((Math.max(...(values.length ? values : [1])) + .025) * 20) / 20;
  const ticks = data.length ? [...new Set(Array.from({ length: 6 }, (_, i) => data[Math.round(i * (data.length - 1) / 5)].date))] : [];
  return <section className="report-section chart-section" data-no-split>
    <SectionTitle number="03" note={demo ? "合成序列 · 仅验证图形显示" : "来源净值 · 非复权收益曲线"}>业绩曲线</SectionTitle>
    <div className="chart-heading"><h3>{report.chart_title}</h3><div><span>{demo ? "演示末值" : "截至日累计净值"}</span><strong>{report.metrics.accumulated_nav.display}</strong></div></div>
    <div className="nav-chart" role="img" aria-label={`${report.chart_title}，${demo ? "合成数据" : "来源净值，未经收益核定"}`}>
      {values.length ? <LineChart width={1176} height={printMode ? (report.template === "monthly" ? 200 : 260) : 375} data={data} margin={{ top: 15, right: 65, bottom: 15, left: 6 }}>
        <CartesianGrid stroke="#e5e9ee" vertical={false} />
        <XAxis dataKey="date" ticks={ticks} interval={0} minTickGap={0} tickLine={false} axisLine={{ stroke: "#dce2eb" }} tick={{ fill: "#667184", fontSize: 16 }} tickFormatter={d => String(d).replaceAll("-", "/")} height={32} />
        <YAxis domain={[bottom, top]} tickCount={6} width={66} tickLine={false} axisLine={false} tick={{ fill: "#667184", fontSize: 17 }} tickFormatter={n => Number(n).toFixed(2)} />
        <Line type="linear" dataKey="value" stroke="#3f70ba" strokeWidth={3} dot={values.length === 1} isAnimationActive={false} />
      </LineChart> : <p className="chart-empty">暂无可用累计净值，请补齐所选份额的数据。</p>}
    </div>
    <p className="chart-footnote">{demo ? "图表末值与上方演示累计净值一致。正式报告将绑定核定份额、截止日及来源版本。" : "曲线使用所选份额已存档累计净值；缺失及异常点不作插值，不作为复权收益。"}</p>
  </section>;
}

export function ReportDocument({ report }: { report: PreviewSnapshot }) {
  if (report.publication) return <PublicationDocument edition={report.publication} day={report.report_date} />;
  if (report.editorial?.layout_mode === "canvas" && report.editorial.canvas) return <CanvasDocument layout={report.editorial.canvas} report={report} />;
  const p = report.product;
  const demo = report.data_status === "layout_demo";
  const information = [
    ["成立日期", p.inception_date], ["策略分类", p.strategy],
    ["年化收益率", report.metrics.annualized.display], ["夏普比率", report.metrics.sharpe.display],
    ["单位净值", report.metrics.unit_nav.display], ["累计净值", report.metrics.accumulated_nav.display],
  ];
  return <article className={`weekly-report ${report.template}`} data-report-root>
    <header className="report-header" data-no-split>
      <div className="header-top"><div className="brand"><span className="brand-mark">{demo ? "吉" : "报"}</span><span>{demo ? "吉余" : "产品周报"}<span className="brand-caption">{demo ? "产品周报" : "内部核对"}</span></span></div><span className="edition">WEEKLY REPORT <i /> {demo ? "排版验证版" : "未核定草稿"}</span></div>
      <div className="header-main"><div className="header-product"><h1>{report.editorial?.title || p.name}</h1><p>{!demo && <>{p.name}<br /></>}{p.code} <b>·</b> {p.share_label} <b>·</b> {p.strategy}</p></div><div className="report-date"><span>报告日期</span><strong>{report.report_date.replaceAll("-", "/")}</strong><small>净值截止 {(report.nav_date || "暂无净值").replaceAll("-", "/")}</small></div></div>
      <div className="orange-rule" />
    </header>
    <div className="demo-notice" data-no-split><strong>{demo ? "排版样张" : "内部草稿"}</strong><span>{report.notice}</span></div>
    <ReportBody report={report}>
      <section data-section="information" className="report-section" data-no-split>
        <SectionTitle number="01" note={demo ? "资料参考原图 · 待业务核定" : "产品主档 · 待核对"}>产品信息</SectionTitle>
        <div className="info-grid">{information.map(([label, value], i) => <div className={i >= 4 ? "nav-cell" : ""} key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>
      </section>
      <section data-section="performance" className="report-section" data-no-split>
        <SectionTitle number="02" note={demo ? "单位：% · 演示指标" : "收益口径未核定"}>收益指标</SectionTitle>
        <table className="performance-table"><colgroup><col style={{ width: "17%" }} />{performanceColumns.map(([key], i) => <col key={key} style={{ width: i > 5 ? "12.5%" : "9.666%" }} />)}</colgroup><thead><tr><th>收益区间</th>{performanceColumns.map(([key, label]) => <th key={key}>{label}</th>)}</tr></thead>
          <tbody><tr><th>{p.short_name}<small>{demo ? "合成数据" : "待核定"}</small></th>{performanceColumns.map(([key]) => <td key={key}><Value value={report.metrics[key]} /></td>)}</tr>
            <tr><th>参考基准<small>{demo ? "非实际指数" : report.benchmark_name || "未绑定"}</small></th>{performanceColumns.map(([key]) => <td key={key}><Value value={report.benchmark[key]} /></td>)}</tr></tbody></table>
        <p className="table-note">{demo ? "收益数字与曲线均为排版测试数据，不代表该产品或任何基准的真实表现。" : report.method ? report.method.basis + " · " + report.method.frequency : "收益口径待核定，请先设置份额业绩资料。"}</p>
      </section>
      {report.template === "monthly" && <section data-section="monthly" className="report-section monthly-section">
        <div className="monthly-heading"><h3>月度收益</h3><span>{demo ? "演示数据" : "待接入核定月收益"} · 截至 {(report.nav_date || report.report_date).slice(5).replace("-", "/")}</span></div>
        <table className="monthly-table"><thead><tr><th>年度</th>{Array.from({ length: 12 }, (_, i) => <th key={i}>{i + 1}月</th>)}<th>合计</th></tr></thead><tbody>{report.monthly.map(row => <tr key={row.year}><th>{row.year}</th>{row.months.map((m, i) => <td key={i} className={m?.raw && Number(m.raw) < 0 ? "negative-month" : ""}>{m ? <Value value={m} /> : "—"}</td>)}<td className="year-total"><Value value={row.total} /></td></tr>)}</tbody></table>
        <p className="table-note">{demo ? "合计使用未舍入的月收益连乘计算；“—”表示演示区间外，不按零收益处理。" : report.monthly.length ? "按各月最后可用净值计算，未结束的月份截至本期净值日。" : "月度收益尚未核定。"}</p>
      </section>}
      <NavChart report={report} />
      <section data-section="strategy" className="report-section strategy-section">
        <SectionTitle number="04" note={demo ? "参考样例文案 · 未核定" : "可编辑文案 · 待核对"}>策略介绍</SectionTitle>
        {(report.strategy_text || "暂无策略介绍，可在左侧编辑。").split("\n").filter(Boolean).map((text, i) => <p className="strategy-copy" key={i}>{text}</p>)}
        {report.feature_text && <aside className="feature-box" data-no-split><strong>产品特点</strong><p>{report.feature_text}</p></aside>}
      </section>
      <section data-section="terms" className="report-section terms-section">
        <SectionTitle number="05" note="条款待核对 · 以核定版本为准">产品要素</SectionTitle>
        <div className="terms-band">{p.short_name} <span>{p.share_label}</span></div>
        <table className="terms-table"><colgroup><col style={{ width: "17%" }} /><col style={{ width: "33%" }} /><col style={{ width: "17%" }} /><col style={{ width: "33%" }} /></colgroup><thead className="print-terms-head"><tr><th colSpan={4}>产品条款 · {p.short_name} · 待核定</th></tr></thead><tbody>{report.terms.map(row => <tr key={row.left_label}><th>{row.left_label}</th><td>{row.left_value}</td><th>{row.right_label}</th><td>{row.right_value}</td></tr>)}</tbody></table>
      </section>
    </ReportBody>
    <footer className="report-footer" data-no-split><strong>{demo ? "样张说明" : "草稿说明"}</strong><p>{demo ? "本页仅验证周报版式与导出效果。净值、收益、基准及曲线为合成演示数据，不代表实际产品业绩。产品名称和说明参考用户提供的历史周报，份额、费用及条款尚未核定，不得作为正式产品材料对外使用。" : "本报告为内部核对草稿。所选份额的净值按保存版本冻结；收益口径、基准与编辑文案未经核定，不构成正式产品业绩材料。"}</p><div><span>{demo ? "吉余产品周报 · 内部排版验证" : `${report.brand_name || ""} · 内部核对`}</span><span>模板 {report.template === "monthly" ? "MONTHLY" : "STANDARD"} / {demo ? "V0.1" : `草稿 V${report.saved_revision || "待保存"}`}</span></div></footer>
  </article>;
}
