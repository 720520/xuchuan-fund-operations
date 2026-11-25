import { useState, type ReactNode } from "react";
import { ArrowRight, Check, ChevronRight, Download, FileText, Mail, Search } from "lucide-react";

import {
  number,
  type Investor,
  type InvestorShareEvent,
  type InvestorShareLedger,
  type Product,
  type ProductInvestorShareLedger,
} from "../api";
import { useQueryResource } from "../query-resource";
import { positionEvidence, positionPresentation } from "../investor-position";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Empty, ErrorNote, Status } from "./workspace-primitives";

type ShareWorkspaceTab = "positions" | "events" | "snapshots" | "sources";
type ShareInvestorSummary = ProductInvestorShareLedger["investors"][number]["investor"];
type ProductInvestorLedger = ProductInvestorShareLedger["investors"][number];
type ShareWorkspaceHolding = {
  key: string;
  title: string;
  subtitle: string;
  productId: string;
  position: InvestorShareLedger["positions"][number];
  ledger: InvestorShareLedger;
  investor?: ShareInvestorSummary;
  latestEvent?: InvestorShareEvent;
  latestSnapshot?: InvestorShareLedger["snapshots"][number];
};

export const shareEventLabels: Record<InvestorShareEvent["event_type"], string> = {
  subscription: "申购",
  additional_subscription: "追加申购",
  redemption: "赎回",
  full_redemption: "全部赎回",
  cash_dividend: "现金分红",
  dividend_reinvestment: "红利再投资",
  transfer: "份额转让",
  adjustment: "份额调整",
};

const shareEventStatusLabels: Record<InvestorShareEvent["status"], string> = {
  pending: "待处理",
  confirmed: "已同步",
  archived: "仅归档",
  void: "已作废",
};

function shareEventDate(event?: InvestorShareEvent) {
  return event?.effective_date || event?.confirmation_date || event?.application_date || "";
}

function sameShare(
  shareId: string | null,
  candidate: { share_id: string | null },
) {
  return candidate.share_id === shareId;
}

function holdingCurrentUnits(holding: ShareWorkspaceHolding) {
  return positionPresentation(holding.position).units;
}

function holdingHasDifference(holding: ShareWorkspaceHolding) {
  return holding.position.difference !== null && Number(holding.position.difference) !== 0;
}

function holdingDataDate(holding: ShareWorkspaceHolding) {
  return positionPresentation(holding.position).date;
}

