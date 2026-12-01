import { useState } from "react";
import { number, type Nav, type ProductInvestorShareLedger } from "../api";
import { useQueryResource } from "../query-resource";
import { positionEvidence, positionHasNoShares, positionPresentation, productPositionComparison, type Position } from "../investor-position";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "./ui/table";
import { Empty, ErrorNote, Status } from "./workspace-primitives";

export function ProductInvestorPositions({ productId, revision, canDownload, onOpenMail, total }: {
  total?: Nav | null; productId: string; revision: number; canDownload: boolean; onOpenMail: (id: string) => void;
}) {
  const state = useQueryResource<ProductInvestorShareLedger>(`/products/${productId}/investor-shares`, revision);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [holdingStatus, setHoldingStatus] = useState<"holding" | "empty">("holding");
  const investors = state.data?.investors || [];
  const latestDate = investors.flatMap(({ ledger }) => ledger.positions.map(p => p.current_units !== null ? p.current_as_of_date || "" : "")).sort().at(-1) || "";
  type Row = ProductInvestorShareLedger["investors"][number] & { position: Position };
  const rows = investors.flatMap<Row>(({ investor, ledger }) =>
    ledger.positions.map(position => ({ investor, ledger, position })));
  const comparison = productPositionComparison(investors.flatMap(({ investor, ledger }) => ledger.positions.map(position => ({ investorId: investor.id, position }))), total);
  const groups = {
    holding: rows.filter(({ position }) => !positionHasNoShares(position)),
    empty: rows.filter(({ position }) => positionHasNoShares(position)),
  };
  const visibleRows = groups[holdingStatus];
  const filtered = visibleRows.filter(({ investor }) => investor.display_name.toLowerCase().includes(query.trim().toLowerCase()));
  const currentPage = Math.min(page, Math.max(0, Math.ceil(filtered.length / 50) - 1));
  return <section className="panel product-detail-info">
    <div className="panel-head"><h2>投资者份额</h2><span>{new Set(visibleRows.map(row => row.investor.id)).size} 位投资者 · {visibleRows.length} 条份额记录</span></div>
    <div className="product-detail-tabs" aria-label="按持有份额筛选">{([['holding', '有份额'], ['empty', '无份额']] as const).map(([key, label]) => <button key={key} aria-pressed={holdingStatus === key} onClick={() => { setHoldingStatus(key); setPage(0); }}>{label}（{new Set(groups[key].map(row => row.investor.id)).size}）</button>)}</div>
    <p className="product-basis-note">{latestDate && `本产品最新持仓记录日为 ${latestDate}。`}{holdingStatus === "holding" ? "显示持有份额及余额待核实的投资者；已确认全部赎回或零份额的记录归入“无份额”。持仓表未列示但尚未核实清仓的记录继续保留。" : "显示已确认全部赎回或有明确零份额依据的记录，保留历史持仓及确认依据供查询。"}不同日期不合计。</p>
    {comparison && <div className={comparison.matches ? "share-reconcile" : "share-reconcile attention"} role="status">
      {comparison.date} 同日已知明细 {comparison.count} 条，合计 {number(comparison.sum, 6)} 份；产品总份额 {number(comparison.total, 6)} 份。
      {comparison.matches ? "同日已知明细合计与产品总份额一致。" : `明细减总份额差额 ${number(comparison.difference, 6)} 份，需核对原始持仓表、重复姓名及账户信息。`}
      {comparison.omitted > 0 && `另有 ${comparison.omitted} 条历史或未知余额未计入。`}合计核对不替代逐户核验。
    </div>}
    <Input aria-label="搜索持仓投资者" placeholder="搜索投资者姓名或名称" value={query} onChange={event => { setQuery(event.target.value); setPage(0); }} />
    <ErrorNote error={state.error} />
    {filtered.length ? <Table><TableHeader><TableRow>{["投资者", "份额类别", "最近已知份额（份）", "数据日期", "状态与依据", "来源"].map(label => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader><TableBody>
      {filtered.slice(currentPage * 50, (currentPage + 1) * 50).map(({ investor, ledger, position }) => {
        const display = position ? positionPresentation(position, latestDate) : null;
        const evidence = position ? positionEvidence(ledger, position) : null;
        const sources = position?.current_source === "snapshot" ? [evidence?.snapshot]
          : position?.current_source === "event_balance" ? [evidence?.event] : [evidence?.snapshot, evidence?.event];
        const mailIds = position.reviewed_exit?.mail_item_ids ?? [...new Set(sources.map(source => source?.source_mail_item_id).filter((id): id is string => Boolean(id)))];
        const docIds = position.reviewed_exit?.document_ids ?? [...new Set(sources.map(source => source?.source_document_id).filter((id): id is string => Boolean(id)))];
        return <TableRow key={`${investor.id}:${position?.share_id || "all"}`}><TableCell>{investor.display_name}</TableCell><TableCell>{position?.share_name || "总份额"}</TableCell><TableCell>{display?.units != null ? number(display.units, 6) : "待核实"}</TableCell><TableCell>{display?.date || "—"}</TableCell><TableCell><Status state={display && !display.attention ? "completed" : "open"} text={display?.status || "尚无份额记录"} /><div className="muted">{display?.source || "尚未取得持仓依据"}</div></TableCell><TableCell>{mailIds.map((id, index) => <Button key={id} variant="ghost" onClick={() => onOpenMail(id)}>来源邮件{mailIds.length > 1 ? index + 1 : ""}</Button>)}{canDownload && docIds.map((id, index) => <a key={id} className="text-link" href={`/api/documents/${id}/download`}>原件{docIds.length > 1 ? index + 1 : ""} </a>)}{!mailIds.length && !docIds.length && "暂无可打开来源"}</TableCell></TableRow>;
      })}
    </TableBody></Table> : <Empty title={state.loading ? "正在读取投资者份额…" : query ? "没有匹配的投资者" : holdingStatus === "holding" ? "暂无有份额的投资者" : "暂无无份额的投资者"} text={query ? "可修改搜索条件，或切换有份额 / 无份额查看。" : holdingStatus === "empty" ? "确认全部赎回或取得明确零份额依据后，记录会归入这里。" : groups.empty.length ? "已确认全部赎回或零份额的投资者可在“无份额”中查询。" : "取得包含投资者名称、份额和日期的持仓资料后显示。"} />}
    {filtered.length > 50 && <div className="row-actions"><Button variant="outline" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>上一页</Button><span>第 {currentPage + 1} / {Math.ceil(filtered.length / 50)} 页 · 共 {filtered.length} 条</span><Button variant="outline" disabled={(currentPage + 1) * 50 >= filtered.length} onClick={() => setPage(currentPage + 1)}>下一页</Button></div>}
  </section>;
}
