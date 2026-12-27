"""
Website checkout with PayPal (Orders v2, intent=AUTHORIZE): POST /website/checkout/...

1. POST /website/checkout/order  -- the basket, customer details, billing and shipping addresses.
   The API prices every line from the catalogue (the website never sends prices), saves the order
   as PENDING and creates the matching PayPal order. The website hands paypal_order_id to the
   PayPal buttons' createOrder. Each P medicine (pharmacy_only) line must carry its consultation
   questionnaire, saved to order_items_questionnaire for the pharmacist to review.
2. The customer approves the payment in PayPal (the buttons' onApprove).
3. POST /website/checkout/order/{paypal_order_id}/authorize  -- authorises the payment (funds are
   held, not taken), checks the amount and stock flags, and marks the order AUTHORISED.

Capturing the money stays a staff step once the order is picked (and, for P medicines, approved
by a pharmacist); see OrderStatus in database/models.py. Off while ecommerce_enabled is false.
"""

from decimal import Decimal
from logging import getLogger
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path
from pydantic_settings import BaseSettings
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from config import require_ecommerce
from database import get_db
from database.models import (
    DeliveryService,
    Fulfilment,
    OrderCoupons,
    OrderEvents,
    OrderItems,
    OrderItemsQuestionnaire,
    Orders,
    OrderStatus,
    Products,
    StockStatus,
)
from live import announce
from shop_coupons import CouponProblem, check_coupon, use_coupon
from routers.website.checkout import paypal
from routers.website.checkout.emails import send_order_received
from routers.website.checkout.delivery import DeliverySettings, choose_delivery, delivery_options
from routers.website.checkout.data_structures import (
    AuthorizeOut,
    BasketIn,
    CheckoutIn,
    CheckoutLineOut,
    CheckoutOrderOut,
    CouponCheckIn,
    CouponCheckOut,
    DeliveryOptionOut,
    DeliveryQuoteIn,
    DeliveryQuoteOut,
    LineProblem,
)
from routers.website.shop.common import discounted, on_sale_now, shop_product_filters

logger = getLogger("fastapi")

ZERO = Decimal("0.00")
# Statuses an order reaches once its payment is authorised; authorising again just reports it.
AUTHORISED_OR_LATER = {
    OrderStatus.AUTHORISED,
    OrderStatus.CAPTURED,
    OrderStatus.DISPATCHED,
    OrderStatus.READY_FOR_COLLECTION,
    OrderStatus.COMPLETED,
}


class CheckoutSettings(BaseSettings):

    class Config:
        env_prefix = "shop_"
        case_sensitive = False

    # Delivery charge settings are in delivery.py (DeliverySettings).
    brand_name: str = "Glad Pharmacy"


router = APIRouter(prefix="/checkout", tags=["website checkout"], dependencies=[Depends(require_ecommerce)])


def _money(value: Decimal) -> dict:
    return {"currency_code": "GBP", "value": f"{value:.2f}"}


def _paypal_address(order: Orders) -> dict:
    address = {
        "address_line_1": order.address_line_1,
        "admin_area_2": order.city or order.town,
        "postal_code": order.postcode,
        "country_code": "GB",
    }
    if order.address_line_2:
        address["address_line_2"] = order.address_line_2
    return address