export function InvestorShareWorkspace({
  revision,
  investors,
  products,
  canDownload,
  onOpenMail,
  investorTypeLabels,
  suitabilityClassLabels,
}: {
  revision: number;
  investors: Investor[];
  products: Product[];
  canDownload: boolean;
  onOpenMail: (id: string) => void;
  investorTypeLabels: Record<string, string>;
  suitabilityClassLabels: Record<string, string>;
}) {
  const [perspective, setPerspective] = useState<"investor" | "product">("investor");
  const [entityId, setEntityId] = useState("");
  const [holdingKey, setHoldingKey] = useState("");
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<ShareWorkspaceTab>("positions");
  const entities = perspective === "investor" ? investors : products;
  const selectedEntity = entities.find((entry) => entry.id === entityId) || entities[0];
  const selectedInvestor = perspective === "investor" ? selectedEntity as Investor | undefined : undefined;
  const selectedProduct = perspective === "product" ? selectedEntity as Product | undefined : undefined;
  const investorLedgerState = useQueryResource<InvestorShareLedger>(
    selectedInvestor ? `/investors/${selectedInvestor.id}/share-events` : null,
    revision,
  );
  const productLedgerState = useQueryResource<ProductInvestorShareLedger>(
    perspective === "product" && selectedProduct
      ? `/products/${selectedProduct.id}/investor-shares`
      : null,
    revision,
  );
  const productLedgers: ProductInvestorLedger[] = productLedgerState.data?.investors || [];

  const filteredEntities = entities.filter((entry) => {
    const haystack = perspective === "investor"
      ? `${(entry as Investor).display_name} ${investorTypeLabels[(entry as Investor).investor_type]}`
      : `${(entry as Product).name} ${(entry as Product).code}`;
    return haystack.toLowerCase().includes(query.trim().toLowerCase());
  });
  const activeLedger = investorLedgerState.data;
  const holdings: ShareWorkspaceHolding[] = perspective === "investor"
    ? (activeLedger?.positions || []).map((position) => {
        const latestEvent = positionEvidence(activeLedger!, position).event;
        const latestSnapshot = activeLedger?.snapshots.find(
          (snapshot) => snapshot.product_id === position.product_id && sameShare(position.share_id, snapshot),
        );
        return {
          key: `${position.product_id}:${position.share_id || "all"}`,
          title: position.product_name,
          subtitle: position.share_name || "总份额",
          productId: position.product_id,
          position,
          ledger: activeLedger!,
          latestEvent,
          latestSnapshot,
        };
      })
    : productLedgers.flatMap(({ investor, ledger }) =>
        ledger.positions.map((position) => ({
          key: `${investor.id}:${position.product_id}:${position.share_id || "all"}`,
          title: investor.display_name,
          subtitle: `${investorTypeLabels[investor.investor_type]} · ${position.share_name || "总份额"}`,
          productId: position.product_id,
          position,
          ledger,
          investor,
          latestEvent: positionEvidence(ledger, position).event,
          latestSnapshot: ledger.snapshots.find(
            (snapshot) => snapshot.product_id === position.product_id && sameShare(position.share_id, snapshot),
          ),
        })),
      );
  const activeHolding = holdings.find((holding) => holding.key === holdingKey) || holdings[0];
  const activeHoldingKey = activeHolding?.key || "";
  const allEvents = perspective === "investor"
    ? (activeLedger?.events || []).map((event) => ({ event, investor: selectedInvestor }))
    : productLedgers.flatMap(({ investor, ledger }) => ledger.events.map((event) => ({ event, investor })));
  const allSnapshots = perspective === "investor"
    ? activeLedger?.snapshots || []
    : productLedgers.flatMap(({ ledger }) => ledger.snapshots);
  const sourceMailCount = new Set([
    ...allEvents.map(({ event }) => event.source_mail_item_id),
    ...allSnapshots.map((snapshot) => snapshot.source_mail_item_id),
  ].filter(Boolean)).size;
  const attentionCount = holdings.filter((holding) =>
    holdingHasDifference(holding) ||
    holdingCurrentUnits(holding) === null,
  ).length;
  const loading = perspective === "investor" ? investorLedgerState.loading : productLedgerState.loading;
  const error = perspective === "investor" ? investorLedgerState.error : productLedgerState.error;

  function selectPerspective(next: "investor" | "product") {
    setPerspective(next);
    setEntityId("");
    setHoldingKey("");
    setQuery("");
    setTab("positions");
  }

  function renderSourceAction(event?: InvestorShareEvent, snapshot?: InvestorShareLedger["snapshots"][number]) {
    const mailId = event?.source_mail_item_id || snapshot?.source_mail_item_id;
    const documentId = event?.source_document_id || snapshot?.source_document_id;
    if (mailId) return <button className="text-link button-link" onClick={() => onOpenMail(mailId)}>查看原始邮件</button>;
    if (documentId && canDownload) return <a className="text-link" href={`/api/documents/${documentId}/download`}>下载来源附件</a>;
    return <span className="muted">来源已留痕</span>;
  }

  return (
    <section className="share-workspace panel">
      <div className="share-workspace-toolbar">
        <div className="material-direction" aria-label="份额查看方向">
          <button className={perspective === "investor" ? "current" : ""} onClick={() => selectPerspective("investor")}>按投资者</button>
          <button className={perspective === "product" ? "current" : ""} onClick={() => selectPerspective("product")}>按产品</button>
        </div>
        <div className="search-inline share-entity-search">
          <Search size={15} />
          <Input
            aria-label={perspective === "investor" ? "搜索投资者" : "搜索产品"}
            placeholder={perspective === "investor" ? "搜索投资者名称或类型" : "搜索产品名称或代码"}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <span className="share-auto-note"><i />持仓表自动整理 · 按数据日期核对</span>
      </div>
      <div className="share-workspace-grid">
        <aside className="share-entity-panel">
          <div className="material-entity-heading">
            <strong>{perspective === "investor" ? "投资者" : "产品"}</strong>
            <span>{filteredEntities.length} 个主体</span>
          </div>
          <div className="share-entity-list">
            {filteredEntities.map((entry) => {
              const investor = perspective === "investor" ? entry as Investor : undefined;
              const product = perspective === "product" ? entry as Product : undefined;
              const selected = entry.id === selectedEntity?.id;
              return (
                <button key={entry.id} className={selected ? "current" : ""} onClick={() => {
                  setEntityId(entry.id);
                  setHoldingKey("");
                }}>
                  <span className="material-entity-name"><i />{investor?.display_name || product?.name}</span>
                  <small>{investor ? `${investorTypeLabels[investor.investor_type]} · ${suitabilityClassLabels[investor.suitability_class || "unknown"]}` : `${product?.code || "产品代码待补"} · ${product?.shares.length || 0} 类份额`}</small>
                  <span className="material-entity-counts">
                    <small>{investor ? `${investor.product_ids.length} 个产品` : `${investors.filter((item) => item.product_ids.includes(entry.id)).length} 个投资者`}</small>
                    <small>{investor ? `${investor.material_count} 份资料` : `${product?.shares.length || 0} 类份额`}</small>
                  </span>
                </button>
              );
            })}
            {!filteredEntities.length && <p className="material-list-empty">没有符合条件的主体。</p>}
          </div>
        </aside>
        <div className="share-workspace-content">
          {selectedEntity ? (
            <>
              <header className="share-subject">
                <div>
                  <span>当前{perspective === "investor" ? "投资者" : "产品"}</span>
                  <h2>{selectedInvestor?.display_name || selectedProduct?.name}</h2>
                  <p>{selectedInvestor
                    ? `${investorTypeLabels[selectedInvestor.investor_type]} · ${suitabilityClassLabels[selectedInvestor.suitability_class || "unknown"]} · 显示最近有依据的份额及日期`
                    : `${selectedProduct?.code || "产品代码待补"} · 按投资者查看持有份额及来源`}</p>
                </div>
                <div className="share-subject-stats">
                  <div><span>持仓项目</span><strong>{holdings.length}</strong></div>
                  <div><span>来源邮件</span><strong>{sourceMailCount}</strong></div>
                  <div className={attentionCount ? "attention" : ""}><span>差异／待处理</span><strong>{attentionCount}</strong></div>
                </div>
              </header>
              <nav className="share-tabs" aria-label="投资者份额分区">
                {([
                  ["positions", "当前份额", holdings.length],
                  ["events", "全部变动", allEvents.length],
                  ["snapshots", "托管快照", allSnapshots.length],
                  ["sources", "来源材料", sourceMailCount],
                ] as [ShareWorkspaceTab, string, number][]).map(([value, label, count]) => (
                  <button key={value} className={tab === value ? "current" : ""} onClick={() => setTab(value)}>{label}<small>{count}</small></button>
                ))}
              </nav>
              <ErrorNote error={error} />
              {tab === "positions" && (
                <div className="share-position-layout">
                  <section className="share-position-main">
                    <div className="share-section-heading"><div><strong>{perspective === "investor" ? "当前持有产品" : "当前投资者份额"}</strong><span>以邮件中的最新有效份额或托管快照为准</span></div></div>
                    {holdings.length ? (
                      <div className="share-position-list">
                        {holdings.map((holding) => {
                          const currentUnits = holdingCurrentUnits(holding);
                          const display = positionPresentation(holding.position);
                          return (
                            <button key={holding.key} className={holding.key === activeHoldingKey ? "current" : ""} onClick={() => setHoldingKey(holding.key)}>
                              <span className="share-position-identity"><strong>{holding.title}</strong><small>{holding.subtitle} · 数据日 {holdingDataDate(holding) || "待补充"}</small></span>
                              <span className="share-position-number"><small>最近已知份额</small><strong>{currentUnits === null ? "待核实" : number(currentUnits, 6)}</strong></span>
                              <span className="share-position-change"><small>最近变动</small><strong>{holding.latestEvent ? `${shareEventLabels[holding.latestEvent.event_type]} ${holding.latestEvent.units_delta === null ? "" : number(holding.latestEvent.units_delta)}` : "托管快照"}</strong></span>
                              <Status state={display.attention ? "open" : "completed"} text={display.status} />
                              <ChevronRight size={15} />
                            </button>
                          );
                        })}
                      </div>
                    ) : (
                      <Empty title={loading ? "正在读取份额…" : "尚无份额记录"} text="取得包含投资者名称、日期和份额的持仓资料后显示；仅有净值邮件无法推算投资者余额。" />
                    )}
                    {allEvents.length > 0 && (
                      <div className="share-recent-events">
                        <div className="share-section-heading"><div><strong>最近变动</strong><span>当前主体的最新业务记录</span></div></div>
                        <div className="share-compact-table">
                          <div className="share-compact-row heading"><span>业务日期</span><span>类型</span><span>{perspective === "investor" ? "产品" : "投资者"}</span><span>份额变动</span><span>来源</span></div>
                          {allEvents.slice(0, 5).map(({ event, investor }) => (
                            <div className="share-compact-row" key={event.id}><span>{shareEventDate(event) || "待补充"}</span><span>{shareEventLabels[event.event_type]}</span><span>{perspective === "investor" ? event.product_name : investor?.display_name}</span><strong>{event.units_delta === null ? "—" : number(event.units_delta)}</strong><span>{renderSourceAction(event)}</span></div>
                          ))}
                        </div>
                      </div>
                    )}
                  </section>
                  <aside className="share-evidence-panel">
                    {activeHolding ? (() => {
                      const currentUnits = holdingCurrentUnits(activeHolding);
                      const hasDifference = holdingHasDifference(activeHolding);
                      const display = positionPresentation(activeHolding.position);
                      return (
                        <div className="share-evidence-card">
                          <header><span>份额详情 · 数据依据</span><h3>{activeHolding.title}</h3><p>{activeHolding.subtitle} · 数据日 {holdingDataDate(activeHolding) || "待补充"}</p><div><span><small>最近已知份额</small><strong>{currentUnits === null ? "待核实" : number(currentUnits, 6)}</strong></span><Status state={display.attention ? "open" : "completed"} text={display.status} /></div></header>
                          <section className="share-evidence-chain">
                            <strong>证据链</strong>
                            {activeHolding.position.reviewed_exit && <article><i><Check size={12} /></i><div><strong>已核实全部赎回</strong><p>{activeHolding.position.reviewed_exit.confirmation_date} · 原持仓快照保留备查</p>{activeHolding.position.reviewed_exit.mail_item_ids.map(id => <button key={id} onClick={() => onOpenMail(id)}>查看赎回来源邮件 <ArrowRight size={11} /></button>)}{canDownload && activeHolding.position.reviewed_exit.document_ids.map(id => <a key={id} href={`/api/documents/${id}/download`}>下载赎回确认依据 <ArrowRight size={11} /></a>)}</div></article>}
                            {activeHolding.latestEvent?.source_mail_item_id && <article><i><Mail size={12} /></i><div><strong>{activeHolding.latestEvent.source_mail_title || "投资者份额邮件"}</strong><p>原始邮件 · 接收后只读留存</p><button onClick={() => onOpenMail(activeHolding.latestEvent!.source_mail_item_id!)}>查看原始邮件 <ArrowRight size={11} /></button></div></article>}
                            {activeHolding.latestSnapshot?.source_mail_item_id && activeHolding.latestSnapshot.source_mail_item_id !== activeHolding.latestEvent?.source_mail_item_id && <article><i><Mail size={12} /></i><div><strong>托管快照来源邮件</strong><button onClick={() => onOpenMail(activeHolding.latestSnapshot!.source_mail_item_id!)}>查看原始邮件 <ArrowRight size={11} /></button></div></article>}
                            {(activeHolding.latestEvent?.source_document_id || activeHolding.latestSnapshot?.source_document_id) && <article><i><FileText size={12} /></i><div><strong>{activeHolding.latestEvent?.source_document_name || "托管份额附件"}</strong><p>邮件附件 · 已关联份额记录</p>{canDownload && <a href={`/api/documents/${activeHolding.latestEvent?.source_document_id || activeHolding.latestSnapshot?.source_document_id}/download`}>下载附件 <ArrowRight size={11} /></a>}</div></article>}
                            {activeHolding.latestEvent && <article><i><Check size={12} /></i><div><strong>{shareEventLabels[activeHolding.latestEvent.event_type]} {activeHolding.latestEvent.units_delta === null ? "" : number(activeHolding.latestEvent.units_delta)}</strong><p>{shareEventStatusLabels[activeHolding.latestEvent.status]} · 原始记录保留</p></div></article>}
                            {!activeHolding.latestEvent?.source_mail_item_id && !activeHolding.latestSnapshot?.source_mail_item_id && !activeHolding.latestEvent?.source_document_id && !activeHolding.latestSnapshot?.source_document_id && <p className="material-list-empty">来源标识已保存，暂无可直接打开的邮件或附件。</p>}
                          </section>
                          <div className={hasDifference ? "share-reconcile attention" : "share-reconcile"}>
                            {`${display.source}。${display.reconciliation}`}

                          </div>
                        </div>
                      );
                    })() : <div className="share-evidence-empty">选择一条份额记录查看邮件与附件依据。</div>}
                  </aside>
                </div>
              )}
              {tab === "events" && <ShareEventList rows={allEvents} perspective={perspective} renderSource={renderSourceAction} />}
              {tab === "snapshots" && <ShareSnapshotList rows={allSnapshots} renderSource={renderSourceAction} />}
              {tab === "sources" && <ShareSourceList events={allEvents.map(({ event }) => event)} snapshots={allSnapshots} canDownload={canDownload} onOpenMail={onOpenMail} />}
            </>
          ) : <Empty title={perspective === "investor" ? "尚未建立投资者" : "尚未建立产品"} text="建立主体并关联邮件资料后即可查看份额。" />}
        </div>
      </div>
    </section>
  );
}

