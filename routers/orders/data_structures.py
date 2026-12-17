from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from database.models import Branch, DeliveryService, Fulfilment, OrderStatus

OrderView = Literal["new", "progress", "finished"]


class ShopOrderItemOut(BaseModel):

    product_id: int
    name: str
    pipcode: Optional[str]
    barcode: Optional[str]
    pharmacy_only: bool  # P medicine
    image_url: Optional[str]
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class ShopOrderEventOut(BaseModel):

    id: int
    status: Optional[OrderStatus]  # None if it didn't change the status
    note: Optional[str]
    actor_name: str  # who did it: the customer, PayPal, Automatic, or the staff member's name
    created: datetime  # UTC


class ShopOrderOut(BaseModel):
    """An order from the website shop. Addresses are lines ready to show."""

    id: int
    name: str
    email: str
    phone: Optional[str]
    status: OrderStatus
    fulfilment: Fulfilment
    delivery_service: Optional[DeliveryService]
    branch: Branch
    tracking_number: Optional[str]
    requires_approval: bool
    approved_at: Optional[datetime]
    subtotal: Decimal
    discount: Decimal
    delivery_charge: Decimal
    total: Decimal
    paypal_reference: Optional[str]  # the capture, or the authorisation before it's captured
    hold_expires: Optional[datetime]  # when PayPal lets go of money that's held but not taken
    created: datetime  # UTC
    shipping_address: list[str]
    billing_address: list[str]
    items: list[ShopOrderItemOut]


class ShopOrdersOut(BaseModel):

    view: OrderView
    counts: dict[OrderView, int]
    orders: list[ShopOrderOut]


class ShopOrderHistoryOut(BaseModel):

    order_id: int
    events: list[ShopOrderEventOut]


class StaffActionIn(BaseModel):

    # Who's doing this, from GET /voicemails/notes/authors. Required from a shop account; anyone else acts as themselves.
    staff_sub: Optional[str] = Field(default=None, max_length=100)


class VoidOrderIn(StaffActionIn):
    """Why the order is being cancelled. The customer's email is worded to match."""

    reason: Literal["out_of_stock", "pharmacist_declined", "customer_request", "other"] = "other"
    # Products on the order that have run out. They're named in the email and marked out of stock in the shop.
    out_of_stock_product_ids: list[int] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def products_match_reason(self):
        if (self.reason == "out_of_stock") != bool(self.out_of_stock_product_ids):
            raise ValueError("Give out_of_stock_product_ids when the reason is out_of_stock, and only then.")
        return self


class OrderPaymentOut(BaseModel):

    order: ShopOrderOut
    payment_pending: bool = False  # PayPal is still processing the capture: don't send the order yet


class OrderPageOut(BaseModel):

    page: int
    pages: int
    page_size: int
    total: int  # orders matching the search, on every page
    orders: list[ShopOrderOut]


class NewOrdersOut(BaseModel):

    new_orders: int


class ItemTotal(BaseModel):

    order_item_name: str
    item_total: int

class MetricsOut(BaseModel):

    total: int
    popular: list[ItemTotal]


class CancelOrderIn(BaseModel):

    reason: str | None = None
    out_of_stock_item_skus: list[int] = []