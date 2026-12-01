"""申万人民币单产品账表；保留原科目和辅助估值行，不重复计入持仓。"""
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

HEADER = ['科目代码','科目名称','数量','单位成本','成本','成本占净值(%)','市价','市值','市值占净值(%)','估值增值','停牌信息','成本（原币）','市值（原币）','估值增值（原币）']


def normalize(filename, rows, header):
    top = [str(c or '').strip() for r in rows[:header] for c in r if str(c or '').strip()]
    signatures = [m for t in top if (m := re.fullmatch(r'申万宏源证券有限公司___(.+)___专用表', t))]
    if len(signatures) != 1 or top.count('估值表') != 1:
        raise ValueError('申万估值表托管机构或产品标题不唯一')
    name = signatures[0][1]
    dates = [t.removeprefix('估值日期：') for t in top if t.startswith('估值日期：')]
    if len(dates) != 1:
        raise ValueError('申万估值日期不唯一')
    day = date.fromisoformat(dates[0]).isoformat()
    if Path(filename).stem != f'{name}{day}资产估值表':
        raise ValueError('申万附件名称与表内产品或日期不一致')
    if top.count('单位:元') != 1:
        raise ValueError('申万估值表计价单位尚未适配')
    from .valuation_parser import decimal
    navs = [t.removeprefix('单位净值：') for t in top if t.startswith('单位净值：')]
    summary_navs = [r[1] for r in rows[header+1:] if r[0] == '基金单位净值：']
    if len(navs) != 1 or len(summary_navs) != 1 or decimal(navs[0]) != decimal(summary_navs[0]):
        raise ValueError('申万标题单位净值与汇总不一致')
    labels = {'资产类合计:':'资产合计', '负债类合计:':'负债合计', '基金资产净值:':'资产净值',
              '基金单位净值：':'今日单位净值', '累计单位净值:':'累计单位净值', '净值日增长率(%):':'日净值增长率'}
    mapping = {0:0,1:1,4:2,5:3,7:4,8:5,9:6,11:7,12:8,14:9,15:10}
    normalized = [list(r) for r in rows]
    for i in range(header+1, len(rows)):
        old = rows[i]; new = [None]*17
        for dest, src in mapping.items():
            if src < len(old): new[dest] = old[src]
        label = str(new[0] or '').strip()
        if re.match(r'\d{4}', label):
            if not re.fullmatch(r'\d{4}[A-Za-z0-9]*', label) or len(label) not in {4,6,8} and len(label) <= 8:
                raise ValueError('申万科目编码尚未适配：'+label)
            # 4/2/2 segments followed by a variable-length security/contract code.
            new[0] = '.'.join(filter(None, [label[:4], label[4:6], label[6:8], label[8:]]))
            new[2] = 'CNY'
            for local, foreign in ((4,11),(7,12),(9,13)):
                if decimal(old[local]) != decimal(old[foreign]):
                    raise ValueError('申万本币与原币金额不同，外币模板尚未适配')
        elif label in labels:
            new[0] = labels[label]
        elif re.match(r'(?:实收资本|基金资产净值|基金单位净值|累计单位净值)[:：].+', label):
            raise ValueError('申万分类份额标签尚未适配，请核对类别代码')
        for col in (8,12):
            if new[col] not in (None,'','-','--'):
                new[col] = str(new[col]).strip().removesuffix('%')+'%'
        if new[0] == '日净值增长率' and new[1] not in (None,''):
            new[1] = str(new[1]).strip().removesuffix('%')+'%'
        normalized[i] = new
    # This source has no registration code. The importer must resolve its exact
    # name uniquely inside the document's manager, never invent a product code.
    return normalized, header, None, name, day, 'swhy-ledger:1'


def validate_derivatives(accounts):
    from .valuation_parser import decimal, derivative_direction, TOLERANCE
    index = {a['code']: a for a in accounts}
    errors = []
    def equal(a, field, expected, reason):
        actual = decimal(a[field])
        if actual is None or expected is None or abs(actual-expected) > TOLERANCE:
            errors.append({'code':a['code'], 'row':a['row'], 'reason':reason})
    for a in accounts:
        if a['code'].startswith('3102.') and a['level'] >= 3:
            segment = a['code'].split('.')[2]
            a['ledger_role'] = {'01':'position', '02':'offset', '99':'valuation_reference'}.get(segment, 'unknown')
    for group in (a for a in accounts if a['code'].startswith('3102.') and a['level'] == 2):
        base = group['code']
        option = '期权' in group['name']
        expected = {'01','99'} if option else {'01','02','99'}
        children = {a['code'].split('.')[2]:a for a in accounts if a['code'].startswith(base+'.') and a['level']==3}
        if set(children) != expected or derivative_direction(group['name']) is None:
            errors.append({'code':base,'row':group['row'],'reason':'衍生品分组或方向尚未适配'})
            continue
        if '估值增值' not in children['99']['name'] or (not option and '冲销' not in children['02']['name']):
            errors.append({'code':base,'row':group['row'],'reason':'衍生品辅助科目含义不符'})
        leaves = {kind:{a['code'].split('.')[3]:a for a in accounts if a['code'].startswith(base+'.'+kind+'.')}
                  for kind in expected}
        missing_reference = set(leaves['01']) - set(leaves['99'])
        if (not leaves['01'] or set(leaves['99']) - set(leaves['01'])
                or any(decimal(leaves['01'][k]['valuation_gain']) != 0 for k in missing_reference)
                or (not option and set(leaves['02']) != set(leaves['01']))):
            errors.append({'code':base,'row':group['row'],'reason':'持仓与冲销/估值增值合约未一一对应'})
            continue
        for key in [None, *leaves['01']]:
            parts = children if key is None else {k:leaves[k].get(key) for k in expected}
            position, reference = parts['01'], parts['99']
            cost, mv, gain = (decimal(position[f]) for f in ('cost','market_value','valuation_gain'))
            equal(position,'valuation_gain',mv-cost if mv is not None and cost is not None else None,'市值减成本与估值增值不符')
            if reference is not None:
                for f in ('cost','market_value'): equal(reference,f,gain,'辅助估值增值与持仓不符')
                for f in ('quantity','valuation_gain'): equal(reference,f,Decimal(0),'辅助估值行不应产生数量或新增损益')
            if not option:
                for f in ('cost','market_value'): equal(parts['02'],f,-cost if cost is not None else None,'冲销金额与初始成本不符')
                for f in ('quantity','valuation_gain'): equal(parts['02'],f,Decimal(0),'冲销行不应产生数量或损益')
        # Quantities are not netted by direction; all original signs are retained.
        equal(group,'quantity',sum((decimal(a['quantity']) or Decimal(0) for a in leaves['01'].values()),Decimal(0)), '分组数量与合约数量不符')
    return {'key':'swhy_derivatives','label':'申万持仓、冲销及辅助估值逐合约核对',
            'status':'failed' if errors else 'passed','errors':errors}
