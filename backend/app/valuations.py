"""Durable valuation import, review, and gap-only unit NAV publication."""
import logging
import hashlib
from decimal import Decimal

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.orm import aliased

from .db import now
from .exceptions import find_issue, open_issue, resolve_issue
from .models import (Document, DocumentMaterial, EffectiveNav, MailItem, Manager, NavRecord, ParseJob,
                     Product, ShareClass, ValuationImport, ValuationSelection, ValuationSnapshot)
from .security import audit, require, rights
from .storage import read_verified
from .valuation_parser import VERSION, is_valuation_file, parse_valuation, value

log = logging.getLogger(__name__)


def lock_manager(db, manager_id):
    if db.bind.dialect.name == 'sqlite':
        db.execute(update(Manager).where(Manager.id==manager_id).values(name=Manager.name))
    else:
        db.scalar(select(Manager).where(Manager.id==manager_id).with_for_update())


def candidates():
    return (or_(Document.filename.contains('估值表'), Document.filename.contains('四级估值')) &
            or_(Document.filename.ilike('%.xls'), Document.filename.ilike('%.xlsx')))


def eligible():
    """Automatic discovery must respect an operator's explicit stop decision."""
    # Correlate by indexed document keys rather than rebuilding three global
    # exclusion lists for every original/ancestor. Aliases keep outer job joins
    # from accidentally correlating away the inner table.
    mail, material, job = aliased(MailItem), aliased(DocumentMaterial), aliased(ParseJob)
    stopped_mail = select(mail.document_id).where(mail.document_id == Document.parent_id,
        mail.classification_source.like('manual%'),
        or_(mail.handling_mode == 'archive', mail.category.notin_(['nav_valuation', 'virtual_nav']))).correlate(Document)
    stopped_material = select(material.document_id).where(material.document_id == Document.id,
        material.organization_source == 'manual', material.category != 'nav_valuation').correlate(Document)
    stopped_parse = select(job.document_id).where(job.document_id == Document.id, job.status == 'skipped',
        job.result['mail_disposition'].as_string().in_(['void', 'duplicate', 'notification'])).correlate(Document)
    return ~stopped_mail.exists() & ~stopped_material.exists() & ~stopped_parse.exists()


def processing_allowed(db, document, *, check_resume=True, sources=None, manual_reparse=False):
    """Recheck source and ancestor stops at execution time, including archives."""
    if manual_reparse:
        from .models import User
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == document.id))
        request = (job.result or {}).get('manual_reparse', {}) if job else {}
        actor = db.get(User, request.get('actor_id')) if request.get('actor_id') else None
        if (not job or not request.get('pending') or job.status not in {'queued', 'processing'} or
                request.get('document_id') != document.id or not actor or not actor.active):
            return False
        permissions = rights(db, actor, document.manager_id)
        material = db.get(DocumentMaterial, document.id)
        # One explicit attachment request bypasses mail disposition, never
        # permissions or a material explicitly classified as non-valuation.
        return bool(permissions['write'] and permissions['archive'] and permissions['investor_read'] and
                    (not material or material.category == 'nav_valuation'))
    pending, seen = [document], set()
    while pending:
        doc = pending.pop()
        if doc is None or doc.id in seen:
            continue
        seen.add(doc.id)
        allowed = (doc.id in sources.eligible_documents if sources is not None else
                   db.scalar(select(Document.id).where(Document.id == doc.id, eligible())))
        if not allowed:
            return False
        mail = (sources.mail_for_document(doc.id) if sources is not None else
                db.scalar(select(MailItem).where(MailItem.document_id == doc.id)))
        if mail and (mail.classification_source or '').startswith('manual') and (
                mail.handling_mode == 'archive' or mail.category not in {'nav_valuation', 'virtual_nav'}):
            return False
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == doc.id)) if check_resume else None
        actor_id = (job.result or {}).get('resume_actor_id') if job else None
        if actor_id:
            from .models import User
            actor = db.get(User, actor_id)
            if not actor or not actor.active:
                return False
            permissions = rights(db, actor, doc.manager_id)
            material = db.get(DocumentMaterial, doc.id)
            if not permissions['write'] or not permissions['archive'] or (
                    material and material.sensitivity == 'investor_sensitive' and not permissions['investor_read']):
                return False
        for parent_id in {doc.parent_id, (doc.metadata_json or {}).get('archive_document_id')} - {None}:
            pending.append((sources.get if sources is not None else db.get)(Document, parent_id))
    return True


