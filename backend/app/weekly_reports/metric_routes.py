from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import uuid4
from fastapi import Depends, HTTPException, Query
from pydantic import Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from ..db import now
from ..models import User
from ..security import require, rights, audit
from .schemas import ReportModel
from .models import ReportMetricDefinition as Definition, ReportMetricCell as Cell, ReportMetricEvent as Event
from .metrics import CALCULATED, INTERVAL_FIELDS, definitions, metric_values, review_key
from .performance import calculate
from .editor import observations


class DefinitionInput(ReportModel):
    name: str = Field(min_length=1, max_length=80)
    unit: str = Field(default='', max_length=12)
    decimals: int = Field(default=2, ge=0, le=8)
    description: str = Field(min_length=1, max_length=1000)

    @field_validator('name', 'description')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('请填写非空内容')
        return value.strip()


class CellRequest(ReportModel):
    share_id: str
    report_date: date
    revision: int = Field(ge=0)


class ValueInput(CellRequest):
    value: Decimal = Field(max_digits=30, decimal_places=10, allow_inf_nan=False)
    source_note: str = Field(min_length=1, max_length=2000)

    @field_validator('source_note')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('请填写数值来源和适用口径')
        return value.strip()


class ReviewInput(CellRequest):
    start_date: date | None = None
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
    decision: Literal['verified', 'rejected']
    note: str = Field(min_length=1, max_length=2000)

    @field_validator('note')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('请填写核对依据或退回原因')
        return value.strip()


