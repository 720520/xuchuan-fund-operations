import { Download, FileText, Search, Upload } from "lucide-react";

import {
  sourceLabel,
  timestamp,
  type Doc,
  type Investor,
  type Product,
} from "../api";
import { Empty, ErrorNote, Status } from "./workspace-primitives";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "./ui/table";

export const materialCategories = [
  ["nav_valuation", "净值与估值"],
  ["contract", "合同与协议"],
  ["investor_qualification", "投资者准入与适当性"],
  ["subscription_redemption", "认申购与赎回材料"],
  ["filing", "产品备案与变更"],
  ["custody_account", "托管及账户材料"],
  ["periodic_report", "定期报告"],
  ["risk_compliance", "风险与合规通知"],
  ["operation_evidence", "运营处理凭证"],
  ["other", "其他资料"],
] as const;

export function materialCategoryOf(document: Doc) {
  if (document.material_status !== "organized") return "pending";
  const explicit = document.category || document.metadata_json.material_category;
  if (explicit) return explicit;
  if (document.source === "lifecycle_material") return "operation_evidence";
  if (
    document.job?.status === "completed" &&
    (document.job.result.record_count || document.job.result.record_ids?.length)
  )
    return "nav_valuation";
  return "pending";
}

export function materialCategoryLabel(category: string) {
  if (category === "pending") return "待整理";
  return materialCategories.find(([value]) => value === category)?.[1] || "其他资料";
}

export function materialProductIds(document: Doc) {
  return (
    document.product_ids ||
    document.products?.map((product) => product.id) ||
    (document.product_id ? [document.product_id] : [])
  );
}

type MaterialFiltersProps = {
  includeSubjects: boolean;
  products: Product[];
  investors: Investor[];
  canReadInvestors: boolean;
  productId: string;
  investorId: string;
  category: string;
  source: string;
  sensitivity: string;
  search: string;
  onProduct: (value: string) => void;
  onInvestor: (value: string) => void;
  onCategory: (value: string) => void;
  onSource: (value: string) => void;
  onSensitivity: (value: string) => void;
  onSearch: (value: string) => void;
};

