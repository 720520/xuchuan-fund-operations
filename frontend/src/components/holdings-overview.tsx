import { Fragment, useMemo, useState } from "react";
import { ArrowLeft, ArrowUpRight, Info, RefreshCw, SlidersHorizontal } from "lucide-react";
import { Button } from "./ui/button";
import { Empty, ErrorNote } from "./workspace-primitives";
import { useQueryResource } from "../query-resource";
import { valuationAmount as amount, type ValuationDetail } from "../valuation";
import { aggregateHoldings, coverageLabels, fundingRows, holdingKind, kindLabels,
  portfolioStats, selectScope, shortProduct, type HoldingGroup, type HoldingKind, type HoldingRow,
  type HoldingsOverview, type OverviewProduct } from "../holdings-overview";
import { HoldingsChart, ProductScaleChart, type ChartDetail } from "./holdings-overview-charts";
import "../holdings-overview.css";

type View = "overview" | "detail" | "coverage" | "method";
type Detail = ChartDetail;
const pct = (n: number | null, denominator: number | null) => n === null || !denominator ? "—" : `${(n / denominator * 100).toFixed(2)}%`;


export function HoldingsOverviewPanel({ managerId, revision }: { managerId: string; revision: number }) {
  const [day, setDay] = useState(""), [localRevision, setLocalRevision] = useState(0);
  const response = useQueryResource<HoldingsOverview>(`/managers/${managerId}/holdings-overview${day ? `?valuation_date=${day}` : ""}`, revision + localRevision);
  const [selected, setSelected] = useState<string[] | null>(null), [draft, setDraft] = useState<string[]>([]), [picker, setPicker] = useState(false), [pickerError, setPickerError] = useState("");
  const [currency, setCurrency] = useState("CNY"), [view, setView] = useState<View>("overview"), [kind, setKind] = useState<HoldingKind>("future");
  const [detail, setDetail] = useState<Detail>({ kind: "future" }), [byProduct, setByProduct] = useState(false), [page, setPage] = useState(0), [source, setSource] = useState<string | null>(null);
  const data = response.data, products = data?.products || [];
  const { chosen, currencies, activeCurrency, scoped } = useMemo(
    () => selectScope(products, selected, currency), [products, selected, currency],
  );
  const stats = useMemo(() => portfolioStats(scoped), [scoped]);
  const focus = detail.productId ? scoped.find(p => p.id === detail.productId) : undefined;
  const detailStats = useMemo(() => view === "detail" && detail.productId
    ? portfolioStats(focus ? [focus] : []) : stats, [view, focus, detail.productId, stats]);
  const grouped = useMemo(() => {
    if (view !== "detail") return [];
    const rows = detail.kind === "funds" ? fundingRows(detailStats.covered).filter(h => !detail.account || h.code === detail.account)
      : detailStats.rows.filter(h => holdingKind(h) === detail.kind && (!detail.category || h.category === detail.category));
    return aggregateHoldings(rows, byProduct);
  }, [view, detail, detailStats, byProduct]);
  const pageCount = Math.max(1, Math.ceil(grouped.length / 10)), pageIndex = Math.min(page, pageCount - 1);
  const kinds: HoldingKind[] = ["security", "future", "option", "funds", ...(stats.rows.some(h => holdingKind(h) === "other") ? ["other" as const] : [])];
  function openDetail(next: Detail) { setDetail(next); setView("detail"); setPage(0); setSource(null); }
  function openProduct(p: OverviewProduct) {
    const rows = p.snapshot?.holdings || [], kinds: HoldingKind[] = ["future", "option", "security", "other"];
    kinds.sort((a, b) => rows.filter(h => holdingKind(h) === b).length - rows.filter(h => holdingKind(h) === a).length);
    openDetail({ kind: rows.length ? kinds[0] : "funds", productId: p.id });
  }
  function changeScope() { setPage(0); setSource(null); setDetail({ kind }); }
  const scopeName = data?.scope === "authorized_products" ? "授权产品" : "存续产品";
  return <div className="license-home" data-view={view}>
    <div className="page-heading"><div><h1>{({ overview: "牌照总览", detail: "持仓明细", coverage: "产品数据覆盖", method: "数据口径" })[view]}</h1><p>{view === "overview" ? "汇总所选产品的规模与持仓" : "保留产品筛选，随时返回总览。"}</p></div><div className="row-actions"><label className="license-date">估值基准日<input type="date" aria-label="总览估值基准日" value={day || data?.date || ""} onChange={e => { setDay(e.target.value); changeScope(); }} /></label>{day && <Button variant="ghost" onClick={() => { setDay(""); changeScope(); }}>最新日期</Button>}<Button variant="outline" aria-label="刷新持仓总览" disabled={response.loading} onClick={() => setLocalRevision(r => r + 1)}><RefreshCw size={15} />刷新</Button></div></div>
    <ErrorNote error={response.error} />
    {response.error && data && <p role="status" className="license-warning">刷新失败，下方保留上次成功读取的数据。</p>}
    {!data ? <Empty title={response.loading ? "正在读取牌照持仓…" : "暂时无法读取总览"} text="按当前账号的产品权限读取同一估值日的有效明细。" /> : <>
      <div className="license-filter-strip"><section className="license-scope" aria-label="总览产品筛选"><div className="license-scope-row"><div><strong><SlidersHorizontal size={14} />产品范围</strong><span>{selected === null ? `全部${scopeName}` : `已选${chosen.length}只${scopeName}`} · {scoped.length}只 {activeCurrency}{chosen.length !== scoped.length ? `（另${chosen.length - scoped.length}只为其他币种）` : ""}</span></div><div className="row-actions">{currencies.length > 1 && <label>统计币种 <select aria-label="统计币种" value={activeCurrency} onChange={e => { setCurrency(e.target.value); changeScope(); }}>{currencies.map(c => <option key={c}>{c}</option>)}</select></label>}<Button variant="outline" aria-expanded={picker} onClick={() => { setDraft(chosen.map(p => p.id)); setPicker(v => !v); setPickerError(""); }}>选择产品</Button></div></div>
        {selected && chosen.length <= 3 && <p className="license-selected-names">{chosen.map(shortProduct).join(" · ")}</p>}
        {picker && <div className="license-picker"><div className="row-actions"><Button variant="ghost" onClick={() => setDraft(products.map(p => p.id))}>全选</Button><Button variant="ghost" onClick={() => setDraft(products.filter(p => p.snapshot).map(p => p.id))}>仅有明细</Button><Button variant="ghost" onClick={() => setDraft([])}>清空</Button></div><div className="license-options">{products.map(p => <label key={p.id}><input type="checkbox" checked={draft.includes(p.id)} onChange={e => setDraft(v => e.target.checked ? [...v, p.id] : v.filter(id => id !== p.id))} /><span>{shortProduct(p)}<small>{p.code} · {p.currency} · {coverageLabels[p.status]}</small></span></label>)}</div><div className="row-actions"><Button onClick={() => { const ids = products.filter(p => draft.includes(p.id)).map(p => p.id); if (!ids.length) { setPickerError("请至少选择一只产品"); return; } setSelected(ids.length === products.length ? null : ids); setPicker(false); changeScope(); }}>应用筛选</Button><Button variant="ghost" onClick={() => setPicker(false)}>取消</Button><span role="alert" className="form-error">{pickerError}</span></div></div>}
      </section>
      <div className="license-coverage"><span><strong>同日明细覆盖 {stats.covered.length} / {scoped.length}只</strong> · {!scoped.length ? "当前范围没有可统计的产品" : scoped.length - stats.covered.length ? `${scoped.length - stats.covered.length}只未计入，查看原因` : "所选范围同日明细完整"}{!data.date && " · 暂无估值日期"}</span><Button variant="ghost" onClick={() => setView("coverage")}>查看覆盖 ›</Button></div></div>
      {view === "overview" ? <>
        <div className="license-kpis">
          <Metric title="已覆盖净资产" value={amount(stats.net, 1e8)} unit="亿元" note={`仅含${stats.covered.length}只有效明细产品`} onClick={() => setView("coverage")} />
          <Metric title="证券市值" value={amount(stats.security)} unit="万元" note="股票、债券及基金账面价值" onClick={() => openDetail({ kind: "security" })} />
          <Metric title="期货名义金额" value={amount(stats.future, 1e8)} unit="亿元" note={stats.unknownFutures ? `含 ${stats.unknownFutures} 条方向待确认合约` : "多空名义金额绝对值合计"} onClick={() => openDetail({ kind: "future" })} />
          <Metric title={stats.unknownOptions ? "已识别期权卖方负债" : "期权卖方负债"} value={amount(stats.sell)} unit="万元" note={`买方资产 ${amount(stats.buy)}万元${stats.unknownOptions ? " · 有方向待确认" : ""}`} onClick={() => openDetail({ kind: "option" })} />
        </div>
        <div className="license-charts">
          <section className="panel license-scale-panel"><div className="panel-head"><div><h2>产品规模分布</h2><p>已覆盖{stats.covered.length}只产品</p></div><Button variant="ghost" onClick={() => setView("coverage")}>全部产品 ›</Button></div><ProductScaleChart products={stats.covered} open={openProduct} /></section>
          <section className="panel license-holdings-panel"><div className="panel-head"><div><h2>持仓分布</h2><p>按类别比较所选产品</p></div><Button variant="ghost" onClick={() => openDetail({ kind })}>查看明细 ›</Button></div><div className="license-tabs" aria-label="持仓图表分类">{kinds.map(k => <button type="button" key={k} aria-pressed={kind === k} onClick={() => setKind(k)}>{kindLabels[k]}</button>)}</div><HoldingsChart stats={stats} kind={kind} open={openDetail} /></section>
        </div>
        <div className="license-footnote"><span><Info size={14} />期权敏感度及可用资金等数据尚未覆盖</span><Button variant="ghost" onClick={() => setView("method")}>查看口径 ›</Button></div>
      </> : <>
        <div className="license-back"><Button variant="ghost" onClick={() => { setView("overview"); setSource(null); }}><ArrowLeft size={15} />返回总览</Button>{view === "detail" && <><span>{focus ? shortProduct(focus) : detail.category || ({ "1002": "银行存款", "1021": "结算备付金", "1031": "存出保证金" }[detail.account || ""] || `当前所选${scoped.length}只产品`)}</span>{(detail.productId || detail.category || detail.account) && <Button variant="ghost" onClick={() => openDetail({ kind: detail.kind })}>查看全部所选产品</Button>}</>}</div>
        {view === "coverage" && <section className="panel"><div className="panel-head"><h2>产品数据覆盖</h2><span>{data.date || "暂无估值日期"} · {scopeName}范围</span></div><div className="license-table"><table><thead><tr><th>产品</th><th>净资产（万元）</th><th>证券 / 期货 / 期权</th><th>状态</th></tr></thead><tbody>{scoped.map(p => <tr key={p.id}><td><button type="button" onClick={() => openProduct(p)}>{shortProduct(p)}</button><small>{p.code}</small></td><td>{amount(p.snapshot?.summary.net_assets)}</td><td>{p.snapshot ? ["security", "future", "option"].map(k => p.snapshot!.holdings.filter(h => holdingKind(h) === k).length).join(" / ") : "—"}</td><td>{coverageLabels[p.status]}</td></tr>)}</tbody></table></div>{!scoped.length && <p>当前范围没有该币种的存续产品。</p>}</section>}
        {view === "method" && <section className="panel license-method"><h2>统计口径与数据完整度</h2><p>仅使用已采用、有效且无版本冲突的同日估值明细。最新日期来自当前账号可见的存续产品；未覆盖产品不按零处理，也不计入比例分母。不同币种分别汇总，基金持仓不穿透。</p><p>证券按账面市值，期货按合约名义金额；期货冲抵科目不重复计算，也不将名义金额加进资产净值。期权分买方资产和卖方负债；账面价值不能代表方向敞口或最大损失。</p><p>存出保证金不直接等于交易占用保证金，结算备付金不直接等于账户可用资金。原表估值增值不等于当日收益。跨产品方向抵消不代表资金或保证金可以互用。</p><p>当前估值快照未提供完整的 Delta、Gamma、Vega、账户可用资金及准确到期日，暂不计算压力损失或追加保证金；不从合约月份猜测到期日。</p>{stats.unknownDirections > 0 && <p className="license-warning">{stats.unknownDirections}条衍生品持仓买卖方向待确认，尚未纳入多空或期权买卖方分项。</p>}</section>}
        {view === "detail" && <section className="panel"><div className="panel-head"><h2>{detail.category || kindLabels[detail.kind]}明细</h2><div className="license-tabs" aria-label="明细组织方式"><button type="button" aria-pressed={!byProduct} onClick={() => { setByProduct(false); setSource(null); setPage(0); }}>按资产合并</button><button type="button" aria-pressed={byProduct} onClick={() => { setByProduct(true); setSource(null); setPage(0); }}>逐产品明细</button></div></div>
          <div className="license-tabs" aria-label="明细分类">{kinds.map(k => <button type="button" key={k} aria-pressed={detail.kind === k} onClick={() => openDetail({ kind: k, productId: detail.productId })}>{kindLabels[k]}</button>)}</div>
          <p className="license-note">{grouped.length}条 · 金额单位：万元 · 比例分母为已覆盖{detailStats.covered.length}只产品净资产{detail.kind === "future" ? "；名义金额不计入资产净值" : detail.kind === "funds" ? "；仅原表已列示科目，不代表可用资金" : ""}。点击名称查看原表依据。</p>
          <div className="license-table"><table><thead><tr><th>资产 / 合约</th><th>类别 / 方向</th>{detail.kind !== "funds" && <th>数量</th>}<th>{detail.kind === "future" ? "名义金额" : detail.kind === "funds" ? "科目余额" : "账面市值"}</th>{detail.kind !== "funds" && <th>估值增值</th>}<th>{detail.kind === "future" ? "名义 / 净资产" : "占净资产"}</th><th>{byProduct ? "产品" : "覆盖产品"}</th></tr></thead><tbody>{grouped.slice(pageIndex * 10, pageIndex * 10 + 10).map(g => {
            const value = detail.kind === "future" && g.amount !== null ? Math.abs(g.amount) : g.amount;
            return <Fragment key={g.key}><tr><td><button type="button" aria-expanded={source === g.key} onClick={() => setSource(source === g.key ? null : g.key)}>{g.name}</button><small>{g.code}</small></td><td>{["future", "option"].includes(detail.kind) ? g.direction || "方向待确认" : g.category}</td>{detail.kind !== "funds" && <td>{amount(g.quantity, 1)}<small>{["future", "option"].includes(detail.kind) ? "手" : "原表数量"}</small></td>}<td>{amount(value)}</td>{detail.kind !== "funds" && <td>{amount(g.gain)}</td>}<td>{pct(value, detailStats.net)}</td><td>{byProduct ? shortProduct(g.rows[0].product) : `${new Set(g.rows.map(h => h.product.id)).size}只`}</td></tr>{source === g.key && <tr><td colSpan={7}><HoldingSources group={g} revision={revision + localRevision} /></td></tr>}</Fragment>;
          })}</tbody></table></div>{!grouped.length && <Empty title={detailStats.covered.length ? "已覆盖产品暂无该类记录" : "缺少有效明细，无法判断持仓"} text={detail.productId && !focus ? "该产品已不在当前筛选范围内。" : "缺失明细不代表零持仓。"} />}
          <div className="license-pagination"><span>第{pageIndex + 1} / {pageCount}页 · 共{grouped.length}条</span><div className="row-actions"><Button variant="outline" disabled={!pageIndex} onClick={() => { setPage(pageIndex - 1); setSource(null); }}>上一页</Button><Button variant="outline" disabled={pageIndex + 1 >= pageCount} onClick={() => { setPage(pageIndex + 1); setSource(null); }}>下一页</Button></div></div>
        </section>}
      </>}
      <p className="license-footer">{data.date ? `估值快照 ${data.date}` : "暂无估值快照"} · 非实时行情 · {activeCurrency} · 通过刷新读取最新数据{response.loading ? " · 正在更新…" : ""}</p>
    </>}
  </div>;
}

