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
