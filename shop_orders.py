"""
Orders from the website shop (the orders table) for the staff dashboard. Read only:
shop_payments.py takes or releases their payments.

Orders from the old WooCommerce shop are separate: see WoocommerceManager.
"""

from datetime import timedelta
from typing import Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from database.models import DashboardUsersV2, OrderEvents, OrderItems, Orders, OrderStatus, Products
from shop_charges import charge_for

# The dashboard's three lists. PENDING and CANCELLED are in none of them: those are checkouts the
# customer never paid for, so there's nothing for staff to do. In progress: paid for, to be sent or
# collected. Sending is the last step for a delivery (we don't hear when it arrives), so DISPATCHED is
# finished (shop_fulfilment.py).
VIEWS = {
    "new": (OrderStatus.AUTHORISED,),
    "progress": (OrderStatus.CAPTURED, OrderStatus.READY_FOR_COLLECTION),
    "finished": (OrderStatus.DISPATCHED, OrderStatus.COMPLETED, OrderStatus.VOIDED, OrderStatus.REFUNDED, OrderStatus.EXPIRED),
}
LIMIT = 100  # the most orders sent at once
PAGE_SIZE = 25  # for every order, where there's paging
HOLD = timedelta(days=29)  # how long PayPal keeps an authorisation
ACTORS = {"customer": "Customer", "paypal": "PayPal", "system": "Automatic"}  # anyone else is staff


def count_new(db_session: Session) -> int:
    return db_session.scalar(select(func.count(Orders.id)).where(Orders.status.in_(VIEWS["new"]))) or 0


def count_views(db_session: Session) -> dict[str, int]:
    by_status = dict(db_session.execute(select(Orders.status, func.count(Orders.id)).group_by(Orders.status)).all())
    return {view: sum(by_status.get(status, 0) for status in statuses) for view, statuses in VIEWS.items()}


def list_orders(db_session: Session, view: str) -> list[dict]:
    """One view's orders with everything staff need to pack them. Oldest first, except finished ones."""
    newest_first = view == "finished"
    orders = db_session.scalars(
        select(Orders)
        .where(Orders.status.in_(VIEWS[view]))
        .order_by(*((Orders.created.desc(), Orders.id.desc()) if newest_first else (Orders.created, Orders.id)))
        .limit(LIMIT)
        .options(*_DETAILS)
    )
    return [order_out(order) for order in orders]


def search_orders(db_session: Session, page: int, search: str = "") -> dict:
    """
    One page of every order, whatever its status (including checkouts that were never paid for), newest
    first. `search` matches part of a customer's name, a product's name or its barcode, or an order number. A
    number on its own only looks at order numbers and barcodes: "12" would be in half the product names.
    A page past the end gives the last one.
    """
    matches = _matching(search)
    total = db_session.scalar(select(func.count(Orders.id)).where(*matches)) or 0
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(page, pages)
    number = _order_number(search)
    orders = db_session.scalars(
        select(Orders)
        .where(*matches)
        # The order with exactly that number comes first, ahead of barcodes containing it.
        .order_by(*([(Orders.id == number).desc()] if number else []), Orders.created.desc(), Orders.id.desc())
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
        .options(*_DETAILS)
    )
    return {"page": page, "pages": pages, "page_size": PAGE_SIZE, "total": total, "orders": [order_out(o) for o in orders]}


# What order_out needs loaded.
_DETAILS = (
    selectinload(Orders.items).joinedload(OrderItems.product).selectinload(Products.images),
    selectinload(Orders.events),
    selectinload(Orders.coupons),
)


def _order_number(search: str) -> Optional[int]:
    """The order number typed, with or without a #, or None. Longer numbers are barcodes."""
    digits = search.strip().removeprefix("#").strip()
    return int(digits) if digits.isascii() and digits.isdigit() and len(digits) < 10 else None


def _matching(search: str) -> list:
    words = search.split()
    if not words:
        return []

    def has_every_word(column):
        return and_(*(column.contains(word, autoescape=True) for word in words))

    def has_product(condition):
        return Orders.items.any(OrderItems.product.has(condition))

    digits = search.replace(" ", "").removeprefix("#")
    if not (digits.isascii() and digits.isdigit()):
        return [or_(has_every_word(Orders.name), has_every_word(Orders.shipping_name), has_product(has_every_word(Products.name)))]

    found = [Orders.id == (_order_number(search) or 0)]
    barcode = digits.lstrip("0")  # scanners differ on a leading 0
    if len(barcode) >= 4:
        found.append(has_product(Products.barcode.contains(barcode)))
    return [or_(*found)]


def order_history(db_session: Session, order_id: int) -> Optional[list[dict]]:
    """Everything that's happened to an order, newest first, or None if it doesn't exist."""
    if db_session.get(Orders, order_id) is None:
        return None
    rows = db_session.execute(
        select(OrderEvents, DashboardUsersV2.full_name)
        .outerjoin(DashboardUsersV2, DashboardUsersV2.sub == OrderEvents.actor)
        .where(OrderEvents.order_id == order_id)
        .order_by(OrderEvents.created.desc(), OrderEvents.id.desc())
    )
    return [
        {
            "id": event.id,
            "status": event.status,
            "note": event.note,
            "actor_name": ACTORS.get(event.actor) or name or "Unknown staff member",
            "created": event.created,
        }
        for event, name in rows
    ]


def _address(order: Orders, prefix: str, name: str) -> list[str]:
    """The address as lines to show, without blanks or a town repeated as the city."""
    lines = [getattr(order, name)]
    lines += [getattr(order, f"{prefix}{part}") for part in ("address_line_1", "address_line_2", "town", "city", "postcode")]
    shown = []
    for line in lines:
        if line and line not in shown:
            shown.append(line)
    return shown


# The payment's been taken (and maybe refunded since).
TAKEN = (
    OrderStatus.CAPTURED, OrderStatus.READY_FOR_COLLECTION, OrderStatus.DISPATCHED, OrderStatus.COMPLETED,
    OrderStatus.REFUNDED,
)


def order_out(order: Orders) -> dict:
    """An order as the dashboard shows it. Its items, products, images, events and coupons must be loaded."""
    held_from = next((event.created for event in order.events if event.status == OrderStatus.AUTHORISED), None)
    return {
        **{field: getattr(order, field) for field in (
            "id", "name", "email", "phone", "status", "fulfilment", "delivery_service", "branch", "tracking_number",
            "requires_approval", "approved_at", "subtotal", "discount", "delivery_charge", "total", "created",
        )},
        "coupons": [
            {"code": c.code, "discount_percent": c.discount_percent, "discount_amount": c.discount_amount}
            for c in order.coupons
        ],
        "amount_taken": charge_for(order).total if order.status in TAKEN else None,
        "paypal_reference": order.paypal_capture_id or order.paypal_authorization_id,
        "hold_expires": held_from + HOLD if held_from and order.status == OrderStatus.AUTHORISED else None,
        "shipping_address": _address(order, "", "shipping_name") if order.postcode else [],
        "billing_address": _address(order, "billing_", "billing_name") if order.billing_postcode else [],
        "items": [
            {
                "product_id": item.item_id,
                "name": item.product.name,
                "pipcode": item.product.pipcode,
                "barcode": item.product.barcode,
                "pharmacy_only": item.product.pharmacy_only,
                "image_url": item.product.images[0].url if item.product.images else None,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "line_total": item.unit_price * item.quantity,
                "fulfilled": item.fulfilled,
            }
            for item in sorted(order.items, key=lambda item: item.product.name.lower())
        ],
    }