def _paypal_order_body(order: Orders, lines: list[tuple[Products, int, Decimal]], brand_name: str) -> dict:
    purchase_unit = {
        "reference_id": "default",
        "invoice_id": f"GLAD-WEB-{order.id}",
        "custom_id": str(order.id),
        "description": f"{brand_name} order {order.id}",
        "amount": {
            **_money(order.total),
            "breakdown": {
                "item_total": _money(order.subtotal),
                "shipping": _money(order.delivery_charge),
                **({"discount": _money(order.discount)} if order.discount else {}),
            },
        },
        "items": [
            {
                "name": product.name[:127],
                "sku": str(product.id),
                "quantity": str(quantity),
                "unit_amount": _money(unit_price),
                "category": "PHYSICAL_GOODS",
            }
            for product, quantity, unit_price in lines
        ],
    }
    delivery = order.fulfilment == Fulfilment.DELIVERY
    if delivery:
        purchase_unit["shipping"] = {
            "type": "SHIPPING",
            "name": {"full_name": order.shipping_name},
            "address": _paypal_address(order),
        }
    return {
        "intent": "AUTHORIZE",
        "purchase_units": [purchase_unit],
        "application_context": {
            "brand_name": brand_name,
            "locale": "en-GB",
            # Delivery: PayPal shows our address and won't let the buyer change it there.
            "shipping_preference": "SET_PROVIDED_ADDRESS" if delivery else "NO_SHIPPING",
            "user_action": "PAY_NOW",
        },
    }


def _price_basket(
    params: CheckoutIn | BasketIn, db_session: Session, need_questionnaires: bool = False
) -> list[tuple[Products, int, Decimal]]:
    """Each line as (product, quantity, unit price now). 409 with every problem if any line can't be ordered.
    Availability is the product's `stock` flag only: stock_quantity isn't maintained yet, so it's not checked.
    With need_questionnaires (placing an order), a pharmacy_only product without its questionnaire is a problem."""
    sale = on_sale_now()
    ids = [line.product_id for line in params.items]
    rows = db_session.execute(
        select(Products, sale.c.discount)
        .outerjoin(sale, sale.c.product_id == Products.id)
        .where(Products.id.in_(ids), *shop_product_filters())
    ).all()
    found = {product.id: (product, discount) for product, discount in rows}

    problems: list[LineProblem] = []
    lines: list[tuple[Products, int, Decimal]] = []
    for line in params.items:
        if line.product_id not in found:
            problems.append(LineProblem(product_id=line.product_id, problem="not_found"))
            continue
        product, discount = found[line.product_id]
        if product.stock != StockStatus.IN_STOCK:
            problems.append(LineProblem(product_id=product.id, problem="out_of_stock"))
        elif product.sale_price <= 0:
            problems.append(LineProblem(product_id=product.id, problem="no_price"))
        elif product.max_per_order and line.quantity > product.max_per_order:
            problems.append(LineProblem(product_id=product.id, problem="too_many", available=product.max_per_order))
        elif need_questionnaires and product.pharmacy_only and line.questionnaire is None:
            problems.append(LineProblem(product_id=product.id, problem="questionnaire_required"))
        else:
            lines.append((product, line.quantity, discounted(product.sale_price, discount)))

    if problems:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Some items in your basket can't be ordered as they are.",
                "lines": [p.model_dump() for p in problems],
            },
        )
    return lines


@router.post("/delivery-quote", response_model=DeliveryQuoteOut)
def delivery_quote(params: DeliveryQuoteIn, db_session: Session = Depends(get_db)):
    """The delivery options for a basket and delivery postcode, so the customer can choose before
    paying. The order works the charge out again from the service it's sent."""

    lines = _price_basket(params, db_session)
    subtotal = sum((unit_price * quantity for _, quantity, unit_price in lines), ZERO)
    options = delivery_options(subtotal, params.postcode)
    return DeliveryQuoteOut(
        subtotal=subtotal,
        local=options[0].service == DeliveryService.LOCAL,
        options=[
            DeliveryOptionOut(
                service=o.service, label=o.label, description=o.description, charge=o.charge, full_price=o.full_price
            )
            for o in options
        ],
        free_delivery_over=DeliverySettings().free_delivery_over,
    )


def _coupon_refused(problem: CouponProblem) -> HTTPException:
    """`coupon` says why, so the website can show the message beside the code."""
    return HTTPException(status_code=409, detail={"message": problem.message, "coupon": problem.problem})


