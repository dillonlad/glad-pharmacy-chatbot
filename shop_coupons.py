"""
The shop's coupons: codes customers type at the checkout for a percentage off their items. Coupons in
database/models.py says when one applies.

The limits are checked when the customer types the code and when they place the order (check_coupon), and the
limits on uses once more when they've paid (use_coupon), which is when the use is counted. So a code left in an
abandoned basket is never used up, and two people can't both have the last use.
"""
import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

import pytz
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models import Coupons, CouponUses, Orders
from routers.website.data_structures import UK_TIMEZONE

PENNY = Decimal("0.01")


class CouponExists(Exception):
    pass


class CouponProblem(Exception):
    """Why a customer can't use a coupon: a short name for the website, and a message to show them."""

    def __init__(self, problem: str, message: str):
        super().__init__(message)
        self.problem = problem
        self.message = message


NOT_FOUND = CouponProblem("not_found", "We don't recognise that code. Check it and try again.")
EXPIRED = CouponProblem("expired", "This code has expired.")
USED_UP = CouponProblem("used_up", "This code has been used as many times as it can be.")
ALREADY_USED = CouponProblem("already_used", "You've already used this code. It works once per customer.")


def _expiry(last_day: Optional[datetime.date]) -> Optional[datetime.datetime]:
    """The midnight that ends a UK day, as the naive UTC the database keeps."""
    if last_day is None:
        return None
    midnight = datetime.datetime.combine(last_day + datetime.timedelta(days=1), datetime.time())
    return UK_TIMEZONE.localize(midnight).astimezone(pytz.utc).replace(tzinfo=None)


def _last_day(expiry: Optional[datetime.datetime]) -> Optional[datetime.date]:
    if expiry is None:
        return None
    last_moment = expiry - datetime.timedelta(microseconds=1)
    return pytz.utc.localize(last_moment).astimezone(UK_TIMEZONE).date()


def _status(coupon: Coupons, uses: int) -> str:
    if not coupon.active:
        return "off"
    if coupon.expiry is not None and coupon.expiry <= datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None):
        return "expired"
    if coupon.max_uses is not None and uses >= coupon.max_uses:
        return "used_up"
    return "active"


def _as_dict(coupon: Coupons, uses: int) -> dict:
    return {
        "id": coupon.id,
        "code": coupon.name,
        "discount": coupon.discount,
        "last_day": _last_day(coupon.expiry),
        "min_spend": coupon.min_spend,
        "max_uses": coupon.max_uses,
        "one_per_customer": coupon.one_per_customer,
        "exclusive": coupon.exclusive,
        "active": coupon.active,
        "uses": uses,
        "status": _status(coupon, uses),
    }


def list_coupons(db_session: Session, coupon_id: Optional[int] = None) -> list[dict]:
    """Every coupon, newest first, or just the one asked for."""
    uses = (
        select(CouponUses.coupon_id, func.sum(CouponUses.number_uses).label("uses"))
        .group_by(CouponUses.coupon_id)
        .subquery()
    )
    stmt = (
        select(Coupons, func.coalesce(uses.c.uses, 0))
        .outerjoin(uses, uses.c.coupon_id == Coupons.id)
        .order_by(Coupons.id.desc())
    )
    if coupon_id is not None:
        stmt = stmt.where(Coupons.id == coupon_id)
    return [_as_dict(coupon, int(count)) for coupon, count in db_session.execute(stmt).all()]


def set_active(db_session: Session, coupon_id: int, active: bool) -> Optional[dict]:
    """
    :return: The coupon as it is now, or None if there isn't one.
    """

    coupon = db_session.get(Coupons, coupon_id)
    if coupon is None:
        return None
    coupon.active = active
    db_session.commit()
    return list_coupons(db_session, coupon_id)[0]


def create_coupon(db_session: Session, params) -> dict:
    """
    :param params: A CouponIn.
    :raises CouponExists: If there's already one with this code.
    """

    if db_session.scalar(select(Coupons.id).where(Coupons.name == params.code)) is not None:
        raise CouponExists()
    coupon = Coupons(
        name=params.code,
        discount=params.discount,
        expiry=_expiry(params.last_day),
        min_spend=params.min_spend,
        max_uses=params.max_uses,
        one_per_customer=params.one_per_customer,
        exclusive=params.exclusive,
        active=params.active,
    )
    db_session.add(coupon)
    try:
        db_session.commit()
    except IntegrityError:
        # Someone else made it a moment ago.
        db_session.rollback()
        raise CouponExists()
    return _as_dict(coupon, 0)


