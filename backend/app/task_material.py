"""Keep full valuation-table review separate from manual NAV completion."""
from .models import Document, ValuationImport
from .valuation_parser import is_valuation_file


def task_material_kind(db, issue, batch=None):
    if issue.kind not in {'parse', 'validation'}:
        return None
    if issue.payload.get('material_kind') == 'valuation' or issue.payload.get('valuation_product_id'):
        return 'valuation'
    get = batch.get if batch is not None else db.get
    document_id = issue.payload.get('document_id')
    document = get(Document, document_id) if document_id else None
    if document and document.manager_id == issue.manager_id:
        imported = get(ValuationImport, document.id)
        if (imported and imported.manager_id == issue.manager_id) or is_valuation_file(document.filename):
            return 'valuation'
    return 'nav'
