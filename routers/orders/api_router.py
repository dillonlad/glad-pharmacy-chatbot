from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from auth import verify_token
from paypal_handler import PayPalHandler
from woocommerce_manager import WoocommerceManager
from data_structures import OrderUpdateOut
from routers.orders.data_structures import (
    CancelOrderIn, CaptureOrderIn, MetricsOut, OrderQuestionnairesOut, ReviewQuestionnaireIn, ReviewQuestionnaireOut, NewOrdersOut, OrderPageOut, OrderPaymentOut, OrderView, ShopOrderHistoryOut,
    DispatchOrderIn, RefundOrderIn, ShopOrdersOut, StaffActionIn, VoidOrderIn,
)
from routers.website.checkout.emails import (
    send_order_cancelled, send_order_confirmed, send_order_dispatched, send_order_ready, send_order_refunded,
)
from shop_fulfilment import collected, dispatch, ready
from shop_orders import count_new, count_views, list_orders, order_history, order_out, search_orders
from shop_payments import PaymentProblem, capture, refund, void
from shop_questionnaires import questionnaires, review
from database.models import QuestionnaireStatus
from voicemail_notes import note_authors

router = APIRouter(prefix="/orders")

# Website shop ------------------------------------------------------------------------------

@router.get("/", response_model=ShopOrdersOut)
def get_shop_orders(view: OrderView = "new", user=Depends(verify_token)):
    """
    Website orders with their items, addresses and history: new (paid for, waiting for staff), progress or
    finished. At most 100, oldest first (finished: newest first). `counts` has the total in each view.
    """

    return {"view": view, "counts": count_views(user.db_session), "orders": list_orders(user.db_session, view)}


@router.get("/all", response_model=OrderPageOut)
def get_all_shop_orders(
    page: int = Query(default=1, ge=1, le=100_000),
    search: str = Query(default="", max_length=100),
    user=Depends(verify_token),
):
    """
    Every website order, newest first, 25 to a page. `search` looks for an order number, a customer's name, a
    product's name or a barcode.
    """

    return search_orders(user.db_session, page, search)


@router.get("/new-count", response_model=NewOrdersOut)
def get_new_order_count(user=Depends(verify_token)):
    """How many website orders are waiting for staff, for the dashboard's badge."""

    return {"new_orders": count_new(user.db_session)}


def _actor(user, staff_sub: str | None) -> str:
    """
    The sub to record in the order's history. A shop account is shared, so it has to say who's using it, as
    it does for voicemail notes.
    """
    if not user.is_shop_account:
        if staff_sub and staff_sub != user.sub:
            raise HTTPException(status_code=403, detail="Only the shop accounts can act for someone else.")
        return user.sub
    if not staff_sub:
        raise HTTPException(status_code=422, detail="Choose who you are, so the order's history is right.")
    if staff_sub not in {person["sub"] for person in note_authors(user.db_session, user)}:
        raise HTTPException(
            status_code=422, detail="Choose someone from the list. They need to be active staff at this branch.",
        )
    return staff_sub


@router.get("/{order_id}/history", response_model=ShopOrderHistoryOut)
def get_order_history(order_id: int, user=Depends(verify_token)):
    """Everything that's happened to a website order, newest first: status changes, emails and notes."""

    events = order_history(user.db_session, order_id)
    if events is None:
        raise HTTPException(status_code=404, detail="This order doesn't exist.")
    return {"order_id": order_id, "events": events}


@router.get("/{order_id}/questionnaires", response_model=OrderQuestionnairesOut)
def get_order_questionnaires(order_id: int, user=Depends(verify_token)):
    """
    The Patient Medicine Consultation Questionnaires on a website order (one per pharmacy medicine line) with
    the customer's answers and each one's review status. Health data: show it only to staff reviewing the order.
    """

    found = questionnaires(user.db_session, order_id)
    if found is None:
        raise HTTPException(status_code=404, detail="This order doesn't exist.")
    return {"order_id": order_id, "questionnaires": found}


@router.post("/{order_id}/questionnaires/{product_id}/review", response_model=ReviewQuestionnaireOut)
def review_order_questionnaire(order_id: int, product_id: int, params: ReviewQuestionnaireIn, user=Depends(verify_token)):
    """
    Approve or reject the questionnaire for one line of a new order. A rejected line isn't sent or charged for
    when the order is completed, and the order can't be completed until none are waiting. Final: 409 if it was
    already decided the other way, or the order isn't new any more. Repeating the same decision is harmless.
    """

    actor = _actor(user, params.staff_sub)
    try:
        result, questionnaire = review(user.db_session, order_id, product_id, actor, QuestionnaireStatus(params.decision))
    except PaymentProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    return {"questionnaire": questionnaire, "order": order_out(result.order)}


@router.post("/{order_id}/capture", response_model=OrderPaymentOut)
def capture_order(
    order_id: int, background_tasks: BackgroundTasks, params: CaptureOrderIn | None = None, user=Depends(verify_token),
):
    """
    Take a website order's payment and email the customer that it's confirmed and being packed. Sending it,
    or marking it ready to collect, is the next step (/dispatch, /ready).

    If some products have run out, list them in `out_of_stock_product_ids`: the customer is charged only for
    the rest (with their coupon's share and the same delivery charge), PayPal releases what's left of the
    hold, the email says what's missing, and those products are marked out of stock in the shop. Items sent
    are marked `fulfilled`. To send nothing, cancel the order instead.

    409 if it can't be taken (e.g. it needs a pharmacist's approval), 422 if the products don't fit the order,
    502 if PayPal couldn't be reached. Safe to repeat. If `payment_pending`, call it again later to finish
    (with the same items: they can't change once PayPal has the request).
    """

    actor = _actor(user, params.staff_sub if params else None)
    try:
        result = capture(user.db_session, order_id, actor, params.out_of_stock_product_ids if params else None)
    except PaymentProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    if result.email:
        background_tasks.add_task(send_order_confirmed, order_id)
    return {"order": order_out(result.order), "payment_pending": result.pending}