def discover(db, limit=50):
    documents = list(db.scalars(select(Document).where(candidates(),eligible(),
        ~exists(select(ValuationImport.document_id).where(ValuationImport.document_id==Document.id)))
        .order_by(Document.received_at, Document.id).limit(limit)))
    for document in documents:
        lock_manager(db, document.manager_id)
        if not db.get(ValuationImport, document.id):
            db.add(ValuationImport(document_id=document.id,manager_id=document.manager_id))
    db.flush()


def sync_parse_job(db, document, snapshot, error, actor=None, candidate=None, nav_result=None, parser_version=None, reused=False):
    job = db.scalar(select(ParseJob).where(ParseJob.document_id==document.id).with_for_update())
    if not job:
        job=ParseJob(manager_id=document.manager_id,document_id=document.id)
        db.add(job)
    job.status, job.updated_at = ('review' if error else 'completed'), now()
    errors = [{'reason': error, **({'candidate': candidate} if candidate else {}),
               **({'code': nav_result['status']} if nav_result else {})}] if error else []
    request = (job.result or {}).get('manual_reparse')
    job.result={'records':[], 'record_ids':(nav_result or {}).get('record_ids', []), 'parser_version':snapshot.parser_version if snapshot else parser_version or VERSION,
                **({'manual_reparse': {**request, 'pending': False}} if request else {}), 'reused_snapshot': reused,
                'valuation_snapshot_id':snapshot.id if snapshot else None,
                'nav_status':(nav_result or {}).get('status', 'not_imported'),
                'errors':errors}
    key=f'parse:{document.id}'
    if error:
        open_issue(db,document.manager_id,'parse',key,{'document_id':document.id,'errors':errors,'material_kind':'valuation',
            'next_action':'register_product' if candidate and error=='产品尚未建档，请核对并建立产品' else None})
    else:
        issue=find_issue(db,document.manager_id,key)
        if issue and issue.status!='resolved':
            resolve_issue(db,issue,{'via':'valuation_import','snapshot_id':snapshot.id},actor=actor)


def resolve_valuation_product(db, document, parsed):
    if parsed['parser_version'] == 'swhy-ledger:1' and parsed['product_code'] is None:
        matches = list(db.scalars(select(Product).where(Product.manager_id == document.manager_id,
            Product.name == parsed['product_name'], Product.lifecycle_status != 'archived')))
        if len(matches) != 1:
            raise ValueError('申万表内未提供产品代码，须在本牌照唯一匹配完整产品名称，请先核对产品档案')
        product = matches[0]
        parsed['product_code'] = product.code
        parsed['identity_basis'] = '表内名称、附件名称一致，并唯一匹配本牌照产品全称'
    else:
        product=db.scalar(select(Product).where(Product.manager_id==document.manager_id,Product.code==parsed['product_code']))
    return product


