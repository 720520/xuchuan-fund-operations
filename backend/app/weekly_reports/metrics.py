"""Metric provenance and review state; no inferred performance calculations."""
import hashlib
import json
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fastapi import HTTPException
from sqlalchemy import select
from ..models import User
from .performance import calculate
from .models import ReportMetricDefinition as Definition, ReportMetricCell as Cell

SOURCE_FIELDS = {
    'unit_nav': ('单位净值', '', 4), 'accumulated_nav': ('累计净值', '', 4),
    'net_assets': ('资产净值', '产品币种', 2), 'total_shares': ('总份额', '份', 2),
}
CALCULATED = {'mtd': '本月以来收益率', 'qtd': '本季以来收益率', 'month': '近一月收益率', 'calmar': '卡玛比率', 'volatility': '年化波动率', 'week': '近一周收益率', 'three_months': '近三月收益率', 'six_months': '近半年收益率',
    'ytd': '今年以来收益率', 'one_year': '近一年收益率', 'since': '成立以来收益率',
    'drawdown_ytd': '今年以来最大回撤', 'drawdown_since': '成立以来最大回撤',
    'annualized': '年化收益率', 'sharpe': '夏普比率'}
STATUS_LABELS = {'missing_data': '缺少数据', 'source_anomaly': '来源异常', 'not_calculated': '尚未计算',
    'pending_review': '待人工核对', 'verified': '已核对', 'rejected': '已退回'}

INTERVAL_FIELDS = (*SOURCE_FIELDS, 'since', 'annualized', 'drawdown_since', 'sharpe', 'volatility', 'calmar')


def review_key(key, start):
    # Built-in names never contain @. Source NAVs are shared for the same cutoff.
    return f"{key}@{start}" if start and key in CALCULATED else key


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def definitions(session, manager_id):
    return [dict(key=key, name=name, unit=unit, decimals=digits, kind='source', description='来自所选份额截止日前的最近有效净值记录；保留实际净值日期。')
            for key, (name, unit, digits) in SOURCE_FIELDS.items()] + [
        dict(key=key, name=name, unit='' if key in ('sharpe','calmar') else '%', decimals=2, kind='calculated',
             description='在自动报表的份额资料中设置收益起算、分红、频率与无风险利率。')
        for key, name in CALCULATED.items()] + [
        dict(key=d.key, name=d.name, unit=d.unit, decimals=d.decimals, kind='manual', description=d.description)
        for d in session.scalars(select(Definition).where(Definition.manager_id == manager_id).order_by(Definition.created_at, Definition.key))]


def validate_bindings(session, manager_id, canvas):
    if not canvas:
        return
    requested = {n.binding for n in canvas.nodes if n.kind == 'metric' and n.binding.startswith('custom_')}
    requested.update(cell.binding for n in canvas.nodes if n.kind == 'table' for row in n.table.cells
                     for cell in row if cell.binding and cell.binding.startswith('custom_'))
    if not requested:
        return
    allowed = set(session.scalars(select(Definition.key).where(Definition.manager_id == manager_id, Definition.key.in_(requested))))
    if requested - allowed:
        raise HTTPException(422, '画布引用了不存在或不属于当前管理人的指标，请重新选择绑定字段')


