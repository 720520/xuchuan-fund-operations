"""Personal templates contain layout only; preview never persists a report."""
from fastapi import Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import select, update, func
from ..db import now
from ..models import Manager
from ..security import require, audit
from .schemas import ReportModel
from .canvas import CanvasLayout
from .metrics import validate_bindings
from .editor import CreateDraft, initial_content, build_snapshot
from .models import WeeklyReportTemplate as Template, WeeklyReportTemplateVersion as TemplateVersion


class TemplateInput(ReportModel):
    name: str = Field(min_length=1, max_length=100)
    canvas: CanvasLayout


class TemplateUpdate(TemplateInput):
    revision: int = Field(ge=1)


def register_designer_routes(app, db, user, get_product):
    def access(session, actor, template_id):
        row = session.get(Template, template_id)
        if not row or row.owner_id != actor.id:
            raise HTTPException(404, '模板不存在')
        require(session, actor, row.manager_id, 'write')
        return row

    def payload(session, row, revision=None):
        v = session.get(TemplateVersion, (row.id, revision or row.revision))
        if not v:
            raise HTTPException(404, '模板版本不存在')
        return {'id': row.id, 'name': v.name, 'revision': v.revision,
                'latest_revision': row.revision, 'canvas': v.canvas, 'updated_at': v.created_at}

    @app.get('/api/managers/{manager_id}/weekly-report-templates')
    def listing(manager_id: str, limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0), actor=Depends(user), session=Depends(db, scope='function')):
        require(session, actor, manager_id, 'write')
        conditions = (Template.manager_id == manager_id, Template.owner_id == actor.id)
        rows = session.scalars(select(Template).where(*conditions).order_by(Template.updated_at.desc(), Template.id).limit(limit).offset(offset))
        return {'total': session.scalar(select(func.count()).select_from(Template).where(*conditions)),
                'items': [{'id': r.id, 'name': r.name, 'revision': r.revision, 'updated_at': r.updated_at} for r in rows]}

    @app.post('/api/managers/{manager_id}/weekly-report-templates', status_code=201)
    def create(manager_id: str, data: TemplateInput, actor=Depends(user), session=Depends(db, scope='function')):
        require(session, actor, manager_id, 'write')
        validate_bindings(session, manager_id, data.canvas)
        if not data.name.strip():
            raise HTTPException(422, '请填写模板名称')
        row = Template(manager_id=manager_id, owner_id=actor.id, name=data.name.strip())
        session.add(row); session.flush()
        session.add(TemplateVersion(template_id=row.id, revision=1, name=row.name, canvas=data.canvas.model_dump()))
        session.flush()
        audit(session, actor, manager_id, 'weekly_template.created', row.id)
        return payload(session, row)

    @app.get('/api/weekly-report-templates/{template_id}')
    def detail(template_id: str, revision: int | None = Query(None, ge=1), actor=Depends(user), session=Depends(db, scope='function')):
        return payload(session, access(session, actor, template_id), revision)

    @app.put('/api/weekly-report-templates/{template_id}')
    def edit(template_id: str, data: TemplateUpdate, actor=Depends(user), session=Depends(db, scope='function')):
        row = access(session, actor, template_id)
        validate_bindings(session, row.manager_id, data.canvas)
        if not data.name.strip():
            raise HTTPException(422, '请填写模板名称')
        changed = session.execute(update(Template).where(Template.id == row.id, Template.revision == data.revision).values(name=data.name.strip(), revision=data.revision + 1, updated_at=now()))
        if changed.rowcount != 1:
            raise HTTPException(409, '模板已被修改，请重新打开最新版或另存为新模板')
        session.add(TemplateVersion(template_id=row.id, revision=data.revision + 1, name=data.name.strip(), canvas=data.canvas.model_dump()))
        session.flush(); session.refresh(row)
        audit(session, actor, row.manager_id, 'weekly_template.saved', row.id, {'revision': row.revision})
        return payload(session, row)

    @app.post('/api/managers/{manager_id}/weekly-report-preview')
    def preview(manager_id: str, data: CreateDraft, actor=Depends(user), session=Depends(db, scope='function')):
        product = get_product(session, actor, data.product_id)
        if product.manager_id != manager_id:
            raise HTTPException(422, '产品不属于当前管理人')
        content = initial_content(product, session.get(Manager, manager_id), data.template, session=session, share_id=data.share_id)
        if data.canvas:
            content.layout_mode = 'canvas'; content.canvas = data.canvas
        return build_snapshot(session, product, data.share_id, data.report_date.isoformat(), content)
