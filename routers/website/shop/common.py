"""Shared by the shop routers (and checkout)."""
import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from sqlalchemy import ColumnElement, func, select

from database.models import Products, SaleItems, Sales

PENNY = Decimal("0.01")

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"


def shop_product_filters() -> list[ColumnElement[bool]]:
    """What the website may see: published, real (not WooCommerce demo) products."""
    return [Products.visible.is_(True), Products.demo.is_(False)]


def on_sale_now():
    """Subquery of (product_id, discount): the biggest discount among sales running right now."""
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)  # DATETIME columns are naive UTC
    return (
        select(SaleItems.product_id.label("product_id"), func.max(Sales.discount).label("discount"))
        .join(Sales, Sales.id == SaleItems.sale_id)
        .where(Sales.start_date <= now, Sales.end_date > now)
        .group_by(SaleItems.product_id)
        .subquery()
    )


def discounted(price: Decimal, discount: Optional[Decimal]) -> Decimal:
    """price less a percentage discount, to the penny (half up). The price itself when there's no discount."""
    if not discount:
        return price
    return (price * (100 - discount) / 100).quantize(PENNY, rounding=ROUND_HALF_UP)