def metric_values(session, product, share_id, report_date, rows, *, result=None):
    result = calculate(session, product, share_id, report_date, rows) if result is None else result
    catalog = definitions(session, product.manager_id)
    cells = {c.metric_key: c for c in session.scalars(select(Cell).where(Cell.share_id == share_id, Cell.report_date == report_date))}
    valid = [(r, revision) for r, revision, reversal in rows if not reversal and not r.validation and Decimal(r.unit_nav) > 0]
    last, nav_revision = valid[-1] if valid else (None, None)
    latest_invalid = bool(rows and (rows[-1][2] or rows[-1][0].validation or Decimal(rows[-1][0].unit_nav) <= 0))
    output = {}
    for definition in catalog:
        key = definition['key']; kind = definition['kind']
        cell = cells.get(review_key(key, result.get("review_start")))
        if key == 'net_assets':
            definition = {**definition, 'unit': '元' if product.currency == 'CNY' else product.currency}
        raw = None; status = 'missing_data'; reason = '该份额在所选报告日期尚未录入此指标。'
        source = {'kind': kind, 'report_date': report_date}
        if kind == 'calculated':
            status = 'not_calculated'
            reason = result.get('issue') or definition['description']
            if 'source' in result:
                source = {**result['source'], 'window_start': result['windows'].get(key, result['source']['start'])}
                v = result['raw'].get(key)
                if v is not None:
                    status, raw = 'pending_review', str(v)
                    reason = f"{source['basis']} · {source['frequency']} · {source['window_start']} 至 {source['nav_date']} · 无风险年利率 {source['risk_free']}%"
                    if source['policy'] == 'weekly/1':
                        source.update(result['evidence'].get(key, {}))
                        span = '按目标周末取值' if source['windows'] == 'weeks' else '按自然区间取值'
                        reason += f" · {span} · 共{source['observations']}个有净值周"
                        if 'from_level' in source:
                            first = Decimal(source['from_level'])
                            last_level = Decimal(source['to_level'])
                            reason += f" · 收益计算净值（含已登记分红和拆分）{last_level:.8f} ÷ {first:.8f} − 1"
                        if key in ('annualized', 'calmar', 'sharpe', 'volatility'):
                            reason += ' · 年化按52周复合，夏普按年化超额收益除以周收益总体年化波动率'
                else:
                    status = 'missing_data'
                    reason = ('未满一年' if result['young'] and key in ('one_year','annualized','calmar','sharpe')
                              else '区间不足或指标无定义')
        elif kind == 'source':
            source.update(nav_date=last.valuation_date if last else None,
                record_id=last.id if last else None, document_id=last.document_id if last else None,
                record_revision=nav_revision, source_type=last.source if last else None,
                anomalies=[{'record_id': r.id, 'date': r.valuation_date, 'revision': revision, 'reversal': reversal, 'validation': r.validation}
                           for r, revision, reversal in rows if reversal or r.validation or Decimal(r.unit_nav) <= 0])
            value = getattr(last, key) if last else None
            if value is not None and Decimal(value).is_finite() and (Decimal(value) > 0 if key in ('unit_nav', 'accumulated_nav') else Decimal(value) >= 0):
                raw = str(value); status = 'pending_review'
                reason = '请依据来源记录核对该数值。'
                if last.valuation_date != report_date:
                    reason = f'最近有效净值日期为{last.valuation_date}，早于报告日期；核对时请确认适用日期。'
            else:
                reason = '截止日前的最近有效净值记录未提供此字段，请到“净值与估值”补充或修正来源。'
            if latest_invalid:
                status = 'source_anomaly'; reason = '最近来源已撤销或存在校验异常，请先在“净值与估值”处理；下方可能为更早的有效记录。'
        elif cell and cell.value is not None:
            raw = cell.value; status = 'pending_review'; reason = '人工录入后待核对，核对通过前不作为报告中的数值。'
            source.update(note=cell.source_note, value_date=report_date)
        candidate_display = ''
        if raw is not None:
            with localcontext() as ctx:
                ctx.prec = 50
                candidate_display = f"{Decimal(raw).quantize(Decimal(1).scaleb(-definition['decimals']), rounding=ROUND_HALF_UP):.{definition['decimals']}f}{definition['unit']}"
        if kind == 'source':
            anomalies = source['anomalies']
            source['anomaly_count'] = len(anomalies)
            source['anomaly_fingerprint'] = digest(anomalies)
            source['anomalies'] = anomalies[-20:]
        fingerprint = digest({'definition': definition, 'raw': raw, 'source': source, 'status': status})
        review = None
        if cell and cell.decision in ('verified', 'rejected'):
            actor = session.get(User, cell.reviewed_by)
            review = {'decision': cell.decision, 'note': cell.review_note, 'by': actor.name if actor else cell.reviewed_by,
                      'at': cell.reviewed_at, 'current': cell.source_fingerprint == fingerprint}
            if review['current'] and status == 'pending_review':
                status = cell.decision
                reason = '已按本次来源核对。' if status == 'verified' else f'已退回：{cell.review_note}'
            elif not review['current'] and status == 'pending_review':
                reason = '来源已变化，原核对结果不再适用，请重新核对。'
        published = raw is not None and status not in ('source_anomaly', 'rejected') and (kind != 'manual' or status == 'verified')
        display = candidate_display if published else ('待核对' if status == 'pending_review' else STATUS_LABELS[status])
        if kind == 'calculated' and status == 'missing_data':
            display = '未满一年' if reason == '未满一年' else '—'
        output[key] = dict(raw=raw if published else None, display=display,
            status='verified' if status == 'verified' else 'observed' if published else 'unavailable',
            label=definition['name'], unit=definition['unit'], definition=definition,
            review_status=status, reason=reason, candidate_raw=raw, candidate_display=candidate_display,
            source=source, review=review, fingerprint=fingerprint, cell_revision=cell.revision if cell else 0,
            can_review=raw is not None and status in ('pending_review', 'verified', 'rejected'))
    return output, digest(output)
