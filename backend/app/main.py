import os
import re
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Query,
    Response,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import String, cast, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from . import schemas as S
from .access import register_access_routes
from .processing_progress import register_processing_routes
from .audit_routes import register_audit_routes
from .auth import register_auth_routes
from .config import Settings
from .calendar_refresh import read_status as calendar_refresh_status
from .db import connect, now, uid
from .document_preview import render_document_preview
from .archive_extraction import register_extraction_routes, is_package, package_condition, job_result, mail_attachment_condition
from .models import ArchiveExtractionJob
from .exceptions import lock_issue as lock_exception, resolve_issue
from .mail_classification import (
    apply_manual_classification,
    full_message_text,
    mail_body_csp,
    safe_message_html,
)
from .mailbox_security import (
    encrypt_password,
    encrypt_sensitive_value,
    mask_sensitive_value,
    stored_config,
    test_connection,
)
from .material_versions import (
    apply_version_state,
    ensure_foundation,
    foundation_for_document,
    foundations_for_documents,
    register_material_version_routes,
    replace_scopes,
    synchronize_legacy_material_links,
    validate_account_scopes,
)
from .material_bulk import register_material_bulk_routes
from .business_matters import register_business_matter_routes
from .mail_routing import register_mail_routing_routes
from .account_opening import register_account_opening_routes
from .position_imports import register_position_import_routes, lock_position_manager
from .position_changes import register_position_change_routes
from .opening_folders import register_opening_folder_routes
from .file_library import register_library_routes
from .archive_listing import archive_page, saved_between
from .operation_rules import register_operation_rule_routes, visible_work_items
from .nav_export import build_nav_export
from .valuations import register_valuation_routes
from .holdings_overview import register_holdings_overview_routes
from .product_routes import build_product, register_product_routes
from .weekly_reports.routes import register_weekly_report_routes
from .investor_shares import (
    calculate_current_position,
    create_share_review_task,
    event_date as share_event_date,
    resolve_share_review_tasks,
    share_event_result,
    share_ledger_result,
    update_snapshot_review_tasks,
)
from .models import (
    AuditEvent,
    Document,
    DocumentMaterial,
    DocumentMaterialInvestor,
    DocumentMaterialProduct,
    EffectiveNav,
    ExceptionTask,
    Investor,
    InvestorBankAccount,
    InvestorBankAccountProduct,
    InvestorPositionSnapshot,
    InvestorProduct,
    InvestorShareEvent,
    MailAction,
    Mailbox,
    MailItem,
    MailItemProduct,
    MailReceipt,
    LogicalMaterial,
    Manager,
    MaterialScope,
    MaterialVersion,
    MaterialVersionState,
    Membership,
    NavRecord,
    OperationWorkItem,
    ParseJob,
    Product,
    ProductGrant,
    ReceiptExpectation,
    ShareClass,
    User,
)
from .security import (
    audit,
    require,
    rights,
    session_user,
)
from .storage import open_verified, read_verified
from .trading_calendar import (
    CLOSURES,
    CalendarUnavailable,
    PUBLIC_HOLIDAY_SOURCES,
    SOURCES,
    VERSION,
    expected_on,
    is_makeup_workday,
    is_trading_day,
    month_days,
    public_holiday,
)
from .receipts import local_now, lock_missing, mark_resend, match_material
from .services import (
    add_nav,
    archive,
    performance,
    refresh_missing,
    select_effective,
    task,
)


def row(value, omit=()):
    if value is None:
        return None
    result = {}
    for column in value.__table__.columns:
        if column.name in omit:
            continue
        v = getattr(value, column.name)
        result[column.name] = str(v) if isinstance(v, Decimal) else v
    return result


