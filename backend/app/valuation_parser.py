"""Read verified custodian account-level valuation sheets without changing NAV.

Accounting rows and tradable positions are separate views: futures cost offsets
remain in the ledger, but never become a second position or a short sale.
"""
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

from .parsing import extract_tables
from .valuation_templates import ledger_layout

VERSION = "citics-ledger:2"
TOLERANCE = Decimal("0.011")
ACCOUNT = re.compile(r"\d{4}(?:\.[^\s.]+)*(?:\s+[A-Z]+)?$")


def is_valuation_file(filename):
    return filename.lower().endswith((".xls", ".xlsx")) and (
        "估值表" in filename or "四级估值" in filename
    )


def decimal(value, *, allow_percent=False):
    if isinstance(value, bool):
        raise ValueError("估值表数值不能是布尔值")
    text = str(value).strip().replace(",", "") if value is not None else ""
    if text in {"", "-", "--", "—", "***"}:
        return None
    if text.endswith('%') and not allow_percent:
        raise ValueError("金额、数量和单位净值不能使用百分比")
    try:
        result = Decimal(text[:-1]) / 100 if text.endswith("%") else Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("估值表含无法识别的数字") from exc
    if not result.is_finite() or abs(result) >= Decimal("1e22"):
        raise ValueError("估值表数字超出允许范围")
    return result


def value(number):
    return None if number is None else format(number.normalize(), "f")