def register_metric_routes(app, db, user, get_product):
    def state(session, product, share_id, report_date, start_date=None):
        if start_date and start_date.isoformat() > report_date:
            raise HTTPException(422, "开始日期不能晚于截止日期")
        _, rows, _ = observations(session, product, share_id, report_date)
        result = calculate(session, product, share_id, report_date, rows, start_date=start_date)
        values = metric_values(session, product, share_id, report_date, rows, result=result)[0]
        if result.get("levels") and values["since"]["candidate_raw"] is not None:
            values["since"]["levels"] = result["levels"]
        if start_date:
            values = {key: values[key] for key in INTERVAL_FIELDS}
            for key, metric in values.items():
                if key in CALCULATED:
                    metric["review_start"] = result.get("review_start")
            values["since"]["label"] = "区间收益率"
            values["drawdown_since"]["label"] = "区间最大回撤"
        return values

    def find_cell(session, product, data, key):
        return session.scalar(select(Cell).where(Cell.share_id == data.share_id, Cell.report_date == data.report_date.isoformat(), Cell.metric_key == key))

    def write_cell(session, actor, product, data, key, kind, changes, evidence):
        cell = find_cell(session, product, data, key)
        if not cell:
            if data.revision != 0:
                raise HTTPException(409, '指标版本已变化，请刷新后核对')
            try:
                with session.begin_nested():
                    cell = Cell(manager_id=product.manager_id, product_id=product.id, share_id=data.share_id,
                                report_date=data.report_date.isoformat(), metric_key=key)
                    session.add(cell); session.flush()
            except IntegrityError:
                raise HTTPException(409, '指标已由其他人录入，请刷新后核对')
        changed = session.execute(update(Cell).where(Cell.id == cell.id, Cell.revision == data.revision).values(
            **changes, revision=data.revision + 1, updated_at=now()))
        if changed.rowcount != 1:
            raise HTTPException(409, '指标已被修改，当前输入仍保留；请刷新数据后核对')
        session.add(Event(cell_id=cell.id, revision=data.revision + 1, kind=kind, payload=evidence, created_by=actor.id))
        session.flush(); session.refresh(cell)
        audit(session, actor, product.manager_id, f'report_metric.{kind}', cell.id, {'metric_key': key, 'revision': cell.revision, 'product_id': product.id, 'share_id': data.share_id, 'report_date': data.report_date.isoformat()})

    @app.get('/api/managers/{manager_id}/report-metric-definitions')
    def catalog(manager_id: str, actor=Depends(user), session=Depends(db, scope='function')):
        if not rights(session, actor, manager_id)['read']:
            raise HTTPException(403, '没有该管理人的查看权限')
        return {'items': definitions(session, manager_id)}

    @app.post('/api/managers/{manager_id}/report-metric-definitions', status_code=201)
    def create_definition(manager_id: str, data: DefinitionInput, actor=Depends(user), session=Depends(db, scope='function')):
        require(session, actor, manager_id, 'write')
        existing = definitions(session, manager_id)
        if any(d['name'] == data.name for d in existing):
            raise HTTPException(409, '此名称已有指标，请直接选择或使用不同名称')
        if sum(d['kind'] == 'manual' for d in existing) >= 100:
            raise HTTPException(422, '当前管理人最多维护100个人工指标')
        definition_id = uuid4().hex
        definition = Definition(key='custom_' + definition_id, manager_id=manager_id, created_by=actor.id, **data.model_dump())
        try:
            with session.begin_nested():
                session.add(definition); session.flush()
        except IntegrityError:
            raise HTTPException(409, '此名称已有指标')
        # Audit object IDs are limited to 36 characters. Keep the full binding in details.
        audit(session, actor, manager_id, 'report_metric.defined', definition_id,
              {'metric_key': definition.key, 'name': definition.name})
        return next(d for d in definitions(session, manager_id) if d['key'] == definition.key)

    @app.get('/api/products/{product_id}/report-metrics')
    def detail(product_id: str, share_id: str, report_date: date, start_date: date | None = None,
               actor=Depends(user), session=Depends(db, scope='function')):
        product = get_product(session, actor, product_id)
        return {'metrics': state(session, product, share_id, report_date.isoformat(), start_date)}

    @app.post('/api/products/{product_id}/report-metrics/{key}/value')
    def submit(product_id: str, key: str, data: ValueInput, actor=Depends(user), session=Depends(db, scope='function')):
        product = get_product(session, actor, product_id)
        require(session, actor, product.manager_id, 'write', product.id)
        definition = session.get(Definition, key)
        if not definition or definition.manager_id != product.manager_id:
            raise HTTPException(422, '仅可录入当前管理人的人工指标，原始净值须在“净值与估值”修正')
        prior = state(session, product, data.share_id, data.report_date.isoformat())[key]
        changes = dict(value=str(data.value), source_note=data.source_note, decision='submitted', source_fingerprint=None,
                       review_note='', reviewed_by=None, reviewed_at=None)
        write_cell(session, actor, product, data, key, 'submitted', changes,
                   {'before': prior, 'value': str(data.value), 'source_note': data.source_note, 'date': data.report_date.isoformat()})
        return state(session, product, data.share_id, data.report_date.isoformat())[key]

    @app.post('/api/products/{product_id}/report-metrics/{key}/review')
    def review(product_id: str, key: str, data: ReviewInput, actor=Depends(user), session=Depends(db, scope='function')):
        product = get_product(session, actor, product_id)
        require(session, actor, product.manager_id, 'write', product.id)
        current = state(session, product, data.share_id, data.report_date.isoformat(), data.start_date).get(key)
        if not current or not current['can_review']:
            raise HTTPException(422, '缺少可核对结果或来源异常，请先处理来源；尚未计算的指标不能直接确认')
        if current['fingerprint'] != data.fingerprint or current['cell_revision'] != data.revision:
            raise HTTPException(409, '来源或核对状态已变化，请刷新数据后重新核对')
        changes = dict(decision=data.decision, source_fingerprint=current['fingerprint'], review_note=data.note,
                       reviewed_by=actor.id, reviewed_at=now())
        storage_key = review_key(key, current.get("review_start"))
        write_cell(session, actor, product, data, storage_key, data.decision, changes, {
            'metric': current, 'decision': data.decision, 'note': data.note,
            'start_date': data.start_date.isoformat() if data.start_date else None,
        })
        return state(session, product, data.share_id, data.report_date.isoformat(), data.start_date)[key]

    @app.get('/api/products/{product_id}/report-metrics/{key}/history')
    def history(product_id: str, key: str, share_id: str, report_date: date, start_date: date | None = None,
                offset: int = Query(0, ge=0), actor=Depends(user), session=Depends(db, scope='function')):
        product = get_product(session, actor, product_id)
        if start_date:
            current = state(session, product, share_id, report_date.isoformat(), start_date).get(key)
            if not current or (key in CALCULATED and "start" not in current["source"]):
                return {'total': 0, 'items': []}
            key = review_key(key, current.get("review_start"))
        else:
            observations(session, product, share_id, report_date.isoformat())
        cell = session.scalar(select(Cell).where(Cell.share_id == share_id, Cell.report_date == report_date.isoformat(), Cell.metric_key == key))
        if not cell:
            return {'total': 0, 'items': []}
        items = session.execute(select(Event, User.name).join(User, Event.created_by == User.id).where(Event.cell_id == cell.id).order_by(Event.revision.desc()).offset(offset).limit(20))
        return {'total': cell.revision, 'items': [{'revision': e.revision, 'kind': e.kind, 'payload': e.payload, 'by': name, 'at': e.created_at} for e, name in items]}