def process_valuation_document(db, settings, document, actor=None, retry=False, manual_reparse=False):
    lock_manager(db, document.manager_id)
    pending_job = db.scalar(select(ParseJob).where(ParseJob.document_id == document.id))
    if (not manual_reparse and pending_job and pending_job.status in {'queued', 'processing'} and
            (pending_job.result or {}).get('manual_reparse', {}).get('pending')):
        # Only the parse worker may consume an explicitly requested retry.
        return db.get(ValuationImport, document.id)
    if not processing_allowed(db, document, manual_reparse=manual_reparse):
        parse_job=db.scalar(select(ParseJob).where(ParseJob.document_id==document.id))
        if parse_job and parse_job.status in {'queued','processing'}:
            parse_job.status,parse_job.updated_at='skipped',now()
            parse_job.result={**(parse_job.result or {}),'skip_reason':'按人工归档或分类决定停止估值解析'}
        stopped = db.get(ValuationImport,document.id)
        if stopped and stopped.status == 'queued':
            stopped.status, stopped.error, stopped.updated_at = 'needs_review', '来源已停止处理或排队人员权限已变化', now()
        return stopped
    job=db.get(ValuationImport,document.id,populate_existing=True)
    if job and job.status!='queued' and not retry:
        return job
    if not job:
        job=ValuationImport(document_id=document.id,manager_id=document.manager_id)
        db.add(job);db.flush()
    candidate = None
    parsed = None
    try:
        parsed=parse_valuation(document.filename,read_verified(settings,document,action='估值明细解析'),settings.max_rows)
        product = resolve_valuation_product(db, document, parsed)
        if not product or product.name!=parsed['product_name']:
            candidate = {'product_code': parsed['product_code'], 'product_name': parsed['product_name'],
                         'share_class': ','.join(dict.fromkeys(['总'] + [c['name'] for c in parsed['classes']])),
                         'valuation_date': parsed['valuation_date'], 'source_basis': '附件表内产品信息'}
            from .candidate_shares import normalize_candidate
            candidate = normalize_candidate(candidate)
            raise ValueError('产品尚未建档，请核对并建立产品' if not product else '产品代码已存在，但表内名称与台账不一致，请核对')
        if document.product_id and document.product_id!=product.id:
            raise ValueError('指定产品与表内产品不一致，未写入估值明细')
    except Exception as exc:
        job.status,job.error,job.updated_at='needs_review',str(exc)[:500],now()
        sync_parse_job(db,document,None,job.error,actor,candidate=candidate,
                       parser_version=parsed['parser_version'] if parsed else None)
        audit(db,actor,document.manager_id,'valuation.import_review',document.id,{'reason':job.error})
        return job
    snapshot=db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.product_id==product.id,
        ValuationSnapshot.valuation_date==parsed['valuation_date'],ValuationSnapshot.fingerprint==parsed['fingerprint']))
    valid = all(c['status'] != 'failed' for c in parsed['checks'])
    if snapshot and snapshot.valid != valid:
        # Parser upgrades may discover an error in an old immutable snapshot.
        # Keep its evidence, but create a reviewable version with the new verdict.
        parsed['fingerprint'] = hashlib.sha256(
            f"{parsed['fingerprint']}:{parsed['parser_version']}:{valid}".encode()).hexdigest()
        snapshot = db.scalar(select(ValuationSnapshot).where(
            ValuationSnapshot.product_id == product.id, ValuationSnapshot.valuation_date == parsed['valuation_date'],
            ValuationSnapshot.fingerprint == parsed['fingerprint']))
    created=snapshot is None
    if created:
        snapshot=ValuationSnapshot(manager_id=product.manager_id,product_id=product.id,
            valuation_date=parsed['valuation_date'],fingerprint=parsed['fingerprint'],document_id=document.id,
            parser_version=parsed['parser_version'],payload=parsed,valid=valid)
        db.add(snapshot);db.flush()
    job.snapshot_id,job.updated_at=snapshot.id,now()
    job.status='succeeded' if snapshot.valid else 'needs_review'
    job.error=None if snapshot.valid else '估值表勾稽核对存在差异，请核对原件并取得正确版本'
    selection=db.get(ValuationSelection,(product.id,snapshot.valuation_date),populate_existing=True)
    if not selection:
        selection=ValuationSelection(manager_id=product.manager_id,product_id=product.id,
            valuation_date=snapshot.valuation_date,snapshot_id=snapshot.id if snapshot.valid else None,
            status='ready' if snapshot.valid and not manual_reparse else 'needs_review')
        if manual_reparse:
            selection.snapshot_id = None
            selection.status = 'conflict' if snapshot.valid else 'needs_review'
        db.add(selection)
    elif created:
        selection.revision+=1
        selection.updated_at=now()
        # Keep the selected original until a user explicitly chooses a version.
        selection.status='conflict' if snapshot.valid else 'needs_review'
    if selection.status!='ready':
        open_issue(db,product.manager_id,'valuation',f'valuation:{product.id}:{snapshot.valuation_date}',
            {'valuation_product_id':product.id,'valuation_date':snapshot.valuation_date,
             'message':'同日估值有不同版本或核对差异，请在估值明细中核对并确认版本。'},
            product_id=product.id,valuation_date=snapshot.valuation_date)
    db.flush()
    from .valuation_nav import selected_valuation_nav, flag_changed_valuation_nav
    nav_result = (selected_valuation_nav(db, settings, selection, actor)
                  if selection.snapshot_id == snapshot.id else {'status': 'selection_pending', 'record_ids': []})
    flag_changed_valuation_nav(db, selection, actor)
    sync_parse_job(db,document,snapshot,job.error or nav_result.get('error'),actor,
                   candidate=nav_result.get('candidate'),nav_result=nav_result,reused=not created)
    audit(db,actor,product.manager_id,'valuation.imported' if created else 'valuation.source_linked',snapshot.id,
          {'document_id':document.id,'product_id':product.id,'valuation_date':snapshot.valuation_date,'valid':snapshot.valid})
    db.flush()
    return job


