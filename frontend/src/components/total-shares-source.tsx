import { useState } from "react";
import { number, type TotalSharesBasis } from "../api";
import { DocumentPreview } from "./document-preview";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./ui/dialog";

export function TotalSharesSource({ basis, canDownload }: {
  basis?: TotalSharesBasis | null; canDownload: boolean;
}) {
  const [open, setOpen] = useState(false);
  if (!basis) return <div className="total-shares-source">总份额：尚未取得同日数据</div>;
  const document = basis.document_id && basis.filename
    ? { id: basis.document_id, filename: basis.filename } : null;
  return <div className="total-shares-source">
    <span>总份额来源：{basis.label}</span>
    {document && canDownload && <button type="button" className="text-link" onClick={() => setOpen(true)}>预览原件</button>}
    {document && !canDownload && <span>（无原件预览权限）</span>}
    {document && canDownload && <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="total-shares-preview">
        <DialogHeader>
          <DialogTitle>总份额原始数据</DialogTitle>
          <DialogDescription>{basis.valuation_date} · {number(basis.value, 2)}份 · {basis.label}</DialogDescription>
        </DialogHeader>
        <div className="total-shares-preview-file"><strong>{document.filename}</strong><small>{basis.location}</small></div>
        <DocumentPreview document={document} title={`总份额依据：${document.filename}`} />
        <div className="row-actions"><a className="text-link" href={`/api/documents/${document.id}/preview`} target="_blank" rel="noopener noreferrer">单独打开</a><a className="text-link" href={`/api/documents/${document.id}/download`}>下载原件</a></div>
      </DialogContent>
    </Dialog>}
  </div>;
}
