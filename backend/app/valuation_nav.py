"""Publish a selected valuation's unit NAV through the normal NAV service."""
from sqlalchemy import select

from .exceptions import find_issue, open_issue
from .models import Document, DocumentMaterial, EffectiveNav, NavRecord, Product, ShareClass, ValuationSnapshot
from .security import audit, require
from .storage import read_verified


def total_share(db, product_id):
    shares = list(db.scalars(select(ShareClass).where(
        ShareClass.product_id == product_id, ShareClass.name.in_(['总', '总份额']))))
    return shares[0] if len(shares) == 1 else None


def selected_valuation_nav(db, settings, selection, actor=None, *, allow_history=False, explicit_selection=False):
    from .nav import add_nav
    from .valuations import lock_manager, processing_allowed, resolve_valuation_product

    lock_manager(db, selection.manager_id)
    if selection.status != 'ready' or not selection.snapshot_id:
        return {'status': 'selection_pending', 'record_ids': []}
    snapshot = db.get(ValuationSnapshot, selection.snapshot_id)
    if not snapshot or not snapshot.valid or snapshot.product_id != selection.product_id:
        return {'status': 'selection_pending', 'record_ids': []}
    product = db.get(Product, snapshot.product_id)
    if product.lifecycle_status in {'archived', 'liquidated'}:
        return {'status': 'product_inactive', 'record_ids': []}
    document = db.get(Document, snapshot.document_id)
    if explicit_selection:
        # The user has separately confirmed this exact version. This exception
        # is scoped to this call and never enables background mail processing.
        for action in ('write', 'archive', 'investor_read'):
            require(db, actor, document.manager_id, action)
        material = db.get(DocumentMaterial, document.id)
        if material and material.category != 'nav_valuation':
            return {'status': 'source_stopped', 'record_ids': [], 'error': '附件已改为非估值资料，请核对资料分类'}
    elif not processing_allowed(db, document):
        return {'status': 'source_stopped', 'record_ids': []}
    share = total_share(db, product.id)
    if not share:
        return {'status': 'share_missing', 'record_ids': [],
                'error': '估值已解析，但总份额类别无法唯一匹配；请维护唯一的“总”或“总份额”后重试',
                'candidate': {'product_code': product.code, 'product_name': product.name, 'share_class': '总'}}
    key = f'valuation:unit:{snapshot.id}'
    prior = db.scalar(select(NavRecord).where(NavRecord.document_id == document.id, NavRecord.row_key == key))
    if prior:
        return {'status': 'recorded', 'record_ids': [prior.id]}
    if not allow_history and snapshot.valuation_date < settings.valuation_nav_auto_from_date:
        return {'status': 'historical_review', 'record_ids': []}
    if db.get(EffectiveNav, (share.id, snapshot.valuation_date)):
        return {'status': 'existing_effective', 'record_ids': []}
    # Verify immutable bytes again before turning a stored summary into NAV.
    from .valuation_parser import parse_valuation
    try:
        verified = parse_valuation(document.filename, read_verified(settings, document, action='估值净值入库'), settings.max_rows)
        verified_product = resolve_valuation_product(db, document, verified)
        if not verified_product or verified_product.id != product.id:
            raise ValueError('原件产品归属与已选估值不一致，请核对')
    except ValueError as exc:
        return {'status': 'validation_review', 'record_ids': [], 'error': str(exc)}
    summary = snapshot.payload['summary']
    if (verified['product_code'] != product.code or verified['product_name'] != product.name
            or verified['valuation_date'] != snapshot.valuation_date or verified['summary'] != summary
            or any(c['status'] == 'failed' for c in verified['checks'])):
        return {'status': 'validation_review', 'record_ids': [], 'error': '当前原件复核与已选估值不一致或勾稽失败，请核对'}
    currencies = {a.get('currency', '').strip() for a in verified['accounts']} - {'', '***'}
    currencies = {'CNY' if c in {'人民币', 'RMB', 'CNY'} else c for c in currencies}
    if currencies != {product.currency}:
        return {'status': 'currency_review', 'record_ids': [], 'error': '估值表币种与产品不能唯一核对，请人工检查'}
    try:
        record = add_nav(db, product.manager_id, product, share,
                         {'valuation_date': snapshot.valuation_date, 'unit_nav': summary['unit_nav'],
                          'currency': product.currency}, actor, document, key, valuation_source=True,
                         parser_version=verified['parser_version'])
    except ValueError as exc:
        return {'status': 'validation_review', 'record_ids': [], 'error': str(exc)}
    if record is None:
        return {'status': 'existing_effective', 'record_ids': []}
    audit(db, actor, product.manager_id, 'valuation.nav_recorded', record.id,
          {'product_id': product.id, 'snapshot_id': snapshot.id, 'document_id': document.id,
           'valuation_date': snapshot.valuation_date, 'historical': allow_history})
    return {'status': 'recorded', 'record_ids': [record.id]}


def flag_changed_valuation_nav(db, selection, actor=None):
    """Version changes require review; never silently move the NAV pointer."""
    share = total_share(db, selection.product_id)
    if not share:
        return
    effective = db.get(EffectiveNav, (share.id, selection.valuation_date))
    record = db.get(NavRecord, effective.record_id) if effective else None
    if not record or record.source != 'valuation_table':
        return
    if selection.status == 'ready' and record.row_key == f'valuation:unit:{selection.snapshot_id}':
        return
    key = f'conflict:{share.id}:{selection.valuation_date}'
    issue = find_issue(db, selection.manager_id, key)
    version = [selection.snapshot_id, selection.revision, selection.status]
    if issue and issue.payload.get('valuation_version') == version:
        return
    ids = list(dict.fromkeys([record.id] + (issue.payload.get('record_ids', []) if issue else [])))
    open_issue(db, selection.manager_id, 'conflict', key,
               {'record_ids': ids, 'reason': 'valuation_version_changed', 'valuation_version': version,
                'message': '估值版本变化；当前有效净值仍来自原版本，请核对净值来源，不能仅凭选版自动替换。'},
               selection.product_id, share.id, selection.valuation_date)