def run_valuation_imports(factory, settings, limit=50):
    with factory.begin() as db:
        discover(db,limit)
        # Upgrade the former identity-only failure once, including historical mail.
        for old in db.scalars(select(ValuationImport).where(ValuationImport.status=='needs_review',
                ValuationImport.error=='表内产品代码与名称须同时匹配已建档产品，请先核对产品资料',
                ValuationImport.document_id.in_(select(Document.id).where(eligible())))
                .order_by(ValuationImport.updated_at,ValuationImport.document_id).limit(limit)):
            old.status='queued'
        db.flush()
        ids=list(db.scalars(select(ValuationImport.document_id).where(ValuationImport.status=='queued',
                           ValuationImport.document_id.in_(select(Document.id).where(eligible())))
                           .order_by(ValuationImport.updated_at,ValuationImport.document_id).limit(limit)))
    done=0
    for document_id in ids:
        try:
            with factory.begin() as db:
                document=db.get(Document,document_id)
                process_valuation_document(db,settings,document)
            done+=1
        except Exception as exc:
            # Transaction rolls back, leaving the job queued for a later worker.
            log.error('Valuation transaction failed: document=%s type=%s',document_id,type(exc).__name__)
    return done


def nav_check(db, snapshot):
    from .valuation_nav import total_share
    share = total_share(db, snapshot.product_id)
    if not share:
        return {'status':'ambiguous','fields':[],'message':'总份额类别缺失或不唯一，无法核对有效净值'}
    record=db.scalar(select(NavRecord).join(EffectiveNav,EffectiveNav.record_id==NavRecord.id)
        .join(ShareClass,ShareClass.id==NavRecord.share_id).where(NavRecord.product_id==snapshot.product_id,
            NavRecord.valuation_date==snapshot.valuation_date,ShareClass.id==share.id))
    if not record:
        return {'status':'missing','fields':[],'message':'尚无同日总份额有效净值，暂不能交叉核对'}
    fields=[]
    for key in ['unit_nav','accumulated_nav','net_assets','total_shares']:
        actual=snapshot.payload['summary'].get(key)
        expected=getattr(record,key)
        difference=Decimal(actual)-Decimal(expected) if actual is not None and expected is not None else None
        fields.append({'field':key,'valuation':actual,'nav':str(expected) if expected is not None else None,
                       'difference':value(difference),'status':'missing' if difference is None else 'matched' if difference==0 else 'different'})
    status='different' if any(f['status']=='different' for f in fields) else 'incomplete' if any(f['status']=='missing' for f in fields) else 'matched'
    message = {'matched':'同日净值四项一致','different':'与同日有效净值有差异，请核对版本','incomplete':'同日净值字段不完整，暂不能全部核对'}[status]
    if record.source == 'valuation_table' and record.row_key == f'valuation:unit:{snapshot.id}':
        message = '单位净值已由本估值表补入；其余汇总保留在估值明细，此处不代表独立来源交叉验证'
    return {'status':status,'fields':fields,'record_id':record.id,'message':message}


