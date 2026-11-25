import { useState } from "react";
import { type Doc, type Investor, type Product } from "../api";
import { MaterialForm } from "../forms";
import { EvidencePreview } from "./evidence-preview";

export function MaterialReview({ document, products, investors, canDownload, done }: {
  document: Doc; products: Product[]; investors: Investor[]; canDownload: boolean; done: () => void;
}) {
  const [editing, setEditing] = useState(false);
  return <div className="material-review-layout">
    <EvidencePreview documents={[document]} canDownload={canDownload} />
    <section>
      <p><strong>所属产品：</strong>{document.products?.map(value => value.name).join("、") || "待补充"}</p>
      <p><strong>所属投资者：</strong>{document.investors?.map(value => value.display_name).join("、") || "待补充"}</p>
      {document.notes && <p className="inline-note">{document.notes}</p>}
      <button className="text-link" aria-expanded={editing} onClick={() => setEditing(value => !value)}>{editing ? "收起归属与核验表单" : "修改归属与核验状态"}</button>
      {editing && <MaterialForm document={document} products={products} investors={investors} done={done} />}
    </section>
  </div>;
}
