import { Download, FileText, Plus } from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { number, sourceLabel, timestamp, type History, type Product, type Share } from "../api";
import { Empty, ErrorNote, PageTitle, Status } from "../components/workspace-primitives";
import { Button } from "../components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../components/ui/table";

type NavSeriesRow = {
  date: string;
  nav: number;
  nav_change: number;
  nav_drawdown: number;
};

type NavPageProps = {
  canDownload: boolean;
  canDownloadAllProducts: boolean;
  canWrite: boolean;
  products: Product[];
  product?: Product;
  share?: Share;
  history?: History;
  historyLoading: boolean;
  historyError?: string;
  series: NavSeriesRow[];
  period: string;
  onPeriod: (period: string) => void;
  onSelectProduct: (productId: string) => void;
  onSelectShare: (shareId: string) => void;
  onExport: () => void;
  onManual: () => void;
};

export function NavPage({
  canDownload,
  canDownloadAllProducts,
  canWrite,
  products,
  product,
  share,
  history,
  historyLoading,
  historyError,
  series,
  period,
  onPeriod,
  onSelectProduct,
  onSelectShare,
  onExport,
  onManual,
}: NavPageProps) {
  return (
    <>
      <PageTitle
        eyebrow="EVERY NUMBER, TRACEABLE"
        title="净值与估值"
        text="以有效版本呈现历史，所有原始版本保持不变。"
      >
        {canDownload && (
          <Button variant="outline" onClick={onExport} disabled={!products.length}>
            <Download />
            导出 Excel
          </Button>
        )}
        {canWrite && (
          <Button onClick={onManual} disabled={!products.length}>
            <Plus />
            人工补录
          </Button>
        )}
      </PageTitle>
      {product && share ? (
        <>
          <div className="toolbar">
            <div className="row-actions">
              <select
                aria-label="选择产品"
                value={product.id}
                onChange={(event) => onSelectProduct(event.target.value)}
              >
                {products.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="选择份额"
                value={share.id}
                onChange={(event) => onSelectShare(event.target.value)}
              >
                {product.shares.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </div>
            <span className="muted">
              {product.code} · {product.currency}
            </span>
          </div>
          <div className="detail-metrics">
            <div>
              <span>最新单位净值</span>
              <strong>{number(share.latest?.unit_nav)}</strong>
              <small>估值日 {share.latest?.valuation_date || "—"}</small>
            </div>
            <div>
              <span>资产净值（元）</span>
              <strong>{number(share.latest?.net_assets, 2)}</strong>
              <small>{sourceLabel(share.latest?.source || "尚无数据")}；未跨份额汇总</small>
            </div>
            <div>
              <span>仓位</span>
              <strong>
                {share.latest?.reported_metrics.position_ratio != null
                  ? number(Number(share.latest.reported_metrics.position_ratio) * 100, 2) + "%"
                  : "—"}
              </strong>
              <small>仅显示附件明确披露字段</small>
            </div>
            <div>
              <span>现金（元）</span>
              <strong>{number(share.latest?.reported_metrics.cash, 2)}</strong>
              <small>未披露字段不推测</small>
            </div>
          </div>
          <ErrorNote error={historyError} />
          <section className="panel">
            <div className="panel-head">
              <div>
                <h2>单位净值走势</h2>
                <p>反账后按有效版本重新展示历史曲线</p>
              </div>
              <select
                aria-label="曲线时间范围"
                value={period}
                onChange={(event) => onPeriod(event.target.value)}
              >
                <option value="all">全部时间</option>
                <option value="90">近三个月</option>
                <option value="30">近一个月</option>
              </select>
            </div>
            {series.length ? (
              <div className="live-chart">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={series} margin={{ left: 10, right: 25, top: 12, bottom: 6 }}>
                    <defs>
                      <linearGradient id="navFill" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#a9654c" stopOpacity={0.15} />
                        <stop offset="100%" stopColor="#a9654c" stopOpacity={0} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 5" vertical={false} stroke="#e6e4dc" />
                    <XAxis dataKey="date" tick={{ fontSize: 11 }} axisLine={false} tickLine={false} />
                    <YAxis
                      domain={[
                        (min: number) =>
                          Math.max(0, min - Math.max(Math.abs(min) * 0.015, 0.001)),
                        (max: number) => max + Math.max(Math.abs(max) * 0.015, 0.001),
                      ]}
                      tickFormatter={(value: number) => value.toFixed(3)}
                      tick={{ fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip />
                    <Area
                      name="单位净值"
                      type="linear"
                      dataKey="nav"
                      stroke="#a9654c"
                      fill="url(#navFill)"
                      strokeWidth={2}
                      dot={series.length < 3}
                      isAnimationActive={false}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <Empty
                title={historyLoading ? "正在读取净值…" : "还没有有效净值"}
                text="上传附件或补录数字后，通过规则的净值将在这里展示。"
              />
            )}
          </section>
          {series.length > 0 && (
            <section className="panel panel-spaced">
              <div className="panel-head">
                <div>
                  <h2>净值变化与回撤</h2>
                  <p>{history?.metric_basis}。变化基准为首条有效净值。</p>
                </div>
              </div>
              <div className="live-chart small-chart">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={series} margin={{ left: 10, right: 25 }}>
                    <CartesianGrid strokeDasharray="3 5" vertical={false} />
                    <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                    <YAxis unit="%" tick={{ fontSize: 10 }} />
                    <Tooltip />
                    <Area
                      name="净值变化 (%)"
                      dataKey="nav_change"
                      stroke="#7b8c73"
                      fill="#7b8c73"
                      fillOpacity={0.05}
                      type="linear"
                      isAnimationActive={false}
                    />
                    <Area
                      name="净值回撤 (%)"
                      dataKey="nav_drawdown"
                      stroke="#b28269"
                      fill="#b28269"
                      fillOpacity={0.12}
                      type="linear"
                      isAnimationActive={false}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </section>
          )}
          <section className="panel panel-spaced">
            <div className="panel-head">
              <div>
                <h2>历史与版本</h2>
                <p>估值日期与材料收到时间分别记录 · 展示最近 1,000 条版本</p>
              </div>
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  {["估值日期", "单位净值", "材料收到时间", "来源 / 操作人", "有效状态", "原件"].map(
                    (label) => (
                      <TableHead key={label}>{label}</TableHead>
                    ),
                  )}
                </TableRow>
              </TableHeader>
              <TableBody>
                {history?.versions.map((row) => (
                  <TableRow key={row.id}>
                    <TableCell>{row.valuation_date}</TableCell>
                    <TableCell className="numeric">{number(row.unit_nav)}</TableCell>
                    <TableCell>{timestamp(row.received_at)}</TableCell>
                    <TableCell>
                      {sourceLabel(row.source)}
                      <small className="block-sub">
                        {row.actor_name || (row.source === "manual" ? row.actor_id : "系统解析")}
                      </small>
                    </TableCell>
                    <TableCell>
                      <Status
                        state={row.reversal ? "reversal" : row.effective ? "completed" : "review"}
                        text={
                          row.reversal
                            ? "反账后 · 有效"
                            : row.effective
                              ? "当前有效"
                              : row.validation.length
                                ? "校验未通过"
                                : "保留版本"
                        }
                      />
                    </TableCell>
                    <TableCell>
                      {row.document_id && canDownloadAllProducts ? (
                        <a className="text-link" href={`/api/documents/${row.document_id}/download`}>
                          下载原件
                        </a>
                      ) : row.document_id ? (
                        "已归档"
                      ) : (
                        "人工录入"
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </section>
          <div className="callout">
            <FileText size={18} />
            <p>
              完整持仓明细、分红及收益口径需用真实托管估值表完成适配；当前不会将空值当作零，也不把单位净值变化冒充投资者实际收益。
            </p>
          </div>
        </>
      ) : (
        <Empty title="先建立产品与份额" text="每条净值必须有明确的产品、份额与估值日期。" />
      )}
    </>
  );
}
