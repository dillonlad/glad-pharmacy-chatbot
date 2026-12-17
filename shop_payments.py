"""
Taking or releasing the PayPal payment on a website order, for staff.

Checkout only holds the customer's money (an authorisation, kept for 29 days). From there:
- capture: the order is packed, so take the payment. AUTHORISED -> CAPTURED.
- void: we can't supply the order, so release the hold. AUTHORISED -> VOIDED. If PayPal had already let
  the hold lapse, EXPIRED. The customer is never charged.

Both lock the order's row, so two people can't act on it at once, and are safe to repeat: a second call
returns the order as it is. What happened goes in the order's history (order_events).

The caller emails the customer when Result.email is set: exactly once, when the order changes state.
"""

from dataclasses import dataclass
from logging import getLogger
from typing import Optional

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from database.models import OrderEvents, OrderItems, Orders, OrderStatus, Products, StockStatus
from routers.website.checkout import paypal

logger = getLogger("fastapi")

PAID = (OrderStatus.CAPTURED, OrderStatus.READY_FOR_COLLECTION, OrderStatus.DISPATCHED, OrderStatus.COMPLETED)
RELEASED = (OrderStatus.VOIDED, OrderStatus.EXPIRED)

# Why staff cancelled, as it reads in the order's history.
REASONS = {
    "out_of_stock": "out of stock",
    "pharmacist_declined": "a pharmacist decided not to supply it",
    "customer_request": "the customer asked",
    "other": "we couldn't supply it",
}

UNREACHABLE = "We couldn't confirm that with PayPal. Try again in a moment: it's safe to repeat."


class PaymentProblem(Exception):
    """Why the payment couldn't be taken or released, as a status code and a message to show staff."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class Result:
    order: Orders
    email: bool = False  # the order has just changed state, so tell the customer
    pending: bool = False  # PayPal is still processing the capture


def capture(db_session: Session, order_id: int, actor: str) -> Result:
    """Take the payment. Raises PaymentProblem."""
    order = _locked_order(db_session, order_id)
    if order.status in PAID:
        return Result(order)
    if order.status != OrderStatus.AUTHORISED:
        raise PaymentProblem(409, f"This order is {order.status.value.lower()}, so its payment can't be taken.")
    if order.requires_approval and not order.approved_at:
        raise PaymentProblem(
            409, "This order has a pharmacy medicine in it. A pharmacist has to approve it before you take the payment.",
        )

    try:
        if order.paypal_capture_id:  # an earlier capture PayPal hadn't finished
            taken = paypal.get_capture(order.paypal_capture_id)
        else:
            taken = _capture_in_paypal(order)
    except (paypal.PayPalError, httpx.HTTPError) as error:
        logger.warning("Order %s: capture not confirmed (%s)", order.id, type(error).__name__)
        raise PaymentProblem(502, UNREACHABLE)

    status = taken.get("status")
    if status in ("DECLINED", "FAILED"):
        order.paypal_capture_id = None
        _record(order, None, actor, "PayPal declined the payment. The customer hasn't been charged.")
        db_session.commit()
        raise PaymentProblem(
            409, "PayPal declined the payment, so the customer hasn't been charged. Don't send the order. "
                 "Try again later, or cancel it.",
        )
    if status == "PENDING":
        if not order.paypal_capture_id:
            order.paypal_capture_id = taken["id"]
            _record(order, None, actor, "Payment requested, but PayPal is still processing it. Don't send the order yet.")
        db_session.commit()
        return Result(order, pending=True)
    if status != "COMPLETED":
        logger.error("Order %s: unexpected capture status %s", order.id, status)
        raise PaymentProblem(502, "PayPal gave an answer we didn't expect. Check this order's payment in PayPal.")

    order.paypal_capture_id = taken["id"]
    order.status = OrderStatus.CAPTURED
    _record(order, OrderStatus.CAPTURED, actor, f"Payment of £{order.total:,.2f} taken.")
    db_session.commit()
    return Result(order, email=True)


def void(db_session: Session, order_id: int, actor: str, reason: str, out_of_stock: list[int]) -> Result:
    """
    Release the payment and cancel the order. Products in `out_of_stock` (on this order) are marked out of
    stock in the shop too. Raises PaymentProblem.
    """
    order = _locked_order(db_session, order_id)
    if order.status in RELEASED:
        return Result(order)
    if order.status in PAID:
        raise PaymentProblem(409, "This order's payment has already been taken, so it needs a refund instead.")
    if order.status != OrderStatus.AUTHORISED:
        raise PaymentProblem(409, f"This order is {order.status.value.lower()}, so there's no payment to release.")
    if order.paypal_capture_id:
        raise PaymentProblem(409, "PayPal is already processing this payment. Wait for it to finish, then refund it.")
    if set(out_of_stock) - {item.item_id for item in order.items}:
        raise PaymentProblem(422, "Some of those products aren't on this order.")

    try:
        released_as = _void_in_paypal(order)
    except (paypal.PayPalError, httpx.HTTPError) as error:
        logger.warning("Order %s: void not confirmed (%s)", order.id, type(error).__name__)
        raise PaymentProblem(502, UNREACHABLE)

    note = f"Order cancelled: {REASONS[reason]}. The customer wasn't charged."
    if out_of_stock:
        db_session.execute(update(Products).where(Products.id.in_(out_of_stock)).values(stock=StockStatus.OUT_OF_STOCK))
        names = ", ".join(item.product.name for item in order.items if item.item_id in out_of_stock)
        note += f" Marked out of stock in the shop: {names}."
    order.status = released_as
    _record(order, released_as, actor, note)
    db_session.commit()
    return Result(order, email=True)


def _locked_order(db_session: Session, order_id: int) -> Orders:
    order = db_session.scalar(
        select(Orders)
        .where(Orders.id == order_id)
        .options(
            selectinload(Orders.items).joinedload(OrderItems.product).selectinload(Products.images),
            selectinload(Orders.events),
        )
        .with_for_update(of=Orders)
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise PaymentProblem(404, "This order doesn't exist.")
    if order.status == OrderStatus.AUTHORISED and not order.paypal_authorization_id:
        raise PaymentProblem(409, "This order has no PayPal payment on it. Check it in PayPal.")
    return order


def _record(order: Orders, status: Optional[OrderStatus], actor: str, note: str) -> None:
    order.events.append(OrderEvents(status=status, actor=actor, note=note))


def _may_have_worked(error: paypal.PayPalError) -> bool:
    """PayPal was down, busy or refused our sign-in, rather than turning down this payment."""
    return error.status >= 500 or error.status in (401, 403, 429)


def _in_paypal(order: Orders) -> tuple[Optional[str], Optional[dict]]:
    """What PayPal says about the order now: its authorisation's status, and its capture if there is one."""
    units = paypal.get_order(order.paypal_order_id).get("purchase_units") or [{}]
    payments = units[0].get("payments") or {}
    authorizations = [a for a in payments.get("authorizations") or [] if a.get("id") == order.paypal_authorization_id]
    captures = [c for c in payments.get("captures") or [] if c.get("status") not in ("DECLINED", "FAILED")]
    return (authorizations[0].get("status") if authorizations else None), (captures[0] if captures else None)


