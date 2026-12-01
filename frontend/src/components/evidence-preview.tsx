import { useState } from "react";
import { DocumentPreview } from "./document-preview";

export function EvidencePreview({ documents, canDownload, documentId, onDocumentChange }: {
  documents: { id: string; filename: string }[];
  canDownload: boolean;
  documentId?: string;
  onDocumentChange?: (id: string) => void;
}) {
  const [selected, setSelected] = useState("");
  const document = documents.find(item => item.id === (documentId ?? selected)) || documents[0];
  if (!documents.length) return <aside className="evidence-preview"><p>暂无可预览原件，可从来源邮件查看附件。</p></aside>;
  if (!canDownload) return <aside className="evidence-preview"><p>当前账号没有原件预览权限。</p></aside>;
  return <aside className="evidence-preview">
    <header><strong>原始材料</strong><a href={`/api/documents/${document.id}/download`}>下载</a></header>
    {documents.length > 1 ? <select aria-label="选择核对原件" value={document.id} onChange={event => { setSelected(event.target.value); onDocumentChange?.(event.target.value); }}>{documents.map(item => <option key={item.id} value={item.id}>{item.filename}</option>)}</select> : <p>{document.filename}</p>}
    <DocumentPreview document={document} title={`核对原件：${document.filename}`} />
    <a href={`/api/documents/${document.id}/preview`} target="_blank" rel="noopener noreferrer">单独打开原件</a>
  </aside>;
}
