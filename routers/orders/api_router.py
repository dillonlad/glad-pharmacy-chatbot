from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from auth import verify_token
from paypal_handler import PayPalHandler
from woocommerce_manager import WoocommerceManager
from data_structures import OrderUpdateOut
from routers.orders.data_structures import (
    CancelOrderIn, MetricsOut, NewOrdersOut, OrderPageOut, OrderPaymentOut, OrderView, ShopOrderHistoryOut, ShopOrdersOut,
    StaffActionIn, VoidOrderIn,
)
from routers.website.checkout.emails import send_order_cancelled, send_order_confirmed
from shop_orders import count_new, count_views, list_orders, order_history, order_out, search_orders
from shop_payments import PaymentProblem, capture, void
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


@router.post("/{order_id}/capture", response_model=OrderPaymentOut)
def capture_order(
    order_id: int, background_tasks: BackgroundTasks, params: StaffActionIn | None = None, user=Depends(verify_token),
):
    """
    Take a website order's payment and email the customer that it's on its way, or ready to collect. Only
    call it once the order is packed. 409 if it can't be taken (e.g. it needs a pharmacist's approval), 502 if
    PayPal couldn't be reached. Safe to repeat. If `payment_pending`, call it again later to finish.
    """

    actor = _actor(user, params.staff_sub if params else None)
    try:
        result = capture(user.db_session, order_id, actor)
    except PaymentProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message)
    if result.email:
        background_tasks.add_task(send_order_confirmed, order_id)
    return {"order": order_out(result.order), "payment_pending": result.pending}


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
