"""
What happens to a website order after its payment is taken (CAPTURED). No money moves here.

  Delivery:    CAPTURED -> DISPATCHED (sent, with a tracking number if it has one). That's the end for us:
               we don't hear when it arrives.
  Collection:  CAPTURED -> READY_FOR_COLLECTION -> COMPLETED (collected). A customer who turns up before
               it's marked ready can be marked collected straight from CAPTURED.

Each step is recorded in the order's history with who did it. Dispatching and marking ready email the
customer (result.email); marking collected doesn't. Repeating a step that's already been done is harmless.
"""

import re
from typing import Optional

from sqlalchemy.orm import Session

from database.models import DeliveryService, Fulfilment, OrderStatus
from live import announce
from shop_payments import PaymentProblem, Result, _locked_order, _record

SERVICE_NAMES = {
    DeliveryService.LOCAL: "our local delivery",
    DeliveryService.FIRST_CLASS: "Royal Mail 1st Class",
    DeliveryService.SECOND_CLASS: "Royal Mail 2nd Class",
    DeliveryService.SECOND_CLASS_SIGNED: "Royal Mail 2nd Class Signed For",
}


def dispatch(db_session: Session, order_id: int, actor: str, tracking_number: Optional[str] = None) -> Result:
    """Mark a delivery order as sent. The tracking number is ignored for our own local delivery."""
    order = _locked_order(db_session, order_id)
    if order.fulfilment != Fulfilment.DELIVERY:
        raise PaymentProblem(409, "This order is being collected, so it can't be sent. Mark it ready for collection instead.")
    if order.status == OrderStatus.DISPATCHED:
        return Result(order)
    _require_paid(order, "sent")

    tracking = None
    if order.delivery_service != DeliveryService.LOCAL and tracking_number:
        tracking = re.sub(r"\s+", "", tracking_number).upper() or None
    order.status = OrderStatus.DISPATCHED
    order.tracking_number = tracking
    note = f"Sent by {SERVICE_NAMES.get(order.delivery_service, 'delivery')}."
    if tracking:
        note += f" Tracking number {tracking}."
    elif order.delivery_service in (DeliveryService.FIRST_CLASS, DeliveryService.SECOND_CLASS_SIGNED, DeliveryService.SECOND_CLASS):
        note += " No tracking number given."
    _record(order, OrderStatus.DISPATCHED, actor, note)
    db_session.commit()
    announce("orders")
    return Result(order, email=True)


def ready(db_session: Session, order_id: int, actor: str) -> Result:
    """Mark a collection order as ready to collect."""
    order = _locked_order(db_session, order_id)
    _require_collection(order)
    if order.status in (OrderStatus.READY_FOR_COLLECTION, OrderStatus.COMPLETED):
        return Result(order)
    _require_paid(order, "marked ready")
    order.status = OrderStatus.READY_FOR_COLLECTION
    _record(order, OrderStatus.READY_FOR_COLLECTION, actor, f"Ready to collect from {order.branch.value.title()}.")
    db_session.commit()
    announce("orders")
    return Result(order, email=True)


def collected(db_session: Session, order_id: int, actor: str) -> Result:
    """Mark a collection order as collected. That finishes it."""
    order = _locked_order(db_session, order_id)
    _require_collection(order)
    if order.status == OrderStatus.COMPLETED:
        return Result(order)
    if order.status not in (OrderStatus.CAPTURED, OrderStatus.READY_FOR_COLLECTION):
        _require_paid(order, "marked collected")
    order.status = OrderStatus.COMPLETED
    _record(order, OrderStatus.COMPLETED, actor, "Collected by the customer.")
    db_session.commit()
    announce("orders")
    return Result(order)


def _require_collection(order) -> None:
    if order.fulfilment != Fulfilment.COLLECTION:
        raise PaymentProblem(409, "This order is being delivered, so it can't be collected. Mark it as sent instead.")


def _require_paid(order, step: str) -> None:
    if order.status == OrderStatus.AUTHORISED:
        raise PaymentProblem(409, f"Complete the order and take the payment before it's {step}.")
    if order.status != OrderStatus.CAPTURED:
        raise PaymentProblem(409, f"This order is {order.status.value.lower().replace('_', ' ')}, so it can't be {step}.")