@router.post("/coupon", response_model=CouponCheckOut)
def check_coupon_code(params: CouponCheckIn, db_session: Session = Depends(get_db)):
    """Whether a coupon can be used on this basket, and what it takes off. Doesn't use it: that happens once
    the order is paid for. 409 if it can't be used, where `coupon` is not_found, expired, used_up,
    already_used or min_spend."""

    lines = _price_basket(params, db_session)
    subtotal = sum((unit_price * quantity for _, quantity, unit_price in lines), ZERO)
    try:
        coupon, discount = check_coupon(db_session, params.code, subtotal, params.email)
    except CouponProblem as problem:
        raise _coupon_refused(problem)
    return CouponCheckOut(
        code=coupon.name,
        discount_percent=coupon.discount,
        one_per_customer=coupon.one_per_customer,
        subtotal=subtotal,
        discount=discount,
    )


@router.post("/order", response_model=CheckoutOrderOut, status_code=201)
def create_checkout_order(params: CheckoutIn, db_session: Session = Depends(get_db)):
    """Prices the basket, saves a PENDING order and creates its PayPal order (intent AUTHORIZE).
    Each pharmacy_only product needs its questionnaire, which is saved with its order line."""

    settings = CheckoutSettings()
    lines = _price_basket(params, db_session, need_questionnaires=True)
    questionnaires = {
        line.product_id: line.questionnaire for line in params.items if line.questionnaire is not None
    }

    subtotal = sum((unit_price * quantity for _, quantity, unit_price in lines), ZERO)
    coupon, discount = None, ZERO
    if params.coupon_code:
        try:
            coupon, discount = check_coupon(db_session, params.coupon_code, subtotal, params.email)
        except CouponProblem as problem:
            raise _coupon_refused(problem)
    # Free delivery goes by the price before the coupon, as in the delivery quote.
    delivery_charge, delivery_service, delivery_label = ZERO, None, None
    if params.fulfilment == Fulfilment.DELIVERY:
        option = choose_delivery(subtotal, params.shipping_address.postcode, params.delivery_service)
        if option is None:
            # No service chosen, or one not offered for this address (e.g. LOCAL when the address
            # couldn't be confirmed as local). The website asks again from a fresh quote.
            raise HTTPException(
                status_code=409,
                detail={"message": "Choose how you'd like your order delivered.", "choose_delivery": True},
            )
        delivery_charge, delivery_service, delivery_label = option.charge, option.service, option.label
    total = subtotal - discount + delivery_charge
    requires_approval = any(product.pharmacy_only for product, _, _ in lines)

    shipping, billing = params.shipping_address, params.billing_address
    order = Orders(
        name=params.name,
        email=params.email,
        phone=params.phone,
        shipping_name=shipping.name if shipping else None,
        address_line_1=shipping.line_1 if shipping else None,
        address_line_2=shipping.line_2 if shipping else None,
        town=shipping.town if shipping else None,
        city=shipping.city if shipping else None,
        country=shipping.country if shipping else "United Kingdom",
        postcode=shipping.postcode if shipping else None,
        billing_name=billing.name,
        billing_address_line_1=billing.line_1,
        billing_address_line_2=billing.line_2,
        billing_town=billing.town,
        billing_city=billing.city,
        billing_country=billing.country,
        billing_postcode=billing.postcode,
        status=OrderStatus.PENDING,
        fulfilment=params.fulfilment,
        branch=params.branch,
        requires_approval=requires_approval,
        subtotal=subtotal,
        discount=discount,
        delivery_charge=delivery_charge,
        delivery_service=delivery_service,
        total=total,
    )
    if coupon:
        order.coupons = [
            OrderCoupons(
                coupon_id=coupon.id, code=coupon.name, discount_percent=coupon.discount, discount_amount=discount
            )
        ]
    order.items = [
        OrderItems(
            item_id=product.id,
            quantity=quantity,
            unit_price=unit_price,
            vat_rate=product.vat_rate,
            # Only P medicines keep their answers; one sent for any other product is dropped.
            questionnaire=(
                OrderItemsQuestionnaire(item_id=product.id, **questionnaires[product.id].model_dump())
                if product.pharmacy_only
                else None
            ),
        )
        for product, quantity, unit_price in lines
    ]
    red_flags = [product.name for product, _, _ in lines if product.pharmacy_only and questionnaires[product.id].has_red_flags]
    note = "Order placed on the website; waiting for PayPal approval." + (f" Delivery: {delivery_label}." if delivery_label else "")
    if coupon:
        note += f" Coupon {coupon.name}: £{discount:,.2f} off."
    if red_flags:
        note += " Red flag symptoms reported for: " + ", ".join(red_flags) + ". A pharmacist must review urgently."
    order.events = [OrderEvents(status=OrderStatus.PENDING, actor="customer", note=note)]
    db_session.add(order)
    db_session.flush()  # gives order.id for PayPal's invoice_id

    try:
        paypal_order = paypal.create_order(_paypal_order_body(order, lines, settings.brand_name), f"glad-web-{order.id}-create")
    except paypal.PayPalError:
        db_session.rollback()
        raise HTTPException(status_code=502, detail="We couldn't start the PayPal payment. Try again in a moment.")
    except Exception:
        db_session.rollback()
        logger.exception("PayPal create order failed")
        raise HTTPException(status_code=502, detail="We couldn't start the PayPal payment. Try again in a moment.")

    order.paypal_order_id = paypal_order["id"]
    db_session.commit()

    return CheckoutOrderOut(
        order_id=order.id,
        paypal_order_id=order.paypal_order_id,
        status=order.status,
        items=[
            CheckoutLineOut(
                product_id=product.id,
                name=product.name,
                quantity=quantity,
                unit_price=unit_price,
                line_total=unit_price * quantity,
            )
            for product, quantity, unit_price in lines
        ],
        subtotal=subtotal,
        discount=discount,
        coupon_code=coupon.name if coupon else None,
        delivery_charge=delivery_charge,
        total=total,
        requires_approval=requires_approval,
        delivery_service=delivery_service,
    )