def difference(before, after):
    old={h['code']:h for h in before.payload['holdings']}
    new={h['code']:h for h in after.payload['holdings']}
    rows=[]
    for code in sorted(old.keys()|new.keys()):
        a,b=old.get(code),new.get(code)
        if not a or not b or Decimal(a['quantity'])!=Decimal(b['quantity']):
            h=b or a
            rows.append({'code':code,'name':h['name'],'category':h['category'],'direction':h['direction'],
                         'before':a['quantity'] if a else None,'after':b['quantity'] if b else None,
                         'kind':'appeared' if not a else 'disappeared' if not b else 'quantity'})
    old_accounts={a['code']:a for a in before.payload['accounts'] if a['level']==1}
    new_accounts={a['code']:a for a in after.payload['accounts'] if a['level']==1}
    accounts=[]
    for code in sorted(old_accounts.keys()|new_accounts.keys()):
        a,b=old_accounts.get(code),new_accounts.get(code)
        av=a['market_value'] if a else None; bv=b['market_value'] if b else None
        delta=Decimal(bv)-Decimal(av) if av is not None and bv is not None else None
        if delta is None or delta:
            accounts.append({'code':code,'name':(b or a)['name'],'before':av,'after':bv,'difference':value(delta)})
    return {'status':'available','before_date':before.valuation_date,'after_date':after.valuation_date,
            'net_assets_change':value(Decimal(after.payload['summary']['net_assets'])-Decimal(before.payload['summary']['net_assets'])),
            'shares_change':value(Decimal(after.payload['summary']['total_shares'])-Decimal(before.payload['summary']['total_shares'])),
            'holdings':rows,'accounts':accounts}


class SelectVersion(BaseModel):
    snapshot_id: str = Field(min_length=1,max_length=36)
    revision: int = Field(ge=1)
    reason: str = Field(min_length=1,max_length=2000)