def _capture_in_paypal(order: Orders) -> dict:
    """
    The capture. Its request id only changes once something is recorded on the order, so a retry after a
    timeout gets the first attempt's answer, and a retry after a decline is a real one. PayPal also refuses
    a second capture, because the first is final.
    """
    request_id = f"glad-web-{order.id}-capture-{len(order.events)}"
    try:
        return paypal.capture_authorization(order.paypal_authorization_id, order.total, request_id)
    except paypal.PayPalError as error:
        if _may_have_worked(error):
            raise
        status, existing = _in_paypal(order)
        if existing:
            return existing  # taken before, but we never recorded it
        if status == "EXPIRED":
            raise PaymentProblem(
                409, "PayPal's hold on the money has run out, so it can't be taken. Cancel the order to let the customer know.",
            )
        if status == "VOIDED":
            raise PaymentProblem(
                409, "This payment was released in PayPal, so it can't be taken. Cancel the order to let the customer know.",
            )
        raise PaymentProblem(409, "PayPal wouldn't take this payment, so the customer hasn't been charged. Check it in PayPal.")


def _void_in_paypal(order: Orders) -> OrderStatus:
    """Releases the hold. Returns the status the order should have: EXPIRED if the hold had already run out."""
    try:
        paypal.void_authorization(order.paypal_authorization_id, f"glad-web-{order.id}-void")
        return OrderStatus.VOIDED
    except paypal.PayPalError as error:
        if _may_have_worked(error):
            raise
        status, existing = _in_paypal(order)
        if existing:
            raise PaymentProblem(409, "PayPal has already taken this payment, so it needs a refund instead.")
        if status == "VOIDED":
            return OrderStatus.VOIDED
        if status == "EXPIRED":
            return OrderStatus.EXPIRED
        raise PaymentProblem(409, "PayPal wouldn't release this payment. Check it in PayPal.")