function ShareEventList({
  rows,
  perspective,
  renderSource,
}: {
  rows: { event: InvestorShareEvent; investor?: ShareInvestorSummary | Investor }[];
  perspective: "investor" | "product";
  renderSource: (event?: InvestorShareEvent) => ReactNode;
}) {
  return rows.length ? <div className="share-tab-list"><div className="share-compact-table full"><div className="share-compact-row event heading"><span>业务日期</span><span>类型</span><span>{perspective === "investor" ? "产品／份额" : "投资者／份额"}</span><span>份额变动</span><span>状态</span><span>来源</span></div>{rows.map(({ event, investor }) => <div className="share-compact-row event" key={event.id}><span>{shareEventDate(event) || "待补充"}</span><span>{shareEventLabels[event.event_type]}</span><span><strong>{perspective === "investor" ? event.product_name : investor?.display_name}</strong><small>{event.share_name || "总份额"}</small></span><strong>{event.units_delta === null ? "—" : number(event.units_delta)}</strong><Status state={event.status === "pending" ? "open" : event.status} text={shareEventStatusLabels[event.status]} /><span>{renderSource(event)}</span></div>)}</div></div> : <Empty title="暂无份额变动" text="申购、赎回、分红和调整记录会按业务日期展示。" />;
}

function ShareSnapshotList({ rows, renderSource }: { rows: InvestorShareLedger["snapshots"]; renderSource: (event?: InvestorShareEvent, snapshot?: InvestorShareLedger["snapshots"][number]) => ReactNode }) {
  return rows.length ? <div className="share-tab-list"><div className="share-compact-table full"><div className="share-compact-row snapshot heading"><span>快照日期</span><span>产品</span><span>份额类别</span><span>托管份额</span><span>来源</span></div>{rows.map((snapshot) => <div className="share-compact-row snapshot" key={snapshot.id}><span>{snapshot.as_of_date}</span><span>{snapshot.product_name}</span><span>{snapshot.share_name || "总份额"}</span><strong>{number(snapshot.units)}</strong><span>{renderSource(undefined, snapshot)}</span></div>)}</div></div> : <Empty title="暂无托管快照" text="托管发送的持仓份额表会作为余额依据，不重复计算为份额变动。" />;
}

