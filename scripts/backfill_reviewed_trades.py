"""Rehearse/apply a verified legacy-review manifest. No values are inferred."""
import argparse
import json
from pathlib import Path

from sqlalchemy import text

from app.config import Settings
from app.db import connect
from app.position_trade import backfill_reviewed_trade


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    settings = Settings()
    engine, factory = connect(settings.database_url)
    try:
        with factory() as db:
            try:
                if engine.dialect.name == 'sqlite':
                    db.execute(text('BEGIN IMMEDIATE'))
                results = [dict(change_id=item['change_id'], **backfill_reviewed_trade(db, settings, item))
                           for item in json.loads(args.manifest.read_text())['items']]
                if args.apply:
                    db.commit()
                else:
                    db.rollback()
                print(json.dumps({'applied': args.apply, 'items': results}, ensure_ascii=False, indent=2))
            except BaseException:
                db.rollback()
                raise
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
