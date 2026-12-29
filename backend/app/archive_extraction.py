"""Packages are immutable evidence. Extraction creates ordinary, traceable originals.

Never extract paths on disk. The queue row is locked for the entire transaction;
crash rollback leaves it queued. Successful members survive business failures and
are not written again on retry. Storage/DB failure rolls back the package attempt.
"""
import hashlib
import io
import logging
import os
import re
import shutil
import stat
import tarfile
import zipfile
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
import rarfile

from .db import now
from .exceptions import find_issue, open_issue, resolve_issue
from .models import (ArchiveExtractionJob, Document, DocumentMaterial, DocumentMaterialProduct, ExceptionTask,
                     MailItem, ParseJob, Product, Investor, DocumentMaterialInvestor, LogicalMaterial, MaterialScope, Manager)
from .security import audit, require
from .storage import read_verified

SUFFIXES = ('.zip', '.rar', '.7z', '.tar', '.gz', '.tgz', '.bz2', '.tbz2', '.xz', '.txz', '.zst')
MAX_ENTRIES = 500
MAX_TOTAL = 256 * 1024 * 1024
MAX_MEMBER = 128 * 1024 * 1024
MAX_DEPTH = 3
log = logging.getLogger(__name__)


def is_package(name):
    return str(name).lower().endswith(SUFFIXES)


def package_condition(document=Document):
    return or_(*(func.lower(document.filename).endswith(ext) for ext in SUFFIXES))



def mail_attachment_condition(mail_document_id):
    package_hashes = select(Document.sha256).where(Document.parent_id==mail_document_id,
        package_condition()).correlate(None)
    return or_(Document.parent_id==mail_document_id,
        Document.metadata_json['zip_sha256'].as_string().in_(package_hashes))


def ensure_extraction(db, document):
    if not is_package(document.filename):
        return None
    job = db.scalar(select(ArchiveExtractionJob).where(ArchiveExtractionJob.document_id == document.id))
    if job is None:
        job = ArchiveExtractionJob(manager_id=document.manager_id, document_id=document.id)
        try:
            with db.begin_nested():
                db.add(job)
                db.flush()
        except IntegrityError:
            job = db.scalar(select(ArchiveExtractionJob).where(ArchiveExtractionJob.document_id==document.id))
            if job is None:
                raise
    parse_job = db.scalar(select(ParseJob).where(ParseJob.document_id==document.id))
    if parse_job and parse_job.status=='queued':
        parse_job.status, parse_job.updated_at = 'skipped', now()
        parse_job.result = {'skip_reason':'压缩包由后台解压，逐份处理内部文件'}
    # A package may mix investors/products. Its contents are never inherited as
    # product grants, and raw downloads always require investor access.
    return job


def discover_extractions(db, limit=50):
    # Old terminal packages never consume subsequent discovery slots.
    docs = db.scalars(select(Document).where(Document.source.in_(["email", "upload"]), package_condition(),
        ~exists(select(ArchiveExtractionJob.id).where(ArchiveExtractionJob.document_id == Document.id)))
        .order_by(Document.received_at, Document.id).limit(limit)).all()
    for doc in docs:
        ensure_extraction(db, doc)
    return len(docs)


class MemberError(Exception):
    pass


class PackageLimit(MemberError):
    """Stop streaming immediately; never decompress rejected TAR members to skip them."""
    pass


def safe_name(name):
    clean = name.replace('\\', '/')
    if (not clean or '\x00' in clean or clean.startswith('/') or
        re.match(r'^[A-Za-z]:', clean) or '..' in PurePosixPath(clean).parts):
        raise MemberError('文件路径不安全，未展开该项')
    return clean


def zip_name(info):
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode('cp437').decode('gb18030')
    except (UnicodeError, ValueError):
        return info.filename


