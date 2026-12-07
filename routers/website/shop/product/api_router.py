"""
Read-only product catalogue for the website shop: GET /website/shop/product[...]

Only products that are published (visible) and real (not WooCommerce demo content) are ever
returned. trade_price and stock_quantity stay internal.
"""
import datetime
import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from database import get_db
from database.models import Categories, Products, SaleItems, Sales, Tags
from routers.website.shop.common import SLUG_PATTERN, shop_product_filters
from routers.website.shop.product.data_structures import (
    MAX_PAGE_SIZE,
    CategoryRefOut,
    ImageOut,
    ProductOut,
    ProductPageOut,
    ProductSort,
    ProductSummaryOut,
    TagRefOut,
)

router = APIRouter(prefix="/product")

PENNY = Decimal("0.01")


def _on_sale_now():
    """Subquery of (product_id, discount): the biggest discount among sales running right now."""
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)  # DATETIME columns are naive UTC
    return (
        select(SaleItems.product_id.label("product_id"), func.max(Sales.discount).label("discount"))
        .join(Sales, Sales.id == SaleItems.sale_id)
        .where(Sales.start_date <= now, Sales.end_date > now)
        .group_by(SaleItems.product_id)
        .subquery()
    )


def _price_fields(product: Products, discount: Optional[Decimal]) -> dict:
    if not discount:
        return {"price": product.sale_price}
    discounted = (product.sale_price * (100 - discount) / 100).quantize(PENNY, rounding=ROUND_HALF_UP)
    return {"price": product.sale_price, "discounted_price": discounted, "discount_percent": discount}


def _summary(product: Products, discount: Optional[Decimal]) -> dict:
    return {
        "id": product.id,
        "name": product.name,
        "slug": product.slug,
        "stock": product.stock,
        "pharmacy_only": product.pharmacy_only,
        "max_per_order": product.max_per_order,
        "image_url": product.images[0].url if product.images else None,
        **_price_fields(product, discount),
    }


@router.get("", response_model=ProductPageOut)
def list_products(
    category: Optional[str] = Query(None, max_length=100, pattern=SLUG_PATTERN, description="Category slug; a department includes its subcategories"),
    tag: Optional[str] = Query(None, max_length=100, pattern=SLUG_PATTERN, description="Tag slug"),
    name: Optional[str] = Query(None, min_length=1, max_length=100, description="Words that must all appear in the name, in any order"),
    barcode: Optional[str] = Query(None, pattern=r"^\d{8,14}$", description="Exact barcode (EAN/UPC)"),
    pipcode: Optional[str] = Query(None, pattern=r"^\d{1,7}$", description="Exact PIP code; leading zeros optional"),
    initial: Optional[str] = Query(None, pattern=r"^([A-Za-z]|0-9)$", description="Names starting with this letter, or 0-9 for a digit (A–Z index)"),
    sort: ProductSort = Query(ProductSort.NAME),
    page: int = Query(1, ge=1),
    page_size: int = Query(MAX_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db_session: Session = Depends(get_db),
):
    """
    Lists shop products, at most 30 per page. Filters combine (AND). A page past the end
    returns no items; total and total_pages say how many there are.
    """

    filters = shop_product_filters()
    if category:
        # Products in a subcategory are linked to its department too, so this covers both levels.
        filters.append(Products.categories.any(Categories.slug == category))
    if tag:
        filters.append(Products.tags.any(Tags.slug == tag))
    if name:
        for word in name.split():
            filters.append(Products.name.contains(word, autoescape=True))  # case-insensitive collation
    if barcode:
        filters.append(Products.barcode == barcode)
    if pipcode:
        filters.append(Products.pipcode == pipcode.zfill(7))
    if initial == "0-9":
        filters.append(Products.name.regexp_match("^[0-9]"))
    elif initial:
        filters.append(Products.name.startswith(initial, autoescape=True))  # case-insensitive collation

    total = db_session.scalar(select(func.count(Products.id)).where(*filters))

    on_sale = _on_sale_now()
    current_price = func.coalesce(Products.sale_price * (100 - on_sale.c.discount) / 100, Products.sale_price)
    order_by = {
        ProductSort.NAME: (Products.name.asc(),),
        ProductSort.PRICE_ASC: (current_price.asc(), Products.name.asc()),
        ProductSort.PRICE_DESC: (current_price.desc(), Products.name.asc()),
        ProductSort.NEWEST: (Products.created.desc(),),
    }[sort]

    stmt: Select = (
        select(Products, on_sale.c.discount)
        .outerjoin(on_sale, on_sale.c.product_id == Products.id)
        .where(*filters)
        .order_by(*order_by, Products.id)  # id breaks ties so pages never overlap
        .offset((page - 1) * page_size)
        .limit(page_size)
        .options(selectinload(Products.images))
    )
    rows = db_session.execute(stmt).all()

    return ProductPageOut(
        items=[ProductSummaryOut(**_summary(product, discount)) for product, discount in rows],
        page=page,
        page_size=page_size,
        total=total,
        total_pages=math.ceil(total / page_size),
    )


@router.get("/{slug}", response_model=ProductOut)
def get_product(slug: str, db_session: Session = Depends(get_db)):
    """One product by its URL slug, with all images, categories and tags. 404 if it isn't in the shop."""

    on_sale = _on_sale_now()
    row = db_session.execute(
        select(Products, on_sale.c.discount)
        .outerjoin(on_sale, on_sale.c.product_id == Products.id)
        .where(Products.slug == slug, *shop_product_filters())
        .options(
            selectinload(Products.images),
            selectinload(Products.categories).joinedload(Categories.parent),
            selectinload(Products.tags),
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Product not found.")
    product, discount = row

    # Departments first, then subcategories, each in menu order
    categories = sorted(product.categories, key=lambda c: (c.parent_id is not None, c.sort_order, c.name))
    return ProductOut(
        **_summary(product, discount),
        description=product.description,
        barcode=product.barcode,
        pipcode=product.pipcode,
        images=[ImageOut(url=image.url, alt_text=image.alt_text) for image in product.images],
        categories=[
            CategoryRefOut(name=c.name, slug=c.slug, parent_slug=c.parent.slug if c.parent else None)
            for c in categories
        ],
        tags=[TagRefOut(name=t.name, slug=t.slug) for t in sorted(product.tags, key=lambda t: t.name)],
    )
