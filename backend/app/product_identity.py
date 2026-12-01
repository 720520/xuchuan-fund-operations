"""Explicit custodian share-code resolution, bounded to a manager and class."""
from .models import Product, ProductCodeAlias, ShareClass


def share_alias(db, manager_id, code, name, share_name):
    alias = db.get(ProductCodeAlias, (manager_id, code)) if code else None
    if not alias:
        return None
    product, share = db.get(Product, alias.product_id), db.get(ShareClass, alias.share_id)
    if name != product.name or share_name != share.name:
        raise ValueError('托管份额代码与已确认产品全称或份额类别不一致，请核对原件')
    return product, share