def rar_error(exc):
    if isinstance(exc, (rarfile.PasswordRequired, rarfile.RarWrongPassword)):
        return '压缩包需要密码或密码不正确，请输入密码后重试'
    if isinstance(exc, rarfile.NeedFirstVolume):
        return 'RAR 分卷不完整，请取得全部分卷或完整单包后重试'
    if isinstance(exc, rarfile.RarCannotExec):
        return 'RAR 解压工具不可用，请安装 unrar 或配置 RAR_TOOL 后重试'
    return 'RAR 文件损坏、校验失败或压缩方式不支持，请取得完整文件后重试'


@contextmanager
def rar_stream(archive, info, password):
    try:
        with archive.open(info, pwd=password) as stream:
            yield stream
    except rarfile.Error as exc:
        raise MemberError(rar_error(exc)) from exc


def _members(name, raw, password):
    """Yield metadata + bounded streams; never execute extracted contents."""
    lower = name.lower()
    # Some custodians send ZIP bytes under a .rar filename. Trust the signature.
    if raw.startswith((b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')) or lower.endswith('.zip') and not raw.startswith(b'Rar!\x1a\x07'):
        try:
            z = zipfile.ZipFile(io.BytesIO(raw))
        except (zipfile.BadZipFile, ValueError):
            raise MemberError('压缩包损坏或不是有效 ZIP，请取得完整文件后重新上传')
        with z:
            if len(z.infolist()) > MAX_ENTRIES:
                raise MemberError('压缩包文件数超过 500 项，请拆分后重新发送')
            for index, info in enumerate(z.infolist()):
                if info.is_dir():
                    continue
                special = stat.S_IFMT(info.external_attr >> 16)
                yield index, zip_name(info), info.file_size, info.compress_size, special not in (0, stat.S_IFREG), lambda info=info: z.open(info, pwd=password)
    elif raw.startswith(b'Rar!\x1a\x07') or lower.endswith('.rar'):
        header_count = 0
        def check_header(info):
            nonlocal header_count
            if info.is_file() or info.is_dir() or info.is_symlink():
                header_count += 1
                if header_count > MAX_ENTRIES:
                    raise PackageLimit('压缩包文件数超过 500 项，请拆分后重新发送')
        try:
            # Read into a pipe; never write member paths to the filesystem.
            local_tool = Path(__file__).resolve().parents[2] / 'runtime/tools/rar/usr/bin/unrar'
            rarfile.UNRAR_TOOL = os.environ.get('RAR_TOOL') or shutil.which('unrar') or str(local_tool)
            rarfile.tool_setup(unar=False, bsdtar=False, sevenzip=False, sevenzip2=False)
            with rarfile.RarFile(io.BytesIO(raw), charset='gb18030', errors='strict', info_callback=check_header) as r:
                pwd = password.decode('utf-8') if password else None
                if pwd:
                    header_count = 0
                    r.setpassword(pwd)
                if r.needs_password() and not pwd and not r.infolist():
                    raise MemberError('压缩包需要密码或密码不正确，请输入密码后重试')
                for index, info in enumerate(r.infolist()):
                    if info.is_dir():
                        continue
                    if info.flags & (rarfile.RAR_FILE_SPLIT_BEFORE | rarfile.RAR_FILE_SPLIT_AFTER):
                        raise MemberError('RAR 分卷不完整，请取得全部分卷或完整单包后重试')
                    special = (not info.is_file() or bool(getattr(info, 'file_redir', None))
                        or stat.S_IFMT(info.mode) not in (0, stat.S_IFREG))
                    yield index, info.filename, info.file_size, info.compress_size, special, lambda info=info: rar_stream(r, info, pwd)
        except rarfile.Error as exc:
            raise MemberError(rar_error(exc)) from exc
    elif lower.endswith(('.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tbz2', '.tar.xz', '.txz')):
        try:
            with tarfile.open(fileobj=io.BytesIO(raw), mode='r|*') as t:
                for index, info in enumerate(t):
                    if index >= MAX_ENTRIES:
                        raise MemberError('压缩包文件数超过 500 项，请拆分后重新发送')
                    if info.isdir():
                        continue
                    yield index, info.name, info.size, max(len(raw), 1), not info.isfile(), lambda info=info: t.extractfile(info)
        except (tarfile.TarError, EOFError):
            raise MemberError('压缩包损坏，无法完整展开，请取得完整文件后重新上传')
    else:
        raise MemberError('暂不支持此压缩格式，请转换为 ZIP 后重新上传；原包已保留')


def _organize(db, doc, root, mail):
    """Only file-level, explicit identifiers are used; never apply a whole package's product."""
    from .material_versions import ensure_foundation
    from .mail_routing import classify_attachment
    if db.get(DocumentMaterial, doc.id):
        return
    category, _ = classify_attachment(doc.filename, '', '')
    mapping = {'subscription_redemption_confirmation': 'subscription_redemption',
               'contract': 'contract', 'nav': 'nav_valuation'}
    recognized = mapping.get(category)
    receipt = re.fullmatch(r'投资者交易确认函【(?:申购|认购|赎回)】_【(?P<code>[^】]+)】(?P<product>.+)_(?P<date>20\d{6})_(?P<investor>.+)_\d+\.pdf', doc.filename, re.I)
    # A fund can itself be an investor. Only the dedicated product segment
    # identifies the held product; names in the investor segment cannot vote.
    product_label = f"【{receipt['code']}】{receipt['product']}" if receipt else doc.filename
    matches = [p for p in db.scalars(select(Product).where(Product.manager_id == doc.manager_id))
        if (len(p.code) >= 4 and re.search(r'(?<![A-Za-z0-9])'+re.escape(p.code)+r'(?![A-Za-z0-9])', product_label, re.I))
        or p.name in product_label]
    business_date = None
    investors = []
    if receipt:
        try:
            business_date = datetime.strptime(receipt['date'], '%Y%m%d').date().isoformat()
        except ValueError:
            pass
        investors = list(db.scalars(select(Investor).where(
            Investor.manager_id==doc.manager_id, Investor.display_name==receipt['investor'])))
    # Unknown extracted material is conservative until a human checks sensitivity.
    material = DocumentMaterial(document_id=doc.id, manager_id=doc.manager_id,
        category=recognized or 'other', title=doc.filename, business_date=business_date, status='organized' if recognized and len(matches)==1 and (category!='subscription_redemption_confirmation' or len(investors)==1) else 'pending',
        sensitivity='standard' if category=='nav' else 'investor_sensitive', organization_source='automatic')
    db.add(material)
    db.flush()
    if len(matches)==1:
        db.add(DocumentMaterialProduct(manager_id=doc.manager_id, document_id=doc.id, product_id=matches[0].id))
        db.flush()
    if len(investors)==1:
        db.add(DocumentMaterialInvestor(manager_id=doc.manager_id, document_id=doc.id, investor_id=investors[0].id))
        db.flush()
    version = ensure_foundation(db, doc)
    logical = db.get(LogicalMaterial, version.logical_material_id)
    if logical.revision==1:
        logical.sensitivity = material.sensitivity
        for scope_type, values in [('product', matches if len(matches)==1 else []), ('investor', investors if len(investors)==1 else [])]:
            for value in values:
                if not db.scalar(select(MaterialScope.id).where(MaterialScope.logical_material_id==logical.id,
                    MaterialScope.scope_type==scope_type, MaterialScope.scope_id==value.id)):
                    db.add(MaterialScope(manager_id=doc.manager_id, logical_material_id=logical.id,
                        scope_type=scope_type, scope_id=value.id))
    audit(db, None, doc.manager_id, 'document.archive_classified', doc.id,
        {'basis':'explicit_filename', 'product_ids':[p.id for p in matches] if len(matches)==1 else [],
         'investor_ids':[i.id for i in investors] if len(investors)==1 else [], 'status':material.status})
    # Ordinary uploads stay save-only. Mail NAV children retain the existing parser.
    if mail and category=='nav' and doc.filename.lower().endswith(('.xls','.xlsx','.xlsm','.csv')):
        duplicate = db.scalar(select(ParseJob.id).join(Document, Document.id==ParseJob.document_id).where(
            Document.manager_id==doc.manager_id, Document.sha256==doc.sha256,
            ParseJob.status.in_(['queued','processing','completed','manual_completed','review'])))
        if not duplicate:
            db.add(ParseJob(manager_id=doc.manager_id, document_id=doc.id))


def process_extraction(db, settings, job_id):
    from .services import archive
    from .mail_routing import ensure_attachment_routes
    from .mailbox_security import decrypt_sensitive_value
    manager_id = db.scalar(select(ArchiveExtractionJob.manager_id).where(ArchiveExtractionJob.id==job_id))
    if not manager_id or not db.scalar(select(Manager.id).where(Manager.id==manager_id).with_for_update(skip_locked=True)):
        return False
    job = db.scalar(select(ArchiveExtractionJob).where(ArchiveExtractionJob.id==job_id)
                    .with_for_update(skip_locked=True).execution_options(populate_existing=True))
    if not job or job.status != 'queued':
        return False
    claimed = db.execute(update(ArchiveExtractionJob).where(
        ArchiveExtractionJob.id==job.id, ArchiveExtractionJob.status=='queued',
        ArchiveExtractionJob.revision==job.revision).values(revision=job.revision+1)).rowcount
    if claimed != 1:
        return False
    root = db.get(Document, job.document_id)
    mail = db.scalar(select(MailItem).where(MailItem.document_id==root.parent_id)) if root.parent_id else None
    results = {key: dict(value) for key, value in (job.results or {}).items() if value.get('status') in ('succeeded', 'skipped_empty')}
    password = None
    if job.password_ciphertext:
        password = decrypt_sensitive_value(settings, 'archive-password', job.id, job.password_ciphertext).encode('utf-8')
    budget = {'count': 0, 'size': 0}

    def walk(name, raw, prefix='', depth=0):
        if depth > MAX_DEPTH:
            raise MemberError('压缩包嵌套超过 3 层，请展开后重新上传')
        entries = 0
        for index, member_name, size, compressed, special, opener in _members(name, raw, password):
            entries += 1
            budget['count'] += 1
            key = f'{prefix}/{index}'
            if budget['count'] > MAX_ENTRIES:
                raise MemberError('解压文件总数超过 500 项，请拆分后重新发送')
            try:
                member_name = safe_name(member_name)
                if special:
                    raise MemberError('链接或特殊文件未展开，请提供普通文件')
                if size < 0 or size > MAX_MEMBER or size > MAX_TOTAL or size > max(compressed, 1) * 500:
                    if not name.lower().endswith('.zip'):
                        raise PackageLimit('解压文件超过处理限制，请拆分后重新发送')
                    raise MemberError('解压文件大小或压缩比超过处理限制，请拆分后重新发送')
                budget['size'] += size
                if budget['size'] > MAX_TOTAL:
                    raise PackageLimit('解压后累计大小超过 256 MiB，请拆分后重新发送')
                if key in results:
                    continue
                with opener() as stream:
                    data = stream.read(min(MAX_MEMBER, MAX_TOTAL-budget['size']+size) + 1)
                if len(data) != size:
                    raise MemberError('文件长度校验失败，未归档该项')
                if is_package(member_name):
                    walk(member_name, data, key, depth+1)
                    continue
                if not data:
                    results[key] = {'status':'skipped_empty', 'filename':member_name, 'reason':'空文件已记录，原包保留，不生成空资料'}
                    continue
                sha = hashlib.sha256(data).hexdigest()
                # Reuse within the same mail/package. Across mails a separate
                # evidence record retains access/provenance; storage is hash-deduplicated.
                parent_id = mail.document_id if mail else root.id
                child = db.scalar(select(Document).where(Document.manager_id==root.manager_id,
                    or_(Document.parent_id==parent_id, Document.metadata_json['zip_sha256'].as_string()==root.sha256),
                    Document.sha256==sha, Document.id!=root.id)
                    .order_by(Document.received_at, Document.id).limit(1))
                if not child:
                    # Internal bounded extraction has its own limit; web uploads
                    # retain settings.max_upload and cannot use this allowance.
                    child = archive(db, replace(settings, max_upload=MAX_MEMBER), root.manager_id, member_name, data,
                        'email' if mail else 'upload', parent_id=parent_id, received_at=root.received_at,
                        metadata={'archive_document_id':root.id, 'archive_member_path':member_name,
                                  'archive_member_key':key, 'zip_sha256':root.sha256, 'save_only':not bool(mail)})
                    _organize(db, child, root, mail)
                results[key] = {'status':'succeeded','filename':member_name,'document_id':child.id}
            except PackageLimit:
                raise
            except (RuntimeError, NotImplementedError) as exc:
                # zipfile reports missing/wrong passwords and unsupported codecs here.
                reason = '压缩包需要密码或密码不正确，请输入密码后重试' if 'password' in str(exc).lower() or 'encrypted' in str(exc).lower() else '压缩方式不支持，请转换为普通 ZIP 后重新上传'
                results[key] = {'status':'failed','filename':member_name,'reason':reason}
            except (MemberError, zipfile.BadZipFile, EOFError, UnicodeError) as exc:
                results[key] = {'status':'failed','filename':member_name,
                    'reason':str(exc) if isinstance(exc, MemberError) else '文件损坏或校验失败，请取得完整文件后重新上传'}
        if not entries:
            raise MemberError('压缩包内没有可归档文件，请核对原件')

    error = None
    try:
        walk(root.filename, read_verified(settings, root))
    except MemberError as exc:
        error = str(exc)
    failures = [r for r in results.values() if r['status']=='failed']
    job.results = results
    job.attempts += 1
    job.error = error or (failures[0]['reason'] if failures else None)
    if not job.error and not any(r['status']=='succeeded' for r in results.values()):
        job.error = '压缩包内仅有空文件，没有可归档资料，请核对原件'
    job.status = 'needs_review' if job.error else 'succeeded'
    job.updated_at, job.revision = now(), job.revision + 1
    job.password_ciphertext = None
    if job.error:
        open_issue(db, job.manager_id, 'archive_extraction', 'archive-extraction:'+root.id,
            {'document_id':root.id, 'extraction_job_id':job.id, 'filename':root.filename,
             'error':job.error, 'success_count':sum(r['status']=='succeeded' for r in results.values()),
             'failed_count':len(failures), 'source_mail_item_id':mail.id if mail else None})
    else:
        issue = find_issue(db, job.manager_id, 'archive-extraction:'+root.id)
        if issue:
            resolve_issue(db, issue, {'via':'archive_extraction_succeeded','job_id':job.id}, audit_action='exception.archive_extraction_resolved')
    if mail:
        ensure_attachment_routes(db, mail)
        mail.revision += 1
        mail.updated_at = now()
    audit(db, None, job.manager_id, 'archive.extracted', root.id,
        {'job_id':job.id,'status':job.status,'files':sum(r['status']=='succeeded' for r in results.values())})
    return True



def organize_confirmation_files(db, limit=100):
    # Single PDF attachments follow the same filename-based organization as extracted files.
    docs = db.scalars(select(Document).where(Document.source=='email',
        Document.filename.contains('交易确认'), func.lower(Document.filename).endswith('.pdf'),
        ~exists(select(DocumentMaterial.document_id).where(DocumentMaterial.document_id==Document.id)))
        .order_by(Document.received_at, Document.id).limit(limit).with_for_update(skip_locked=True)).all()
    for doc in docs:
        mail = db.scalar(select(MailItem).where(MailItem.document_id==doc.parent_id))
        _organize(db, doc, doc, mail)
    return len(docs)


def run_extractions(factory, settings, limit=50):
    with factory.begin() as db:
        discover_extractions(db, limit)
        organize_confirmation_files(db, limit * 2)
    with factory() as db:
        ids = list(db.scalars(select(ArchiveExtractionJob.id).where(ArchiveExtractionJob.status=='queued')
                              .order_by(ArchiveExtractionJob.created_at, ArchiveExtractionJob.id).limit(limit)))
    count = 0
    for job_id in ids:
        try:
            with factory.begin() as db:
                count += bool(process_extraction(db, settings, job_id))
        except Exception as exc:
            log.error('Archive extraction failed: job=%s type=%s', job_id, type(exc).__name__)
            # Original/member evidence is rolled back atomically on technical failure.
            # A total DB outage may prevent this status write; queued state resumes later.
            try:
                with factory.begin() as db:
                    job = db.scalar(select(ArchiveExtractionJob).where(ArchiveExtractionJob.id==job_id).with_for_update())
                    if not job or job.status!='queued':
                        continue
                    job.status, job.error = 'needs_review', '解压处理失败，原包已保留；请检查存储或数据库后重试'
                    job.password_ciphertext = None
                    job.attempts += 1
                    job.revision += 1
                    job.updated_at = now()
                    open_issue(db, job.manager_id, 'archive_extraction', 'archive-extraction:'+job.document_id,
                        {'document_id':job.document_id,'extraction_job_id':job.id,'error':job.error})
            except Exception:
                log.error('Unable to persist extraction failure: job=%s', job_id)
    return count


def job_result(db, job):
    root = db.get(Document, job.document_id)
    return {'id':job.id,'document_id':job.document_id,'filename':root.filename,'status':job.status,
        'revision':job.revision,'error':job.error,'attempts':job.attempts,'updated_at':job.updated_at,
        'success_count':len({r['document_id'] for r in (job.results or {}).values() if r['status']=='succeeded'}),
        'empty_count':sum(r['status']=='skipped_empty' for r in (job.results or {}).values()),
        'failures':[r for r in (job.results or {}).values() if r['status']=='failed']}


class RetryExtraction(BaseModel):
    revision: int = Field(ge=1)
    password: str | None = Field(default=None, max_length=256)


class BatchRetryExtraction(BaseModel):
    scope: Literal['day', 'pending_exceptions'] = 'day'
    day: date | None = None

    @model_validator(mode='after')
    def check_scope(self):
        if (self.scope == 'day') != (self.day is not None):
            raise ValueError('按日重试须指定日期；异常中心重试不接受日期')
        return self


BATCH_RETRY_LIMIT = 500


def batch_retry_query(manager_id, day):
    # Passwords require a per-package input; a resolved issue is a deliberate
    # manual disposition and must not be reopened by a bulk action.
    query = select(ArchiveExtractionJob).where(
        ArchiveExtractionJob.manager_id == manager_id,
        ArchiveExtractionJob.status == 'needs_review',
        ~func.coalesce(ArchiveExtractionJob.error, '').contains('密码'),
        ~exists(select(ExceptionTask.id).where(
            ExceptionTask.manager_id == manager_id,
            ExceptionTask.dedup_key == 'archive-extraction:' + ArchiveExtractionJob.document_id,
            ExceptionTask.status == 'resolved',
        )),
    )
    if day is not None:
        from .processing_progress import day_bounds
        start, end = day_bounds(day)
        return query.where(ArchiveExtractionJob.updated_at >= start, ArchiveExtractionJob.updated_at < end)
    # The exception center includes history, but only jobs with a pending
    # extraction issue belong to that queue. Do not act on unrelated jobs.
    return query.where(exists(select(ExceptionTask.id).where(
        ExceptionTask.manager_id == manager_id,
        ExceptionTask.kind == 'archive_extraction',
        ExceptionTask.dedup_key == 'archive-extraction:' + ArchiveExtractionJob.document_id,
        ExceptionTask.status != 'resolved',
    )))


def register_extraction_routes(app, db, user, settings, get_document):
    @app.get('/api/managers/{manager_id}/archive-extractions/pending-retry')
    def pending_retry(manager_id: str, actor=Depends(user), session=Depends(db, scope='function')):
        require(session, actor, manager_id, 'archive')
        require(session, actor, manager_id, 'investor_read')
        count = session.scalar(select(func.count()).select_from(batch_retry_query(manager_id, None).subquery()))
        return {'count': count, 'limit': BATCH_RETRY_LIMIT}

    @app.post('/api/managers/{manager_id}/archive-extractions/retry-batch')
    def retry_batch(manager_id: str, data: BatchRetryExtraction, actor=Depends(user), session=Depends(db, scope='function')):
        require(session, actor, manager_id, 'archive')
        require(session, actor, manager_id, 'investor_read')
        require(session, actor, manager_id, 'write')
        require(session, actor, manager_id, 'investor_write')
        jobs = list(session.scalars(batch_retry_query(manager_id, data.day)
            .order_by(ArchiveExtractionJob.updated_at, ArchiveExtractionJob.id)
            .limit(BATCH_RETRY_LIMIT).with_for_update(skip_locked=True)))
        queued = skipped = 0
        for job in jobs:
            get_document(session, actor, job.document_id)
            revision = job.revision
            changed = session.execute(update(ArchiveExtractionJob).where(
                ArchiveExtractionJob.id == job.id,
                ArchiveExtractionJob.revision == revision,
                ArchiveExtractionJob.status == 'needs_review',
            ).values(status='queued', revision=revision + 1, error=None,
                     password_ciphertext=None, updated_at=now())).rowcount
            if changed != 1:
                skipped += 1
                continue
            queued += 1
            audit(session, actor, manager_id, 'archive.extraction_requeued', job.id,
                  {'revision': revision + 1, 'via': 'batch_retry', 'scope': data.scope,
                   'day': str(data.day) if data.day else None})
        return {'queued': queued, 'skipped': skipped}

    @app.get('/api/archive-extractions/{job_id}')
    def detail(job_id: str, actor=Depends(user), session=Depends(db, scope='function')):
        job = session.get(ArchiveExtractionJob, job_id)
        if not job:
            raise HTTPException(404, '解压任务不存在')
        get_document(session, actor, job.document_id)
        require(session, actor, job.manager_id, 'investor_read')
        return job_result(session, job)

    @app.post('/api/archive-extractions/{job_id}/retry')
    def retry(job_id: str, data: RetryExtraction, actor=Depends(user), session=Depends(db, scope='function')):
        job = session.scalar(select(ArchiveExtractionJob).where(ArchiveExtractionJob.id==job_id).with_for_update())
        if not job:
            raise HTTPException(404, '解压任务不存在')
        get_document(session, actor, job.document_id)
        require(session, actor, job.manager_id, 'write')
        require(session, actor, job.manager_id, 'investor_write')
        if data.revision!=job.revision:
            raise HTTPException(409, '任务已更新，请刷新后重试')
        if job.status!='needs_review':
            return job_result(session, job)
        changed = session.execute(update(ArchiveExtractionJob).where(
            ArchiveExtractionJob.id==job.id, ArchiveExtractionJob.revision==data.revision,
            ArchiveExtractionJob.status=='needs_review').values(status='queued', revision=data.revision+1)).rowcount
        if changed != 1:
            raise HTTPException(409, '任务已更新，请刷新后重试')
        if data.password:
            from .mailbox_security import encrypt_sensitive_value
            job.password_ciphertext = encrypt_sensitive_value(settings, 'archive-password', job.id, data.password)
        job.status, job.error, job.updated_at = 'queued', None, now()
        audit(session, actor, job.manager_id, 'archive.extraction_requeued', job.id, {'revision':job.revision})
        return job_result(session, job)