@router.post("/{order_id}/dispatch", response_model=OrderPaymentOut)
def dispatch_order(order_id: int, params: DispatchOrderIn, background_tasks: BackgroundTasks, user=Depends(verify_token)):
    """
    Mark a paid delivery order as sent, with its Royal Mail tracking number if it has one, and email the
    customer that it's on its way. That finishes the order. 409 if it isn't a paid delivery order. Safe to repeat.
    """

    actor = _actor(user, params.staff_sub)
    try:
        result = dispatch(user.db_session, order_id, actor, params.tracking_number)
    except PaymentProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    if result.email:
        background_tasks.add_task(send_order_dispatched, order_id)
    return {"order": order_out(result.order)}


@router.post("/{order_id}/ready", response_model=OrderPaymentOut)
def ready_order(order_id: int, params: StaffActionIn, background_tasks: BackgroundTasks, user=Depends(verify_token)):
    """
    Mark a paid collection order as ready, and email the customer that they can collect it. 409 if it isn't
    a paid collection order. Safe to repeat.
    """

    actor = _actor(user, params.staff_sub)
    try:
        result = ready(user.db_session, order_id, actor)
    except PaymentProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    if result.email:
        background_tasks.add_task(send_order_ready, order_id)
    return {"order": order_out(result.order)}


@router.post("/{order_id}/collected", response_model=OrderPaymentOut)
def collected_order(order_id: int, params: StaffActionIn, user=Depends(verify_token)):
    """Mark a paid collection order as collected, which finishes it. No email. 409 if it can't be. Safe to repeat."""

    actor = _actor(user, params.staff_sub)
    try:
        result = collected(user.db_session, order_id, actor)
    except PaymentProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    return {"order": order_out(result.order)}


@router.post("/{order_id}/void", response_model=OrderPaymentOut)
def void_order(order_id: int, params: VoidOrderIn, background_tasks: BackgroundTasks, user=Depends(verify_token)):
    """
    Cancel a website order: release the held payment and email the customer why. 409 if the payment has already
    been taken (that needs a refund), 502 if PayPal couldn't be reached. Safe to repeat.
    """

    actor, out_of_stock = _actor(user, params.staff_sub), params.out_of_stock_product_ids
    try:
        result = void(user.db_session, order_id, actor, params.reason, out_of_stock)
    except PaymentProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    if result.email:
        background_tasks.add_task(send_order_cancelled, order_id, params.reason, out_of_stock)
    return {"order": order_out(result.order)}


@router.post("/{order_id}/refund", response_model=OrderPaymentOut)
def refund_order(order_id: int, params: RefundOrderIn, background_tasks: BackgroundTasks, user=Depends(verify_token)):
    """
    Cancel a website order whose payment has been taken: refund everything the customer paid and email them
    why. 409 if the payment hasn't been taken yet (void it instead) or PayPal won't refund it, 502 if PayPal
    couldn't be reached. Safe to repeat: it never refunds twice. `payment_pending` if PayPal is still
    processing the refund.
    """

    actor = _actor(user, params.staff_sub)
    try:
        result = refund(user.db_session, order_id, actor, params.reason)
    except PaymentProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    if result.email:
        background_tasks.add_task(send_order_refunded, order_id, params.reason)
    return {"order": order_out(result.order), "payment_pending": result.pending}


# Old WooCommerce shop ----------------------------------------------------------------------

@router.get("/metrics", response_model=MetricsOut)
async def get_metrics(user=Depends(verify_token)):
    """
    Get metrics for most popular items.
    """

    db_session = user.db_session
    wc_manager = WoocommerceManager(db_session)
    return wc_manager.get_metrics()


@router.post("/cancel-order", response_model=dict[str, list[OrderUpdateOut]])
async def cancel_order(
    transaction_id: str,
    params: CancelOrderIn,
    user=Depends(verify_token)
):
    """
    Cancel a specific paypal order.
    """
    
    db_session = user.db_session
    paypal_handler = PayPalHandler()
    paypal_handler.start_session()
    paypal_handler.void_auth(transaction_id)
    paypal_handler.close_session()

    wc_manager = WoocommerceManager(db_session)
    for product_id in wc_manager.product_ids_for_skus(params.out_of_stock_item_skus):
        wc_manager.update_product(product_id, stock_status="outofstock")

    order_updates = wc_manager.get_orders()

    return {
        "orders": order_updates
    }

@router.post("/complete-order", response_model=dict[str, list[OrderUpdateOut]])
async def complete_order(
    transaction_id: str,
    user=Depends(verify_token)
):
    """
    Completes a specific paypal order.
    """
    
    db_session = user.db_session
    paypal_handler = PayPalHandler()
    paypal_handler.start_session()
    paypal_handler.capture_auth(transaction_id)
    paypal_handler.close_session()

    wc_manager = WoocommerceManager(db_session)
    order_updates = wc_manager.get_orders()

    return {
        "orders": order_updates
    }