def _authorization(paypal_order: dict) -> Optional[dict]:
    units = paypal_order.get("purchase_units") or [{}]
    authorizations = (units[0].get("payments") or {}).get("authorizations") or []
    return authorizations[0] if authorizations else None


def _authorize_out(order: Orders) -> AuthorizeOut:
    return AuthorizeOut(
        order_id=order.id,
        status=order.status,
        total=order.total,
        requires_approval=order.requires_approval,
        created=order.created,
    )


def _void(order: Orders, authorization_id: str, note: str) -> None:
    """Releases the customer's held funds and marks the order VOIDED (caller commits)."""
    try:
        paypal.void_authorization(authorization_id, f"glad-web-{order.id}-void")
    except Exception:
        logger.exception("Couldn't void PayPal authorisation %s for order %s", authorization_id, order.id)
        note += " Voiding the PayPal authorisation failed: void it by hand in PayPal."
    order.paypal_authorization_id = authorization_id
    order.status = OrderStatus.VOIDED
    order.events.append(OrderEvents(status=OrderStatus.VOIDED, actor="system", note=note))


@router.post("/order/{paypal_order_id}/authorize", response_model=AuthorizeOut)
def authorize_checkout_order(
    background_tasks: BackgroundTasks,
    paypal_order_id: str = Path(pattern=r"^[A-Z0-9]{10,36}$"),
    db_session: Session = Depends(get_db),
):
    """After the customer approves in PayPal: authorise the payment, check the stock flags, mark it AUTHORISED."""

    order = db_session.scalar(
        select(Orders).where(Orders.paypal_order_id == paypal_order_id).options(selectinload(Orders.items)).with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.status in AUTHORISED_OR_LATER:
        return _authorize_out(order)  # already done (a retry or a double click)
    if order.status != OrderStatus.PENDING:
        raise HTTPException(status_code=409, detail="This order can't be paid for any more. Start again from your basket.")

    try:
        result = paypal.authorize_order(paypal_order_id, f"glad-web-{order.id}-authorize")
    except paypal.PayPalError as error:
        if error.issue == "ORDER_ALREADY_AUTHORIZED":
            result = paypal.get_order(paypal_order_id)
        elif error.issue in ("INSTRUMENT_DECLINED", "PAYER_ACTION_REQUIRED"):
            # The PayPal buttons can restart so the customer picks another way to pay.
            raise HTTPException(
                status_code=422,
                detail={"message": "PayPal couldn't use that payment method. Choose another way to pay.", "issue": error.issue, "restart": True},
            )
        elif error.issue == "ORDER_NOT_APPROVED":
            raise HTTPException(status_code=409, detail="The payment hasn't been approved in PayPal yet.")
        else:
            raise HTTPException(status_code=502, detail="We couldn't confirm the payment with PayPal. Try again in a moment.")

    authorization = _authorization(result)
    if not authorization or authorization.get("status") not in ("CREATED", "PENDING"):
        raise HTTPException(status_code=422, detail={"message": "PayPal didn't authorise the payment. Choose another way to pay.", "restart": True})

    amount = authorization.get("amount") or {}
    if amount.get("currency_code") != "GBP" or Decimal(amount.get("value", "0")) != order.total:
        _void(order, authorization["id"], f"PayPal authorised {amount} but the order total is GBP {order.total}; voided.")
        db_session.commit()
        raise HTTPException(status_code=409, detail="The payment didn't match your order, so we've cancelled it. You haven't been charged.")

    # Check nothing was marked out of stock while the customer was paying. Only the `stock` flag counts:
    # stock_quantity isn't maintained yet, so it's neither checked nor reduced. The locking read sees
    # the latest flag, not this transaction's earlier snapshot.
    item_ids = [item.item_id for item in order.items]
    in_stock = set(
        db_session.scalars(
            select(Products.id)
            .where(Products.id.in_(item_ids), Products.stock == StockStatus.IN_STOCK)
            .with_for_update(read=True)
        )
    )
    sold_out = [item_id for item_id in item_ids if item_id not in in_stock]

    if sold_out:
        _void(order, authorization["id"], f"Sold out while paying (products {sold_out}); payment voided.")
        db_session.commit()
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Sorry, something in your basket sold out while you were paying. We've cancelled the payment, so you haven't been charged.",
                "lines": [LineProblem(product_id=pid, problem="out_of_stock").model_dump() for pid in sold_out],
            },
        )

    # Counted here, once they've paid, so an abandoned basket doesn't use the coupon up.
    try:
        use_coupon(db_session, order)
    except CouponProblem as problem:
        _void(order, authorization["id"], f"Coupon couldn't be used any more ({problem.problem}); payment voided.")
        db_session.commit()
        raise HTTPException(
            status_code=409,
            detail={
                "message": f"{problem.message} We've cancelled the payment, so you haven't been charged.",
                "coupon": problem.problem,
            },
        )

    order.paypal_authorization_id = authorization["id"]
    order.status = OrderStatus.AUTHORISED
    note = f"Payment of GBP {order.total} authorised in PayPal (held, not yet captured)."
    if authorization.get("status") == "PENDING":
        note += " PayPal is still reviewing it: check it's cleared before capturing."
    if order.requires_approval:
        note += " Contains a pharmacy medicine: needs a pharmacist's approval before capture."
    order.events.append(OrderEvents(status=OrderStatus.AUTHORISED, actor="customer", note=note))
    db_session.commit()
    announce("orders")
    db_session.refresh(order)
    # "We've received your order" email, after the response. Only here, on the first authorisation,
    # so a retry or double click doesn't send it twice.
    background_tasks.add_task(send_order_received, order.id)
    return _authorize_out(order)
