"""
What a website order costs the customer, given which of its lines were sent (order_items.fulfilled).

An order's subtotal, discount, delivery_charge and total are fixed at checkout and are what PayPal holds.
When staff take the payment for only some of the items, the customer pays for those alone:
- subtotal: the lines being sent.
- discount: the coupon's share of them. Coupons are a percentage off, so it's the order's discount scaled
  to the smaller subtotal (and it still works if the coupon has since been deleted).
- delivery: unchanged. It was the price the customer agreed to, and it can't go up, because PayPal won't
  take more than it holds.
The result never exceeds the order's total.

Shared by the payment (shop_payments), the dashboard (shop_orders) and the confirmation email, so they
always agree.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from database.models import OrderItems, Orders

CENT = Decimal("0.01")


@dataclass
class Charge:
    sent: list[OrderItems]  # the lines the customer pays for
    missing: list[OrderItems]  # lines we couldn't send: not charged
    subtotal: Decimal
    discount: Decimal
    delivery: Decimal
    total: Decimal

    @property
    def partial(self) -> bool:
        return bool(self.missing)


def charge_for(order: Orders, sent_ids: set[int] | None = None) -> Charge:
    """
    The charge for sending the lines in `sent_ids` (product ids). Without it, the lines marked fulfilled,
    or every line if none are (an order whose payment hasn't been taken yet).
    """
    if sent_ids is None:
        sent_ids = {item.item_id for item in order.items if item.fulfilled} or {item.item_id for item in order.items}
    sent = [item for item in order.items if item.item_id in sent_ids]
    missing = [item for item in order.items if item.item_id not in sent_ids]
    if not missing:
        return Charge(sent, [], order.subtotal, order.discount, order.delivery_charge, order.total)

    subtotal = sum((item.unit_price * item.quantity for item in sent), Decimal("0")).quantize(CENT)
    discount = Decimal("0.00")
    if order.discount and order.subtotal:
        discount = (order.discount * subtotal / order.subtotal).quantize(CENT, rounding=ROUND_HALF_UP)
    total = min(subtotal - discount + order.delivery_charge, order.total)
    return Charge(sent, missing, subtotal, discount, order.delivery_charge, total)