function ShareSourceList({ events, snapshots, canDownload, onOpenMail }: { events: InvestorShareEvent[]; snapshots: InvestorShareLedger["snapshots"]; canDownload: boolean; onOpenMail: (id: string) => void }) {
  const sources = [...events.map((event) => ({ key: `event:${event.id}`, date: shareEventDate(event), title: event.source_mail_title || event.source_document_name || `${event.product_name}份额业务材料`, mailId: event.source_mail_item_id, documentId: event.source_document_id, kind: "份额变动依据" })), ...snapshots.map((snapshot) => ({ key: `snapshot:${snapshot.id}`, date: snapshot.as_of_date, title: `${snapshot.product_name}托管份额快照`, mailId: snapshot.source_mail_item_id, documentId: snapshot.source_document_id, kind: "托管快照" }))].filter((source, index, rows) => rows.findIndex((candidate) => candidate.mailId && candidate.mailId === source.mailId || !candidate.mailId && candidate.documentId && candidate.documentId === source.documentId || candidate.key === source.key) === index);
  return sources.length ? <div className="share-source-grid">{sources.map((source) => <article key={source.key}><i>{source.mailId ? <Mail size={15} /> : <FileText size={15} />}</i><div><span>{source.kind}</span><strong>{source.title}</strong><small>{source.date || "日期待补充"} · 原件留存</small></div><div>{source.mailId ? <Button variant="outline" onClick={() => onOpenMail(source.mailId!)}>原始邮件</Button> : source.documentId && canDownload ? <a className="icon-link" href={`/api/documents/${source.documentId}/download`}><Download size={15} /></a> : null}</div></article>)}</div> : <Empty title="暂无来源材料" text="份额邮件和托管附件完成关联后会集中显示在这里。" />;
}