function Metric({ title, value, unit, note, onClick }: { title: string; value: string; unit: string; note: string; onClick: () => void }) {
  return <button type="button" className="license-metric" onClick={onClick}><span>{title}<ArrowUpRight size={13} /></span><strong>{value}<small>{unit}</small></strong><small>{note}</small></button>;
}
function HoldingSources({ group, revision }: { group: HoldingGroup; revision: number }) {
  return <div className="license-sources"><strong>{group.name} · 原表依据</strong>{group.rows.map(h => <HoldingSource key={`${h.product.id}:${h.code}:${h.row}`} row={h} revision={revision} />)}</div>;
}
function HoldingSource({ row: h, revision }: { row: HoldingRow; revision: number }) {
  const snapshot = h.product.snapshot!;
  const response = useQueryResource<ValuationDetail>(`/products/${h.product.id}/valuations/${snapshot.date}?snapshot_id=${snapshot.id}`, revision);
  const detail = response.data, source = detail?.sources.find(s => s.id === detail.primary_document_id);
  return <div className="license-source"><strong>{shortProduct(h.product)}</strong><p>原表金额 {amount(h.market_value)}万元 · 科目 {h.code} · 第{h.row}行 · {snapshot.date}</p><p>{h.account_group}{h.directionInferred ? " · 买卖方由权利仓/义务仓科目识别" : ""} · 估值增值 {amount(h.valuation_gain)}万元</p><ErrorNote error={response.error} />{response.loading && !detail && <p>正在读取来源…</p>}{detail && <><p>{source?.filename || "原件信息不可用"} · {detail.payload.sheet}{detail.snapshot_id !== detail.active_snapshot_id || detail.status !== "ready" ? " · 版本状态已变化，请刷新总览核对" : ""}</p>{source?.can_download && <div className="row-actions"><a href={`/api/documents/${source.id}/preview`} target="_blank" rel="noopener noreferrer">预览原件</a><a href={`/api/documents/${source.id}/download`}>下载原件</a></div>}</>}</div>;
}
