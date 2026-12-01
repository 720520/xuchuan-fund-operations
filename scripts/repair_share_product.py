"""Preview or apply an evidence-backed single-share product repair.

Run with PYTHONPATH=backend; DATABASE_URL selects the database. Without --apply,
all work rolls back. Back up the database before an authorized apply.
"""
import argparse
import json
from app.config import Settings
from app.db import connect
from app.product_share_repair import repair_share_product


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',required=True);p.add_argument('--target',required=True)
    p.add_argument('--reason',required=True);p.add_argument('--apply',action='store_true')
    args=p.parse_args()
    engine,factory=connect(Settings().database_url)
    with factory() as db:
        result=repair_share_product(db,args.source,args.target,args.reason,apply=args.apply)
        if args.apply:db.commit()
        else:db.rollback()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    engine.dispose()


if __name__=='__main__':main()
