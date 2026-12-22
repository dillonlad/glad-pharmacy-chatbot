"""
The shop's products as staff see them: all of them, including the hidden, discontinued and demo ones the
website leaves out, and marking them in or out of stock. The website's own catalogue is routers/website/shop.
"""
import datetime
from logging import getLogger
from typing import Optional

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.orm import Session, joinedload, selectinload

from database.models import Categories, ProductCategories, Products, StockStatus
from routers.website.shop.common import discounted, on_sale_now

logger = getLogger("fastapi")

PAGE_SIZE = 50
PAST_SALES = 5  # how many ended sales a product's details list
MIN_CODE_DIGITS = 4  # fewer than this would be somewhere in most barcodes

_ROW = (selectinload(Products.images), selectinload(Products.categories).joinedload(Categories.parent))


def _matching(search: str) -> tuple[list, list]:
    """
    Conditions for a search, and what to sort its results by first. Every word has to be in the name, or the
    whole thing is (part of) a barcode or PIP code, typed with or without spaces and leading zeros.
    """
    words = search.split()
    if not words:
        return [], []
    in_name = and_(*(Products.name.contains(word, autoescape=True) for word in words))
    digits = "".join(words)
    code = digits.lstrip("0")
    if not (digits.isascii() and digits.isdigit() and len(digits) >= MIN_CODE_DIGITS and code):
        return [in_name], []
    # Stored codes differ on leading zeros too, as a 12-digit UPC is the same code as 0 and then it.
    exact = or_(*(column.in_([code.zfill(n) for n in range(len(code), 15)]) for column in (Products.pipcode, Products.barcode)))
    found = or_(in_name, Products.pipcode.contains(code), Products.barcode.contains(code))
    return [found], [case((exact, 0), else_=1)]


def _row(product: Products, discount) -> dict:
    return {
        "id": product.id,
        "name": product.name,
        "barcode": product.barcode or None,
        "pipcode": product.pipcode or None,
        "stock": product.stock,
        "visible": product.visible,
        "demo": product.demo,
        "pharmacy_only": product.pharmacy_only,
        "price": product.sale_price,
        "discount_percent": discount,
        "discounted_price": discounted(product.sale_price, discount) if discount else None,
        "image_url": product.images[0].url if product.images else None,
        "categories": [
            {"id": c.id, "name": c.name, "parent_name": c.parent.name if c.parent else None}
            for c in sorted(product.categories, key=lambda c: (c.parent_id is not None, c.sort_order, c.name))
        ],
    }


def list_products(
    db_session: Session, page: int, search: str = "", category_id: Optional[int] = None, uncategorised: bool = False,
) -> dict:
    """
    One page of products by name, all of them unless searched or filtered. An exact barcode or PIP code comes
    first. A department includes its subcategories. A page past the end gives the last one.
    """
    filters, first = _matching(search)
    if uncategorised:
        filters.append(~Products.categories.any())
    elif category_id is not None:
        # Products in a subcategory are linked to its department too.
        filters.append(Products.categories.any(Categories.id == category_id))

    total = db_session.scalar(select(func.count(Products.id)).where(*filters)) or 0
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(page, pages)
    on_sale = on_sale_now()
    rows = db_session.execute(
        select(Products, on_sale.c.discount)
        .outerjoin(on_sale, on_sale.c.product_id == Products.id)
        .where(*filters)
        .order_by(*first, Products.name, Products.id)
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
        .options(*_ROW)
    ).all()
    return {
        "page": page, "pages": pages, "page_size": PAGE_SIZE, "total": total,
        "products": [_row(product, discount) for product, discount in rows],
    }


def product_details(db_session: Session, product_id: int, show_trade_price: bool) -> Optional[dict]:
    """Everything about one product, or None if there isn't one with that id."""
    on_sale = on_sale_now()
    found = db_session.execute(
        select(Products, on_sale.c.discount)
        .outerjoin(on_sale, on_sale.c.product_id == Products.id)
        .where(Products.id == product_id)
        .options(*_ROW, selectinload(Products.tags), selectinload(Products.sales))
    ).first()
    if found is None:
        return None
    product, discount = found

    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)  # DATETIME columns are naive UTC
    current = sorted((s for s in product.sales if s.end_date > now), key=lambda s: s.start_date)
    ended = sorted((s for s in product.sales if s.end_date <= now), key=lambda s: s.end_date, reverse=True)
    return {
        **_row(product, discount),
        "slug": product.slug,
        "on_website": product.visible and not product.demo,
        "description": product.description,
        "trade_price": product.trade_price if show_trade_price else None,
        "vat_rate": product.vat_rate,
        "stock_quantity": product.stock_quantity,
        "max_per_order": product.max_per_order,
        "images": [{"url": image.url, "alt_text": image.alt_text} for image in product.images],
        "tags": [{"name": tag.name, "slug": tag.slug} for tag in sorted(product.tags, key=lambda t: t.name)],
        "sales": [
            {
                "id": s.id, "name": s.name, "discount": s.discount, "start_date": s.start_date, "end_date": s.end_date,
                "running": s.start_date <= now < s.end_date,
            }
            for s in current + ended[:PAST_SALES]
        ],
        "created": product.created,
        "updated": product.updated,
    }


class StockProblem(Exception):
    """Why a product's stock can't be changed, to show staff."""


def set_stock(db_session: Session, product_id: int, stock: StockStatus, actor: str) -> bool:
    """
    Mark a product in or out of stock, which decides at once whether the website sells it. Repeating it is
    harmless. False if there's no such product. A discontinued product stays that way, and one without a price
    can't be put in stock.
    """
    product = db_session.execute(select(Products.stock, Products.sale_price).where(Products.id == product_id)).first()
    if product is None:
        return False
    if product.stock == stock:
        return True
    if product.stock == StockStatus.DISCONTINUED:
        raise StockProblem("This product is discontinued, so its stock can't be changed.")
    if stock == StockStatus.IN_STOCK and product.sale_price <= 0:
        raise StockProblem("This product has no price yet. It needs one before it can go in stock.")
    # Only from the status just checked, in case it changes in between.
    changed = db_session.execute(
        update(Products).where(Products.id == product_id, Products.stock == product.stock).values(stock=stock)
    ).rowcount
    db_session.commit()
    if not changed:
        raise StockProblem("Someone else has just changed this product. Open it again to see how it is now.")
    logger.info("Product %s: %s -> %s by %s", product_id, product.stock.value, stock.value, actor)
    return True


def category_tree(db_session: Session) -> dict:
    """The departments and their subcategories in menu order, with how many products each has."""
    counts = dict(
        db_session.execute(
            select(ProductCategories.category_id, func.count()).group_by(ProductCategories.category_id)
        ).tuples().all()
    )
    departments = db_session.scalars(
        select(Categories)
        .where(Categories.parent_id.is_(None))
        .order_by(Categories.sort_order, Categories.name)
        .options(selectinload(Categories.children))
    )

    def counted(category: Categories) -> dict:
        return {"id": category.id, "name": category.name, "products": counts.get(category.id, 0)}

    return {
        "total": db_session.scalar(select(func.count(Products.id))) or 0,
        "uncategorised": db_session.scalar(select(func.count(Products.id)).where(~Products.categories.any())) or 0,
        "categories": [{**counted(d), "children": [counted(c) for c in d.children]} for d in departments],
    }
