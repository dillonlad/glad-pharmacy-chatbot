import datetime
import decimal
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, field_validator, model_validator

from database.models import (
    Branch,
    DeliveryService,
    Fulfilment,
    OrderStatus,
    PatientSex,
    PregnancyStatus,
    QuestionnaireFor,
    SymptomDuration,
    UsedBefore,
)
from routers.website.data_structures import EMAIL_PATTERN, PHONE_PATTERN

# UK postcodes, with or without the space (normalised to "AB1 2CD" below).
UK_POSTCODE_PATTERN = r"^[A-Za-z]{1,2}[0-9][A-Za-z0-9]? ?[0-9][A-Za-z]{2}$"
MAX_LINES = 50
MAX_QUANTITY = 100
MAX_ANSWER = 2000  # characters in a free-text questionnaire answer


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


Answer = Optional[str]

# (yes/no field, its details field, how to ask for them) for each "Yes (please give details)" question.
_DETAILS_NEEDED = [
    ("tried_other_treatments", "other_treatments_details", "what else you've tried"),
    ("takes_other_medicines", "other_medicines_details", "the other medicines you take"),
    ("has_medical_conditions", "medical_conditions_details", "your medical conditions"),
    ("has_allergies", "allergies_details", "your allergies"),
    ("has_red_flags", "red_flags_details", "the symptoms you've had"),
]


class QuestionnaireIn(BaseModel):
    """
    The Patient Medicine Consultation Questionnaire for one pharmacy_only product
    (stored in order_items_questionnaire). Details are required wherever the answer is yes,
    and all three declarations must be ticked.
    """

    for_whom: QuestionnaireFor
    patient_name: Answer = Field(default=None, max_length=100)
    patient_relationship: Answer = Field(default=None, max_length=100)
    date_of_birth: datetime.date
    sex: PatientSex
    pregnancy: PregnancyStatus
    pregnancy_details: Answer = Field(default=None, max_length=MAX_ANSWER)
    symptoms: str = Field(min_length=1, max_length=MAX_ANSWER)
    symptom_duration: SymptomDuration
    used_before: UsedBefore
    used_before_details: Answer = Field(default=None, max_length=MAX_ANSWER)
    tried_other_treatments: bool
    other_treatments_details: Answer = Field(default=None, max_length=MAX_ANSWER)
    takes_other_medicines: bool
    other_medicines_details: Answer = Field(default=None, max_length=MAX_ANSWER)
    has_medical_conditions: bool
    medical_conditions_details: Answer = Field(default=None, max_length=MAX_ANSWER)
    has_allergies: bool
    allergies_details: Answer = Field(default=None, max_length=MAX_ANSWER)
    has_red_flags: bool
    red_flags_details: Answer = Field(default=None, max_length=MAX_ANSWER)
    declared_accurate: Literal[True]
    declared_pharmacist_review: Literal[True]
    declared_read_leaflet: Literal[True]

    @field_validator(
        "patient_name",
        "patient_relationship",
        "pregnancy_details",
        "symptoms",
        "used_before_details",
        "other_treatments_details",
        "other_medicines_details",
        "medical_conditions_details",
        "allergies_details",
        "red_flags_details",
        mode="before",
    )
    @classmethod
    def tidy_text(cls, value):
        # Keeps line breaks in longer answers; just trims, and blank becomes None.
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("date_of_birth")
    @classmethod
    def plausible_birth_date(cls, value: datetime.date):
        today = datetime.date.today()
        if value > today:
            raise ValueError("The date of birth can't be in the future.")
        if value.year < today.year - 120:
            raise ValueError("Check the date of birth.")
        return value

    @model_validator(mode="after")
    def details_where_needed(self):
        if self.for_whom == QuestionnaireFor.SOMEONE_ELSE:
            if not self.patient_name or not self.patient_relationship:
                raise ValueError("Give the patient's name and their relationship to you.")
        else:
            self.patient_name = self.patient_relationship = None
        if self.pregnancy == PregnancyStatus.YES and not self.pregnancy_details:
            raise ValueError("Tell us more about the pregnancy, trying to conceive or breastfeeding.")
        if self.pregnancy != PregnancyStatus.YES:
            self.pregnancy_details = None
        if self.used_before == UsedBefore.YES_PROBLEMS and not self.used_before_details:
            raise ValueError("Tell us about the side effects, or how it didn't work.")
        if self.used_before != UsedBefore.YES_PROBLEMS:
            self.used_before_details = None
        for answer, details, what in _DETAILS_NEEDED:
            if getattr(self, answer) and not getattr(self, details):
                raise ValueError(f"Tell us {what}.")
            if not getattr(self, answer):
                setattr(self, details, None)
        return self


class CheckoutLineIn(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(ge=1, le=MAX_QUANTITY)
    # Required when ordering a pharmacy_only product; ignored for other products and by /delivery-quote.
    questionnaire: Optional[QuestionnaireIn] = None


# What the customer typed. Any text is allowed: a code that can't exist just isn't found.
CouponCode = Annotated[
    str, BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v), Field(min_length=1, max_length=50)
]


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
    coupon_code: Optional[CouponCode] = None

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
    discount: decimal.Decimal  # what the coupon takes off the subtotal; 0 without one
    coupon_code: Optional[str]
    delivery_charge: decimal.Decimal
    total: decimal.Decimal
    requires_approval: bool
    # Why delivery is free, if it is: "order_total" (over the threshold) or "local" (near a pharmacy).
    delivery_service: Optional[DeliveryService] = None


class LineProblem(BaseModel):
    """Why a basket line can't be ordered, so the website can point at it."""

    product_id: int
    problem: Literal["not_found", "out_of_stock", "no_price", "too_many", "not_enough_stock", "questionnaire_required"]
    available: Optional[int] = None  # the most that can be ordered, for too_many / not_enough_stock


class AuthorizeOut(BaseModel):
    """POST /website/checkout/order/{paypal_order_id}/authorize."""

    order_id: int
    status: OrderStatus
    total: decimal.Decimal
    requires_approval: bool
    created: datetime.datetime


class BasketIn(BaseModel):
    items: list[CheckoutLineIn] = Field(min_length=1, max_length=MAX_LINES)

    @model_validator(mode="after")
    def unique_items(self):
        ids = [line.product_id for line in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Each product should appear once, with its quantity.")
        return self


class DeliveryQuoteIn(BasketIn):
    """A basket and delivery postcode, to show the delivery charge before ordering."""

    postcode: str = Field(pattern=UK_POSTCODE_PATTERN)

    @field_validator("postcode", mode="before")
    @classmethod
    def tidy_postcode(cls, value):
        return AddressIn.tidy_postcode(value)


class CouponCheckIn(BasketIn):
    """A basket and the coupon code the customer typed, to show what it takes off before ordering."""

    code: CouponCode
    # Leave it out if they haven't given it yet: whether they've used the coupon is checked when they order.
    email: Optional[str] = Field(default=None, max_length=254, pattern=EMAIL_PATTERN)

    @field_validator("email", mode="before")
    @classmethod
    def tidy_email(cls, value):
        return (value.strip().lower() or None) if isinstance(value, str) else value


class CouponCheckOut(BaseModel):
    """A coupon they can use. The discount is off the items, not the delivery."""

    code: str
    discount_percent: decimal.Decimal
    one_per_customer: bool
    subtotal: decimal.Decimal
    discount: decimal.Decimal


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
