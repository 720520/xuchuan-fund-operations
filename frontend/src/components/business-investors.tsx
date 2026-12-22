import { useState } from "react";
import type { Investor, InvestorBankAccount, Product } from "../api";
import { PositionChangePanel } from "./position-change-panel";
import { PositionImportPanel } from "./position-import-panel";
import { InvestorShareWorkspace } from "./investor-share-workspace";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { ErrorNote } from "./workspace-primitives";

export function BusinessInvestors({ managerId, investors, products, revision, error, canWrite, canDownload, onEdit, onBusiness, onAccount, onUpload, onMaterials, onOpenMail }: {
  managerId: string; investors: Investor[]; products: Product[]; revision: number; error?: string; canWrite: boolean; canDownload: boolean;
  onBusiness: (investor: Investor) => void;
  onEdit: (investor?: Investor) => void; onAccount: (investor: Investor, account?: InvestorBankAccount) => void;
  onUpload: (investor: Investor) => void; onOpenMail: (id: string) => void;
  onMaterials: (investor: Investor) => void;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [shares, setShares] = useState(false);
  const [changesOpened, setChangesOpened] = useState(false);
  const [imports, setImports] = useState(false);
  return <details className="panel optional-fields business-investors" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>投资者信息与份额</summary>
    {open && <><ErrorNote error={error} /><div className="list-tools"><Input aria-label="搜索投资者" placeholder="搜索投资者名称" value={search} onChange={event => setSearch(event.target.value)} />{canWrite && <Button onClick={() => onEdit()}>新增投资者</Button>}</div>
      {investors.filter(item => item.display_name.includes(search)).map(investor => <div className="panel-head" key={investor.id}><div><strong>{investor.display_name}</strong><p>{investor.products.map(product => product.name).join("、") || "尚未关联产品"}</p></div><div className="row-actions"><Button variant="ghost" onClick={() => onMaterials(investor)}>查看资料</Button>{canWrite && <><Button onClick={() => onBusiness(investor)}>新建申赎</Button><Button variant="outline" onClick={() => onEdit(investor)}>编辑信息</Button><Button variant="ghost" onClick={() => onAccount(investor)}>新增银行账户</Button>{investor.bank_accounts?.map(account => <Button key={account.id} variant="ghost" onClick={() => onAccount(investor, account)}>{account.bank_name} · {account.account_number_masked || "账户"}</Button>)}<Button variant="ghost" onClick={() => onUpload(investor)}>上传文件</Button></>}</div></div>)}
      <details className="optional-fields" onToggle={event => setShares(event.currentTarget.open)}><summary>查看持仓与份额流水</summary>{shares && <InvestorShareWorkspace revision={revision} investors={investors} products={products} canDownload={canDownload} onOpenMail={onOpenMail} investorTypeLabels={{ individual: "个人", institution: "机构", fund_product: "基金产品", asset_management: "资管计划", manager_co_investment: "管理人跟投", other: "其他" }} suitabilityClassLabels={{ ordinary: "普通投资者", professional: "专业投资者", unknown: "待确认" }} />}</details>
      <details className="optional-fields" onToggle={event => { if (event.currentTarget.open) setChangesOpened(true); }}><summary>份额变化与确认单</summary>{changesOpened && <PositionChangePanel managerId={managerId} revision={revision} canWrite={canWrite} canDownload={canDownload} onOpenMail={onOpenMail} />}</details>
      <details className="optional-fields" onToggle={event => setImports(event.currentTarget.open)}><summary>持仓附件导入记录</summary>{imports && <PositionImportPanel key={managerId} managerId={managerId} revision={revision} canWrite={canWrite} canDownload={canDownload} onOpenMail={onOpenMail} />}</details>
    </>}
  </details>;
}
