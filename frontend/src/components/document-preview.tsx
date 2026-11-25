import { lazy, Suspense } from "react";

const PdfPreview = lazy(() => import("./pdf-preview"));

export function DocumentPreview({ document, title }: {
  document: { id: string; filename: string };
  title: string;
}) {
  const src = `/api/documents/${document.id}/preview`;
  if (/\.pdf$/i.test(document.filename)) {
    return <Suspense fallback={<div className="pdf-preview-message" role="status">正在加载 PDF 阅读器…</div>}>
      <PdfPreview key={document.id} src={src} title={title} />
    </Suspense>;
  }
  return <iframe key={document.id} title={title} src={src} sandbox="" />;
}
