"""Read-only, permission-scoped, same-day holdings for the manager homepage."""
from datetime import date

from fastapi import Depends, HTTPException
from sqlalchemy import func, select

from .models import Product, ProductGrant, ValuationSelection, ValuationSnapshot
from .security import rights


def register_holdings_overview_routes(app, db, user):
    @app.get('/api/managers/{manager_id}/holdings-overview')
    def overview(manager_id: str, valuation_date: date | None = None,
                 actor=Depends(user), session=Depends(db, scope='function')):
        permissions = rights(session, actor, manager_id)
        if not permissions['read']:
            raise HTTPException(403, '没有该牌照的查看权限')
        query = select(Product).where(Product.manager_id == manager_id,
                                      Product.lifecycle_status == 'active')
        if not permissions['all_products']:
            query = query.where(Product.id.in_(select(ProductGrant.product_id).where(
                ProductGrant.user_id == actor.id)))
        products = list(session.scalars(query.order_by(Product.code, Product.id)))
        ids = [p.id for p in products]
        # Include unresolved selections when choosing the latest date: never
        # silently fall back to an older good date and conceal a new conflict.
        day = valuation_date.isoformat() if valuation_date else session.scalar(
            select(func.max(ValuationSelection.valuation_date)).where(
                ValuationSelection.manager_id == manager_id,
                ValuationSelection.product_id.in_(ids)))
        selections = {s.product_id: s for s in session.scalars(
            select(ValuationSelection).where(ValuationSelection.manager_id == manager_id,
                ValuationSelection.product_id.in_(ids), ValuationSelection.valuation_date == day))} if day else {}
        snapshot_ids = [s.snapshot_id for s in selections.values()
                        if s.status == 'ready' and s.snapshot_id]
        snapshots = {s.id: s for s in session.scalars(select(ValuationSnapshot).where(
            ValuationSnapshot.id.in_(snapshot_ids), ValuationSnapshot.manager_id == manager_id,
            ValuationSnapshot.product_id.in_(ids), ValuationSnapshot.valuation_date == day,
            ValuationSnapshot.valid.is_(True)))} if snapshot_ids else {}
        items = []
        for p in products:
            selection = selections.get(p.id)
            snapshot = snapshots.get(selection.snapshot_id) if selection else None
            status = selection.status if selection else 'missing'
            payload = None
            if snapshot and snapshot.product_id == p.id:
                payload = {'id': snapshot.id, 'date': day,
                    'summary': snapshot.payload['summary'],
                    'holdings': snapshot.payload['holdings'],
                    'accounts': [a for a in snapshot.payload['accounts']
                                 if a['level'] == 1 and a['code'] in {'1002', '1021', '1031'}]}
            elif status == 'ready':
                status = 'needs_review'
            items.append({'id': p.id, 'code': p.code, 'name': p.name,
                          'currency': p.currency, 'status': status, 'snapshot': payload})
        return {'date': day, 'scope': 'manager' if permissions['all_products'] else 'authorized_products',
                'products': items}