def register_valuation_routes(app, db, user, settings, get_document):
    def product_access(session,actor,product_id,action='read'):
        product=session.get(Product,product_id)
        if not product:
            raise HTTPException(404,'产品不存在')
        require(session,actor,product.manager_id,action,product_id)
        return product

    def source_result(session,actor,document):
        result={'id':document.id,'filename':document.filename,'received_at':document.received_at,
                'can_download':False,'mail_ids':[]}
        try:
            get_document(session,actor,document.id)
        except HTTPException:
            return result
        result['can_download']=rights(session,actor,document.manager_id)['download']
        parents={document.parent_id} if document.parent_id else set()
        zip_sha=(document.metadata_json or {}).get('zip_sha256')
        if zip_sha:
            parents.update(session.scalars(select(Document.parent_id).where(Document.manager_id==document.manager_id,Document.sha256==zip_sha)))
        for mail in session.scalars(select(MailItem).where(MailItem.manager_id==document.manager_id,MailItem.document_id.in_([x for x in parents if x]))):
            try:
                get_document(session,actor,mail.document_id)
                result['mail_ids'].append(mail.id)
            except HTTPException:
                pass
        return result

    @app.get('/api/products/{product_id}/valuations')
    def listing(product_id:str,before:str|None=None,limit:int=Query(100,ge=1,le=500),actor=Depends(user),session=Depends(db,scope='function')):
        product_access(session,actor,product_id)
        query=select(ValuationSelection).where(ValuationSelection.product_id==product_id)
        if before:
            query=query.where(ValuationSelection.valuation_date<before)
        selections=list(session.scalars(query.order_by(ValuationSelection.valuation_date.desc()).limit(limit+1)))
        items=[]
        for s in selections[:limit]:
            snapshot=session.get(ValuationSnapshot,s.snapshot_id) if s.snapshot_id else None
            items.append({'date':s.valuation_date,'status':s.status,'revision':s.revision,'snapshot_id':s.snapshot_id,
                          'summary':snapshot.payload['summary'] if snapshot else None})
        return {'items':items,'next_before':items[-1]['date'] if len(selections)>limit else None}

    @app.get('/api/products/{product_id}/valuations/{day}')
    def detail(product_id:str,day:str,snapshot_id:str|None=None,actor=Depends(user),session=Depends(db,scope='function')):
        product_access(session,actor,product_id)
        selection=session.get(ValuationSelection,(product_id,day))
        if not selection:
            raise HTTPException(404,'该估值日尚无明细')
        versions=list(session.scalars(select(ValuationSnapshot).where(ValuationSnapshot.product_id==product_id,
            ValuationSnapshot.valuation_date==day).order_by(ValuationSnapshot.created_at,ValuationSnapshot.id)))
        chosen=next((v for v in versions if v.id==(snapshot_id or selection.snapshot_id)),None)
        if snapshot_id and not chosen:
            raise HTTPException(404,'版本不属于该产品及估值日')
        chosen=chosen or next((v for v in reversed(versions) if v.valid), versions[-1])
        source_job=session.scalar(select(ParseJob).where(ParseJob.document_id==chosen.document_id))
        sources=list(session.scalars(select(Document).join(ValuationImport,ValuationImport.document_id==Document.id)
            .where(ValuationImport.snapshot_id==chosen.id).order_by(Document.received_at,Document.id)))
        previous=session.scalar(select(ValuationSelection).where(ValuationSelection.product_id==product_id,
            ValuationSelection.valuation_date<day).order_by(ValuationSelection.valuation_date.desc()).limit(1))
        comparison={'status':'missing','message':'暂无更早估值日可比较'}
        if previous and (selection.status!='ready' or previous.status!='ready' or chosen.id!=selection.snapshot_id):
            comparison={'status':'unavailable','message':'当前或前一估值日版本尚待确认，暂不计算日间变化'}
        elif previous and previous.snapshot_id:
            comparison=difference(session.get(ValuationSnapshot,previous.snapshot_id),chosen)
        return {'product_id':product_id,'date':day,'status':selection.status,'revision':selection.revision,
            'active_snapshot_id':selection.snapshot_id,'snapshot_id':chosen.id,'valid':chosen.valid,'payload':chosen.payload,
            'versions':[{'id':v.id,'created_at':v.created_at,'valid':v.valid,'summary':v.payload['summary'],
                         'holdings_count':len(v.payload['holdings'])} for v in versions],
            'sources':[source_result(session,actor,d) for d in sources],
            'primary_document_id':chosen.document_id,
            'source_parse_status':source_job.status if source_job else None,
            'source_parse_message':((source_job.result or {}).get('skip_reason') or
                '; '.join(e.get('reason', '') for e in (source_job.result or {}).get('errors', []))) if source_job else None,
            'nav_check':nav_check(session,chosen),'comparison':comparison}

    @app.post('/api/products/{product_id}/valuations/{day}/select')
    def choose(product_id:str,day:str,data:SelectVersion,actor=Depends(user),session=Depends(db,scope='function')):
        product=product_access(session,actor,product_id,'write')
        lock_manager(session,product.manager_id)
        selection=session.get(ValuationSelection,(product_id,day),populate_existing=True)
        candidate=session.get(ValuationSnapshot,data.snapshot_id)
        if not selection or not candidate or candidate.product_id!=product_id or candidate.valuation_date!=day:
            raise HTTPException(422,'版本不属于该产品及估值日')
        if not candidate.valid:
            raise HTTPException(422,'该版本勾稽核对未通过，请取得正确估值表')
        if not data.reason.strip():
            raise HTTPException(422,'请填写采用该版本的原因')
        get_document(session, actor, candidate.document_id)
        pending_job = session.scalar(select(ParseJob).where(ParseJob.document_id == candidate.document_id).with_for_update())
        if pending_job and pending_job.status in {'queued', 'processing'}:
            raise HTTPException(409, '原件正在解析，请等待本次结果后再确认采用')
        old_id=selection.snapshot_id
        changed=session.execute(update(ValuationSelection).where(ValuationSelection.product_id==product_id,
            ValuationSelection.valuation_date==day,ValuationSelection.revision==data.revision)
            .values(snapshot_id=candidate.id,status='ready',revision=data.revision+1,updated_at=now()).execution_options(synchronize_session=False)).rowcount
        if changed!=1:
            raise HTTPException(409,'版本已更新，请刷新后重新核对')
        issue=find_issue(session,product.manager_id,f'valuation:{product_id}:{day}')
        if issue and issue.status!='resolved':
            resolve_issue(session,issue,{'snapshot_id':candidate.id,'reason':data.reason.strip()},actor=actor)
        audit(session,actor,product.manager_id,'valuation.selected',candidate.id,
              {'before_snapshot_id':old_id,'reason':data.reason.strip(),'valuation_date':day})
        session.refresh(selection)
        from .valuation_nav import flag_changed_valuation_nav, selected_valuation_nav
        flag_changed_valuation_nav(session, selection, actor)
        # Selecting a first usable version may fill an empty date, but never
        # switches an already published NAV to a different valuation version.
        nav_result = selected_valuation_nav(session, settings, selection, actor, explicit_selection=True)
        sync_parse_job(session, session.get(Document, candidate.document_id), candidate,
                       nav_result.get('error'), actor, candidate=nav_result.get('candidate'), nav_result=nav_result)
        return {'snapshot_id':candidate.id,'revision':data.revision+1}