export function MaterialFilters({
  includeSubjects,
  products,
  investors,
  canReadInvestors,
  productId,
  investorId,
  category,
  source,
  sensitivity,
  search,
  onProduct,
  onInvestor,
  onCategory,
  onSource,
  onSensitivity,
  onSearch,
}: MaterialFiltersProps) {
  return (
    <div className="material-workbench-filters">
      {includeSubjects && (
        <>
          <select aria-label="按产品筛选资料" value={productId} onChange={(event) => onProduct(event.target.value)}>
            <option value="">全部产品</option>
            {products.map((product) => (
              <option key={product.id} value={product.id}>
                {product.name}
              </option>
            ))}
          </select>
          {canReadInvestors && (
            <select aria-label="按投资者筛选资料" value={investorId} onChange={(event) => onInvestor(event.target.value)}>
              <option value="">全部投资者</option>
              {investors.map((investor) => (
                <option key={investor.id} value={investor.id}>
                  {investor.display_name}
                </option>
              ))}
            </select>
          )}
        </>
      )}
      <select aria-label="按资料类别筛选" value={category} onChange={(event) => onCategory(event.target.value)}>
        <option value="">全部类别</option>
        <option value="pending">待整理</option>
        {materialCategories.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
      <select aria-label="按资料来源筛选" value={source} onChange={(event) => onSource(event.target.value)}>
        <option value="">全部来源</option>
        <option value="email">邮件附件</option>
        <option value="upload">手动上传</option>
        <option value="directory_import">待整理目录导入</option>
        <option value="lifecycle_material">生命周期材料</option>
      </select>
      {canReadInvestors && (
        <select aria-label="按敏感级别筛选资料" value={sensitivity} onChange={(event) => onSensitivity(event.target.value)}>
          <option value="">全部敏感级别</option>
          <option value="standard">普通业务资料</option>
          <option value="investor_sensitive">投资者敏感资料</option>
        </select>
      )}
      <div className="search-inline">
        <Search size={15} />
        <Input
          aria-label="搜索资料"
          placeholder="搜索标题或文件名"
          value={search}
          onChange={(event) => onSearch(event.target.value)}
        />
      </div>
    </div>
  );
}

type MaterialTableProps = {
  documents: Doc[];
  total: number;
  allCount: number;
  loading: boolean;
  error?: string;
  relationMode: boolean;
  perspective: "product" | "investor";
  productNames: Map<string, string>;
  canDownload: boolean;
  canWrite: boolean;
  paginated: boolean;
  page: number;
  pageSize: number;
  onPreview: (document: Doc) => void;
  onOrganize: (document: Doc) => void;
  onReparse: (document: Doc) => void;
  onUpload: () => void;
  onPage: (page: number) => void;
};

export function MaterialTable({
  documents,
  total,
  allCount,
  loading,
  error,
  relationMode,
  perspective,
  productNames,
  canDownload,
  canWrite,
  paginated,
  page,
  pageSize,
  onPreview,
  onOrganize,
  onReparse,
  onUpload,
  onPage,
}: MaterialTableProps) {
  return (
    <>
      <ErrorNote error={error} />
      {documents.length ? (
        <Table>
          <TableHeader>
            <TableRow>
              {["类别", "资料", "关联", "业务日期", "来源", "状态", "操作"].map((label) => (
                <TableHead key={label}>{label}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {documents.map((document) => {
              const relatedNames =
                relationMode && perspective === "product"
                  ? document.investors?.map((investor) => investor.display_name).join("、")
                  : document.products?.map((product) => product.name).join("、") ||
                    materialProductIds(document)
                      .map((id) => productNames.get(id))
                      .filter(Boolean)
                      .join("、");
              return (
                <TableRow key={document.id}>
                  <TableCell>
                    <span className={`material-category ${materialCategoryOf(document) === "pending" ? "pending" : ""}`}>
                      {materialCategoryLabel(materialCategoryOf(document))}
                    </span>
                    {document.sensitivity === "investor_sensitive" && (
                      <small className="sensitive-mark">敏感资料</small>
                    )}
                  </TableCell>
                  <TableCell>
                    <div className="file-identity compact-file-identity">
                      <FileText size={17} />
                      <div>
                        {canDownload ? (
                          <button className="material-file-open" onClick={() => onPreview(document)}>
                            {document.title || document.metadata_json.subject || document.filename}
                          </button>
                        ) : (
                          <strong>{document.title || document.metadata_json.subject || document.filename}</strong>
                        )}
                        <small className="block-sub">
                          {document.filename} · {(document.size / 1024).toFixed(1)} KB
                        </small>
                      </div>
                    </div>
                    {(!document.category || document.category === "nav_valuation") &&
                      document.job?.result.errors?.slice(0, 1).map((parseError, index) => (
                        <small key={index} className="parse-error">
                          {parseError.reason}
                        </small>
                      ))}
                  </TableCell>
                  <TableCell>
                    {relatedNames ||
                      (relationMode && perspective === "product"
                        ? "待关联投资者"
                        : "待关联产品")}
                    {!relationMode && document.investors?.length ? (
                      <small className="block-sub">
                        投资者：
                        {document.investors.map((investor) => investor.display_name).join("、")}
                      </small>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    {document.business_date ||
                      (document.period_start
                        ? `${document.period_start} 至 ${document.period_end || "待补充"}`
                        : "待补充")}
                  </TableCell>
                  <TableCell>
                    {sourceLabel(document.source)}
                    {document.parent_id && <small className="block-sub">邮件附件</small>}
                    {document.organization_source === "system_parse" && (
                      <small className="block-sub">解析成功后自动整理</small>
                    )}
                    <small className="block-sub">{timestamp(document.received_at)}</small>
                  </TableCell>
                  <TableCell>
                    <Status
                      state={
                        document.material_status === "organized"
                          ? "completed"
                          : document.job?.status || "open"
                      }
                      text={
                        document.material_status === "organized"
                          ? document.organization_source === "system_parse"
                            ? "系统已整理"
                            : "已整理"
                          : document.job
                            ? undefined
                            : "待整理"
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <div className="row-actions material-row-actions">
                      {canDownload && (
                        <Button variant="ghost" onClick={() => onPreview(document)}>
                          查看
                        </Button>
                      )}
                      {canWrite && (
                        <Button variant="outline" onClick={() => onOrganize(document)}>
                          {document.material_status === "organized" ? "调整" : "整理"}
                        </Button>
                      )}
                      {canDownload && (
                        <a className="icon-link" aria-label={`下载 ${document.filename}`} href={`/api/documents/${document.id}/download`}>
                          <Download size={15} />
                        </a>
                      )}
                      {canWrite &&
                        document.job &&
                        (!document.category || document.category === "nav_valuation") &&
                        !["queued", "processing"].includes(document.job.status) && (
                          <Button variant="ghost" onClick={() => onReparse(document)}>
                            重新解析
                          </Button>
                        )}
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      ) : (
        <Empty
          title={loading ? "正在读取资料…" : allCount ? "当前范围内没有资料" : "还没有归档资料"}
          text={allCount ? "调整关系或筛选条件后再查看。" : "上传业务资料，或由只读邮箱接收附件后开始整理。"}
        >
          {canWrite && (
            <Button variant="outline" onClick={onUpload}>
              <Upload />
              上传第一份材料
            </Button>
          )}
        </Empty>
      )}
      <div className="table-footer material-pagination">
        <span>
          {!paginated
            ? `共 ${total} 条`
            : total
              ? `第 ${page * pageSize + 1}–${Math.min((page + 1) * pageSize, total)} 条，共 ${total} 条`
              : "当前没有符合条件的资料"}
        </span>
        {paginated && (
          <div className="row-actions">
            <Button variant="outline" disabled={page === 0 || loading} onClick={() => onPage(Math.max(0, page - 1))}>
              上一页
            </Button>
            <Button variant="outline" disabled={(page + 1) * pageSize >= total || loading} onClick={() => onPage(page + 1)}>
              下一页
            </Button>
          </div>
        )}
      </div>
    </>
  );
}
