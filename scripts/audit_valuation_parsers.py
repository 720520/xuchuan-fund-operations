"""Read-only replay of archived valuation originals against stored snapshots."""

import argparse
import hashlib
import io
import json
import sqlite3
from collections import Counter
from pathlib import Path

from openpyxl import load_workbook

from app.parsing import extract_tables
from app.valuation_parser import parse_valuation


def audit(database, storage):
    storage = storage.resolve()
    connection = sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    try:
        originals = connection.execute('''
            SELECT d.id, d.manager_id, d.filename, d.storage_key, d.sha256, v.status AS prior_status,
                   s.payload AS prior_payload, s.valid AS prior_valid
            FROM documents d LEFT JOIN valuation_imports v ON v.document_id=d.id
            LEFT JOIN valuation_snapshots s ON s.id=v.snapshot_id
            WHERE (d.filename LIKE '%估值表%' OR d.filename LIKE '%四级估值%' OR v.document_id IS NOT NULL)
              AND (lower(d.filename) LIKE '%.xlsx' OR lower(d.filename) LIKE '%.xls')
            ORDER BY d.received_at, d.id
        ''').fetchall()
        name_codes = {}
        for manager, name, code in connection.execute("SELECT manager_id,name,code FROM products WHERE lifecycle_status != 'archived'"):
            name_codes.setdefault((manager,name), []).append(code)
    finally:
        connection.close()
    results = []
    for original in originals:
        item = {key: original[key] for key in ('id', 'filename', 'prior_status', 'prior_valid')}
        try:
            path = (storage / original['storage_key']).resolve()
            if storage not in path.parents:
                raise ValueError('原件路径超出归档目录')
            content = path.read_bytes()
            if hashlib.sha256(content).hexdigest() != original['sha256']:
                raise ValueError('原件哈希不一致')
            tables = list(extract_tables(original['filename'], content))
            if original['filename'].lower().endswith('.xlsx'):
                book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
                try:
                    item['dimensions'] = [
                        {'sheet': sheet.title, 'declared_rows': sheet.max_row, 'declared_columns': sheet.max_column,
                         'actual_rows': len(rows), 'actual_columns': max(map(len, rows), default=0)}
                        for sheet, (_, rows) in zip(book, tables)
                    ]
                finally:
                    book.close()
            parsed = parse_valuation(original['filename'], content)
            if parsed['parser_version'] == 'swhy-ledger:1' and parsed['product_code'] is None:
                codes = name_codes.get((original['manager_id'],parsed['product_name']), [])
                if len(codes) != 1:
                    raise ValueError('申万产品全称未能在本牌照唯一匹配')
                parsed['product_code'] = codes[0]
            item.update(product_code=parsed['product_code'], product_name=parsed['product_name'],
                        valuation_date=parsed['valuation_date'], parser_version=parsed['parser_version'],
                        account_count=len(parsed['accounts']), holding_count=len(parsed['holdings']),
                        class_count=len(parsed['classes']),
                        failed_checks=[check for check in parsed['checks'] if check['status'] == 'failed'])
            item['status'] = 'check_failed' if item['failed_checks'] else 'passed'
            if original['prior_payload']:
                prior = json.loads(original['prior_payload'])
                item['changed_fields'] = [key for key in (
                    'product_code', 'product_name', 'valuation_date', 'summary', 'accounts', 'holdings', 'classes'
                ) if parsed[key] != prior.get(key)]
                item['fingerprint_changed'] = parsed['fingerprint'] != prior.get('fingerprint')
        except Exception as exc:
            item.update(status='error', error=str(exc))
        results.append(item)
    return {'count': len(results), 'statuses': dict(Counter(item['status'] for item in results)),
            'errors': dict(Counter(item['error'] for item in results if 'error' in item)), 'documents': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=Path('runtime/development.db'))
    parser.add_argument('--storage', type=Path, default=Path('runtime/archive'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.database, args.storage)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'documents'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