def create_app(settings=None):
    settings = settings or Settings()
    app = FastAPI(
        title="序川 · 基金运营", version="0.1.0", docs_url=None, redoc_url=None
    )
    engine, factory = connect(settings.database_url)
    app.state.settings, app.state.engine, app.state.factory = settings, engine, factory
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type"],
    )

    @app.middleware("http")
    async def boundaries(request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("origin") not in settings.origins:
                return JSONResponse({"detail": "请求来源不可信"}, status_code=403)
            try:
                size = int(request.headers.get("content-length", "0"))
            except ValueError:
                return JSONResponse({"detail": "无效请求长度"}, status_code=400)
            if size > settings.max_upload + 1024 * 1024:
                return JSONResponse({"detail": "请求超过上传限制"}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cache-Control"] = (
            "no-store" if request.url.path.startswith("/api") else "no-cache"
        )
        if (request.url.path.startswith("/api/mail-items/") and request.url.path.endswith("/body")
                and response.status_code == 200 and response.headers.get("content-type", "").startswith("text/html")):
            # A URL-backed frame has its own CSP; srcdoc would inherit the main
            # page's image ban even when the mail viewer explicitly allows images.
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Referrer-Policy"] = "no-referrer"
        elif request.url.path == "/weekly-report-preview.html":
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; frame-ancestors 'self'; base-uri 'none'; object-src 'none'"
        elif request.url.path.startswith("/api/documents/") and request.url.path.endswith("/preview"):
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; object-src 'none'"
            )
        else:
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
            )
        return response

    @app.exception_handler(CalendarUnavailable)
    async def calendar_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(IntegrityError)
    async def integrity_error(request, exc):
        return JSONResponse(
            {"detail": "记录冲突或关联无效，请刷新后重试"}, status_code=409
        )

    def db():
        with factory() as session:
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise

    def user(request: Request, session=Depends(db, scope="function")):
        return session_user(session, request.cookies.get("xuchuan_session"))

    def manager_permission(session, actor, manager_id):
        p = rights(session, actor, manager_id)
        if not (p["read"] or p["admin"]):
            raise HTTPException(403, "没有该牌照的访问权限")
        return p

    def product_query(session, actor, manager_id):
        p = manager_permission(session, actor, manager_id)
        if p["all_products"] and not p["archive"]:
            record_cross_read(session, actor, manager_id)
        q = select(Product).where(Product.manager_id == manager_id)
        if not p["all_products"]:
            q = q.where(
                Product.id.in_(
                    select(ProductGrant.product_id).where(
                        ProductGrant.user_id == actor.id
                    )
                )
            )
        return q

    def get_product(session, actor, product_id, action="read"):
        p = session.get(Product, product_id)
        if not p:
            raise HTTPException(404, "产品不存在")
        require(session, actor, p.manager_id, action, p.id)
        if action == "read" and not rights(session, actor, p.manager_id)["archive"]:
            record_cross_read(session, actor, p.manager_id)
        return p

    def record_cross_read(session, actor, manager_id):
        if session.scalar(
            select(Membership.id).where(
                Membership.user_id == actor.id, Membership.manager_id == manager_id
            )
        ):
            return
        since = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
        if not session.scalar(
            select(AuditEvent.id)
            .where(
                AuditEvent.actor_id == actor.id,
                AuditEvent.manager_id == manager_id,
                AuditEvent.action == "manager.cross_read",
                AuditEvent.created_at >= since,
            )
            .limit(1)
        ):
            audit(
                session,
                actor,
                manager_id,
                "manager.cross_read",
                manager_id,
                {"scope": "product_details", "coalesced_window_minutes": 30},
            )

    def get_document(session, actor, document_id, *, sources=None):
        get = sources.get if sources is not None else session.get
        doc = get(Document, document_id)
        if not doc:
            raise HTTPException(404, "原件不存在")
        permissions = rights(session, actor, doc.manager_id)
        # Mixed-product attachments must not be leaked through a single product grant.
        if not permissions["archive"]:
            raise HTTPException(403, "原始附件可能含其他产品，须具有牌照全产品查看权限")
        if not permissions["investor_read"] and (is_package(doc.filename) or (
                sources.has_extraction(doc.id) if sources is not None else
                session.scalar(select(ArchiveExtractionJob.id).join(Document, Document.id == ArchiveExtractionJob.document_id).where(Document.parent_id == doc.id).limit(1)))):
            raise HTTPException(403, "压缩包及其来源邮件可能包含多位投资者资料，需要投资者查看权限")
        material = get(DocumentMaterial, doc.id)
        if (
            material
            and material.sensitivity == "investor_sensitive"
            and not permissions["investor_read"]
        ):
            raise HTTPException(403, "投资者敏感资料需要单独权限")
        mail_root_id = doc.parent_id or doc.id
        if not permissions["investor_read"]:
            if sources is not None:
                mail = sources.mail_for_document(mail_root_id)
                sensitive_mail = mail and mail.category in {"investor_redemption", "virtual_nav"}
            else:
                sensitive_mail = session.scalar(select(MailItem.id).where(
                    MailItem.document_id == mail_root_id,
                    MailItem.category.in_(["investor_redemption", "virtual_nav"])))
            if sensitive_mail:
                raise HTTPException(403, "投资者业务邮件及附件需要单独权限")
        require(session, actor, doc.manager_id)
        return doc

    def document_metadata(session, documents):
        ids = [doc.id for doc in documents]
        foundations = foundations_for_documents(session, ids)
        extractions = {job.document_id: job for job in session.scalars(
            select(ArchiveExtractionJob).where(ArchiveExtractionJob.document_id.in_(ids))
        )}
        uploaders = {doc.uploader_id for doc in documents if doc.uploader_id}
        names = dict(session.execute(select(User.id, User.name).where(User.id.in_(uploaders))).all()) if uploaders else {}
        return {
            doc.id: {
                **foundations.get(doc.id, {}),
                "extraction": job_result(session, extractions[doc.id]) if doc.id in extractions else None,
                "uploader_name": names.get(doc.uploader_id),
            }
            for doc in documents
        }

    def document_result(session, doc, job=None, material=None, products=(), investors=(), metadata=None):
        detail = row(job)
        if detail:
            parsed = job.result or {}
            detail["result"] = {
                "errors": parsed.get("errors", [])[:25],
                "error_count": len(parsed.get("errors", [])),
                "record_ids": parsed.get("record_ids", [])[:100],
                "record_count": len(parsed.get("record_ids", [])),
                "parser_version": parsed.get("parser_version"),
                "skip_reason": parsed.get("skip_reason"),
            }
        linked = list(products)
        linked_investors = list(investors)
        return {
            **row(doc, {"storage_key"}),
            **(metadata if metadata is not None else document_metadata(session, [doc])[doc.id]),
            "title": material.title if material else None,
            "category": material.category if material else None,
            "material_type": material.material_type if material else None,
            "business_date": material.business_date if material else None,
            "period_start": material.period_start if material else None,
            "period_end": material.period_end if material else None,
            "notes": material.notes if material else "",
            "sensitivity": material.sensitivity if material else "standard",
            "material_status": material.status if material else "pending",
            "organization_source": material.organization_source if material else None,
            "material_revision": material.revision if material else 0,
            "organized_at": material.confirmed_at if material else None,
            "organized_by": material.confirmed_by if material else None,
            "product_ids": [product.id for product in linked],
            "products": [{"id": product.id, "name": product.name} for product in linked],
            "investor_ids": [investor.id for investor in linked_investors],
            "investors": [
                {
                    "id": investor.id,
                    "display_name": investor.display_name,
                    "investor_type": investor.investor_type,
                }
                for investor in linked_investors
            ],
            "job": detail,
        }

    from .product_candidates import register_product_candidate_routes
    register_product_candidate_routes(app, db, user, get_document)
    from .mail_intake import register_mail_intake_routes
    register_mail_intake_routes(app, db, user, get_document)
    register_extraction_routes(app, db, user, settings, get_document)
    register_valuation_routes(app, db, user, settings, get_document)
    register_holdings_overview_routes(app, db, user)
    register_material_version_routes(app, db, user, settings, get_document)
    register_material_bulk_routes(app, db, user, settings, get_document)
    register_business_matter_routes(app, db, user, settings, get_document, row)
    register_mail_routing_routes(app, db, user, row)
    register_account_opening_routes(app, db, user, settings, get_document)
    register_opening_folder_routes(app, db, user, settings, get_document)
    register_library_routes(app, db, user, settings, get_document)
    register_operation_rule_routes(app, db, user, get_document)
    register_position_import_routes(app, db, user, get_document)
    register_position_change_routes(app, db, user, settings, get_document)

    def bank_account_result(session, account, product_ids=None):
        if product_ids is None:
            product_ids = list(session.scalars(
                select(InvestorBankAccountProduct.product_id)
                .where(InvestorBankAccountProduct.bank_account_id == account.id)
                .order_by(InvestorBankAccountProduct.product_id)
            ))
        return {
            **row(account, {"account_number_ciphertext"}),
            "product_ids": product_ids,
        }

    def investor_result(session, investor, products=(), material_count=0, bank_accounts=None):
        return {
            **row(investor, {"certificate_number_ciphertext"}),
            "products": [
                {"id": product.id, "name": product.name} for product in products
            ],
            "product_ids": [product.id for product in products],
            "material_count": material_count,
            "bank_accounts": bank_accounts if bank_accounts is not None else [
                bank_account_result(session, account)
                for account in session.scalars(
                    select(InvestorBankAccount)
                    .where(InvestorBankAccount.investor_id == investor.id)
                    .order_by(InvestorBankAccount.status, InvestorBankAccount.bank_name)
                )
            ],
        }

    def investor_source_document(session, manager_id, investor_id, document_id):
        if not document_id:
            return None
        document = session.get(Document, document_id)
        if not document or document.manager_id != manager_id:
            raise HTTPException(422, "字段来源原件不存在或不属于当前牌照")
        material = session.get(DocumentMaterial, document_id)
        if not material or material.sensitivity != "investor_sensitive":
            raise HTTPException(422, "字段来源必须是已归档的投资者敏感资料")
        linked_investor_ids = set(
            session.scalars(
                select(DocumentMaterialInvestor.investor_id).where(
                    DocumentMaterialInvestor.document_id == document_id
                )
            )
        )
        if linked_investor_ids and investor_id not in linked_investor_ids:
            raise HTTPException(422, "字段来源原件已关联其他投资者")
        if not linked_investor_ids:
            session.add(
                DocumentMaterialInvestor(
                    manager_id=manager_id,
                    document_id=document_id,
                    investor_id=investor_id,
                    created_at=now(),
                )
            )
        return document.id

    def apply_investor_profile(session, investor, data):
        investor.suitability_class = data.suitability_class
        investor.professional_investor_type = data.professional_investor_type
        investor.certificate_type = data.certificate_type
        if data.clear_certificate_number:
            investor.certificate_number_ciphertext = None
            investor.certificate_number_masked = None
        elif data.certificate_number:
            investor.certificate_number_ciphertext = encrypt_sensitive_value(
                settings,
                "investor_certificate",
                investor.id,
                data.certificate_number,
            )
            investor.certificate_number_masked = mask_sensitive_value(
                data.certificate_number
            )
        investor.certificate_valid_until = (
            data.certificate_valid_until.isoformat()
            if data.certificate_valid_until
            else None
        )
        investor.nationality_or_region = data.nationality_or_region
        investor.contact_email = data.contact_email
        investor.contact_phone = data.contact_phone
        investor.specific_object_status = data.specific_object_status
        investor.specific_object_confirmed_at = (
            data.specific_object_confirmed_at.isoformat()
            if data.specific_object_confirmed_at
            else None
        )
        investor.risk_level = data.risk_level
        investor.risk_assessed_at = (
            data.risk_assessed_at.isoformat() if data.risk_assessed_at else None
        )
        investor.risk_expires_at = (
            data.risk_expires_at.isoformat() if data.risk_expires_at else None
        )
        investor.qualified_material_status = data.qualified_material_status
        investor.qualified_material_from = (
            data.qualified_material_from.isoformat()
            if data.qualified_material_from
            else None
        )
        investor.qualified_material_until = (
            data.qualified_material_until.isoformat()
            if data.qualified_material_until
            else None
        )
        investor.profile_source_document_id = investor_source_document(
            session, investor.manager_id, investor.id, data.profile_source_document_id
        )
        investor.suitability_source_document_id = investor_source_document(
            session,
            investor.manager_id,
            investor.id,
            data.suitability_source_document_id,
        )

    def investor_products(session, manager_id, product_ids):
        products = list(
            session.scalars(
                select(Product).where(
                    Product.manager_id == manager_id,
                    Product.id.in_(product_ids),
                )
            )
        ) if product_ids else []
        if len(products) != len(product_ids):
            raise HTTPException(422, "关联产品不存在或不属于当前牌照")
        return products

    def replace_investor_products(session, actor, investor, product_ids):
        products = investor_products(session, investor.manager_id, product_ids)
        session.execute(
            delete(InvestorProduct).where(
                InvestorProduct.investor_id == investor.id
            )
        )
        timestamp = now()
        for product_id in product_ids:
            session.add(
                InvestorProduct(
                    manager_id=investor.manager_id,
                    investor_id=investor.id,
                    product_id=product_id,
                    status="confirmed",
                    created_by=actor.id,
                    created_at=timestamp,
                )
            )
        products.sort(key=lambda product: product.name)
        return products

    def replace_bank_account_products(session, account, product_ids):
        investor_products(session, account.manager_id, product_ids)
        session.execute(
            delete(InvestorBankAccountProduct).where(
                InvestorBankAccountProduct.bank_account_id == account.id
            )
        )
        timestamp = now()
        for product_id in product_ids:
            session.add(
                InvestorBankAccountProduct(
                    manager_id=account.manager_id,
                    bank_account_id=account.id,
                    product_id=product_id,
                    created_at=timestamp,
                )
            )

    def share_decimal(value, label, scale=6):
        if value in (None, ""):
            return None
        try:
            parsed = Decimal(value)
            quantum = Decimal(1).scaleb(-scale)
            if not parsed.is_finite() or parsed != parsed.quantize(quantum):
                raise ValueError
            return parsed
        except (InvalidOperation, ValueError):
            raise HTTPException(422, f"{label}不是有效数字或小数位过多")

    def share_event_context(
        session, investor, product_id, share_id=None, mail_item_id=None,
        document_id=None, supersedes_event_id=None,
    ):
        product = session.get(Product, product_id)
        if not product or product.manager_id != investor.manager_id:
            raise HTTPException(422, "关联产品不存在或不属于当前牌照")
        share = None
        if share_id:
            share = session.get(ShareClass, share_id)
            if not share or share.manager_id != investor.manager_id or share.product_id != product.id:
                raise HTTPException(422, "份额类别不存在或不属于所选产品")
        mail_item = None
        if mail_item_id:
            mail_item = session.get(MailItem, mail_item_id)
            if not mail_item or mail_item.manager_id != investor.manager_id:
                raise HTTPException(422, "来源邮件不存在或不属于当前牌照")
        document = None
        if document_id:
            document = session.get(Document, document_id)
            if not document or document.manager_id != investor.manager_id:
                raise HTTPException(422, "来源原件不存在或不属于当前牌照")
            if mail_item and document.id not in mail_document_ids(session, mail_item):
                raise HTTPException(422, "来源附件不属于所选邮件")
        supersedes = None
        if supersedes_event_id:
            supersedes = session.get(InvestorShareEvent, supersedes_event_id)
            if (
                not supersedes
                or supersedes.manager_id != investor.manager_id
                or supersedes.investor_id != investor.id
                or supersedes.product_id != product.id
            ):
                raise HTTPException(422, "被更正的份额记录不存在或业务主体不一致")
        return product, share, mail_item, document, supersedes

    def ensure_investor_product(session, actor, investor, product_id):
        relation = session.scalar(
            select(InvestorProduct).where(
                InvestorProduct.investor_id == investor.id,
                InvestorProduct.product_id == product_id,
            )
        )
        if not relation:
            session.add(
                InvestorProduct(
                    manager_id=investor.manager_id,
                    investor_id=investor.id,
                    product_id=product_id,
                    status="confirmed",
                    created_by=actor.id,
                    created_at=now(),
                )
            )

    def link_share_source_material(
        session, actor, investor, product_id, document, event_type, evidence_stage
    ):
        if not document:
            return
        material = session.get(DocumentMaterial, document.id)
        timestamp = now()
        if not material:
            if evidence_stage == "snapshot":
                material_type = "position_statement"
            elif evidence_stage == "confirmation":
                material_type = "share_confirmation"
            elif event_type in {"redemption", "full_redemption"}:
                material_type = "redemption_form"
            elif event_type in {"cash_dividend", "dividend_reinvestment"}:
                material_type = "dividend_notice"
            else:
                material_type = "subscription_form"
            material = DocumentMaterial(
                document_id=document.id,
                manager_id=investor.manager_id,
                category="subscription_redemption",
                material_type=material_type,
                title=document.filename,
                notes="由投资者份额信息整理时建立",
                sensitivity="investor_sensitive",
                status="organized",
                organization_source="manual",
                confirmed_by=actor.id,
                confirmed_at=timestamp,
                created_at=timestamp,
                updated_at=timestamp,
                revision=1,
            )
            session.add(material)
        elif material.sensitivity != "investor_sensitive":
            material.sensitivity = "investor_sensitive"
            material.updated_at = timestamp
            material.revision += 1
        if not session.scalar(select(DocumentMaterialInvestor.id).where(
            DocumentMaterialInvestor.document_id == document.id,
            DocumentMaterialInvestor.investor_id == investor.id,
        )):
            session.add(DocumentMaterialInvestor(
                manager_id=investor.manager_id,
                document_id=document.id,
                investor_id=investor.id,
                created_at=now(),
            ))
        if not session.scalar(select(DocumentMaterialProduct.id).where(
            DocumentMaterialProduct.document_id == document.id,
            DocumentMaterialProduct.product_id == product_id,
        )):
            session.add(DocumentMaterialProduct(
                manager_id=investor.manager_id,
                document_id=document.id,
                product_id=product_id,
                created_at=now(),
            ))

    def complete_share_mail_action(session, mail_item, object_type, object_id):
        if not mail_item:
            return
        action = session.scalar(
            select(MailAction).where(MailAction.mail_item_id == mail_item.id)
        )
        if not action or action.status != "open":
            return
        action.status = "completed"
        action.result = {
            "via": "investor_share_organization",
            "object_type": object_type,
            "object_id": object_id,
        }
        action.updated_at = now()
        action.revision += 1

    def get_issue(session, actor, issue_id):
        issue = session.get(ExceptionTask, issue_id)
        if not issue:
            raise HTTPException(404, "待办不存在")
        permissions = require(session, actor, issue.manager_id, "member")
        if issue.kind == "valuation":
            require(session, actor, issue.manager_id, "read", issue.product_id)
        if issue.kind == "archive_extraction":
            get_document(session, actor, issue.payload.get("document_id"))
            require(session, actor, issue.manager_id, "investor_read")
        if issue.kind == "investor_share" and not permissions["investor_read"]:
            raise HTTPException(403, "没有投资者份额异常的查看权限")
        return issue

    def mail_document_ids(session, mail_item):
        document_ids = {mail_item.document_id}
        document_ids.update(session.scalars(select(Document.id).where(Document.manager_id==mail_item.manager_id, mail_attachment_condition(mail_item.document_id))))
        parents = list(document_ids)
        while parents:
            children = list(
                session.scalars(
                    select(Document.id).where(Document.parent_id.in_(parents))
                )
            )
            parents = [
                document_id
                for document_id in children
                if document_id not in document_ids
            ]
            document_ids.update(parents)
        return document_ids

    def settle_mail_exceptions(
        session,
        actor,
        mail_item,
        disposition,
        reason,
        primary_issue_id=None,
    ):
        document_ids = mail_document_ids(session, mail_item)
        for job in session.scalars(
            select(ParseJob).where(
                ParseJob.document_id.in_(document_ids),
                ParseJob.status.in_(["queued", "review", "skipped"]),
            )
        ):
            job.status = "skipped"
            job.updated_at = now()
            job.result = {
                **(job.result or {}),
                "reason": "邮件已由运营人员判定无需继续解析",
                "mail_disposition": disposition,
            }

        resolved = 0
        open_issues = list(
            session.scalars(
                select(ExceptionTask).where(
                    ExceptionTask.manager_id == mail_item.manager_id,
                    ExceptionTask.status != "resolved",
                )
            )
        )
        for linked_issue in open_issues:
            related = linked_issue.payload.get("document_id") in document_ids
            record_ids = linked_issue.payload.get("record_ids", [])
            if record_ids and not related:
                related = bool(
                    session.scalar(
                        select(NavRecord.id)
                        .where(
                            NavRecord.id.in_(record_ids),
                            NavRecord.document_id.in_(document_ids),
                        )
                        .limit(1)
                    )
                )
            if linked_issue.id != primary_issue_id and (
                linked_issue.kind not in {"parse", "validation"} or not related
            ):
                continue
            if linked_issue.id == primary_issue_id or related:
                resolve_issue(
                    session,
                    linked_issue,
                    {
                        "via": "mail_disposition",
                        "disposition": disposition,
                        "reason": reason,
                        "mail_item_id": mail_item.id,
                        "actor_id": actor.id,
                        "at": now(),
                    },
                    actor=actor,
                    audit_action="exception.mail_disposition_resolved",
                )
                resolved += 1
        return resolved

    def issue_row(session, issue, batch=None):
        get = batch.get if batch is not None else session.get
        item = row(issue)
        from .task_material import task_material_kind
        item['material_kind'] = task_material_kind(session, issue, batch)
        source = get(Document, issue.payload.get('document_id')) if issue.payload.get('document_id') else None
        item['source_document'] = {'id': source.id, 'filename': source.filename} if source and source.manager_id == issue.manager_id else None
        product_candidate = next((e['candidate'] for e in issue.payload.get('errors', [])
            if isinstance(e.get('candidate'), dict)), {})
        item["product_name"] = (
            get(Product, issue.product_id).name
            if issue.product_id
            else product_candidate.get('product_name') or "待识别产品"
        )
        if not item.get('valuation_date') and product_candidate.get('valuation_date'):
            item['valuation_date'] = product_candidate['valuation_date']
        item["assignee_name"] = (
            get(User, issue.assignee_id).name if issue.assignee_id else None
        )
        candidates = []
        if batch is not None:
            candidates = batch.nav_candidates(issue)
        elif issue.payload.get("record_ids"):
            candidates = list(session.scalars(
                select(NavRecord).where(NavRecord.manager_id == issue.manager_id,
                    NavRecord.id.in_(issue.payload["record_ids"]))
                .order_by(NavRecord.received_at, NavRecord.id)
            ))
        from .nav_evidence import candidate_evidence
        item["candidates"] = [{**row(candidate), **candidate_evidence(session, candidate, batch)}
                              for candidate in candidates]

        if issue.kind == "investor_share":
            investor_id = issue.payload.get("investor_id")
            investor = get(Investor, investor_id) if investor_id else None
            event_id = issue.payload.get("share_event_id")
            snapshot_id = issue.payload.get("snapshot_id")
            event = get(InvestorShareEvent, event_id) if event_id else None
            snapshot = (
                get(InvestorPositionSnapshot, snapshot_id)
                if snapshot_id else None
            )
            item["investor_name"] = investor.display_name if investor else None
            item["investor_share_event"] = (
                share_event_result(batch if batch is not None else session, event) if event else None
            )
            item["investor_position_snapshot"] = (
                {
                    **row(snapshot),
                    "units": str(snapshot.units),
                    "product_name": get(Product, snapshot.product_id).name,
                    "share_name": get(ShareClass, snapshot.share_id).name
                    if snapshot.share_id else None,
                }
                if snapshot else None
            )

        document_ids = [issue.payload.get("document_id")]
        # Conflicts usually arise from the newest delivery, so link the exception
        # to that mail before older candidate sources.
        document_ids.extend(candidate.document_id for candidate in reversed(candidates))
        if issue.payload.get("expectation_id"):
            expectation = get(
                ReceiptExpectation, issue.payload["expectation_id"]
            )
            if expectation and expectation.manager_id == issue.manager_id:
                document_ids.append(expectation.document_id)

        mail_item = None
        direct_mail_item_id = issue.payload.get("source_mail_item_id")
        if direct_mail_item_id:
            direct_mail_item = get(MailItem, direct_mail_item_id)
            if direct_mail_item and direct_mail_item.manager_id == issue.manager_id:
                mail_item = direct_mail_item
        visited = set()
        for document_id in (filter(None, document_ids) if not mail_item else ()):
            document = get(Document, document_id)
            while document and document.id not in visited:
                visited.add(document.id)
                mail_item = batch.mail_for_document(document.id) if batch is not None else session.scalar(
                    select(MailItem).where(
                        MailItem.manager_id == issue.manager_id,
                        MailItem.document_id == document.id,
                    )
                )
                if mail_item and mail_item.manager_id != issue.manager_id:
                    mail_item = None
                if mail_item or not document.parent_id:
                    break
                document = get(Document, document.parent_id)
            if mail_item:
                break
        item["mail_item_id"] = mail_item.id if mail_item else None
        item["mail_item_category"] = mail_item.category if mail_item else None
        return item

    def nav_from_input(
        session, actor, manager_id, data, document=None, row_key=None, action="write"
    ):
        p = get_product(session, actor, data.product_id, action)
        if p.lifecycle_status in {"liquidated", "archived"}:
            raise HTTPException(422, "已清算或已归档产品不可人工补录净值；恢复运作后方可操作")
        s = session.get(ShareClass, data.share_id)
        if (
            p.manager_id != manager_id
            or not s
            or s.product_id != p.id
            or s.manager_id != manager_id
        ):
            raise HTTPException(422, "产品、份额与牌照不一致")
        try:
            return add_nav(
                session,
                manager_id,
                p,
                s,
                data.model_dump(mode="json"),
                actor,
                document,
                row_key,
                manual=True,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    register_auth_routes(app, db, user, settings, row)
    register_weekly_report_routes(app, db, user, settings, product_query, get_product)
    from .system_updates import register_system_update_routes
    register_system_update_routes(app, db, user, settings)

    register_product_routes(
        app,
        db,
        user,
        settings,
        row,
        product_query,
        manager_permission,
        get_product,
        lambda: local_now(),
        get_document,
    )

    @app.post("/api/managers/{manager_id}/nav", status_code=201)
    def manual_nav(
        manager_id: str,
        data: S.NavInput,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "write")
        return row(nav_from_input(session, actor, manager_id, data))

    @app.get("/api/managers/{manager_id}/nav/export")
    def export_nav(
        manager_id: str,
        start_date: date = Query(...),
        end_date: date = Query(...),
        product_ids: list[str] | None = Query(None, alias="product_id"),
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        if start_date > end_date:
            raise HTTPException(422, "开始日期不能晚于结束日期")
        permissions = manager_permission(session, actor, manager_id)
        if not permissions["download"]:
            raise HTTPException(403, "没有导出净值的下载权限")

        requested = set(product_ids or [])
        accessible_products = list(session.scalars(product_query(session, actor, manager_id)))
        accessible_ids = {product.id for product in accessible_products}
        if requested and not requested.issubset(accessible_ids):
            raise HTTPException(403, "选择的产品中包含无权查看的产品")
        selected_ids = requested or accessible_ids

        records = []
        if selected_ids:
            result = session.execute(
                select(NavRecord, EffectiveNav, Product, ShareClass)
                .join(
                    EffectiveNav,
                    EffectiveNav.record_id == NavRecord.id,
                )
                .join(Product, Product.id == NavRecord.product_id)
                .join(ShareClass, ShareClass.id == NavRecord.share_id)
                .where(
                    NavRecord.manager_id == manager_id,
                    NavRecord.product_id.in_(selected_ids),
                    NavRecord.valuation_date >= start_date.isoformat(),
                    NavRecord.valuation_date <= end_date.isoformat(),
                )
                .order_by(
                    NavRecord.valuation_date,
                    Product.code,
                    Product.name,
                    ShareClass.name,
                )
                .limit(50_001)
            ).all()
            if len(result) > 50_000:
                raise HTTPException(422, "导出记录超过 50000 条，请缩小日期范围或选择单个产品")
            records = [
                {
                    "valuation_date": nav.valuation_date,
                    "product_code": product.code,
                    "product_name": product.name,
                    "share_name": share.name,
                    "currency": product.currency,
                    "unit_nav": nav.unit_nav,
                    "accumulated_nav": nav.accumulated_nav,
                    "net_assets": nav.net_assets,
                    "total_shares": nav.total_shares,
                    "source": nav.source,
                    "reversal": effective.reversal,
                    "received_at": nav.received_at,
                    "record_id": nav.id,
                    "document_id": nav.document_id,
                    "revision": effective.revision,
                }
                for nav, effective, product, share in result
            ]

        manager = session.get(Manager, manager_id)
        generated_at = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
        content = build_nav_export(
            manager_name=manager.name,
            start_date=start_date,
            end_date=end_date,
            records=records,
            generated_at=generated_at,
        )
        audit(
            session,
            actor,
            manager_id,
            "nav.exported",
            manager_id,
            {
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "product_ids": sorted(requested),
                "scope": "selected" if requested else "all_accessible",
                "row_count": len(records),
            },
        )
        filename = f"产品净值_{start_date:%Y%m%d}_{end_date:%Y%m%d}.xlsx"
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": (
                    "attachment; filename=nav_export.xlsx; "
                    f"filename*=UTF-8''{quote(filename)}"
                )
            },
        )

    @app.get("/api/products/{product_id}/nav")
    def nav_history(
        product_id: str,
        share_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        p = get_product(session, actor, product_id)
        s = session.get(ShareClass, share_id)
        if not s or s.product_id != p.id:
            raise HTTPException(404, "份额不存在")
        records = list(
            session.scalars(
                select(NavRecord)
                .join(EffectiveNav, EffectiveNav.record_id == NavRecord.id)
                .where(NavRecord.manager_id == p.manager_id, NavRecord.share_id == s.id)
                .order_by(NavRecord.valuation_date)
            )
        )
        versions = []
        for r, effective_id, reversal, actor_name in session.execute(
            select(NavRecord, EffectiveNav.record_id, EffectiveNav.reversal, User.name)
            .outerjoin(EffectiveNav, (EffectiveNav.share_id == NavRecord.share_id)
                       & (EffectiveNav.valuation_date == NavRecord.valuation_date))
            .outerjoin(User, User.id == NavRecord.actor_id)
            .where(NavRecord.manager_id == p.manager_id, NavRecord.share_id == s.id)
            .order_by(NavRecord.valuation_date.desc(), NavRecord.received_at.desc(), NavRecord.id)
            .limit(1000)
        ):
            versions.append(
                {
                    **row(r),
                    "effective": effective_id == r.id,
                    "reversal": bool(effective_id == r.id and reversal),
                    "actor_name": actor_name,
                }
            )
        return {
            "effective": [row(r) for r in records],
            "versions": versions,
            "series": performance(records),
            "metric_basis": "单位净值变化 / 净值回撤，不是分红再投资总回报",
        }

    @app.get("/api/nav/{record_id}/sources")
    def nav_sources(record_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        record = session.get(NavRecord, record_id)
        if not record:
            raise HTTPException(404, "净值记录不存在")
        get_product(session, actor, record.product_id)
        from .nav_reconciliation import source_details
        return source_details(session, record)

    @app.get("/api/managers/{manager_id}/investors")
    def investors(
        manager_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        require(session, actor, manager_id, "investor_read")
        records = list(
            session.scalars(
                select(Investor)
                .where(Investor.manager_id == manager_id)
                .order_by(Investor.display_name, Investor.created_at)
            )
        )
        if not records:
            return []
        products_by_investor = {record.id: [] for record in records}
        for investor_id, product in session.execute(
            select(InvestorProduct.investor_id, Product)
            .join(Product, Product.id == InvestorProduct.product_id)
            .where(InvestorProduct.manager_id == manager_id)
            .order_by(Product.name)
        ):
            products_by_investor.setdefault(investor_id, []).append(product)
        material_counts = dict(
            session.execute(
                select(
                    DocumentMaterialInvestor.investor_id,
                    func.count(DocumentMaterialInvestor.id),
                )
                .where(DocumentMaterialInvestor.manager_id == manager_id)
                .group_by(DocumentMaterialInvestor.investor_id)
            ).all()
        )
        account_products = {}
        for account_id, product_id in session.execute(
            select(InvestorBankAccountProduct.bank_account_id, InvestorBankAccountProduct.product_id)
            .where(InvestorBankAccountProduct.manager_id == manager_id)
            .order_by(InvestorBankAccountProduct.product_id)
        ):
            account_products.setdefault(account_id, []).append(product_id)
        accounts = {}
        for account in session.scalars(
            select(InvestorBankAccount)
            .where(InvestorBankAccount.manager_id == manager_id)
            .order_by(InvestorBankAccount.status, InvestorBankAccount.bank_name, InvestorBankAccount.id)
        ):
            accounts.setdefault(account.investor_id, []).append(
                bank_account_result(session, account, account_products.get(account.id, []))
            )
        return [
            investor_result(
                session,
                record,
                products_by_investor[record.id],
                material_counts.get(record.id, 0),
                accounts.get(record.id, []),
            )
            for record in records
        ]

    @app.post("/api/managers/{manager_id}/investors", status_code=201)
    def create_investor(
        manager_id: str,
        data: S.InvestorSave,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "investor_write")
        if data.revision != 0:
            raise HTTPException(409, "新投资者记录的版本必须从零开始")
        investor_products(session, manager_id, data.product_ids)
        investor = Investor(
            manager_id=manager_id,
            investor_type=data.investor_type,
            display_name=data.display_name,
            status=data.status,
            source=data.source,
            notes=data.notes,
            created_by=actor.id,
        )
        session.add(investor)
        session.flush()
        apply_investor_profile(session, investor, data)
        products = replace_investor_products(
            session, actor, investor, data.product_ids
        )
        audit(
            session,
            actor,
            manager_id,
            "investor.created",
            investor.id,
            {
                "investor_type": investor.investor_type,
                "suitability_class": investor.suitability_class,
                "status": investor.status,
                "source": investor.source,
                "product_ids": data.product_ids,
                "certificate_number_changed": bool(data.certificate_number),
            },
        )
        return investor_result(session, investor, products, 0)

    @app.put("/api/investors/{investor_id}")
    def update_investor(
        investor_id: str,
        data: S.InvestorSave,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        investor = session.scalar(
            select(Investor).where(Investor.id == investor_id).with_for_update()
        )
        if not investor:
            raise HTTPException(404, "投资者记录不存在")
        require(session, actor, investor.manager_id, "investor_write")
        if investor.revision != data.revision:
            raise HTTPException(409, "投资者信息已经变化，请刷新后重试")
        previous_product_ids = list(
            session.scalars(
                select(InvestorProduct.product_id).where(
                    InvestorProduct.investor_id == investor.id
                )
            )
        )
        before = {
            "investor_type": investor.investor_type,
            "suitability_class": investor.suitability_class,
            "specific_object_status": investor.specific_object_status,
            "qualified_material_status": investor.qualified_material_status,
            "status": investor.status,
            "source": investor.source,
            "product_ids": previous_product_ids,
            "revision": investor.revision,
        }
        investor.investor_type = data.investor_type
        investor.display_name = data.display_name
        investor.status = data.status
        investor.source = data.source
        investor.notes = data.notes
        certificate_number_changed = bool(
            data.certificate_number or data.clear_certificate_number
        )
        apply_investor_profile(session, investor, data)
        investor.updated_at = now()
        investor.revision += 1
        products = replace_investor_products(
            session, actor, investor, data.product_ids
        )
        audit(
            session,
            actor,
            investor.manager_id,
            "investor.updated",
            investor.id,
            {
                "before": before,
                "after": {
                    "investor_type": investor.investor_type,
                    "suitability_class": investor.suitability_class,
                    "specific_object_status": investor.specific_object_status,
                    "qualified_material_status": investor.qualified_material_status,
                    "status": investor.status,
                    "source": investor.source,
                    "product_ids": data.product_ids,
                    "revision": investor.revision,
                    "certificate_number_changed": certificate_number_changed,
                },
                "reason": data.correction_reason or "直接维护投资者当前有效信息",
            },
        )
        return investor_result(
            session,
            investor,
            products,
            session.scalar(
                select(func.count(DocumentMaterialInvestor.id)).where(
                    DocumentMaterialInvestor.investor_id == investor.id
                )
            ),
        )

    @app.get("/api/investors/{investor_id}/share-events")
    def investor_share_events(
        investor_id: str,
        product_id: str | None = None,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        investor = session.get(Investor, investor_id)
        if not investor:
            raise HTTPException(404, "投资者记录不存在")
        require(session, actor, investor.manager_id, "investor_read")
        if product_id:
            product = session.get(Product, product_id)
            if not product or product.manager_id != investor.manager_id:
                raise HTTPException(422, "筛选产品不存在或不属于当前牌照")
        return share_ledger_result(session, investor, product_id)

    @app.get("/api/products/{product_id}/investor-shares")
    def product_investor_shares(
        product_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        product = session.get(Product, product_id)
        if not product:
            raise HTTPException(404, "产品不存在")
        require(session, actor, product.manager_id, "investor_read")
        records = list(session.scalars(
            select(Investor)
            .where(
                Investor.manager_id == product.manager_id,
                Investor.id.in_(select(InvestorPositionSnapshot.investor_id).where(
                    InvestorPositionSnapshot.product_id == product.id,
                    InvestorPositionSnapshot.manager_id == product.manager_id,
                )),
            )
            .order_by(Investor.display_name, Investor.created_at)
        ))
        return {
            "product": {"id": product.id, "name": product.name, "code": product.code},
            "investors": [
                {
                    "investor": {
                        "id": investor.id,
                        "display_name": investor.display_name,
                        "investor_type": investor.investor_type,
                        "suitability_class": investor.suitability_class,
                        "status": investor.status,
                    },
                    "ledger": share_ledger_result(session, investor, product.id, statement_positions_only=True),
                }
                for investor in records
            ],
        }

    @app.post("/api/investors/{investor_id}/share-events", status_code=201)
    def create_investor_share_event(
        investor_id: str,
        data: S.InvestorShareEventCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        investor = session.get(Investor, investor_id)
        if not investor:
            raise HTTPException(404, "投资者记录不存在")
        require(session, actor, investor.manager_id, "investor_write")
        product, share, mail_item, document, supersedes = share_event_context(
            session, investor, data.product_id, data.share_id,
            data.source_mail_item_id, data.source_document_id,
            data.supersedes_event_id,
        )
        requested_amount = share_decimal(data.requested_amount, "申请金额")
        confirmed_amount = share_decimal(data.confirmed_amount, "确认金额")
        units_delta = share_decimal(data.units_delta, "份额变动")
        unit_nav = share_decimal(data.unit_nav, "确认净值", 8)
        fee_amount = share_decimal(data.fee_amount, "手续费")
        balance_after = share_decimal(data.balance_after, "确认后份额")
        if data.event_type in {"redemption", "full_redemption"} and units_delta is not None and units_delta > 0:
            raise HTTPException(422, "赎回的份额变动应填写负数")
        if data.business_ref:
            duplicate = session.scalar(select(InvestorShareEvent).where(
                InvestorShareEvent.manager_id == investor.manager_id,
                InvestorShareEvent.investor_id == investor.id,
                InvestorShareEvent.product_id == product.id,
                InvestorShareEvent.business_ref == data.business_ref,
                InvestorShareEvent.status != "void",
            ))
            if duplicate:
                raise HTTPException(409, "相同投资者、产品和业务编号的份额记录已经存在")
        elif mail_item:
            duplicate = session.scalar(select(InvestorShareEvent).where(
                InvestorShareEvent.investor_id == investor.id,
                InvestorShareEvent.product_id == product.id,
                InvestorShareEvent.share_id == (share.id if share else None),
                InvestorShareEvent.event_type == data.event_type,
                InvestorShareEvent.source_mail_item_id == mail_item.id,
                InvestorShareEvent.status != "void",
            ))
            if duplicate:
                raise HTTPException(409, "这封邮件中相同投资者、产品和业务类型已经整理过")
        elif data.evidence_stage == "confirmation" and (units_delta is not None or confirmed_amount is not None):
            duplicate = session.scalar(select(InvestorShareEvent).where(
                InvestorShareEvent.investor_id == investor.id,
                InvestorShareEvent.product_id == product.id,
                InvestorShareEvent.share_id == (share.id if share else None),
                InvestorShareEvent.event_type == data.event_type,
                InvestorShareEvent.confirmation_date == (
                    data.confirmation_date.isoformat() if data.confirmation_date else None
                ),
                InvestorShareEvent.units_delta == units_delta,
                InvestorShareEvent.confirmed_amount == confirmed_amount,
                InvestorShareEvent.status != "void",
            ))
            if duplicate:
                raise HTTPException(409, "相同确认日、金额和份额的记录已经存在，请核对是否为重复材料")
        timestamp = now()
        auto_confirmed = bool(
            data.evidence_stage == "confirmation"
            and mail_item
            and (units_delta is not None or balance_after is not None)
            and (data.confirmation_date or data.effective_date)
        )
        event_status = (
            "confirmed"
            if auto_confirmed
            else "pending"
            if data.evidence_stage == "confirmation"
            else "archived"
        )
        event = InvestorShareEvent(
            manager_id=investor.manager_id,
            investor_id=investor.id,
            product_id=product.id,
            share_id=share.id if share else None,
            event_type=data.event_type,
            evidence_stage=data.evidence_stage,
            status=event_status,
            application_date=data.application_date.isoformat() if data.application_date else None,
            confirmation_date=data.confirmation_date.isoformat() if data.confirmation_date else None,
            effective_date=data.effective_date.isoformat() if data.effective_date else None,
            requested_amount=requested_amount,
            confirmed_amount=confirmed_amount,
            units_delta=units_delta,
            unit_nav=unit_nav,
            fee_amount=fee_amount,
            balance_after=balance_after,
            business_ref=data.business_ref,
            source_mail_item_id=mail_item.id if mail_item else None,
            source_document_id=document.id if document else None,
            supersedes_event_id=supersedes.id if supersedes else None,
            notes=data.notes,
            created_by=actor.id,
            confirmed_by=actor.id if auto_confirmed else None,
            created_at=timestamp,
            updated_at=timestamp,
            confirmed_at=timestamp if auto_confirmed else None,
        )
        session.add(event)
        ensure_investor_product(session, actor, investor, product.id)
        link_share_source_material(
            session, actor, investor, product.id, document,
            data.event_type, data.evidence_stage,
        )
        session.flush()
        complete_share_mail_action(session, mail_item, "share_event", event.id)
        if event.status == "pending":
            create_share_review_task(
                session,
                event,
                "confirmation_incomplete" if mail_item else "source_mail_missing",
                {
                    "message": "正式确认信息缺少可自动入账的数据或邮件依据，请核对来源。",
                    "missing_units": units_delta is None and balance_after is None,
                    "missing_mail": mail_item is None,
                },
            )
        audit(session, actor, investor.manager_id, "investor_share_event.created", event.id, {
            "investor_id": investor.id,
            "product_id": product.id,
            "share_id": event.share_id,
            "event_type": event.event_type,
            "evidence_stage": event.evidence_stage,
            "status": event.status,
            "source_mail_item_id": event.source_mail_item_id,
            "source_document_id": event.source_document_id,
            "supersedes_event_id": event.supersedes_event_id,
            "auto_confirmed": auto_confirmed,
        })
        return share_event_result(session, event)

    @app.put("/api/investor-share-events/{event_id}/status")
    def update_investor_share_event_status(
        event_id: str,
        data: S.InvestorShareEventStatus,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        event = session.scalar(select(InvestorShareEvent).where(
            InvestorShareEvent.id == event_id
        ).with_for_update())
        if not event:
            raise HTTPException(404, "份额记录不存在")
        require(session, actor, event.manager_id, "investor_write")
        if event.revision != data.revision:
            raise HTTPException(409, "份额记录已经变化，请刷新后重试")
        if event.status in {"void", "confirmed"}:
            raise HTTPException(409, "已确认或已作废的记录不能直接改写，请新增更正记录")
        if data.status == "confirmed":
            if event.evidence_stage != "confirmation":
                raise HTTPException(422, "只有正式确认材料才能计入持仓")
            if event.units_delta is None and event.balance_after is None:
                raise HTTPException(422, "确认入账前必须填写份额变动或确认后份额")
        before = event.status
        event.status = data.status
        event.updated_at = now()
        event.revision += 1
        if data.status == "confirmed":
            event.confirmed_by = actor.id
            event.confirmed_at = event.updated_at
        event.notes = (event.notes + "\n" if event.notes else "") + data.reason
        resolve_share_review_tasks(session, event, actor, data.reason)
        audit(session, actor, event.manager_id, "investor_share_event.status_changed", event.id, {
            "before": before,
            "after": event.status,
            "reason": data.reason,
            "revision": event.revision,
        })
        return share_event_result(session, event)

    @app.post("/api/investors/{investor_id}/position-snapshots", status_code=201)
    def create_investor_position_snapshot(
        investor_id: str,
        data: S.InvestorPositionSnapshotCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        investor = session.get(Investor, investor_id)
        if not investor:
            raise HTTPException(404, "投资者记录不存在")
        require(session, actor, investor.manager_id, "investor_write")
        # Automatic imports use this same lock before inspecting/inserting facts.
        lock_position_manager(session, investor.manager_id)
        product, share, mail_item, document, _ = share_event_context(
            session, investor, data.product_id, data.share_id,
            data.source_mail_item_id, data.source_document_id,
        )
        snapshot = InvestorPositionSnapshot(
            manager_id=investor.manager_id,
            investor_id=investor.id,
            product_id=product.id,
            share_id=share.id if share else None,
            as_of_date=data.as_of_date.isoformat(),
            units=share_decimal(data.units, "持仓份额"),
            source_mail_item_id=mail_item.id if mail_item else None,
            source_document_id=document.id if document else None,
            notes=data.notes,
            created_by=actor.id,
            created_at=now(),
        )
        session.add(snapshot)
        ensure_investor_product(session, actor, investor, product.id)
        link_share_source_material(
            session, actor, investor, product.id, document,
            "adjustment", "snapshot",
        )
        try:
            session.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "相同日期和来源的持仓快照已经存在") from exc
        complete_share_mail_action(session, mail_item, "position_snapshot", snapshot.id)
        same_day_event = session.scalar(
            select(InvestorShareEvent)
            .where(
                InvestorShareEvent.investor_id == investor.id,
                InvestorShareEvent.product_id == product.id,
                InvestorShareEvent.share_id == snapshot.share_id,
                InvestorShareEvent.status == "confirmed",
                InvestorShareEvent.balance_after.is_not(None),
                or_(
                    InvestorShareEvent.effective_date == snapshot.as_of_date,
                    InvestorShareEvent.confirmation_date == snapshot.as_of_date,
                ),
            )
            .order_by(InvestorShareEvent.created_at.desc())
            .limit(1)
        )
        snapshot_difference = (
            snapshot.units - same_day_event.balance_after if same_day_event else None
        )
        update_snapshot_review_tasks(
            session, snapshot, actor, snapshot_difference
        )
        audit(session, actor, investor.manager_id, "investor_position_snapshot.created", snapshot.id, {
            "investor_id": investor.id,
            "product_id": product.id,
            "share_id": snapshot.share_id,
            "as_of_date": snapshot.as_of_date,
            "source_mail_item_id": snapshot.source_mail_item_id,
            "source_document_id": snapshot.source_document_id,
            "difference": str(snapshot_difference) if snapshot_difference is not None else None,
        })
        return {**row(snapshot), "units": str(snapshot.units)}

    @app.post("/api/investors/{investor_id}/bank-accounts", status_code=201)
    def create_investor_bank_account(
        investor_id: str,
        data: S.InvestorBankAccountSave,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        investor = session.get(Investor, investor_id)
        if not investor:
            raise HTTPException(404, "投资者记录不存在")
        require(session, actor, investor.manager_id, "investor_write")
        if data.revision != 0:
            raise HTTPException(409, "新银行账户的版本必须从零开始")
        if not data.account_number:
            raise HTTPException(422, "新增银行账户必须填写账号")
        account_id = uid()
        account = InvestorBankAccount(
            id=account_id,
            manager_id=investor.manager_id,
            investor_id=investor.id,
            account_name=data.account_name,
            account_number_ciphertext=encrypt_sensitive_value(
                settings,
                "investor_bank_account",
                account_id,
                data.account_number,
            ),
            account_number_masked=mask_sensitive_value(data.account_number),
            bank_name=data.bank_name,
            branch_name=data.branch_name,
            currency=data.currency.upper(),
            status=data.status,
            source_document_id=investor_source_document(
                session, investor.manager_id, investor.id, data.source_document_id
            ),
            created_by=actor.id,
        )
        session.add(account)
        session.flush()
        replace_bank_account_products(session, account, data.product_ids)
        audit(
            session,
            actor,
            investor.manager_id,
            "investor.bank_account_created",
            account.id,
            {
                "investor_id": investor.id,
                "bank_name": account.bank_name,
                "currency": account.currency,
                "status": account.status,
                "product_ids": data.product_ids,
                "source_document_id": account.source_document_id,
            },
        )
        return bank_account_result(session, account)

    @app.put("/api/investor-bank-accounts/{account_id}")
    def update_investor_bank_account(
        account_id: str,
        data: S.InvestorBankAccountSave,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        account = session.scalar(
            select(InvestorBankAccount)
            .where(InvestorBankAccount.id == account_id)
            .with_for_update()
        )
        if not account:
            raise HTTPException(404, "银行账户不存在")
        require(session, actor, account.manager_id, "investor_write")
        if account.revision != data.revision:
            raise HTTPException(409, "银行账户已经变化，请刷新后重试")
        before = {
            "bank_name": account.bank_name,
            "currency": account.currency,
            "status": account.status,
            "product_ids": list(
                session.scalars(
                    select(InvestorBankAccountProduct.product_id).where(
                        InvestorBankAccountProduct.bank_account_id == account.id
                    )
                )
            ),
            "revision": account.revision,
        }
        account.account_name = data.account_name
        if data.account_number:
            account.account_number_ciphertext = encrypt_sensitive_value(
                settings,
                "investor_bank_account",
                account.id,
                data.account_number,
            )
            account.account_number_masked = mask_sensitive_value(
                data.account_number
            )
        account.bank_name = data.bank_name
        account.branch_name = data.branch_name
        account.currency = data.currency.upper()
        account.status = data.status
        account.source_document_id = investor_source_document(
            session,
            account.manager_id,
            account.investor_id,
            data.source_document_id,
        )
        account.updated_at = now()
        account.revision += 1
        replace_bank_account_products(session, account, data.product_ids)
        audit(
            session,
            actor,
            account.manager_id,
            "investor.bank_account_updated",
            account.id,
            {
                "before": before,
                "after": {
                    "bank_name": account.bank_name,
                    "currency": account.currency,
                    "status": account.status,
                    "product_ids": data.product_ids,
                    "revision": account.revision,
                    "account_number_changed": bool(data.account_number),
                    "source_document_id": account.source_document_id,
                },
            },
        )
        return bank_account_result(session, account)

    @app.post("/api/managers/{manager_id}/documents", status_code=201)
    async def upload(
        manager_id: str,
        file: UploadFile = File(...),
        product_id: str | None = Form(None),
        investor_id: str | None = Form(None),
        material_scope: str | None = Form(None),
        save_only: bool = Form(False),
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "write")
        if material_scope not in {None, "product", "investor"}:
            raise HTTPException(422, "资料目录范围不正确")
        if material_scope == "product" and not product_id:
            raise HTTPException(422, "从产品目录上传时必须指定产品")
        if material_scope == "investor" and not investor_id:
            raise HTTPException(422, "从投资者目录上传时必须指定投资者")
        if product_id:
            p = get_product(session, actor, product_id, "write")
            if p.manager_id != manager_id:
                raise HTTPException(422, "产品与牌照不一致")
        linked_investor = None
        if investor_id:
            require(session, actor, manager_id, "investor_write")
            linked_investor = session.get(Investor, investor_id)
            if not linked_investor or linked_investor.manager_id != manager_id:
                raise HTTPException(422, "投资者不存在或不属于当前牌照")
        content = await file.read(settings.max_upload + 1)
        await file.close()
        if save_only:
            from .simple_archive import save_original
            doc, duplicate = save_original(session, settings, manager_id,
                file.filename or "attachment.bin", content, actor, product_id,
                linked_investor.id if linked_investor else None)
            return {**row(doc, {"storage_key"}), "duplicate": duplicate}
        doc = archive(
            session,
            settings,
            manager_id,
            file.filename or "attachment.bin",
            content,
            "upload",
            actor,
            product_id,
        )
        job = ParseJob(manager_id=manager_id, document_id=doc.id, status="skipped" if is_package(doc.filename) else "queued", result={"skip_reason": "压缩包由后台自动解压"} if is_package(doc.filename) else {})
        session.add(job)
        session.flush()
        if linked_investor or material_scope == "product":
            timestamp = now()
            is_investor_material = linked_investor is not None
            material = DocumentMaterial(
                document_id=doc.id,
                manager_id=manager_id,
                category="other",
                title=doc.filename,
                notes=(
                    "从投资者目录上传，资料类别待人工整理"
                    if is_investor_material
                    else "从产品目录上传，资料类别待人工整理"
                ),
                sensitivity="investor_sensitive" if is_investor_material else "standard",
                status="pending",
                organization_source="manual",
                confirmed_by=actor.id,
                confirmed_at=timestamp,
                created_at=timestamp,
                updated_at=timestamp,
                revision=1,
            )
            session.add(material)
            session.flush()
            if linked_investor:
                session.add(
                    DocumentMaterialInvestor(
                        manager_id=manager_id,
                        document_id=doc.id,
                        investor_id=linked_investor.id,
                        created_at=timestamp,
                    )
                )
            if product_id:
                session.add(
                    DocumentMaterialProduct(
                        manager_id=manager_id,
                        document_id=doc.id,
                        product_id=product_id,
                        created_at=timestamp,
                    )
                )
            job.status = "skipped"
            job.result = {
                "skip_reason": (
                    "投资者敏感资料已安全归档，等待人工确认资料类别"
                    if is_investor_material
                    else "产品资料已安全归档，等待人工确认资料类别"
                )
            }
            job.updated_at = timestamp
            audit(
                session,
                actor,
                manager_id,
                "document.investor_linked" if is_investor_material else "document.product_linked",
                doc.id,
                {
                    "investor_id": linked_investor.id if linked_investor else None,
                    "product_id": product_id,
                    "material_scope": material_scope or "investor",
                    "sensitivity": "investor_sensitive" if is_investor_material else "standard",
                },
            )
        ensure_foundation(session, doc, actor)
        # Raw evidence + durable queue are committed together, parsing is in a separate worker.
        return {**row(doc, {"storage_key"}), **foundation_for_document(session, doc)}

    @app.get("/api/managers/{manager_id}/documents")
    def documents(
        manager_id: str,
        paginated: bool = False,
        limit: int = 50,
        offset: int = 0,
        q: str = "",
        status: str = "all",
        product_id: str = "",
        investor_id: str = "",
        mail_item_id: str = "",
        file_kind: str = "all",
        archive_id: str = "",
        saved_from: date | None = None,
        saved_to: date | None = None,
        product_collection: str = "",
        receipt_product_id: str = "",
        category: str = "",
        material_type: str = "",
        verification_status: str = "",
        expiry: str = "",
        quick_filter: str = "",
        source: str = "",
        sensitivity: str = "",
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        permissions = require(session, actor, manager_id, "archive")
        grouped = file_kind == "grouped"
        if file_kind not in {"all", "files", "archives", "grouped"}:
            raise HTTPException(422, "文件类型筛选无效")
        if grouped and (not paginated or product_collection or receipt_product_id or mail_item_id):
            raise HTTPException(422, "折叠仅用于文件档案分页查询")
        if not grouped and (archive_id or saved_from or saved_to):
            raise HTTPException(422, "请使用文件档案分页查询")
        if archive_id and not permissions["investor_read"]:
            raise HTTPException(403, "查看压缩包需要投资者查看权限")
        if saved_from and saved_to and saved_from > saved_to:
            raise HTTPException(422, "开始日期不能晚于结束日期")
        if product_collection not in {"", "common", "all", "contracts", "accounts", "reports", "investor_shares"}:
            raise HTTPException(422, "产品资料分类无效")
        if product_collection and (not paginated or not product_id):
            raise HTTPException(422, "产品资料查询必须指定产品并分页")
        if product_collection:
            scoped_product = get_product(session, actor, product_id)
            if scoped_product.manager_id != manager_id:
                raise HTTPException(404, "产品不属于当前管理人")
            if product_collection == "investor_shares":
                require(session, actor, manager_id, "investor_read")
        # Library ZIPs are stored whole, so keep the only copy in the file list.
        archive_condition = (Document.source != "library") & package_condition()
        folded_counts = {}
        page_result = None
        if paginated:
            if not 1 <= limit <= 100 or offset < 0:
                raise HTTPException(422, "分页参数超出允许范围")
            if status not in {"all", "pending", "linked", "attention", "work"}:
                raise HTTPException(422, "资料状态筛选无效")
            if category not in {
                "",
                "pending",
                "nav_valuation",
                "contract",
                "investor_qualification",
                "subscription_redemption",
                "filing",
                "custody_account",
                "periodic_report",
                "risk_compliance",
                "operation_evidence",
                "other",
            }:
                raise HTTPException(422, "资料类别筛选无效")
            if sensitivity not in {"", "standard", "investor_sensitive"}:
                raise HTTPException(422, "敏感级别筛选无效")
            if verification_status not in {"", "pending_verification", "valid", "expired", "disabled"}:
                raise HTTPException(422, "资料核验状态筛选无效")
            if expiry not in {"", "expired", "expiring_30", "no_expiry"}:
                raise HTTPException(422, "资料有效期筛选无效")
            if quick_filter not in {"", "needs_review", "expiring_30", "expired", "manager_reusable"}:
                raise HTTPException(422, "常用筛选无效")

            material_ids = select(DocumentMaterial.document_id).where(
                DocumentMaterial.manager_id == manager_id
            )
            data_evidence_ids = select(DocumentMaterial.document_id).where(
                DocumentMaterial.manager_id == manager_id,
                DocumentMaterial.organization_source.in_(["automatic", "system_parse"]),
                or_(
                    DocumentMaterial.category == "nav_valuation",
                    DocumentMaterial.material_type == "position_statement",
                ),
            )
            organized_ids = select(DocumentMaterial.document_id).where(
                DocumentMaterial.manager_id == manager_id,
                DocumentMaterial.status == "organized",
            )
            sensitive_ids = select(DocumentMaterial.document_id).where(
                DocumentMaterial.manager_id == manager_id,
                DocumentMaterial.sensitivity == "investor_sensitive",
            )
            product_link_ids = select(DocumentMaterialProduct.document_id).where(
                DocumentMaterialProduct.manager_id == manager_id
            )
            investor_link_ids = select(DocumentMaterialInvestor.document_id).where(
                DocumentMaterialInvestor.manager_id == manager_id
            )
            attention_ids = select(ParseJob.document_id).where(
                ParseJob.manager_id == manager_id,
                ParseJob.status.in_({"queued", "processing", "review"}),
            )
            sensitive_mail_roots = select(MailItem.document_id).where(
                MailItem.manager_id == manager_id,
                MailItem.category.in_(["investor_redemption", "virtual_nav"]),
            )
            accessible = select(Document.id).where(
                Document.manager_id == manager_id,
                or_(~func.lower(Document.filename).like("%.eml"), Document.source == "library"),
            )
            if product_collection:
                from .product_materials import product_file_groups, share_source_ids
                nav_files, share_files = product_file_groups(manager_id)
                accessible = accessible.where(~nav_files)
                if not permissions["investor_read"]:
                    accessible = accessible.where(~share_files)
            if receipt_product_id:
                receipt_product = get_product(session, actor, receipt_product_id)
                if receipt_product.manager_id != manager_id:
                    raise HTTPException(404, "产品不属于当前管理人")
                accessible = accessible.where(
                    Document.media_type != "message/rfc822",
                    or_(Document.product_id.is_(None), Document.product_id == receipt_product_id),
                    or_(~Document.id.in_(product_link_ids), Document.id.in_(product_link_ids.where(
                        DocumentMaterialProduct.product_id == receipt_product_id))),
                )
            if file_kind == "archives":
                accessible = accessible.where(archive_condition)
            else:
                if not product_collection and not receipt_product_id:
                    accessible = accessible.where(~Document.id.in_(data_evidence_ids))
                if file_kind == "files":
                    accessible = accessible.where(~archive_condition)
            if not permissions["investor_read"]:
                accessible = accessible.where(
                    ~package_condition(),
                    ~Document.id.in_(sensitive_ids),
                    ~Document.id.in_(sensitive_mail_roots),
                    or_(
                        Document.parent_id.is_(None),
                        ~Document.parent_id.in_(sensitive_mail_roots),
                    ),
                )

            linked_condition = or_(
                Document.product_id.is_not(None),
                Document.id.in_(product_link_ids),
                Document.id.in_(investor_link_ids),
            )
            pending_condition = ~Document.id.in_(organized_ids)
            attention_condition = Document.id.in_(attention_ids)

            filtered = saved_between(accessible, saved_from, saved_to)
            if mail_item_id:
                source_mail = session.get(MailItem, mail_item_id)
                if not source_mail or source_mail.manager_id != manager_id:
                    raise HTTPException(404, "来源邮件不存在")
                if source_mail.category in {"investor_redemption", "virtual_nav"}:
                    require(session, actor, manager_id, "investor_read")
                source_hashes = select(Document.sha256).where(
                    Document.manager_id == manager_id,
                    Document.parent_id == source_mail.document_id,
                )
                filtered = filtered.where(or_(
                    Document.parent_id == source_mail.document_id,
                    Document.metadata_json["zip_sha256"].as_string().in_(source_hashes),
                ))
            if status == "pending":
                filtered = filtered.where(pending_condition)
            elif status == "linked":
                filtered = filtered.where(linked_condition)
            elif status == "attention":
                filtered = filtered.where(attention_condition)
            elif status == "work":
                filtered = filtered.where(or_(pending_condition, attention_condition))
            if product_id:
                legacy_product_condition = Document.product_id == product_id
                if product_collection:
                    # Once organized, current links take precedence over immutable
                    # upload-time ownership; moving a file must remove it here.
                    legacy_product_condition = legacy_product_condition & ~Document.id.in_(material_ids)
                product_scope = or_(
                    legacy_product_condition,
                    Document.id.in_(
                        select(DocumentMaterialProduct.document_id).where(
                            DocumentMaterialProduct.manager_id == manager_id,
                            DocumentMaterialProduct.product_id == product_id,
                        )
                    ),
                )
                if product_collection in {"all", "investor_shares"} and permissions["investor_read"]:
                    # Show evidence of this product's imported shares without
                    # assigning a multi-product statement to every product dossier.
                    product_scope = or_(product_scope, Document.id.in_(share_source_ids(manager_id, product_id)))
                filtered = filtered.where(product_scope)
            if investor_id:
                filtered = filtered.where(
                    Document.id.in_(
                        select(DocumentMaterialInvestor.document_id).where(
                            DocumentMaterialInvestor.manager_id == manager_id,
                            DocumentMaterialInvestor.investor_id == investor_id,
                        )
                    )
                )
            if product_collection == "investor_shares":
                filtered = filtered.where(share_files)
            elif product_collection and product_collection != "all":
                collection_categories = {
                    "common": ["contract", "filing", "custody_account"],
                    "contracts": ["contract", "filing"],
                    "accounts": ["custody_account"],
                    "reports": ["periodic_report", "risk_compliance"],
                }[product_collection]
                filtered = filtered.where(Document.id.in_(
                    select(DocumentMaterial.document_id).where(
                        DocumentMaterial.manager_id == manager_id,
                        DocumentMaterial.category.in_(collection_categories),
                    )
                ))
                # Product-level shortcuts should not be flooded by investor files.
                filtered = filtered.where(~Document.id.in_(investor_link_ids), ~share_files)
                if product_collection == "common":
                    latest_versions = select(
                        MaterialVersion.logical_material_id,
                        func.max(MaterialVersion.version_no).label("version_no"),
                    ).group_by(MaterialVersion.logical_material_id).subquery()
                    older_documents = select(MaterialVersion.document_id).join(
                        latest_versions,
                        MaterialVersion.logical_material_id == latest_versions.c.logical_material_id,
                    ).where(MaterialVersion.version_no < latest_versions.c.version_no)
                    filtered = filtered.where(~Document.id.in_(older_documents))
            if category == "pending":
                filtered = filtered.where(pending_condition)
            elif category:
                category_ids = select(DocumentMaterial.document_id).where(
                    DocumentMaterial.manager_id == manager_id,
                    DocumentMaterial.category == category,
                )
                if category == "nav_valuation":
                    completed_ids = select(ParseJob.document_id).where(
                        ParseJob.manager_id == manager_id,
                        ParseJob.status == "completed",
                    )
                    filtered = filtered.where(
                        or_(
                            Document.id.in_(category_ids),
                            Document.id.in_(completed_ids),
                        )
                    )
                elif category == "operation_evidence":
                    filtered = filtered.where(
                        or_(
                            Document.id.in_(category_ids),
                            Document.source == "lifecycle_material",
                        )
                    )
                else:
                    filtered = filtered.where(Document.id.in_(category_ids))
            if source:
                filtered = filtered.where(Document.source == source)
            if sensitivity == "investor_sensitive":
                filtered = filtered.where(Document.id.in_(sensitive_ids))
            elif sensitivity == "standard":
                filtered = filtered.where(~Document.id.in_(sensitive_ids))
            version_state_rows = (
                select(MaterialVersion.document_id)
                .join(MaterialVersionState, MaterialVersionState.version_id == MaterialVersion.id)
            )
            if material_type:
                typed_documents = (
                    select(MaterialVersion.document_id)
                    .join(LogicalMaterial, LogicalMaterial.id == MaterialVersion.logical_material_id)
                    .where(
                        LogicalMaterial.manager_id == manager_id,
                        LogicalMaterial.material_type == material_type[:50],
                    )
                )
                filtered = filtered.where(Document.id.in_(typed_documents))
            today_text = date.today().isoformat()
            expiry_limit = (date.today() + timedelta(days=30)).isoformat()
            effective_filter = verification_status
            if quick_filter == "needs_review":
                effective_filter = "pending_verification"
            elif quick_filter == "expired":
                effective_filter = "expired"
            elif quick_filter == "expiring_30":
                expiry = "expiring_30"
            if effective_filter == "expired":
                filtered = filtered.where(Document.id.in_(version_state_rows.where(or_(
                    MaterialVersionState.verification_status == "expired",
                    (
                        (MaterialVersionState.verification_status == "valid")
                        & MaterialVersionState.valid_until.is_not(None)
                        & (MaterialVersionState.valid_until < today_text)
                    ),
                ))))
            elif effective_filter == "valid":
                filtered = filtered.where(Document.id.in_(version_state_rows.where(
                    MaterialVersionState.verification_status == "valid",
                    or_(
                        MaterialVersionState.valid_until.is_(None),
                        MaterialVersionState.valid_until >= today_text,
                    ),
                )))
            elif effective_filter:
                filtered = filtered.where(Document.id.in_(version_state_rows.where(
                    MaterialVersionState.verification_status == effective_filter
                )))
            if expiry == "expired":
                filtered = filtered.where(Document.id.in_(version_state_rows.where(
                    MaterialVersionState.valid_until.is_not(None),
                    MaterialVersionState.valid_until < today_text,
                )))
            elif expiry == "expiring_30":
                filtered = filtered.where(Document.id.in_(version_state_rows.where(
                    MaterialVersionState.valid_until.is_not(None),
                    MaterialVersionState.valid_until >= today_text,
                    MaterialVersionState.valid_until <= expiry_limit,
                )))
            elif expiry == "no_expiry":
                filtered = filtered.where(Document.id.in_(version_state_rows.where(
                    MaterialVersionState.valid_until.is_(None)
                )))
            if quick_filter == "manager_reusable":
                reusable = (
                    select(MaterialVersion.document_id)
                    .join(MaterialScope, MaterialScope.logical_material_id == MaterialVersion.logical_material_id)
                    .where(
                        MaterialScope.manager_id == manager_id,
                        MaterialScope.scope_type == "manager",
                    )
                )
                filtered = filtered.where(Document.id.in_(reusable))
            query_text = q.strip().lower()[:200]
            if query_text:
                pattern = f"%{query_text}%"
                matching_materials = select(DocumentMaterial.document_id).where(
                    DocumentMaterial.manager_id == manager_id,
                    or_(
                        func.lower(DocumentMaterial.title).like(pattern),
                        func.lower(DocumentMaterial.notes).like(pattern),
                    ),
                )
                matching_logical_materials = (
                    select(MaterialVersion.document_id)
                    .join(
                        LogicalMaterial,
                        LogicalMaterial.id == MaterialVersion.logical_material_id,
                    )
                    .where(
                        LogicalMaterial.manager_id == manager_id,
                        func.lower(LogicalMaterial.canonical_name).like(pattern),
                    )
                )
                matching_product_links = (
                    select(DocumentMaterialProduct.document_id)
                    .join(Product, Product.id == DocumentMaterialProduct.product_id)
                    .where(
                        DocumentMaterialProduct.manager_id == manager_id,
                        or_(
                            func.lower(Product.name).like(pattern),
                            func.lower(Product.code).like(pattern),
                        ),
                    )
                )
                matching_legacy_products = select(Product.id).where(
                    Product.manager_id == manager_id,
                    or_(
                        func.lower(Product.name).like(pattern),
                        func.lower(Product.code).like(pattern),
                    ),
                )
                matching_investor_links = (
                    select(DocumentMaterialInvestor.document_id)
                    .join(Investor, Investor.id == DocumentMaterialInvestor.investor_id)
                    .where(
                        DocumentMaterialInvestor.manager_id == manager_id,
                        func.lower(Investor.display_name).like(pattern),
                    )
                )
                filtered = filtered.where(
                    or_(
                        func.lower(Document.filename).like(pattern),
                        func.lower(
                            Document.metadata_json["archive_member_path"].as_string()
                            if grouped else cast(Document.metadata_json, String)
                        ).like(pattern),
                        Document.id.in_(matching_materials),
                        Document.id.in_(matching_logical_materials),
                        Document.id.in_(matching_product_links),
                        Document.product_id.in_(matching_legacy_products),
                        Document.id.in_(matching_investor_links),
                    )
                )
            if grouped:
                documents, folded_counts, total = archive_page(
                    session, filtered, manager_id=manager_id, visible=accessible if permissions["investor_read"] else None,
                    linked=linked_condition, attention=attention_condition, archive_condition=archive_condition,
                    archive_id=archive_id, searching=bool(query_text), offset=offset, limit=limit,
                )
                page_result = {"total": total, "limit": limit, "offset": offset}
            else:
                counts = dict(session.execute(accessible.with_only_columns(
                    func.count().label("all"),
                    func.count().filter(pending_condition).label("pending"),
                    func.count().filter(linked_condition).label("linked"),
                    func.count().filter(attention_condition).label("attention"),
                    func.count().filter(or_(pending_condition, attention_condition)).label("work"),
                )).mappings().one())
                total = session.scalar(
                    select(func.count()).select_from(filtered.subquery())
                ) or 0
                documents = list(
                    session.scalars(
                        select(Document)
                        .where(Document.id.in_(filtered))
                        .order_by(Document.received_at.desc(), Document.id.desc())
                        .offset(offset)
                        .limit(limit)
                    )
                )
                page_result = {
                    "total": total,
                    "limit": limit,
                    "offset": offset,
                    "counts": counts,
                }
        else:
            statement = select(Document).where(Document.manager_id == manager_id)
            if not permissions["investor_read"]:
                statement = statement.where(~package_condition())
            if file_kind == "archives":
                statement = statement.where(archive_condition)
            elif file_kind == "files":
                statement = statement.where(~archive_condition)
            documents = list(session.scalars(
                statement
                .order_by(Document.received_at.desc())
                .limit(300)
            ))
        if not documents:
            return {**page_result, "items": []} if page_result else []
        document_ids = [doc.id for doc in documents]
        jobs = {
            job.document_id: job
            for job in session.scalars(
                select(ParseJob).where(ParseJob.document_id.in_(document_ids))
            )
        }
        materials = {
            material.document_id: material
            for material in session.scalars(
                select(DocumentMaterial).where(
                    DocumentMaterial.document_id.in_(document_ids)
                )
            )
        }
        if not permissions["investor_read"]:
            mail_root_ids = {doc.parent_id or doc.id for doc in documents}
            sensitive_mail_roots = set(
                session.scalars(
                    select(MailItem.document_id).where(
                        MailItem.manager_id == manager_id,
                        MailItem.document_id.in_(mail_root_ids),
                        MailItem.category.in_(["investor_redemption", "virtual_nav"]),
                    )
                )
            )
            documents = [
                doc
                for doc in documents
                if (doc.parent_id or doc.id) not in sensitive_mail_roots
                and (
                    materials.get(doc.id) is None
                    or materials[doc.id].sensitivity != "investor_sensitive"
                )
            ]
            document_ids = [doc.id for doc in documents]
            if not documents:
                return []
        links_by_document = {}
        for link in session.scalars(
            select(DocumentMaterialProduct).where(
                DocumentMaterialProduct.document_id.in_(document_ids)
            )
        ):
            links_by_document.setdefault(link.document_id, []).append(link.product_id)
        investor_links_by_document = {}
        for link in session.scalars(
            select(DocumentMaterialInvestor).where(
                DocumentMaterialInvestor.document_id.in_(document_ids)
            )
        ):
            investor_links_by_document.setdefault(link.document_id, []).append(
                link.investor_id
            )
        referenced_product_ids = {
            product_id
            for doc in documents
            for product_id in (
                links_by_document.get(doc.id, [])
                if doc.id in materials
                else ([doc.product_id] if doc.product_id else [])
            )
        }
        product_by_id = {
            product.id: product
            for product in session.scalars(
                select(Product).where(Product.id.in_(referenced_product_ids))
            )
        } if referenced_product_ids else {}
        referenced_investor_ids = {
            investor_id
            for investor_ids in investor_links_by_document.values()
            for investor_id in investor_ids
        }
        investor_by_id = {
            investor.id: investor
            for investor in session.scalars(
                select(Investor).where(Investor.id.in_(referenced_investor_ids))
            )
        } if referenced_investor_ids else {}
        metadata = document_metadata(session, documents)
        for key, count in folded_counts.items():
            metadata[key]["folded_count"] = count
        result = []
        for doc in documents:
            product_ids = (
                links_by_document.get(doc.id, [])
                if doc.id in materials
                else ([doc.product_id] if doc.product_id else [])
            )
            linked_products = sorted(
                (product_by_id[item] for item in product_ids if item in product_by_id),
                key=lambda product: product.name,
            )
            linked_investors = sorted(
                (
                    investor_by_id[item]
                    for item in investor_links_by_document.get(doc.id, [])
                    if item in investor_by_id
                ),
                key=lambda investor: investor.display_name,
            )
            result.append(
                document_result(
                    session,
                    doc,
                    jobs.get(doc.id),
                    materials.get(doc.id),
                    linked_products,
                    linked_investors,
                    metadata[doc.id],
                )
            )
        return {**page_result, "items": result} if page_result else result

    @app.get("/api/managers/{manager_id}/material-workspace")
    def material_workspace(
        manager_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        permissions = require(session, actor, manager_id, "archive")
        documents = list(
            session.scalars(
                select(Document).where(
                    Document.manager_id == manager_id,
                    ~func.lower(Document.filename).like("%.eml"),
                    ~Document.id.in_(
                        select(DocumentMaterial.document_id).where(
                            DocumentMaterial.manager_id == manager_id,
                            DocumentMaterial.organization_source.in_(["automatic", "system_parse"]),
                            or_(
                                DocumentMaterial.category == "nav_valuation",
                                DocumentMaterial.material_type == "position_statement",
                            ),
                        )
                    ),
                )
            )
        )
        document_ids = [document.id for document in documents]
        materials = {
            material.document_id: material
            for material in session.scalars(
                select(DocumentMaterial).where(
                    DocumentMaterial.document_id.in_(document_ids)
                )
            )
        } if document_ids else {}
        if not permissions["investor_read"]:
            mail_root_ids = {document.parent_id or document.id for document in documents}
            sensitive_mail_roots = set(
                session.scalars(
                    select(MailItem.document_id).where(
                        MailItem.manager_id == manager_id,
                        MailItem.document_id.in_(mail_root_ids),
                        MailItem.category.in_(["investor_redemption", "virtual_nav"]),
                    )
                )
            ) if mail_root_ids else set()
            documents = [
                document
                for document in documents
                if (document.parent_id or document.id) not in sensitive_mail_roots
                and (
                    materials.get(document.id) is None
                    or materials[document.id].sensitivity != "investor_sensitive"
                )
            ]
            document_ids = [document.id for document in documents]

        product_links = {}
        for link in session.scalars(
            select(DocumentMaterialProduct).where(
                DocumentMaterialProduct.document_id.in_(document_ids)
            )
        ) if document_ids else []:
            product_links.setdefault(link.document_id, set()).add(link.product_id)
        investor_links = {}
        for link in session.scalars(
            select(DocumentMaterialInvestor).where(
                DocumentMaterialInvestor.document_id.in_(document_ids)
            )
        ) if document_ids else []:
            investor_links.setdefault(link.document_id, set()).add(link.investor_id)
        jobs = {
            job.document_id: job
            for job in session.scalars(
                select(ParseJob).where(ParseJob.document_id.in_(document_ids))
            )
        } if document_ids else {}

        products = list(
            session.scalars(
                product_query(session, actor, manager_id).where(
                    Product.lifecycle_status.notin_(["liquidated", "archived"])
                )
            )
        )
        product_ids = {product.id for product in products}
        investors = list(
            session.scalars(select(Investor).where(Investor.manager_id == manager_id))
        ) if permissions["investor_read"] else []
        investor_ids = {investor.id for investor in investors}
        investor_status_by_id = {investor.id: investor.status for investor in investors}

        product_stats = {
            product_id: {"material_count": 0, "attention_count": 0, "relations": set()}
            for product_id in product_ids
        }
        investor_stats = {
            investor_id: {
                "material_count": 0,
                "attention_count": 0,
                "relations": set(),
                "checklist_counts": {},
            }
            for investor_id in investor_ids
        }
        relation_stats = {}
        for relation in session.scalars(
            select(InvestorProduct).where(InvestorProduct.manager_id == manager_id)
        ) if permissions["investor_read"] else []:
            if relation.product_id not in product_ids or relation.investor_id not in investor_ids:
                continue
            product_stats[relation.product_id]["relations"].add(relation.investor_id)
            investor_stats[relation.investor_id]["relations"].add(relation.product_id)
            relation_stats[(relation.product_id, relation.investor_id)] = {
                "material_count": 0,
                "attention_count": 0,
                "holding_status": "confirmed",
                "relation_source": "administrator",
                "current_units": None,
                "as_of_date": None,
            }

        # Derive display status from row-level business evidence.  Only the
        # latest snapshot for each share participates in current holdings;
        # older positive rows still preserve a historical investment relation.
        latest_snapshots = {}
        for snapshot in session.scalars(
            select(InvestorPositionSnapshot)
            .where(
                InvestorPositionSnapshot.manager_id == manager_id,
                InvestorPositionSnapshot.investor_id.in_(investor_ids),
                InvestorPositionSnapshot.product_id.in_(product_ids),
            )
            .order_by(
                InvestorPositionSnapshot.as_of_date,
                InvestorPositionSnapshot.created_at,
                InvestorPositionSnapshot.id,
            )
        ) if relation_stats else []:
            key = (snapshot.product_id, snapshot.investor_id, snapshot.share_id)
            latest_snapshots[key] = snapshot
        snapshots_by_relation = {}
        for (product_id, investor_id, _), snapshot in latest_snapshots.items():
            snapshots_by_relation.setdefault((product_id, investor_id), []).append(snapshot)

        confirmed_events = {}
        for event in session.scalars(
            select(InvestorShareEvent)
            .where(
                InvestorShareEvent.manager_id == manager_id,
                InvestorShareEvent.status == "confirmed",
                InvestorShareEvent.investor_id.in_(investor_ids),
                InvestorShareEvent.product_id.in_(product_ids),
            )
            .order_by(InvestorShareEvent.created_at, InvestorShareEvent.id)
        ) if relation_stats else []:
            confirmed_events.setdefault((event.product_id, event.investor_id), []).append(event)

        for key, values in relation_stats.items():
            events = confirmed_events.get(key, [])
            snapshots = snapshots_by_relation.get(key, [])
            if not events and not snapshots:
                continue
            events_by_share = {}
            for event in events:
                events_by_share.setdefault(event.share_id, []).append(event)
            snapshots_by_share = {}
            for snapshot in snapshots:
                snapshots_by_share.setdefault(snapshot.share_id, []).append(snapshot)
            positions = [
                calculate_current_position(
                    events_by_share.get(share_id, []), snapshots_by_share.get(share_id, [])
                )
                for share_id in set(events_by_share) | set(snapshots_by_share)
            ]
            known = bool(positions) and all(position.units is not None for position in positions)
            units = sum((position.units for position in positions), Decimal("0")) if known else None
            as_of_dates = [position.as_of_date for position in positions if position.as_of_date]
            values.update(
                holding_status=(
                    "active" if units is not None and units > 0
                    else "historical" if units is not None
                    else "confirmed"
                ),
                relation_source="position" if snapshots else "transaction",
                current_units=str(units) if units is not None else None,
                as_of_date=max(as_of_dates, default=None),
            )

        checklist_rules = {
            "commitment": ({"qualified_investor_commitment"}, ("合格投资者承诺",)),
            "risk": ({"risk_questionnaire"}, ("风险测评", "风险评估", "评估问卷", "测评问卷")),
            "information": ({"investor_information_form"}, ("投资者信息表", "投资者基本信息表")),
            "identity": ({"identity_front", "identity_back", "identity_document"}, ("身份证", "身份证明", "证件照片")),
            "assets": ({"asset_proof"}, ("资产规模", "资产证明", "收入证明", "金融资产")),
            "institution": ({"institution_certificate"}, ("营业执照", "许可证", "机构证明")),
            "representative": ({"representative_identity", "authorization"}, ("法人身份证", "法定代表人", "经办人", "授权委托")),
            "filing": ({"product_filing_certificate"}, ("备案函", "备案证明", "产品证明")),
            "tax": ({"tax_declaration"}, ("税收", "税务", "居民身份声明")),
            "professional": ({"professional_investor_proof"}, ("专业投资者",)),
            "specific": ({"special_object_confirmation"}, ("特定对象",)),
        }

        for document in documents:
            material = materials.get(document.id)
            linked_products = (
                product_links.get(document.id, set())
                if material
                else ({document.product_id} if document.product_id else set())
            ) & product_ids
            linked_investors = investor_links.get(document.id, set()) & investor_ids
            attention = (
                material is None
                or material.status != "organized"
                or jobs.get(document.id) is not None
                and jobs[document.id].status in {"queued", "processing", "review"}
            )
            for product_id in linked_products:
                product_stats[product_id]["material_count"] += 1
                product_stats[product_id]["attention_count"] += int(attention)
            for investor_id in linked_investors:
                investor_stats[investor_id]["material_count"] += 1
                investor_stats[investor_id]["attention_count"] += int(attention)
                haystack = f"{document.filename} {material.title if material else ''}".lower()
                material_type = material.material_type if material else None
                for key, (types, patterns) in checklist_rules.items():
                    if material_type in types or any(pattern.lower() in haystack for pattern in patterns):
                        counts = investor_stats[investor_id]["checklist_counts"]
                        counts[key] = counts.get(key, 0) + 1
            for product_id in linked_products:
                for investor_id in linked_investors:
                    relation = relation_stats.get((product_id, investor_id))
                    if relation is None:
                        continue
                    relation["material_count"] += 1
                    relation["attention_count"] += int(attention)

        return {
            "products": [
                {
                    "id": product_id,
                    "material_count": values["material_count"],
                    "attention_count": values["attention_count"],
                    "relation_count": len(values["relations"]),
                }
                for product_id, values in product_stats.items()
            ],
            "investors": [
                {
                    "id": investor_id,
                    "material_count": values["material_count"],
                    "attention_count": values["attention_count"]
                    + int(investor_status_by_id[investor_id] == "pending"),
                    "relation_count": len(values["relations"]),
                    "checklist_counts": values["checklist_counts"],
                }
                for investor_id, values in investor_stats.items()
            ],
            "relations": [
                {
                    "product_id": product_id,
                    "investor_id": investor_id,
                    **values,
                }
                for (product_id, investor_id), values in relation_stats.items()
            ],
        }

    @app.put("/api/documents/{document_id}/material")
    def organize_document(
        document_id: str,
        data: S.MaterialOrganization,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        doc = get_document(session, actor, document_id)
        require(session, actor, doc.manager_id, "write")
        if doc.media_type == "message/rfc822" or doc.filename.lower().endswith(".eml"):
            raise HTTPException(422, "邮件正文作为通信原件保留，请整理其附件")

        product_ids = data.product_ids
        linked_products = list(
            session.scalars(
                select(Product).where(
                    Product.manager_id == doc.manager_id,
                    Product.id.in_(product_ids),
                )
            )
        ) if product_ids else []
        if len(linked_products) != len(product_ids):
            raise HTTPException(422, "关联产品不存在或不属于当前牌照")
        investor_ids = data.investor_ids
        if investor_ids or data.sensitivity == "investor_sensitive":
            require(session, actor, doc.manager_id, "investor_write")
        if investor_ids and data.sensitivity != "investor_sensitive":
            raise HTTPException(422, "关联投资者的资料必须标记为投资者敏感资料")
        if (
            data.category in {"investor_qualification", "subscription_redemption"}
            and data.sensitivity != "investor_sensitive"
        ):
            raise HTTPException(422, "投资者资料类别必须使用敏感资料权限")
        linked_investors = list(
            session.scalars(
                select(Investor).where(
                    Investor.manager_id == doc.manager_id,
                    Investor.id.in_(investor_ids),
                )
            )
        ) if investor_ids else []
        if len(linked_investors) != len(investor_ids):
            raise HTTPException(422, "关联投资者不存在或不属于当前牌照")
        validate_account_scopes(session, doc.manager_id, data.account_ids)
        if data.account_ids or data.business_ids:
            require(session, actor, doc.manager_id, "investor_write")

        foundation_version = ensure_foundation(session, doc, actor)
        logical = session.scalar(
            select(LogicalMaterial)
            .where(LogicalMaterial.id == foundation_version.logical_material_id)
            .with_for_update()
        )
        version_state = session.scalar(
            select(MaterialVersionState)
            .where(MaterialVersionState.version_id == foundation_version.id)
            .with_for_update()
        )
        if data.logical_revision and logical.revision != data.logical_revision:
            raise HTTPException(409, "逻辑资料已变化，请刷新后重试")
        if data.version_revision and version_state.revision != data.version_revision:
            raise HTTPException(409, "资料版本状态已变化，请刷新后重试")
        previous_scopes = [
            {"scope_type": scope.scope_type, "scope_id": scope.scope_id}
            for scope in session.scalars(
                select(MaterialScope)
                .where(MaterialScope.logical_material_id == logical.id)
                .order_by(MaterialScope.scope_type, MaterialScope.scope_id)
            )
        ]

        material = session.scalar(
            select(DocumentMaterial)
            .where(DocumentMaterial.document_id == doc.id)
            .with_for_update()
        )
        previous_product_ids = []
        previous_investor_ids = []
        if material:
            if material.revision != data.revision:
                raise HTTPException(409, "资料整理结果已经变化，请刷新后重试")
            previous_product_ids = list(
                session.scalars(
                    select(DocumentMaterialProduct.product_id).where(
                        DocumentMaterialProduct.document_id == doc.id
                    )
                )
            )
            previous_investor_ids = list(
                session.scalars(
                    select(DocumentMaterialInvestor.investor_id).where(
                        DocumentMaterialInvestor.document_id == doc.id
                    )
                )
            )
            before = {
                "category": material.category,
                "material_type": material.material_type,
                "title": material.title,
                "business_date": material.business_date,
                "period_start": material.period_start,
                "period_end": material.period_end,
                "product_ids": previous_product_ids,
                "investor_ids": previous_investor_ids,
                "sensitivity": material.sensitivity,
                "notes": material.notes,
                "revision": material.revision,
                "logical_material": {
                    "canonical_name": logical.canonical_name,
                    "material_type": logical.material_type,
                    "sensitivity": logical.sensitivity,
                    "revision": logical.revision,
                },
                "version_state": {
                    "valid_from": version_state.valid_from,
                    "valid_until": version_state.valid_until,
                    "verification_status": version_state.verification_status,
                    "revision": version_state.revision,
                },
            }
            material.revision += 1
        else:
            if data.revision != 0:
                raise HTTPException(409, "资料尚未整理，请刷新后重试")
            before = None
            material = DocumentMaterial(
                document_id=doc.id,
                manager_id=doc.manager_id,
                confirmed_by=actor.id,
                revision=1,
            )
            session.add(material)

        timestamp = now()
        material.category = data.category
        material.material_type = data.material_type
        material.title = data.title or None
        material.business_date = data.business_date.isoformat() if data.business_date else None
        material.period_start = data.period_start.isoformat() if data.period_start else None
        material.period_end = data.period_end.isoformat() if data.period_end else None
        material.notes = data.notes
        material.sensitivity = data.sensitivity
        material.status = "organized"
        material.organization_source = "manual"
        material.confirmed_by = actor.id
        material.confirmed_at = timestamp
        material.updated_at = timestamp
        if before is None:
            material.created_at = timestamp
        logical.canonical_name = data.canonical_name or data.title or doc.filename
        logical.material_type = data.material_type
        logical.sensitivity = data.sensitivity
        logical.updated_at = timestamp
        logical.revision += 1
        apply_version_state(
            version_state,
            valid_from=data.valid_from,
            valid_until=data.valid_until,
            status=data.verification_status,
            actor=actor,
        )
        version_state.revision += 1
        session.flush()

        replace_scopes(
            session,
            logical,
            actor,
            manager_scope=data.manager_scope,
            product_ids=product_ids,
            investor_ids=investor_ids,
            account_ids=data.account_ids,
            business_ids=data.business_ids,
        )
        synchronize_legacy_material_links(
            session,
            logical,
            product_ids=product_ids,
            investor_ids=investor_ids,
            sensitivity=data.sensitivity,
        )

        job = session.scalar(
            select(ParseJob)
            .where(ParseJob.document_id == doc.id)
            .with_for_update()
        )
        if data.category == "nav_valuation":
            parsed_records = (job.result or {}).get("record_ids", []) if job else []
            if not job:
                job = ParseJob(manager_id=doc.manager_id, document_id=doc.id)
                session.add(job)
            elif not parsed_records and job.status not in {"queued", "processing"}:
                job.status = "queued"
                job.result = {
                    key: value
                    for key, value in (job.result or {}).items()
                    if key != "skip_reason"
                }
                job.updated_at = timestamp
        elif (
            job
            and not (job.result or {}).get("record_ids")
            and job.status not in {"processing", "skipped"}
        ):
            job.status = "skipped"
            job.result = {
                **(job.result or {}),
                "skip_reason": "资料已人工确认为非净值类别，不进入净值解析",
            }
            job.updated_at = timestamp

        after = {
            "category": material.category,
            "material_type": material.material_type,
            "title": material.title,
            "business_date": material.business_date,
            "period_start": material.period_start,
            "period_end": material.period_end,
            "product_ids": product_ids,
            "investor_ids": investor_ids,
            "sensitivity": material.sensitivity,
            "notes": material.notes,
            "revision": material.revision,
            "logical_material": {
                "id": logical.id,
                "canonical_name": logical.canonical_name,
                "material_type": logical.material_type,
                "sensitivity": logical.sensitivity,
                "revision": logical.revision,
                "manager_scope": data.manager_scope,
                "account_ids": data.account_ids,
                "business_ids": data.business_ids,
            },
            "version_state": {
                "id": foundation_version.id,
                "valid_from": version_state.valid_from,
                "valid_until": version_state.valid_until,
                "verification_status": version_state.verification_status,
                "revision": version_state.revision,
            },
        }
        audit(
            session,
            actor,
            doc.manager_id,
            "document.material_organized",
            doc.id,
            {"before": before, "after": after},
        )
        current_scopes = []
        if data.manager_scope or not (
            product_ids or investor_ids or data.account_ids or data.business_ids
        ):
            current_scopes.append({"scope_type": "manager", "scope_id": doc.manager_id})
        current_scopes.extend(
            {"scope_type": scope_type, "scope_id": scope_id}
            for scope_type, values in (
                ("product", product_ids),
                ("investor", investor_ids),
                ("account", data.account_ids),
                ("business", data.business_ids),
            )
            for scope_id in values
        )
        current_scopes.sort(key=lambda item: (item["scope_type"], item["scope_id"]))
        if previous_scopes != current_scopes:
            audit(
                session,
                actor,
                doc.manager_id,
                "material.scopes_updated",
                logical.id,
                {"before": previous_scopes, "after": current_scopes},
            )
        session.flush()
        linked_products.sort(key=lambda product: product.name)
        linked_investors.sort(key=lambda investor: investor.display_name)
        return document_result(
            session, doc, job, material, linked_products, linked_investors
        )

    @app.get("/api/documents/{document_id}/download")
    def download(
        document_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        doc = get_document(session, actor, document_id)
        require(session, actor, doc.manager_id, "download")
        path = open_verified(settings, doc, action="下载")
        audit(session, actor, doc.manager_id, "document.downloaded", doc.id)
        return FileResponse(
            path,
            filename=doc.filename,
            media_type="application/octet-stream",
            content_disposition_type="attachment",
        )

    @app.get("/api/documents/{document_id}/preview")
    def preview_document(
        document_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        doc = get_document(session, actor, document_id)
        require(session, actor, doc.manager_id, "download")
        path = open_verified(settings, doc, action="查看")
        audit(session, actor, doc.manager_id, "document.previewed", doc.id)
        suffix = Path(doc.filename).suffix.lower()
        inline_types = {
            ".pdf": "application/pdf",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
        }
        if suffix in inline_types:
            return FileResponse(
                path,
                filename=doc.filename,
                media_type=inline_types[suffix],
                content_disposition_type="inline",
                headers={"X-Content-Type-Options": "nosniff"},
            )
        return HTMLResponse(
            render_document_preview(path, doc.filename),
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.post("/api/documents/{document_id}/reparse")
    def reparse(
        document_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        doc = get_document(session, actor, document_id)
        require(session, actor, doc.manager_id, "write")
        material = session.get(DocumentMaterial, doc.id)
        if material and material.category != "nav_valuation":
            raise HTTPException(422, "该资料已确认为非净值类别，不进入净值解析")
        job = session.scalar(
            select(ParseJob).where(ParseJob.document_id == doc.id).with_for_update()
        )
        if not job:
            raise HTTPException(422, "原始邮件不直接解析，请选择附件")
        if job.status in {"queued", "processing"} and (job.result or {}).get('manual_reparse', {}).get('pending'):
            return {**row(job), "request_id": (job.result or {}).get('manual_reparse', {}).get('request_id')}
        from .valuation_parser import is_valuation_file
        if is_valuation_file(doc.filename):
            job.result = {'manual_reparse': {'request_id': uid(), 'actor_id': actor.id,
                'document_id': doc.id, 'requested_at': now(), 'pending': True}}
        job.status, job.updated_at = "queued", now()
        request = (job.result or {}).get('manual_reparse', {})
        audit(session, actor, doc.manager_id, "document.reparse_requested", doc.id,
              {'scope': 'current_attachment', 'request_id': request.get('request_id')})
        return {**row(job), 'request_id': request.get('request_id')}

    @app.get("/api/documents/{document_id}/reparse")
    def reparse_status(document_id: str, actor=Depends(user), session=Depends(db, scope="function")):
        doc = get_document(session, actor, document_id)
        job = session.scalar(select(ParseJob).where(ParseJob.document_id == doc.id))
        if not job:
            raise HTTPException(404, "解析任务不存在")
        from .models import ValuationSnapshot
        result = job.result or {}
        snapshot_id = result.get('valuation_snapshot_id')
        snapshot = session.get(ValuationSnapshot, snapshot_id) if snapshot_id else None
        return {'request_id': result.get('manual_reparse', {}).get('request_id'),
                'status': job.status, 'updated_at': job.updated_at,
                'snapshot_id': snapshot.id if snapshot else None,
                'product_id': snapshot.product_id if snapshot else None,
                'date': snapshot.valuation_date if snapshot else None,
                'valid': snapshot.valid if snapshot else None,
                'reused': result.get('reused_snapshot', False),
                'message': result.get('skip_reason') or '; '.join(e.get('reason', '') for e in result.get('errors', []))}

    @app.post("/api/documents/{document_id}/confirm-product", status_code=201)
    def confirm_document_product(
        document_id: str,
        data: S.ProductCandidateCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        from .product_candidates import confirm_candidate
        doc = get_document(session, actor, document_id)
        return confirm_candidate(session, actor, doc, data, get_document, build_product)

    @app.get("/api/managers/{manager_id}/tasks")
    def tasks(
        manager_id: str, active_only: bool = False,
        actor=Depends(user), session=Depends(db, scope="function")
    ):
        permissions = require(session, actor, manager_id, "member")
        query = (
            select(ExceptionTask)
            .where(ExceptionTask.manager_id == manager_id)
            .order_by(ExceptionTask.created_at.desc())
        )
        if not permissions["investor_read"]:
            query = query.where(~ExceptionTask.kind.in_(["investor_share", "archive_extraction"]))
        if not permissions["archive"]:
            query = query.where(ExceptionTask.kind != "archive_extraction")
        if not permissions["all_products"]:
            query = query.where(or_(ExceptionTask.kind != "valuation", ExceptionTask.product_id.in_(
                select(ProductGrant.product_id).where(ProductGrant.user_id == actor.id))))
        active = list(session.scalars(query.where(ExceptionTask.status != "resolved")))
        recent = [] if active_only else list(
            session.scalars(query.where(ExceptionTask.status == "resolved").limit(100))
        )
        # Never hide an old unresolved task merely because newer resolved tasks exist.
        from .read_batch import TaskReadBatch
        issues = active + recent
        batch = TaskReadBatch(session, issues)
        return [issue_row(session, issue, batch) for issue in issues]

    @app.post("/api/tasks/{issue_id}/custodian-resend")
    def custodian_resend(issue_id: str, data: S.ReceiptFollowup,
                         actor=Depends(user), session=Depends(db, scope="function")):
        initial = get_issue(session, actor, issue_id)
        issue = lock_missing(session, issue_id, initial.manager_id, data.revision)
        mark_resend(session, issue, actor, data.reason)
        return issue_row(session, issue)

    @app.post("/api/tasks/{issue_id}/material-received")
    def material_received(issue_id: str, data: S.MaterialReceived,
                          actor=Depends(user), session=Depends(db, scope="function")):
        initial = get_issue(session, actor, issue_id)
        document = get_document(session, actor, data.document_id)
        issue = lock_missing(session, issue_id, initial.manager_id, data.revision)
        match_material(session, issue, document, actor, data.reason)
        return issue_row(session, issue)

    @app.post("/api/tasks/{issue_id}/claim")
    def claim(
        issue_id: str,
        data: S.Revision,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        get_issue(session, actor, issue_id)
        raise HTTPException(410, "异常中心已改为共享处理，无需领取")

    @app.get("/api/managers/{manager_id}/handoff-tasks")
    def handoff_tasks(
        manager_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        require(session, actor, manager_id, "admin")
        result = []
        for issue in session.scalars(
            select(ExceptionTask)
            .where(
                ExceptionTask.manager_id == manager_id,
                ExceptionTask.status != "resolved",
            )
            .order_by(ExceptionTask.created_at.desc())
        ):
            item = row(issue, {"payload", "resolution"})
            item.update(
                {
                    "payload": {},
                    "resolution": None,
                    "candidates": [],
                    "product_name": session.get(Product, issue.product_id).name
                    if issue.product_id
                    else "待识别产品",
                    "assignee_name": session.get(User, issue.assignee_id).name
                    if issue.assignee_id
                    else None,
                }
            )
            result.append(item)
        return result

    @app.post("/api/tasks/{issue_id}/assign")
    def assign(
        issue_id: str,
        data: S.Assign,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        get_issue(session, actor, issue_id)
        raise HTTPException(410, "异常中心已改为共享处理，不再转派")

    @app.post("/api/tasks/{issue_id}/resolve")
    def resolve(
        issue_id: str,
        data: S.Resolution,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        issue = get_issue(session, actor, issue_id)
        if issue.kind not in {"conflict", "validation"}:
            raise HTTPException(422, "该类待办必须通过收件、解析或补录解决")
        select_effective(
            session,
            actor,
            issue,
            data.record_id,
            data.reversal,
            data.reason,
            data.revision,
        )
        return {"ok": True}

    @app.post("/api/tasks/{issue_id}/mail-disposition")
    def mail_disposition(
        issue_id: str,
        data: S.ExceptionMailDisposition,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        initial = get_issue(session, actor, issue_id)
        if initial.kind == "archive_extraction":
            raise HTTPException(422, "解压异常请通过解压任务重试，成功后自动关闭")
        if initial.kind == "valuation":
            raise HTTPException(422, "估值版本差异须在估值明细核对，不能通过邮件归档关闭")
        if initial.payload.get("position_change_id"):
            raise HTTPException(422, "份额变化请在确认单核对入口办结，邮件归档不代表交易已核对")
        require(session, actor, initial.manager_id, "write")
        issue = session.scalar(
            select(ExceptionTask)
            .where(ExceptionTask.id == issue_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if issue.status == "resolved" or issue.revision != data.revision:
            raise HTTPException(409, "待办已更新，请刷新后处理")
        linked = issue_row(session, issue)
        mail_item = (
            session.get(MailItem, linked["mail_item_id"])
            if linked.get("mail_item_id")
            else None
        )
        if not mail_item or mail_item.manager_id != issue.manager_id:
            raise HTTPException(422, "该异常没有可处理的邮件来源")
        if mail_item.category in {"investor_redemption", "virtual_nav"}:
            require(session, actor, issue.manager_id, "investor_write")

        labels = {
            "notification": "仅作通知",
            "duplicate": "重复邮件",
            "void": "误发或作废",
        }
        before = {
            "category": mail_item.category,
            "handling_mode": mail_item.handling_mode,
            "status": mail_item.status,
        }
        apply_manual_classification(
            session,
            mail_item,
            "other" if data.disposition == "notification" else mail_item.category,
            "archive",
            None,
        )
        mail_item.status = "completed"
        mail_item.classification_source = f"manual_{data.disposition}"
        settled = settle_mail_exceptions(
            session,
            actor,
            mail_item,
            data.disposition,
            data.reason,
            issue.id,
        )
        audit(
            session,
            actor,
            issue.manager_id,
            "mail_item.disposition_set",
            mail_item.id,
            {
                "before": before,
                "disposition": data.disposition,
                "label": labels[data.disposition],
                "reason": data.reason,
                "resolved_exceptions": settled,
            },
        )
        return {"ok": True, "resolved_exceptions": settled}

    @app.post("/api/tasks/{issue_id}/complete-material")
    def complete_material(
        issue_id: str,
        data: S.ManualCompletion,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        issue = get_issue(session, actor, issue_id)
        if issue.kind not in {"parse", "validation"} or issue.status == "resolved":
            raise HTTPException(409, "该待办已解决或不支持人工补齐")
        from .task_material import task_material_kind
        if task_material_kind(session, issue) == 'valuation':
            raise HTTPException(422, "这是估值表核对事项，补录净值不能补齐汇总项或持仓明细；请取得完整估值表并上传，或核对原件后重新解析")
        issue = lock_exception(session, issue.id, data.revision)
        doc = (
            session.get(Document, issue.payload.get("document_id"))
            if issue.kind == "parse"
            else None
        )
        records = []
        for i, data_row in enumerate(data.records):
            if issue.kind == "validation" and (
                data_row.share_id != issue.share_id
                or data_row.valuation_date.isoformat() != issue.valuation_date
            ):
                raise HTTPException(422, "更正须对应原份额与估值日期")
            r = nav_from_input(
                session,
                actor,
                issue.manager_id,
                data_row,
                doc,
                f"manual:{issue.id}:{data.revision}:{i}" if doc else None,
                "member",
            )
            if r.validation:
                raise HTTPException(422, "补录内容仍有校验错误，未保存")
            records.append(r.id)
        resolution = {
                "via": "manual_completion",
                "record_ids": records,
                "reason": data.reason,
                "complete_material": True,
            }
        if doc:
            job = session.scalar(select(ParseJob).where(ParseJob.document_id == doc.id))
            if job:
                job.status, job.updated_at = "manual_completed", now()
                job.result = {**job.result, "manual_record_ids": records}
        resolve_issue(
            session,
            issue,
            resolution,
            actor=actor,
            audit_action="exception.manual_completed",
        )
        return {"ok": True, "record_ids": records}

    @app.post("/api/managers/{manager_id}/check-missing")
    def missing(
        manager_id: str,
        valuation_date: date,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "write")
        if valuation_date > datetime.now(ZoneInfo("Asia/Shanghai")).date():
            raise HTTPException(422, "不能检查未来估值日期")
        refresh_missing(session, manager_id, on_date=valuation_date)
        audit(
            session,
            actor,
            manager_id,
            "receipt.checked",
            manager_id,
            {"valuation_date": valuation_date.isoformat()},
        )
        return {"ok": True}

    register_audit_routes(app, db, user, manager_permission, row)

    register_access_routes(app, db, user, manager_permission, row)
    register_processing_routes(app, db, user, settings, issue_row)

    @app.get("/api/managers/{manager_id}/mailboxes")
    def mailboxes(
        manager_id: str, actor=Depends(user), session=Depends(db, scope="function")
    ):
        p = manager_permission(session, actor, manager_id)
        if not (p["archive"] or p["admin"]):
            raise HTTPException(403, "没有邮箱状态权限")
        return [
            {
                **row(m, {"credential_ciphertext", "env_prefix"}),
                "credential_configured": bool(
                    m.credential_ciphertext
                    or os.getenv(m.env_prefix + "_PASSWORD")
                    or os.getenv(m.env_prefix + "_OAUTH_TOKEN")
                ),
            }
            for m in session.scalars(
                select(Mailbox)
                .where(Mailbox.manager_id == manager_id)
                .order_by(Mailbox.label)
            )
        ]

    @app.post("/api/managers/{manager_id}/mail-items/archive")
    def archive_mail_items(manager_id: str, data: S.MailArchiveBatch,
                           actor=Depends(user), session=Depends(db, scope="function")):
        permissions = require(session, actor, manager_id, "write")
        ids = [item.item_id for item in data.items]
        records = {item.id: item for item in session.scalars(
            select(MailItem).where(MailItem.manager_id == manager_id, MailItem.id.in_(ids))
            .order_by(MailItem.id).with_for_update()
        )}
        if len(records) != len(ids):
            raise HTTPException(404, "邮件不存在或不属于当前牌照")
        for request in data.items:
            item = records[request.item_id]
            if item.category in {"investor_redemption", "virtual_nav"} and not permissions["investor_write"]:
                raise HTTPException(403, "没有投资者邮件处理权限")
            if item.revision != request.revision:
                raise HTTPException(409, "邮件已变化，请刷新后重试")
        for request in data.items:
            item = records[request.item_id]
            if item.status == "completed":
                continue
            item.status, item.updated_at = "completed", now()
            item.revision += 1
            action = session.scalar(select(MailAction).where(
                MailAction.mail_item_id == item.id).with_for_update())
            if action and action.status == "open":
                action.status, action.updated_at = "cancelled", now()
                action.revision += 1
                action.result = {"via": "mail_archived", "actor_id": actor.id, "at": now()}
            # Filing mail must not stop queued parsing or change financial records.
            audit(session, actor, manager_id, "mail_item.archived", item.id,
                  {"category": item.category})
        return {"ok": True, "count": len(records)}

    @app.get("/api/managers/{manager_id}/mail-items")
    def mail_items(
        manager_id: str,
        item_id: str | None = None,
        mailbox_id: str | None = None,
        paginated: bool = False,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=500),
        q: str = Query("", max_length=500),
        view: str = Query("all", pattern="^(inbox|all|action|completed|receipt|pending|archived|attention)$"),
        actor=Depends(user), session=Depends(db, scope="function"),
    ):
        permissions = require(session, actor, manager_id, "archive")
        query = select(MailItem).where(MailItem.manager_id == manager_id)
        if item_id:
            query = query.where(MailItem.id == item_id)
        if not permissions["investor_read"]:
            query = query.where(MailItem.category.notin_(["investor_redemption", "virtual_nav"]),
                ~MailItem.document_id.in_(select(Document.parent_id).where(package_condition(), Document.parent_id.is_not(None))))
        if mailbox_id:
            box = session.get(Mailbox, mailbox_id)
            if not box or box.manager_id != manager_id:
                raise HTTPException(404, "邮箱不存在")
            query = query.where(MailItem.document_id.in_(
                select(MailReceipt.document_id).where(MailReceipt.mailbox_id == mailbox_id)
            ))
        if view == "archived":
            query = query.where(MailItem.status == "completed")
        elif view == "attention":
            review_roots = select(Document.parent_id).join(ParseJob, ParseJob.document_id == Document.id).where(
                Document.manager_id == manager_id, ParseJob.status == "review",
                Document.parent_id.is_not(None),
            )
            query = query.where(or_(
                MailItem.document_id.in_(review_roots),
                (MailItem.status != "completed") & or_(
                    MailItem.handling_mode == "pending",
                    MailItem.id.in_(select(MailAction.mail_item_id).where(MailAction.status == "open")),
                ),
            ))
        if view == "inbox" and not q.strip() and not item_id:
            completed_actions = select(MailAction.mail_item_id).where(
                MailAction.status == "completed"
            )
            review_mail_roots = (
                select(Document.parent_id)
                .join(ParseJob, ParseJob.document_id == Document.id)
                .where(
                    Document.manager_id == manager_id,
                    Document.parent_id.is_not(None),
                    ParseJob.status == "review",
                )
            )
            query = query.where(
                MailItem.status != "completed",
                ~MailItem.id.in_(completed_actions),
                or_(
                    MailItem.category != "nav_valuation",
                    MailItem.document_id.in_(review_mail_roots),
                ),
            )
        if view in {"action", "completed"}:
            query = query.where(MailItem.id.in_(select(MailAction.mail_item_id).where(
                MailAction.status == ("open" if view == "action" else "completed")
            )))
        elif view == "receipt":
            query = query.where(MailItem.handling_mode.in_(["receipt", "archive"]))
        elif view == "pending":
            query = query.where(MailItem.handling_mode == "pending")
        if q.strip():
            needle = q.strip()
            query = query.where(or_(
                MailItem.title.contains(needle, autoescape=True),
                MailItem.sender.contains(needle, autoescape=True),
                MailItem.id.in_(select(MailItemProduct.mail_item_id).join(
                    Product, Product.id == MailItemProduct.product_id
                ).where(Product.name.contains(needle, autoescape=True))),
                MailItem.document_id.in_(
                    select(Document.parent_id).where(
                        Document.manager_id == manager_id,
                        Document.parent_id.is_not(None),
                        Document.filename.contains(needle, autoescape=True),
                    )
                ),
            ))
        total = session.scalar(select(func.count()).select_from(query.subquery())) if paginated else 0
        items = list(session.scalars(query.order_by(
            MailItem.created_at.desc(), MailItem.id.desc()
        ).offset(offset if paginated else 0).limit(limit if paginated else 500)))
        page = {"total": total, "offset": offset, "limit": limit}
        if not items:
            return {**page, "items": []} if paginated else []
        item_ids = [item.id for item in items]
        document_ids = [item.document_id for item in items]
        actions = {
            action.mail_item_id: action
            for action in session.scalars(
                select(MailAction).where(MailAction.mail_item_id.in_(item_ids))
            )
        }
        product_map = {item_id: [] for item_id in item_ids}
        for item_id, product_id, name in session.execute(
            select(MailItemProduct.mail_item_id, Product.id, Product.name)
            .join(Product, MailItemProduct.product_id == Product.id)
            .where(MailItemProduct.mail_item_id.in_(item_ids))
            .order_by(Product.name)
        ):
            product_map[item_id].append({"id": product_id, "name": name})
        source_map = {document_id: [] for document_id in document_ids}
        for document_id, source_mailbox_id, label, username, folder in session.execute(
            select(
                MailReceipt.document_id,
                Mailbox.id,
                Mailbox.label,
                Mailbox.username,
                MailReceipt.folder,
            )
            .join(Mailbox, MailReceipt.mailbox_id == Mailbox.id)
            .where(MailReceipt.document_id.in_(document_ids))
            .order_by(Mailbox.label, MailReceipt.folder)
        ):
            source_map[document_id].append(
                {"mailbox_id": source_mailbox_id, "mailbox": label, "username": username, "folder": folder}
            )
        result = []
        for item in items:
            result.append(
                {
                    **row(item),
                    "action": row(actions.get(item.id)),
                    "products": product_map[item.id],
                    "sources": source_map[item.document_id],
                    "receipt_count": len(source_map[item.document_id]),
                    "attachment_count": session.scalar(select(func.count()).select_from(Document).where(Document.manager_id==item.manager_id, mail_attachment_condition(item.document_id), ~package_condition())) or 0,
                }
            )
        return {**page, "items": result} if paginated else result

    @app.get("/api/mail-items/{item_id}")
    def mail_item_detail(
        item_id: str, external_images: bool = False, actor=Depends(user), session=Depends(db, scope="function")
    ):
        item = session.get(MailItem, item_id)
        if not item:
            raise HTTPException(404, "邮件记录不存在")
        require(session, actor, item.manager_id, "archive")
        if item.category in {"investor_redemption", "virtual_nav"}:
            require(session, actor, item.manager_id, "investor_read")
        original = get_document(session, actor, item.document_id)
        raw = read_verified(settings, original, subject="邮件原件", action="展示")
        try:
            message = BytesParser(policy=policy.default).parsebytes(raw)
        except Exception as exc:
            raise HTTPException(422, "邮件原件格式无法展开，请下载原件核对") from exc
        attachments = list(
            session.scalars(
                select(Document)
                .where(Document.manager_id==item.manager_id, mail_attachment_condition(original.id))
                .order_by(Document.received_at, Document.filename)
            )
        )
        if not rights(session, actor, item.manager_id)["investor_read"]:
            sensitive_document_ids = set(
                session.scalars(
                    select(DocumentMaterial.document_id).where(
                        DocumentMaterial.document_id.in_(
                            [attachment.id for attachment in attachments]
                        ),
                        DocumentMaterial.sensitivity == "investor_sensitive",
                    )
                )
            )
            attachments = [
                attachment
                for attachment in attachments
                if attachment.id not in sensitive_document_ids
            ]
        extraction_jobs = list(session.scalars(select(ArchiveExtractionJob).where(
            ArchiveExtractionJob.document_id.in_([a.id for a in attachments]))))
        package_info = [job_result(session, job) for job in extraction_jobs]
        attachments = [a for a in attachments if not is_package(a.filename)]
        sources = []
        for label, username, folder in session.execute(
            select(Mailbox.label, Mailbox.username, MailReceipt.folder)
            .join(MailReceipt, MailReceipt.mailbox_id == Mailbox.id)
            .where(MailReceipt.document_id == original.id)
            .order_by(Mailbox.label, MailReceipt.folder)
        ):
            sources.append({"mailbox": label, "username": username, "folder": folder})
        image_info = {}
        body_html = safe_message_html(message, allow_external_images=external_images, image_info=image_info)
        return {
            "id": item.id,
            "document_id": original.id,
            **image_info,
            "subject": str(message.get("Subject", "")).strip() or "（无主题邮件）",
            "sender": str(message.get("From", "")).strip(),
            "to": str(message.get("To", "")).strip(),
            "cc": str(message.get("Cc", "")).strip(),
            "sent_at": str(message.get("Date", "")).strip(),
            "received_at": original.received_at,
            "body": full_message_text(message),
            "body_html": body_html,
            "category": item.category,
            "business_date": item.business_date,
            "sources": sources,
            "extractions": package_info,
            "attachments": [
                {
                    "id": attachment.id,
                    "filename": attachment.filename,
                    "size": attachment.size,
                    "media_type": attachment.media_type,
                    "sha256": attachment.sha256,
                    "archive_document_id": (attachment.metadata_json or {}).get("archive_document_id"),
                }
                for attachment in attachments
            ],
        }

    @app.get("/api/mail-items/{item_id}/body", response_class=HTMLResponse)
    def mail_item_body(
        item_id: str, external_images: bool = False, actor=Depends(user), session=Depends(db, scope="function")
    ):
        detail = mail_item_detail(item_id, external_images, actor, session)
        return HTMLResponse(
            detail["body_html"] or "<p>邮件没有可显示的 HTML 正文，请查看纯文本。</p>",
            headers={"Content-Security-Policy": mail_body_csp(external_images) + "; frame-ancestors 'self'"},
        )

    @app.get("/api/managers/{manager_id}/calendar")
    def operations_calendar(
        manager_id: str,
        month: str,
        include_work: bool = False,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        if not re.fullmatch(r"20\d{2}-(?:0[1-9]|1[0-2])", month):
            raise HTTPException(422, "月份格式应为 YYYY-MM")
        permissions = manager_permission(session, actor, manager_id)
        year, month_number = (int(value) for value in month.split("-"))
        covered = year in CLOSURES
        # Stored appointments remain readable even if trading days are unknown.
        if include_work and not covered:
            dates = [date(year, month_number, i) for i in range(1, monthrange(year, month_number)[1] + 1)]
        else:
            dates = month_days(year, month_number)
        counts = {}
        if include_work:
            counts = dict(session.execute(
                select(OperationWorkItem.business_date, func.count())
                .where(*visible_work_items(manager_id, actor, permissions),
                       OperationWorkItem.status.in_(["open", "waiting"]),
                       OperationWorkItem.business_date.between(str(dates[0]), str(dates[-1])))
                .group_by(OperationWorkItem.business_date)
            ).all())
        return {
            "month": month,
            "calendar_version": VERSION,
            "trading_calendar_available": covered,
            "calendar_through": max(CLOSURES),
            "sources": {
                "trading_days": SOURCES.get(year),
                "public_holidays": PUBLIC_HOLIDAY_SOURCES.get(year),
            },
            "refresh": calendar_refresh_status(settings),
            "days": [
                {
                    "date": day.isoformat(),
                    "weekday": day.weekday(),
                    "trading_day": is_trading_day(day) if covered else None,
                    **({"work_count": counts.get(str(day), 0)} if include_work else {}),
                    "holiday_name": public_holiday(day),
                    "makeup_workday": is_makeup_workday(day),
                }
                for day in dates
            ],
        }

    @app.post("/api/mail-actions/{action_id}/complete")
    def complete_mail_action(
        action_id: str,
        data: S.MailActionCompletion,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        action = session.scalar(
            select(MailAction)
            .where(MailAction.id == action_id)
            .with_for_update()
        )
        if not action:
            raise HTTPException(404, "邮件待办不存在")
        require(session, actor, action.manager_id, "write")
        if action.revision != data.revision:
            raise HTTPException(409, "待办已被其他人更新，请刷新后重试")
        if action.status != "open":
            raise HTTPException(409, "待办已经结束")
        action.status = "completed"
        action.result = {"reason": data.reason, "actor_id": actor.id, "at": now()}
        action.updated_at = now()
        action.revision += 1
        item = session.get(MailItem, action.mail_item_id)
        item.status = "completed"
        item.updated_at = now()
        item.revision += 1
        audit(
            session,
            actor,
            action.manager_id,
            "mail_action.completed",
            action.id,
            {"mail_item_id": item.id, "reason": data.reason},
        )
        return {"ok": True, "revision": action.revision}

    @app.put("/api/mail-items/{item_id}/classification")
    def update_mail_classification(
        item_id: str,
        data: S.MailClassification,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        item = session.scalar(
            select(MailItem).where(MailItem.id == item_id).with_for_update()
        )
        if not item:
            raise HTTPException(404, "邮件记录不存在")
        require(session, actor, item.manager_id, "write")
        if item.revision != data.revision:
            raise HTTPException(409, "邮件分类已被其他人更新，请刷新后重试")
        before = {
            "category": item.category,
            "handling_mode": item.handling_mode,
            "status": item.status,
        }
        was_archived = item.status == "completed"
        apply_manual_classification(
            session,
            item,
            data.category,
            data.handling_mode,
            data.suggested_action,
        )
        if was_archived and data.handling_mode != "task":
            item.status = "completed"
        parse_candidate = (
            data.category in {"nav_valuation", "virtual_nav"} and data.handling_mode != "archive"
        )
        resolved_exceptions = 0
        if not parse_candidate:
            resolved_exceptions = settle_mail_exceptions(
                session,
                actor,
                item,
                "classification",
                "邮件人工分类后不再作为净值材料解析",
            )
        audit(
            session,
            actor,
            item.manager_id,
            "mail_item.classified",
            item.id,
            {
                "before": before,
                "after": {
                    "category": item.category,
                    "handling_mode": item.handling_mode,
                    "status": item.status,
                },
                "resolved_exceptions": resolved_exceptions,
            },
        )
        return {"ok": True, "revision": item.revision}

    def check_mailbox_connection(config):
        try:
            return test_connection(config)
        except Exception as exc:  # noqa: BLE001 - remote errors are deliberately bounded
            raise HTTPException(
                422,
                f"连接测试失败（{type(exc).__name__}）。请检查服务器、端口、加密方式、账号、IMAP开关和客户端授权码。",
            ) from None

    def mailbox_values(data):
        return {
            "label": data.label,
            "host": data.host.lower(),
            "port": data.port,
            "tls": data.tls,
            "username": data.username.strip(),
            "since": data.since.isoformat(),
            "all_folders": data.all_folders,
            "send_id": data.send_id,
            "enabled": data.enabled,
        }

    def connection_values(values, password):
        return {
            "host": values["host"],
            "port": values["port"],
            "tls": values["tls"],
            "username": values["username"],
            "password": password,
            "send_id": values["send_id"],
        }

    @app.post("/api/managers/{manager_id}/mailboxes", status_code=201)
    def create_mailbox(
        manager_id: str,
        data: S.MailboxCreate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "admin")
        values = mailbox_values(data)
        duplicate = session.scalar(
            select(Mailbox.id).where(
                Mailbox.manager_id == manager_id,
                Mailbox.host == values["host"],
                Mailbox.username == values["username"],
            )
        )
        if duplicate:
            raise HTTPException(409, "该牌照已登记同一邮箱账号，请编辑现有配置")
        folders = check_mailbox_connection(connection_values(values, data.password))
        box_id = uid()
        box = Mailbox(
            id=box_id,
            manager_id=manager_id,
            env_prefix="MAIL_WEB_" + box_id.replace("-", "").upper(),
            credential_ciphertext=encrypt_password(settings, box_id, data.password),
            **values,
        )
        session.add(box)
        session.flush()
        audit(
            session,
            actor,
            manager_id,
            "mailbox.created",
            box.id,
            {
                "host": box.host,
                "username": box.username,
                "all_folders": box.all_folders,
                "enabled": box.enabled,
                "folder_count": len(folders),
                "credential": "encrypted",
            },
        )
        return {"id": box.id, "folders": folders}

    @app.put("/api/managers/{manager_id}/mailboxes/{mailbox_id}")
    def update_mailbox(
        manager_id: str,
        mailbox_id: str,
        data: S.MailboxUpdate,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "admin")
        box = session.scalar(
            select(Mailbox)
            .where(Mailbox.id == mailbox_id, Mailbox.manager_id == manager_id)
            .with_for_update()
        )
        if not box:
            raise HTTPException(404, "邮箱不存在")
        values = mailbox_values(data)
        duplicate = session.scalar(
            select(Mailbox.id).where(
                Mailbox.manager_id == manager_id,
                Mailbox.host == values["host"],
                Mailbox.username == values["username"],
                Mailbox.id != box.id,
            )
        )
        if duplicate:
            raise HTTPException(409, "该牌照已登记同一邮箱账号")
        folders = []
        if data.enabled or data.password:
            password = data.password or stored_config(settings, box).get("password")
            folders = check_mailbox_connection(connection_values(values, password))
        before = {
            "host": box.host,
            "username": box.username,
            "enabled": box.enabled,
            "all_folders": box.all_folders,
        }
        for key, value in values.items():
            setattr(box, key, value)
        if data.password:
            box.credential_ciphertext = encrypt_password(
                settings, box.id, data.password
            )
        box.error = None
        audit(
            session,
            actor,
            manager_id,
            "mailbox.updated",
            box.id,
            {
                "before": before,
                "after": {
                    "host": box.host,
                    "username": box.username,
                    "enabled": box.enabled,
                    "all_folders": box.all_folders,
                },
                "credential_replaced": bool(data.password),
                "folder_count": len(folders) if folders else None,
            },
        )
        return {"ok": True, "folders": folders}

    @app.post("/api/managers/{manager_id}/mailboxes/{mailbox_id}/test")
    def test_mailbox(
        manager_id: str,
        mailbox_id: str,
        actor=Depends(user),
        session=Depends(db, scope="function"),
    ):
        require(session, actor, manager_id, "admin")
        box = session.scalar(
            select(Mailbox).where(
                Mailbox.id == mailbox_id, Mailbox.manager_id == manager_id
            )
        )
        if not box:
            raise HTTPException(404, "邮箱不存在")
        folders = check_mailbox_connection(stored_config(settings, box))
        audit(
            session,
            actor,
            manager_id,
            "mailbox.connection_tested",
            box.id,
            {"folder_count": len(folders)},
        )
        return {"ok": True, "folders": folders}

    frontend = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


app = create_app()
