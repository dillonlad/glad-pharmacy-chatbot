from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from datetime import date

from database.models import Branch, DeliveryService, Fulfilment, OrderStatus, QuestionnaireStatus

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
    fulfilled: bool  # sent and charged for; false until the payment is taken, and for items that had run out


class ShopOrderEventOut(BaseModel):

    id: int
    status: Optional[OrderStatus]  # None if it didn't change the status
    note: Optional[str]
    actor_name: str  # who did it: the customer, PayPal, Automatic, or the staff member's name
    created: datetime  # UTC


class ShopOrderCouponOut(BaseModel):
    """A coupon applied to an order, as it was at checkout."""

    code: str
    discount_percent: Decimal
    discount_amount: Decimal  # off the whole order; less is taken off if some items aren't sent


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
    coupons: list[ShopOrderCouponOut]
    delivery_charge: Decimal
    total: Decimal  # what PayPal held at checkout
    amount_taken: Optional[Decimal]  # what the customer paid, once the payment's taken: less if items ran out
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


class CaptureOrderIn(StaffActionIn):

    # Products on the order that have run out: not sent or charged for. Leave empty to take the whole order.
    out_of_stock_product_ids: list[int] = Field(default_factory=list, max_length=100)


class DispatchOrderIn(StaffActionIn):

    # Royal Mail's tracking number, if the service has one. Spaces are removed. Ignored for local delivery.
    tracking_number: Optional[str] = Field(default=None, max_length=40)


class RefundOrderIn(StaffActionIn):
    """Why the order is being refunded. The customer's email is worded to match."""

    reason: Literal["out_of_stock", "pharmacist_declined", "customer_request", "other"] = "other"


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


class QuestionnaireAnswersOut(BaseModel):
    """The customer's answers, as they gave them. Enum answers are their codes (e.g. 1_TO_3_DAYS)."""

    questionnaire_version: str
    for_whom: str
    patient_name: Optional[str]
    patient_relationship: Optional[str]
    date_of_birth: date
    sex: str
    pregnancy: str
    pregnancy_details: Optional[str]
    symptoms: str
    symptom_duration: str
    used_before: str
    used_before_details: Optional[str]
    tried_other_treatments: bool
    other_treatments_details: Optional[str]
    takes_other_medicines: bool
    other_medicines_details: Optional[str]
    has_medical_conditions: bool
    medical_conditions_details: Optional[str]
    has_allergies: bool
    allergies_details: Optional[str]
    has_red_flags: bool  # review urgently
    red_flags_details: Optional[str]
    declared_accurate: bool
    declared_pharmacist_review: bool
    declared_read_leaflet: bool


class QuestionnaireOut(BaseModel):

    product_id: int
    product_name: str
    quantity: int
    status: QuestionnaireStatus
    submitted: datetime  # UTC
    answers: QuestionnaireAnswersOut


class OrderQuestionnairesOut(BaseModel):

    order_id: int
    questionnaires: list[QuestionnaireOut]  # only lines that have one (pharmacy medicines)


class ReviewQuestionnaireIn(StaffActionIn):

    decision: Literal["APPROVED", "REJECTED"]


class ReviewQuestionnaireOut(BaseModel):

    questionnaire: QuestionnaireOut
    order: "ShopOrderOut"


class OrderPaymentOut(BaseModel):

    order: ShopOrderOut
    payment_pending: bool = False  # PayPal is still processing the capture (don't send the order yet), or the refund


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