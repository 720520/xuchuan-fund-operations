"""Read-only, scoped first-stage report inventory. Never imports app/database writers."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PRODUCTS = [
    ("SVH342", "天乙1号", "B类", "2022-04-11", "南华商品"),
    ("SBBA95", "天乙2号", "B类", "2025-07-14", "南华商品"),
    ("SAVH33", "牡丹", "B类", "2025-06-16", "南华商品"),
    ("SAYW68", "全球易一号", "B类", "2025-05-19", "沪深300"),
    ("SAYB79", "美提斯2号", "B类", "2025-06-26", "南华商品"),
    ("SBPA11", "漫衍", "C类", "2026-01-15", "米筐小市值"),
    ("SBNQ36", "翔元1号", None, "2026-01-16", None),
]


def run(database: Path, archive: Path, output: Path, cutoff: str) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    result = {"checked_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
              "database": str(database.resolve()), "mode": "read_only_transaction",
              "sample_cutoff": cutoff, "products": [], "limits": [
                  "有效指针的数量与起止日不等于历史完整、收益口径已核定或可正式出报。",
                  "原件按产品关联、分类及文件名检索；不等于全文OCR或全部邮件人工审核。",
                  "样例份额、成立日期和基准仅为用户图片中的待核定线索。",
                  "未连接托管机构或外部行情源，未改写业务数据库。"]}
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    result["dedicated_return_tables"] = [t for t in tables if any(
        k in t for k in ("benchmark", "distribution", "total_return", "report_series"))]
    managers = set()
    for code, short, expected_share, pictured_inception, benchmark in PRODUCTS:
        matches = list(db.execute("SELECT * FROM products WHERE code=? AND lifecycle_status='active'", (code,)))
        if len(matches) != 1:
            raise ValueError(f"{code}: expected exactly one active product; found {len(matches)}")
        p = matches[0]
        managers.add(p["manager_id"])
        item = {"id": p["id"], "manager_id": p["manager_id"], "code": code, "name": p["name"],
                "short_name": short, "sample_share": expected_share, "sample_inception": pictured_inception,
                "sample_benchmark": benchmark,
                "master_fields": {k: p[k] for k in ("established_on", "strategy", "custodian_name")},
                "shares": [], "gaps": []}
        for s in db.execute("SELECT * FROM share_classes WHERE product_id=? ORDER BY name", (p["id"],)):
            points = list(db.execute("""SELECT n.id,n.valuation_date,n.unit_nav,n.accumulated_nav,
                n.document_id,n.source,n.validation,e.reversal,e.revision
                FROM effective_nav e JOIN nav_records n ON n.id=e.record_id
                WHERE e.share_id=? AND e.manager_id=? ORDER BY n.valuation_date""", (s["id"], p["manager_id"])))
            at_cutoff = [r for r in points if r["valuation_date"] <= cutoff]
            last = at_cutoff[-1] if at_cutoff else None
            share = {"id": s["id"], "name": s["name"], "point_count": len(points),
                     "first_date": points[0]["valuation_date"] if points else None,
                     "latest_date": points[-1]["valuation_date"] if points else None,
                     "cutoff_point_count": len(at_cutoff), "missing_accumulated": sum(r["accumulated_nav"] is None for r in points),
                     "reversed_points": sum(bool(r["reversal"]) for r in points),
                     "validation_flagged_points": sum(bool(json.loads(r["validation"] or "[]")) for r in points),
                     "sample_point": dict(last) if last else None}
            if last:
                sources = set(r[0] for r in db.execute("SELECT document_id FROM nav_sources WHERE record_id=?", (last["id"],)))
                if last["document_id"]:
                    sources.add(last["document_id"])
                share["sample_evidence"] = []
                for document_id in sorted(sources):
                    d = db.execute("SELECT id,filename,storage_key,sha256 FROM documents WHERE id=? AND manager_id=?", (document_id, p["manager_id"])).fetchone()
                    if not d:
                        continue
                    path = (archive / d["storage_key"]).resolve()
                    if not path.is_relative_to(archive.resolve()):
                        raise ValueError("archive path escaped")
                    share["sample_evidence"].append({"document_id": d["id"], "filename": d["filename"],
                        "exists": path.is_file(), "sha256_matches": path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == d["sha256"]})
            item["shares"].append(share)
        item["rule_version_count"] = db.execute("SELECT count(*) FROM product_operation_rule_versions WHERE product_id=?", (p["id"],)).fetchone()[0]
        item["open_nav_issues"] = [dict(r) for r in db.execute("""SELECT kind,count(*) count FROM exception_tasks
            WHERE product_id=? AND status!='resolved' AND (share_id IS NOT NULL OR kind IN ('nav_conflict','validation')) GROUP BY kind""", (p["id"],))]
        linked = list(db.execute("""SELECT DISTINCT d.id,d.filename,m.category,m.material_type
            FROM documents d LEFT JOIN document_materials m ON m.document_id=d.id
            WHERE d.manager_id=? AND (d.product_id=? OR d.id IN (
              SELECT document_id FROM document_material_products WHERE product_id=?
              UNION SELECT mv.document_id FROM material_versions mv JOIN material_scopes ms
                ON ms.logical_material_id=mv.logical_material_id WHERE ms.scope_type='product' AND ms.scope_id=?))""",
            (p["manager_id"], p["id"], p["id"], p["id"])))
        item["linked_document_count"] = len(linked)
        item["classified_candidates"] = [dict(r) for r in linked if
            r["material_type"] in ("fund_contract", "dividend_notice", "periodic_report") or
            any(w in r["filename"] for w in ("分红", "合同", "拆分", "复权", "周报"))]
        chosen = next((s for s in item["shares"] if s["name"] == expected_share), None)
        if not expected_share:
            item["gaps"].append("样例未明确份额，须核定报告份额。")
        elif chosen is None:
            item["gaps"].append(f"样例为{expected_share}，库中未找到对应份额；不能自动以总份额替代。")
        elif chosen["first_date"] and chosen["first_date"] > pictured_inception:
            item["gaps"].append(f"{expected_share}首点{chosen['first_date']}晚于图片成立日；需核对份额实际设立日及成立以来历史。")
        for share in item["shares"]:
            if share["first_date"] and share["first_date"] < pictured_inception:
                item["gaps"].append(f"{share['name']}首点{share['first_date']}早于图片成立日{pictured_inception}，需核定成立基点。")
        missing = [label for field, label in [("established_on", "成立日期"), ("strategy", "策略"), ("custodian_name", "托管机构")] if not item["master_fields"][field]]
        if missing:
            item["gaps"].append("、".join(missing) + "主档字段未填，需核定补齐。")
        if not item["rule_version_count"]:
            item["gaps"].append("产品运营规则版本未建立。")
        item["gaps"].append("收益/分红事件覆盖与基准序列尚未核定；样例图片不足以支撑自动计算。")
        result["products"].append(item)
    if len(managers) != 1:
        raise ValueError("inventory spans managers; refine scope")
    manager = next(iter(managers))
    candidates = list(db.execute("""SELECT d.id,d.filename,d.product_id,m.material_type
        FROM documents d LEFT JOIN document_materials m ON m.document_id=d.id
        WHERE d.manager_id=? AND (d.filename LIKE '%分红%' OR d.filename LIKE '%拆分%'
        OR d.filename LIKE '%复权%' OR d.filename LIKE '%南华%' OR d.filename LIKE '%沪深300%'
        OR d.filename LIKE '%米筐%' OR d.filename LIKE '%合同%')""", (manager,)))
    result["manager_filename_candidates"] = [dict(r) for r in candidates]
    contract = Path('/home/yuan/文档/xwechat_files/wxid_uyfufflzus7i22_1169/msg/file/2026-09/吉余牡丹私募证券投资基金基金合同（2026-2）-定稿版20260205.docx')
    result["prior_document_reference"] = {"product": "牡丹", "path": str(contract), "exists": contract.is_file(),
        "note": "依据项目历史合同差距分析定位，仅核验文件存在；未重新核定合同条款。"}
    db.rollback()
    db.close()
    (output / "数据盘点证据.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    lines = ["# 七产品周报数据盘点", "", f"核查时间：{result['checked_at']}；图片样例截止：{cutoff}。", "",
             "本次通过SQLite只读事务查询实际本地业务库。记录数量不代表可正式出报；没有写入或迁移业务数据。", "",
             "## 总览", "", "| 产品 / 代码 | 样例份额（待核定） | 库中份额与历史范围 | 主要缺口 |", "| --- | --- | --- | --- |"]
    for p in result["products"]:
        coverage = "；".join(f"{s['name']} {s['first_date']}—{s['latest_date']}（{s['point_count']}点）" for s in p["shares"])
        lines.append(f"| {p['short_name']} / {p['code']} | {p['sample_share'] or '未明示'} | {coverage} | {' '.join(p['gaps'][:1])} |")
    lines.extend(["", "## 共同缺口与处理顺序", "",
        f"1. 主档有缺项产品{sum(any(not v for v in p['master_fields'].values()) for p in result['products'])}只；未建立运营规则版本产品{sum(not p['rule_version_count'] for p in result['products'])}只。图片中已有线索，可整理预填后核定，不能自动认作合同事实。",
        f"2. 按表名发现的基准/分红/总回报相关表：{', '.join(result['dedicated_return_tables']) or '未发现'}。原件检索按关联、分类和文件名进行，不是全面OCR；不能据此证明产品从未分红。",
        "3. 需区分产品成立日与份额设立日，按表中实际历史范围核查，不得将总份额历史拼接为B/C份额历史。",
        "4. 若样例份额未找到，先核定映射或补对应份额净值，禁止靠数值相近推断。",
        "5. 各产品最新净值见上表，不代表下一应收估值日已齐全。应按各产品应收规则核查；当前样张仅做排版，不宣称本周成品。",
        "6. 样例中牡丹周收益/风险等级、美提斯收益、翔元年化存在冲突，仍待按来源核定。首次优先确定天乙1号和美提斯2号的份额及收益来源。", "",
        "## 可复核的依据", "", "详细产品ID、份额ID、样例日记录ID、指针版本、原件ID、哈希检查和未解决净值事项见同目录《数据盘点证据.json》。"])
    for p in result["products"]:
        checks = [e for s in p["shares"] for e in s.get("sample_evidence", [])]
        lines.extend(["", f"### {p['short_name']}（{p['code']}）", "",
            f"关联档案{p['linked_document_count']}份；合同/分红/周报候选{len(p['classified_candidates'])}份。样例截止点关联原件检查{len(checks)}项，其中哈希匹配{sum(e['sha256_matches'] for e in checks)}项。",
            "未解决净值相关事项：" + ("、".join(f"{x['kind']} {x['count']}项" for x in p['open_nav_issues']) or "本查询未发现") + "。事项需按估值日和适用范围检查，不能仅凭总数决定整产品能否出报。"])
        lines.extend(f"- {g}" for g in p["gaps"])
    lines.extend(["", "## 合同及检索边界", "",
        f"项目旧分析引用的牡丹合同：{'文件仍存在' if contract.is_file() else '当前路径未找到'}。未重新提取或核定条款，是否最新有效版本待确认。",
        f"本管理人按相关文件名找到{len(candidates)}份候选，具体名称与归属见JSON。其他产品合同不得套用；用户提供的8张周报仍可作为文案和版式线索。",
        "本清单反映核查时的本地库与上述检索范围；无外部托管/行情核验，未全面检查归档内容或压缩包内未解析文件。", ""])
    (output / "七产品数据盘点与缺项.md").write_text("\n".join(lines))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cutoff", default="2026-11-27")
    args = parser.parse_args()
    inventory = run(args.database, args.archive, args.output, args.cutoff)
    print(json.dumps({"products": len(inventory['products']), "output": str(args.output),
                      "read_only": True}, ensure_ascii=False))