def parse_valuation(filename, content, max_rows=10000):
    try:
        tables = list(extract_tables(filename, content, max_rows))
    except Exception as exc:
        raise ValueError("无法读取估值表，请核对附件格式或文件是否损坏") from exc
    occupied = [(name, rows) for name, rows in tables if any(any(str(c or '').strip() for c in r) for r in rows)]
    if len(occupied) != 1:
        raise ValueError("估值表需为单产品、单估值日工作表，多表模板暂不支持")
    sheet, rows = occupied[0]
    source_rows=rows
    rows,header,code,name,day,parser_version=ledger_layout(filename,rows)
    data_start=header+1 if parser_version=='ebscn-ledger:1' else header+2
    labels, accounts = {}, []
    for i, cells in enumerate(rows[data_start:], data_start+1):
        r = list(cells) + [None] * max(0, 17-len(cells))
        label = str(r[0] or "").strip()
        if not label:
            continue
        if label in labels:
            raise ValueError(f"估值表存在重复科目或汇总标签：{label[:60]}")
        labels[label] = (i, r)
        if ACCOUNT.fullmatch(label):
            a = {"code": label, "name": str(r[1] or '').strip(), "level": label.count('.')+1,
                 "row": i, "currency": str(r[2] or ''), "status": str(r[15] or '').strip()}
            if parser_version=='ebscn-ledger:1':
                a['source_code']=str(source_rows[i-1][0])
            for field, col in [("quantity",4),("unit_cost",5),("cost",7),("price",9),("market_value",11),("weight",12),("valuation_gain",14)]:
                a[field] = value(decimal(r[col], allow_percent=field == 'weight'))
            accounts.append(a)
    if not accounts or len(accounts) > max_rows:
        raise ValueError("未找到有效会计科目明细")
    summary, summary_rows = {}, {}
    for field, label, col in [("assets","资产合计",11),("liabilities","负债合计",11),
                              ("net_assets","资产净值",11),("total_shares","实收资本",4),
                              ("unit_nav","今日单位净值",1),("accumulated_nav","累计单位净值",1),
                              ("daily_return","日净值增长率",1)]:
        if label not in labels:
            if field == "daily_return":
                summary[field] = None
                continue
            raise ValueError(f"缺少必需汇总项：{label}")
        row, cells = labels[label]
        amount = decimal(cells[col], allow_percent=field == 'daily_return')
        if amount is None and field != 'daily_return':
            raise ValueError(f"汇总金额为空：{label}")
        summary[field], summary_rows[field] = value(amount), row
    checks = []
    def check(key, label, difference, tolerance=TOLERANCE):
        checks.append({"key":key,"label":label,"status":"passed" if abs(difference)<=tolerance else "failed", "difference":value(difference)})
    net = decimal(summary['net_assets'])
    check('balance', '资产－负债＝净资产', decimal(summary['assets'])-decimal(summary['liabilities'])-net)
    top = [a for a in accounts if a['level']==1]
    if any(a['market_value'] is None for a in top):
        raise ValueError("一级科目市值缺失，不能按零处理")
    total = sum((decimal(a['market_value']) * (-1 if a['code'].startswith('2') else 1) for a in top if a['code'].startswith(('1','2','3'))), Decimal(0))
    check('ledger', '一级科目净额与净资产一致', total-net)
    shares = decimal(summary['total_shares'])
    if shares > 0:
        check('unit_nav', '单位净值四位小数舍入一致', net/shares-decimal(summary['unit_nav']), Decimal('.0000500001'))
    else:
        checks.append({'key':'unit_nav','label':'总份额须大于零方可核对单位净值','status':'failed','difference':None})
    checks.append({'key':'summary_values','label':'净资产、份额与净值有效',
                   'status':'passed' if net > 0 and shares > 0 and decimal(summary['unit_nav']) > 0
                   and decimal(summary['accumulated_nav']) > 0 else 'failed','difference':None})
    index = {a['code']:a for a in accounts}
    children = {}
    for a in accounts:
        parent = a['code'].rsplit('.',1)[0] if '.' in a['code'] else None
        if parent:
            if parent not in index:
                raise ValueError(f"科目缺少上级：{a['code'][:60]}")
            children.setdefault(parent, []).append(a)
    hierarchy_count, hierarchy_errors, derived_zero_rows = 0, [], []
    def ledger_amount(account):
        if account['market_value'] is not None:
            return decimal(account['market_value'])
        parts=children.get(account['code'], [])
        amounts=[ledger_amount(c) for c in parts]
        # Some CITICS netted futures groups suppress an exact zero. Prove it
        # from their complete children, retaining the original blank field.
        if parts and all(v is not None for v in amounts) and sum(amounts,Decimal(0))==0:
            if account['row'] not in derived_zero_rows:
                derived_zero_rows.append(account['row'])
            return Decimal(0)
        return None
    for a in accounts:
        sub = children.get(a['code'], [])
        a['is_leaf'] = not sub
        if sub and a['market_value'] is not None:
            amounts=[ledger_amount(c) for c in sub]
            if any(v is None for v in amounts):
                hierarchy_errors.append({'code':a['code'],'row':a['row'],'reason':'下级市值缺失'})
                continue
            gap = decimal(a['market_value'])-sum(amounts,Decimal(0))
            hierarchy_count += 1
            if abs(gap)>TOLERANCE:
                hierarchy_errors.append({'code':a['code'],'row':a['row'],'difference':value(gap)})
    checks.append({'key':'hierarchy','label':'上下级科目加总一致','status':'failed' if hierarchy_errors else 'passed', 'count':hierarchy_count,'errors':hierarchy_errors,'derived_zero_rows':derived_zero_rows})
    classes = {}
    for label, (row, cells) in labels.items():
        m = re.fullmatch(r"－－(资产净值|实收资本|今日单位净值|累计单位净值)其中\[([^]]+)\]\[([^]]+)\]", label)
        if not m:
            continue
        kind, share_code, share_name = m.groups()
        field, col = {'资产净值':('net_assets',11),'实收资本':('total_shares',4),'今日单位净值':('unit_nav',1),'累计单位净值':('accumulated_nav',1)}[kind]
        target = classes.setdefault(share_code, {'code':share_code,'name':share_name,'rows':{}})
        if target['name'] != share_name or field in target:
            raise ValueError('同一份额代码对应不同名称或重复汇总字段')
        target[field], target['rows'][field] = value(decimal(cells[col])), row
    for c in classes.values():
        if any(c.get(field) is None for field in ['net_assets', 'total_shares', 'unit_nav', 'accumulated_nav']):
            raise ValueError('份额类别汇总字段缺失')
        class_net, class_shares = decimal(c['net_assets']), decimal(c['total_shares'])
        valid = class_net >= 0 and class_shares >= 0 and decimal(c['unit_nav']) > 0 and decimal(c['accumulated_nav']) > 0
        if class_shares > 0:
            check('class_nav_'+c['code'], c['name']+'单位净值舍入一致',
                  class_net/class_shares-decimal(c['unit_nav']), Decimal('.0000500001'))
        else:
            valid = valid and class_net == 0
        checks.append({'key':'class_values_'+c['code'], 'label':c['name']+'份额汇总有效',
                       'status':'passed' if valid else 'failed', 'difference':None})
    for field, title in [('net_assets','份额类别净资产合计一致'),('total_shares','份额类别份额合计一致')]:
        if classes:
            if any(c.get(field) is None for c in classes.values()):
                raise ValueError('份额类别汇总字段缺失')
            check('classes_'+field,title,sum((decimal(c[field]) for c in classes.values()),Decimal(0))-decimal(summary[field]))
    holdings=[]
    uncovered=[]
    for a in accounts:
        if not a['is_leaf'] or not a['code'].startswith(('11', '31')):
            continue
        if any('冲抵' in index['.'.join(a['code'].split('.')[:level])]['name'] for level in range(1, a['level'])):
            continue
        if a['level']!=4 or a['quantity'] is None or a['market_value'] is None or a['code'][:4] not in {'1102','1105','1108','3102'}:
            if a['quantity'] not in {None, '0'} or a['market_value'] not in {None, '0'}:
                uncovered.append({'code':a['code'],'row':a['row'],'reason':'投资科目类别、层级、数量或市值尚不能完整识别'})
            continue
        parent=index[a['code'].rsplit('.',1)[0]]
        group=index['.'.join(a['code'].split('.')[:2])]
        if '冲抵' in parent['name']:
            continue
        category=('期权' if '期权' in group['name'] else '期货') if a['code'].startswith('3102.') else {'1102':'股票','1105':'公募基金/ETF','1108':'私募基金'}[a['code'][:4]]
        holdings.append({**a,'category':category,'direction':'卖方' if '卖方' in group['name'] else '买方' if '买方' in group['name'] else None,'account_group':group['name'],'amount_basis':'合约名义规模' if category=='期货' else '账面市值'})
    checks.append({'key':'holdings_coverage','label':'投资科目均已识别为持仓或明确冲抵项',
                   'status':'failed' if uncovered else 'passed','errors':uncovered})
    result={'product_code':code,'product_name':name,'valuation_date':day,'sheet':sheet,'summary':summary,'summary_rows':summary_rows,
            'accounts':accounts,'holdings':holdings,'classes':list(classes.values()),'checks':checks,'parser_version':parser_version}
    # Ignore source positions and formatting, but include every accounting fact.
    canonical={'summary':summary,'accounts':sorted([{k:v for k,v in a.items() if k not in {'row','is_leaf'}} for a in accounts],key=lambda a:a['code']),
               'classes':sorted([{k:v for k,v in c.items() if k!='rows'} for c in classes.values()],key=lambda c:c['code'])}
    result['fingerprint']=hashlib.sha256(json.dumps(canonical,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return result
