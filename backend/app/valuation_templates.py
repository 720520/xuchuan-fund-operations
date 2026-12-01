"""Verified ledger layouts. Normalize columns in memory, preserving source rows."""
import re
from datetime import date
from pathlib import Path

HTSC_HEADER = ['科目代码','科目名称','币种','汇率','数量','单位成本','成本','','成本占比','行情','市值','','市值占比','估值增值','','停牌信息']
CMS_HEADER = ['科目代码','科目名称','币种','汇率','数量','单位成本','成本-本币','成本占比','行情','市值-本币','市值占比','估值增值-本币','停牌信息','权益信息']
CMS_SECOND = [v.replace('-本币', '') for v in CMS_HEADER]
SWHY_HEADER = ['科目代码','科目名称','数量','单位成本','成本','成本占净值(%)','市价','市值','市值占净值(%)','估值增值','停牌信息']


def matches(row, expected):
    return [v if v is not None else '' for v in row[:len(expected)]] == expected and not any(str(v or '').strip() for v in row[len(expected):])


def ledger_layout(filename, rows):
    header = next((i for i,r in enumerate(rows[:12]) if len(r)>=2 and list(r[:2])==['科目代码','科目名称']),None)
    if header is None or header+2>=len(rows):
        raise ValueError('尚未适配该四级估值表头，请核对托管模板')
    titles=[str(r[0]).strip() for r in rows[:header] if r]
    h=rows[header]
    from .valuation_swhy import HEADER as SWHY_FULL_HEADER, normalize as normalize_swhy
    if matches(h, SWHY_FULL_HEADER):
        return normalize_swhy(filename, rows, header)
    from .valuation_ebscn import HEADER as EBSCN_HEADER, normalize as normalize_ebscn
    if matches(h, EBSCN_HEADER):
        return normalize_ebscn(filename,rows,header)
    if matches(h, SWHY_HEADER) and any(t.startswith('申万宏源证券有限公司___') for t in titles):
        labels={str(r[0] or '').strip() for r in rows[header+1:] if r}
        required=['资产合计','负债合计','资产净值','实收资本']
        missing=[label for label in required if label not in labels]
        if missing:
            raise ValueError('估值表缺少必需汇总项：'+'、'.join(missing)+'；请提供完整估值表')
    if matches(h, HTSC_HEADER):
        version='htsc-ledger:1'
        pattern=r'([A-Za-z0-9]+)_(.+)_产品估值表_日报_(\d{8})'
        signature='华泰证券股份有限公司__{}__专用表'
        money_columns=[7,11,14]
        sub=rows[header+1]
    elif matches(h,CMS_HEADER):
        version='cmschina-ledger:1'
        pattern=r'([A-Za-z0-9]+)(.+)委托资产资产估值表(\d{8})'
        signature='招商证券股份有限公司_{}_专用表'
        if not matches(rows[header+1],CMS_SECOND):
            raise ValueError('招商估值表双层表头不一致')
        money_columns=[6,9,11]
        sub=rows[header+2]
    elif len(h)>=17:
        version='citics-ledger:2'
        pattern=r'([A-Za-z0-9]+)_(.+)_资产估值表_(\d{8})(?:_四级)?'
        signature=None
        expected={4:'数量',7:'成本',9:'行情',11:'市值',12:'市值占比',14:'估值增值'}
        if any(h[i]!=v for i,v in expected.items()):
            raise ValueError('估值表金额列与已验证模板不一致，禁止按位置猜测')
        money_columns=[7,11,14]
        sub=rows[header+1]
    else:
        raise ValueError('尚未适配该四级估值表头，请核对托管模板')
    if len(sub)<=max(money_columns) or any(sub[i]!='本币' for i in money_columns):
        raise ValueError('估值表金额列与已验证模板不一致，禁止按位置猜测')
    identities=[m for t in titles if (m:=re.fullmatch(pattern,t))]
    if len(identities)!=1:
        raise ValueError('未能从表内唯一识别产品代码、名称和日期')
    code,name,stamp=identities[0].groups()
    day=date(int(stamp[:4]),int(stamp[4:6]),int(stamp[6:])).isoformat()
    if signature and titles.count(signature.format(name))!=1:
        raise ValueError('估值表内托管机构或产品名称与已验证模板不一致')
    days=[t.replace('日期：','').replace('日期:','') for t in titles if t.startswith(('日期：','日期:'))]
    if days!=[day]:
        raise ValueError('表内标题日期与估值日期不一致')
    if version=='citics-ledger:2':
        file_identity=re.search(r'([A-Za-z0-9]+)_(.+)_资产估值表_(\d{8})',filename)
        if file_identity and file_identity.groups()!=(code,name,stamp):
            raise ValueError('附件名称与表内产品或日期不一致')
    else:
        stem=Path(filename).stem
        file_patterns=[pattern]
        if version=='htsc-ledger:1':
            file_patterns.append(r'华泰证券_估值表_([A-Za-z0-9]+)_(.+)_(\d{8})_四级科目')
        identity=next((m for p in file_patterns if (m:=re.fullmatch(p,stem))),None)
        if not identity or identity.groups()!=(code,name,stamp):
            raise ValueError('附件名称与表内产品或日期不一致')
    if version!='citics-ledger:2':
        # Slots are the canonical CITICS field positions, not source cell addresses.
        mapping={0:0,1:1,2:2,3:3,4:4,5:5,7:6,8:7,9:8,11:9,12:10,14:11,15:12,16:13}
        normalized=[list(r) for r in rows]
        for i in range(header+2,len(rows)):
            old=rows[i]
            if version=='cmschina-ledger:1':
                new=[None]*17
                for dest,src in mapping.items():
                    if src<len(old):new[dest]=old[src]
            else:
                new=list(old)+[None]*max(0,17-len(old))
            label=str(new[0] or '').strip()
            if label=='单位净值':new[0]='今日单位净值'
            elif re.match(r'^[-－—–]{2,}单位净值其中\[', label):
                new[0]=re.sub(r'^[-－—–]{2,}单位净值其中\[', '－－今日单位净值其中[', label, count=1)
            normalized[i]=new
        rows=normalized
    return rows,header,code,name,day,version