def _check_uses(db_session: Session, coupon: Coupons, email: Optional[str], lock: bool = False) -> None:
    """
    :param lock: Read the latest uses rather than this transaction's earlier view of them.
    :raises CouponProblem: If it's been used too many times, by everyone or by this customer.
    """

    total = select(func.coalesce(func.sum(CouponUses.number_uses), 0)).where(CouponUses.coupon_id == coupon.id)
    theirs = select(CouponUses.id).where(CouponUses.coupon_id == coupon.id, CouponUses.email_address == email)
    if lock:
        total, theirs = total.with_for_update(), theirs.with_for_update()
    # Theirs first: it's the more useful thing to tell someone who used the last one themselves.
    if coupon.one_per_customer and email and db_session.scalar(theirs) is not None:
        raise ALREADY_USED
    if coupon.max_uses is not None and db_session.scalar(total) >= coupon.max_uses:
        raise USED_UP


def check_coupon(db_session: Session, code: str, subtotal: Decimal, email: Optional[str]) -> tuple[Coupons, Decimal]:
    """
    Whether a customer can use a coupon now. Changes nothing.

    :param code: What they typed, tidied to capitals.
    :param subtotal: The price of their items, without delivery.
    :param email: In lower case. Without it, whether they've used the coupon before isn't checked.
    :return: The coupon, and how much it takes off.
    :raises CouponProblem: If they can't use it.
    """

    coupon = db_session.scalar(select(Coupons).where(Coupons.name == code))
    # One that's off looks the same as one that doesn't exist.
    if coupon is None or not coupon.active:
        raise NOT_FOUND
    if _status(coupon, 0) == "expired":
        raise EXPIRED
    _check_uses(db_session, coupon, email)
    if coupon.min_spend is not None and subtotal < coupon.min_spend:
        raise CouponProblem("min_spend", f"Spend £{coupon.min_spend:,.2f} or more on your items to use this code.")
    discount = (subtotal * coupon.discount / 100).quantize(PENNY, rounding=ROUND_HALF_UP)
    # PayPal can't take a payment of nothing.
    return coupon, min(discount, subtotal - PENNY)


def use_coupon(db_session: Session, order: Orders) -> None:
    """
    Count this order's use of each of its coupons, now it's been paid for. The caller commits. The coupon stays locked until
    then, so its uses are counted one at a time. Only the limits on uses are checked again: a coupon that expired
    while they were paying is still honoured.

    :raises CouponProblem: If someone else has just had the last use, or they've used it on another order.
    """

    coupons = db_session.scalars(
        select(Coupons)
        .where(Coupons.id.in_(_coupon_ids(order)))
        .order_by(Coupons.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    email = order.email.lower()
    # Check them all before counting any, so a refusal leaves nothing half counted.
    for coupon in coupons:
        _check_uses(db_session, coupon, email, lock=True)
    for coupon in coupons:
        used = _uses_by(db_session, coupon.id, email)
        if used is None:
            db_session.add(CouponUses(coupon_id=coupon.id, email_address=email, number_uses=1))
        else:
            used.number_uses += 1


def return_coupon(db_session: Session, order: Orders) -> None:
    """Take an order's use of its coupons off again, as we didn't supply it or charge for it. The caller commits."""

    for coupon_id in _coupon_ids(order):
        used = _uses_by(db_session, coupon_id, order.email.lower())
        if used is None:
            continue
        if used.number_uses > 1:
            used.number_uses -= 1
        else:
            db_session.delete(used)


def _coupon_ids(order: Orders) -> list[int]:
    """The order's coupons, less any deleted since."""
    return sorted(applied.coupon_id for applied in order.coupons if applied.coupon_id is not None)


def _uses_by(db_session: Session, coupon_id: int, email: str) -> Optional[CouponUses]:
    return db_session.scalar(
        select(CouponUses)
        .where(CouponUses.coupon_id == coupon_id, CouponUses.email_address == email)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
