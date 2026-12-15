import datetime
import decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from database.models import Branch, DeliveryService, Fulfilment, OrderStatus
from routers.website.data_structures import EMAIL_PATTERN, PHONE_PATTERN

# UK postcodes, with or without the space (normalised to "AB1 2CD" below).
UK_POSTCODE_PATTERN = r"^[A-Za-z]{1,2}[0-9][A-Za-z0-9]? ?[0-9][A-Za-z]{2}$"
MAX_LINES = 50
MAX_QUANTITY = 100


def _tidy(value: Optional[str]) -> Optional[str]:
    """Collapses runs of whitespace; blank becomes None."""
    if value is None:
        return None
    value = " ".join(value.split())
    return value or None


class AddressIn(BaseModel):
    """A UK address. name is who it's for (shipping) or who's paying (billing)."""

    name: str = Field(min_length=1, max_length=100)
    line_1: str = Field(min_length=1, max_length=200)
    line_2: Optional[str] = Field(default=None, max_length=200)
    town: Optional[str] = Field(default=None, max_length=100)
    city: Optional[str] = Field(default=None, max_length=100)
    postcode: str = Field(pattern=UK_POSTCODE_PATTERN)
    # UK only for now: PayPal is sent country code GB.
    country: Literal["United Kingdom"] = "United Kingdom"

    @field_validator("name", "line_1", "line_2", "town", "city", mode="before")
    @classmethod
    def tidy_text(cls, value):
        return _tidy(value) if isinstance(value, str) else value

    @field_validator("postcode", mode="before")
    @classmethod
    def tidy_postcode(cls, value):
        if not isinstance(value, str):
            return value
        compact = "".join(value.split()).upper()
        return f"{compact[:-3]} {compact[-3:]}" if len(compact) > 3 else compact

    @model_validator(mode="after")
    def needs_town_or_city(self):
        if not self.town and not self.city:
            raise ValueError("Give a town or city.")
        return self


class CheckoutLineIn(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(ge=1, le=MAX_QUANTITY)


class CheckoutIn(BaseModel):
    """
    POST /website/checkout/order. Prices are never sent: the API works them out from the catalogue.
    shipping_address is required for DELIVERY and ignored for COLLECTION.
    """

    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    phone: Optional[str] = Field(default=None, max_length=20, pattern=PHONE_PATTERN)
    fulfilment: Fulfilment
    branch: Branch
    shipping_address: Optional[AddressIn] = None
    # Delivery only: one of the options from /delivery-quote. Ignored for a local address
    # (always our own delivery) and for collection.
    delivery_service: Optional[DeliveryService] = None
    billing_address: AddressIn
    items: list[CheckoutLineIn] = Field(min_length=1, max_length=MAX_LINES)

    @field_validator("name", "phone", mode="before")
    @classmethod
    def tidy_text(cls, value):
        return _tidy(value) if isinstance(value, str) else value

    @field_validator("email", mode="before")
    @classmethod
    def tidy_email(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def check_order(self):
        if self.fulfilment == Fulfilment.DELIVERY and self.shipping_address is None:
            raise ValueError("A delivery order needs a shipping address.")
        if self.fulfilment == Fulfilment.COLLECTION:
            self.shipping_address = None
            self.delivery_service = None
        ids = [line.product_id for line in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Each product should appear once, with its quantity.")
        return self


class CheckoutLineOut(BaseModel):
    product_id: int
    name: str
    quantity: int
    unit_price: decimal.Decimal
    line_total: decimal.Decimal


class CheckoutOrderOut(BaseModel):
    """The order as priced by the API. paypal_order_id goes to the PayPal buttons' createOrder."""

    order_id: int
    paypal_order_id: str
    status: OrderStatus
    items: list[CheckoutLineOut]
    subtotal: decimal.Decimal
    delivery_charge: decimal.Decimal
    total: decimal.Decimal
    requires_approval: bool
    # Why delivery is free, if it is: "order_total" (over the threshold) or "local" (near a pharmacy).
    delivery_service: Optional[DeliveryService] = None


class LineProblem(BaseModel):
    """Why a basket line can't be ordered, so the website can point at it."""

    product_id: int
    problem: Literal["not_found", "out_of_stock", "no_price", "too_many", "not_enough_stock"]
    available: Optional[int] = None  # the most that can be ordered, for too_many / not_enough_stock


class AuthorizeOut(BaseModel):
    """POST /website/checkout/order/{paypal_order_id}/authorize."""

    order_id: int
    status: OrderStatus
    total: decimal.Decimal
    requires_approval: bool
    created: datetime.datetime


class DeliveryQuoteIn(BaseModel):
    """A basket and delivery postcode, to show the delivery charge before ordering."""

    postcode: str = Field(pattern=UK_POSTCODE_PATTERN)
    items: list[CheckoutLineIn] = Field(min_length=1, max_length=MAX_LINES)

    @field_validator("postcode", mode="before")
    @classmethod
    def tidy_postcode(cls, value):
        return AddressIn.tidy_postcode(value)

    @model_validator(mode="after")
    def unique_items(self):
        ids = [line.product_id for line in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Each product should appear once, with its quantity.")
        return self


class DeliveryOptionOut(BaseModel):
    service: DeliveryService
    label: str
    description: str
    charge: decimal.Decimal
    # The price before any free-delivery discount (same as charge when there's none).
    full_price: decimal.Decimal


class DeliveryQuoteOut(BaseModel):
    """The delivery options for a basket and postcode, cheapest first. local: only our own delivery."""

    subtotal: decimal.Decimal
    local: bool
    options: list[DeliveryOptionOut]
    free_delivery_over: decimal.Decimal
