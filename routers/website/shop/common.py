"""Shared by the shop routers."""
from sqlalchemy import ColumnElement

from database.models import Products

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"


def shop_product_filters() -> list[ColumnElement[bool]]:
    """What the website may see: published, real (not WooCommerce demo) products."""
    return [Products.visible.is_(True), Products.demo.is_(False)]
