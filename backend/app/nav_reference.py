"""Identify and archive investor virtual-NAV statements, never product NAVs."""
from email.utils import parseaddr

from sqlalchemy import select

from .db import now
from .exceptions import find_issue, resolve_issue
from .models import DocumentMaterial, DocumentMaterialProduct, MailItem, Product
from .security import audit

VERSION = 'reference:citics:v1'
TITLE = '基金虚拟净值表现估算'
HEADERS = {'客户名称', '基金账号', '估值基准日', '计提方式', '持仓份额',
           '虚拟业绩报酬', '虚拟净值', '实际净值', '实际累计净值', '产品代码', '产品名称'}


def is_reference_mail(subject, sender):
    return TITLE in subject and parseaddr(sender)[1].lower().rsplit('@', 1)[-1] == 'citics.com'


def inspect_reference(filename, tables, context):
    """Return an explicit reference decision, or None for an ordinary workbook."""
    from .custodian_parsers import header_index
    from .parsing import business_date

    indicated = TITLE in filename or TITLE in context.get('subject', '')
    matches = []
    populated = [(sheet, rows) for sheet, rows in tables
                 if any(any(str(v or '').strip() for v in row) for row in rows)]
    for sheet, rows in populated:
        found = next(((i, header_index(row)) for i, row in enumerate(rows[:8])
                      if HEADERS <= set(header_index(row))), None)
        if found:
            matches.append((sheet, rows, *found))
    if not indicated and not matches:
        return None
    if (not matches or len(matches) != len(populated)
            or context.get('sender_domain', '') not in {'', 'citics.com'}):
        return {'error': '虚拟净值参考资料的结构或来源未通过识别，请核对模板；不会写入正式净值'}
    scopes, dates = set(), set()
    for _, rows, index, columns in matches:
        for row in rows[index + 1:]:
            get = lambda name: row[columns[name]] if columns[name] < len(row) else None
            code, name, day = get('产品代码'), get('产品名称'), get('估值基准日')
            if not code and not day:
                continue
            if not code or not name or not day:
                return {'error': '虚拟净值参考资料缺少产品身份或日期，请核对原件'}
            try:
                dates.add(business_date(day))
            except (ValueError, TypeError):
                return {'error': '虚拟净值参考资料日期无法识别，请核对原件'}
            scopes.add((str(code).strip(), str(name).strip()))
    if not dates:
        return {'error': '虚拟净值参考资料未发现有效数据行，请核对原件'}
    return {'kind': 'virtual_nav', 'products': [{'code': c, 'name': n} for c, n in sorted(scopes)],
            'period_start': min(dates), 'period_end': max(dates)}


def organize_reference(db, document, job, reference, actor=None):
    stamp = now()
    material = db.get(DocumentMaterial, document.id)
    if not material:
        material = DocumentMaterial(document_id=document.id, manager_id=document.manager_id,
            category='other', material_type='custom', title=('虚拟净值／业绩报酬估算 · ' + document.filename)[:500],
            sensitivity='investor_sensitive', business_date=reference['period_end'],
            period_start=reference['period_start'], period_end=reference['period_end'],
            notes='投资者参考资料；模拟赎回扣除业绩报酬后的净值，不作为正式产品净值。',
            organization_source=VERSION, status='organized', confirmed_by=actor.id if actor else None)
        db.add(material)
        db.flush()
    for scope in reference['products']:
        product = db.scalar(select(Product).where(Product.manager_id == document.manager_id,
            Product.code == scope['code'], Product.name == scope['name']))
        if product and not db.scalar(select(DocumentMaterialProduct.id).where(
                DocumentMaterialProduct.document_id == document.id,
                DocumentMaterialProduct.product_id == product.id)):
            db.add(DocumentMaterialProduct(manager_id=document.manager_id,
                document_id=document.id, product_id=product.id))
    previous = job.result or {}
    if previous.get('reference', {}).get('kind') == 'virtual_nav':
        job.status = 'completed'
        return
    job.status, job.updated_at = 'completed', stamp
    job.result = {'records': [], 'record_ids': [], 'errors': [], 'parser_version': VERSION,
                  'reference': reference, 'reason': '已归档为虚拟净值／业绩报酬估算，不进入正式净值',
                  'previous_result': previous}
    issue = find_issue(db, document.manager_id, f'parse:{document.id}', for_update=True)
    if issue and issue.status != 'resolved':
        resolve_issue(db, issue, {'via': VERSION, 'document_id': document.id,
            'reason': job.result['reason']}, actor=actor, audit_action='exception.reference_archived',
            expected_revision=issue.revision)
    mail = db.scalar(select(MailItem).where(MailItem.document_id == document.parent_id))
    if mail and not (mail.classification_source or '').startswith('manual'):
        mail.category = 'virtual_nav'
        mail.classification_source = VERSION
        mail.updated_at = stamp
        mail.revision += 1
    audit(db, actor, document.manager_id, 'document.reference_archived', document.id,
          {'rule': VERSION, 'reference': reference, 'previous_result': previous})
