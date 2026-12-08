"""Everbright's confirmed, CNY, classed ledger layout; source row numbers stay intact."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

HEADER = ['科目代码','科目名称','数量','单位成本','成本','成本占净值%','市价','市值','市值占净值%','估值增值','停牌信息']


def normalize(filename, rows, header):
    identity=re.fullmatch(r'(S[A-Z0-9]{5})_(.+)_(\d{8})_估值表',Path(filename).stem)
    if not identity:
        raise ValueError('光大估值附件名称未能唯一识别产品代码、名称和日期')
    code,name,stamp=identity.groups()
    day=date(int(stamp[:4]),int(stamp[4:6]),int(stamp[6:])).isoformat()
    top=[str(c or '').strip() for r in rows[:header] for c in r if str(c or '').strip()]
    signatures=[m for t in top if (m:=re.fullmatch(r'(.+)___(.+)___专用表',t))]
    if top.count('证券投资基金估值表')!=1 or len(signatures)!=1 or signatures[0][2]!=name:
        raise ValueError('光大估值附件名称与表内产品名称不一致')
    if [t for t in top if t.startswith('估值日期：')]!=['估值日期：'+day]:
        raise ValueError('光大估值附件日期与表内日期不一致')
    if [t for t in top if t.startswith('净值是否确认：')]!=['净值是否确认：已确认']:
        raise ValueError('光大估值表尚未确认净值，请取得已确认版本')
    if [t for t in top if t.startswith('单位：')]!=['单位：元']:
        raise ValueError('光大估值表计价单位与已验证人民币模板不一致')
    nav_headers=[t.removeprefix('单位净值：') for t in top if t.startswith('单位净值：')]
    nav_rows=[str(r[1]) for r in rows[header+1:] if len(r)>1 and r[0]=='基金单位净值：']
    try:
        if len(nav_headers)!=1 or len(nav_rows)!=1 or Decimal(nav_headers[0])!=Decimal(nav_rows[0]):
            raise ValueError('光大估值表标题单位净值与汇总不一致')
    except InvalidOperation as exc:
        raise ValueError('光大估值表单位净值无法识别') from exc
    labels={'资产类合计:':'资产合计','负债类合计:':'负债合计','基金资产净值:':'资产净值',
            '基金单位净值：':'今日单位净值','累计单位净值:':'累计单位净值',
            '净值日增长率(%)':'日净值增长率'}
    class_labels={'实收资本':'实收资本','基金资产净值':'资产净值',
                  '基金单位净值':'今日单位净值','累计单位净值':'累计单位净值'}
    mapping={0:0,1:1,4:2,5:3,7:4,8:5,9:6,11:7,12:8,14:9,15:10}
    normalized=[list(r) for r in rows]
    class_codes=set()
    for i in range(header+1,len(rows)):
        old=rows[i];new=[None]*17
        for dest,src in mapping.items():
            if src<len(old):new[dest]=old[src]
        label=str(new[0] or '').strip()
        if re.match(r'\d{4}',label):
            if not re.fullmatch(r'\d{4}[A-Za-z0-9]*',label) or len(label) not in {4,6,8,14}:
                raise ValueError('光大估值科目编码长度尚未适配：'+label)
            if label.startswith('31'):
                raise ValueError('光大衍生品科目模板尚需核对，未自动确认持仓')
            new[0]='.'.join(filter(None,[label[:4],label[4:6],label[6:8],label[8:]]))
            new[2]='CNY'
        elif label in labels:
            new[0]=labels[label]
        else:
            match=re.fullmatch(r'(实收资本|基金资产净值|基金单位净值|累计单位净值)[:：](.+)',label)
            if match:
                kind,suffix=match.groups()
                share=re.fullmatch(re.escape(code[1:])+r'([A-Z])\1类份额',suffix)
                if not share:
                    raise ValueError('光大表内份额代码与附件产品代码不一致或类别未适配')
                letter=share[1];share_code=code[1:]+letter
                class_codes.add(share_code)
                new[0]=f'－－{class_labels[kind]}其中[{share_code}][{letter}类]'
        # Explicit percent columns contain percentage points, not decimal ratios.
        for col in (8,12):
            if new[col] not in (None,'','-','--'):
                new[col]=str(new[col]).strip().removesuffix('%')+'%'
        if new[0]=='日净值增长率' and new[1] not in (None,''):
            new[1]=str(new[1]).strip().removesuffix('%')+'%'
        normalized[i]=new
    if not class_codes:
        raise ValueError('光大估值表缺少可核对产品代码的份额汇总')
    return normalized,header,code,name,day,'ebscn-ledger:1'


def validate_etf_reference(accounts):
    """Prove the EBSCN ETF 99 row repeats gains already in the 01 market value.

    Keep every original amount. Only the verified leaf reference is excluded
    from hierarchy addition and positions; unfamiliar structures stay in review.
    """
    from .valuation_parser import decimal, TOLERANCE
    index = {a['code']: a for a in accounts}
    reference = index.get('1105.03.99')
    if reference is None:
        return None
    errors = []

    def error(account, reason):
        errors.append({'code': account['code'], 'row': account['row'], 'reason': reason})

    def equal(account, field, expected):
        actual = decimal(account[field])
        if actual is None or expected is None or abs(actual - expected) > TOLERANCE:
            label = {'quantity': '数量', 'cost': '成本', 'market_value': '市值', 'valuation_gain': '估值增值'}[field]
            error(account, f'{label}与ETF持仓成本、市值及估值增值关系不符')

    group, position = index.get('1105.03'), index.get('1105.03.01')
    children = [a for a in accounts if a['code'].startswith('1105.03.') and a['level'] == 3]
    leaves = [a for a in accounts if a['code'].startswith('1105.03.01.')]
    if (group is None or position is None or group['name'] != 'ETF基金'
            or position['name'] != 'ETF基金成本' or reference['name'] != 'ETF基金估值增值'
            or {a['code'] for a in children} != {'1105.03.01', '1105.03.99'}
            or not leaves or any(a['level'] != 4 for a in leaves)
            or any(a['code'].startswith('1105.03.99.') for a in accounts)):
        error(reference, 'ETF成本与辅助估值科目结构尚未适配')
    else:
        for a in [group, position, *leaves]:
            cost, market_value = decimal(a['cost']), decimal(a['market_value'])
            equal(a, 'valuation_gain', market_value - cost
                  if market_value is not None and cost is not None else None)
        for field in ('quantity', 'cost', 'market_value', 'valuation_gain'):
            amounts = [decimal(a[field]) for a in leaves]
            total = sum(amounts, Decimal(0)) if all(v is not None for v in amounts) else None
            equal(position, field, total)
            equal(group, field, decimal(position[field]))
        for field in ('cost', 'market_value'):
            equal(reference, field, decimal(position['valuation_gain']))
        for field in ('quantity', 'unit_cost', 'price', 'valuation_gain'):
            if decimal(reference[field]) not in (None, Decimal(0)):
                error(reference, '辅助估值行不应产生数量、价格或新增损益')
    if not errors:
        reference['ledger_role'] = 'valuation_reference'
    return {'key': 'ebscn_etf_reference', 'label': 'ETF辅助估值增值与持仓及汇总一致',
            'status': 'failed' if errors else 'passed', 'errors': errors,
            'reference_rows': [reference['row']] if not errors else []}
