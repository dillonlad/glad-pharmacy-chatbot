import datetime
from typing import Literal, Optional

import pytz
from pydantic import BaseModel, Field, field_validator, model_validator

# Deliberately loose: catches typos like a missing @ without rejecting unusual real addresses.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
PHONE_PATTERN = r"^\+?[0-9 ()\-]{7,20}$"


class SpamCheckFields(BaseModel):
    """
    Anti-spam fields the website adds to every form. Never stored.

    website: a honeypot input hidden from people; bots that fill every field fill it in.
    elapsed_ms: milliseconds between the person first focusing the form and submitting it.
    """

    website: Optional[str] = Field(default=None, max_length=500)
    elapsed_ms: Optional[int] = Field(default=None, ge=0)

    def spam_reason(self, min_seconds: float) -> Optional[str]:
        """Why this looks like a bot, or None if it looks human."""
        if self.website and self.website.strip():
            return "honeypot"
        if self.elapsed_ms is None:
            return "no timing"
        if self.elapsed_ms < min_seconds * 1000:
            return "too fast"
        return None


class ContactFormIn(SpamCheckFields):
    """
    A contact form submission from the website. Name is required, plus an email address or a phone
    number (or both). Blank strings count as missing.
    """

    name: str = Field(min_length=1, max_length=100)
    email: Optional[str] = Field(default=None, max_length=254, pattern=EMAIL_PATTERN)
    phone: Optional[str] = Field(default=None, max_length=20, pattern=PHONE_PATTERN)
    message: Optional[str] = Field(default=None, max_length=5000)

    @field_validator("name", "email", "phone", "message", mode="before")
    @classmethod
    def strip_blank(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def email_or_phone(self):
        if self.email is None and self.phone is None:
            raise ValueError("Give an email address or a phone number.")
        return self


class StatusOut(BaseModel):

    status: str


# Repeat prescription service sign-up ---------------------------------------------------------

# GP practices near our branches, as offered on the old WordPress form. 'Other' needs gp_other.
GP_PRACTICES = (
    "The Jubilee Practice",
    "Apple Tree",
    "The Ivy Medical Group (Lambley Lane)",
    "Lowdham Medical Centre",
    "The Calverton Practice",
    "East Bridgford Med Centre",
    "Other",
)
GpPractice = Literal[GP_PRACTICES]
Gender = Literal["male", "female", "other", "prefer_not_to_say"]

UK_POSTCODE_PATTERN = r"^[A-Za-z]{1,2}[0-9][A-Za-z0-9]? ?[0-9][A-Za-z]{2}$"


def nhs_number_is_valid(number: str) -> bool:
    """Modulus 11 check digit, as defined by NHS Digital."""
    if len(number) != 10 or not number.isdigit():
        return False
    total = sum(int(digit) * weight for digit, weight in zip(number[:9], range(10, 1, -1)))
    check = 11 - total % 11
    if check == 11:
        check = 0
    return check != 10 and check == int(number[9])


class PrescriptionSignupIn(SpamCheckFields):
    """
    A sign-up for the free repeat prescription collection and delivery service.
    Mirrors the old gladpharmacy.co.uk form, with the address made UK-only and required for delivery.
    """

    gp_practice: GpPractice
    gp_other: Optional[str] = Field(default=None, max_length=500)
    branch: Literal["lowdham", "calverton"]

    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    phone: Optional[str] = Field(default=None, max_length=20, pattern=PHONE_PATTERN)
    date_of_birth: datetime.date
    gender: Gender
    sex_at_birth: Optional[Gender] = None
    nhs_number: Optional[str] = None
    regular_medication: bool

    address_line1: Optional[str] = Field(default=None, max_length=200)
    address_line2: Optional[str] = Field(default=None, max_length=200)
    town: Optional[str] = Field(default=None, max_length=100)
    county: Optional[str] = Field(default=None, max_length=100)
    postcode: Optional[str] = Field(default=None, pattern=UK_POSTCODE_PATTERN)

    order_method: Literal["nhs_app", "telephone"]
    fulfilment: Literal["delivery", "collection"]
    notify_by: Optional[Literal["whatsapp", "phone", "text", "email"]] = None

    @field_validator(
        "gp_other", "name", "email", "phone", "nhs_number", "address_line1", "address_line2",
        "town", "county", "postcode", mode="before",
    )
    @classmethod
    def strip_blank(cls, value):
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("nhs_number")
    @classmethod
    def check_nhs_number(cls, value):
        if value is None:
            return None
        digits = value.replace(" ", "").replace("-", "")
        if not nhs_number_is_valid(digits):
            raise ValueError("That isn't a valid NHS number.")
        return digits

    @field_validator("postcode")
    @classmethod
    def format_postcode(cls, value):
        if value is None:
            return None
        compact = value.replace(" ", "").upper()
        return f"{compact[:-3]} {compact[-3:]}"

    @field_validator("date_of_birth")
    @classmethod
    def check_date_of_birth(cls, value):
        today = datetime.date.today()
        if value > today or value.year < today.year - 120:
            raise ValueError("Check the date of birth.")
        return value

    @model_validator(mode="after")
    def conditional_fields(self):
        if self.gp_practice == "Other" and not self.gp_other:
            raise ValueError("Give your GP's name or address.")
        if self.gp_practice != "Other":
            self.gp_other = None
        if self.fulfilment == "delivery" and not (self.address_line1 and self.town and self.postcode):
            raise ValueError("Give your address so we can deliver.")
        if self.notify_by in ("whatsapp", "phone", "text") and not self.phone:
            raise ValueError("Give a phone number so we can notify you that way.")
        if self.sex_at_birth == self.gender:
            self.sex_at_birth = None
        return self


# Prescription collection notice ---------------------------------------------------------------

UK_TIMEZONE = pytz.timezone("Europe/London")
# How far ahead a patient may say they're coming. Catches mistyped years.
COLLECTION_MAX_DAYS_AHEAD = 30
# A time this recent still counts: the website's "I'm leaving now" rounds to the nearest 10
# minutes, which can be a few minutes ago, and the form takes a moment to send.
COLLECTION_GRACE = datetime.timedelta(minutes=15)


def uk_now() -> datetime.datetime:
    """Current UK local time, naive (collection_date/collection_time are stored as UK local time)."""
    return datetime.datetime.now(UK_TIMEZONE).replace(tzinfo=None)


class PrescriptionCollectionFields(BaseModel):
    """
    A patient telling us they're coming to collect a prescription, and when (UK local time).
    customer_name is whoever is collecting on the patient's behalf; leave it out (or blank) when
    the patient is collecting it themselves.
    """

    patient_name: str = Field(min_length=1, max_length=100)
    customer_name: Optional[str] = Field(default=None, max_length=100)
    branch_name: Literal["lowdham", "calverton"]
    patient_postcode: str = Field(pattern=UK_POSTCODE_PATTERN)
    collection_date: datetime.date
    collection_time: datetime.time

    @field_validator("patient_name", "customer_name", mode="before")
    @classmethod
    def tidy_name(cls, value):
        if isinstance(value, str):
            return " ".join(value.split())
        return value

    @field_validator("customer_name")
    @classmethod
    def blank_to_none(cls, value):
        return value or None

    @field_validator("patient_postcode", mode="before")
    @classmethod
    def strip_postcode(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("patient_postcode")
    @classmethod
    def format_postcode(cls, value):
        compact = value.replace(" ", "").upper()
        return f"{compact[:-3]} {compact[-3:]}"

    @field_validator("collection_time")
    @classmethod
    def drop_seconds(cls, value):
        return value.replace(second=0, microsecond=0, tzinfo=None)

    @model_validator(mode="after")
    def check_collection(self):
        if self.customer_name and self.customer_name.casefold() == self.patient_name.casefold():
            self.customer_name = None
        now = uk_now()
        when = datetime.datetime.combine(self.collection_date, self.collection_time)
        if when < now - COLLECTION_GRACE:
            raise ValueError("Choose a collection time that hasn't passed.")
        if self.collection_date > now.date() + datetime.timedelta(days=COLLECTION_MAX_DAYS_AHEAD):
            raise ValueError(f"Choose a collection date within the next {COLLECTION_MAX_DAYS_AHEAD} days.")
        return self


class PrescriptionCollectionIn(SpamCheckFields, PrescriptionCollectionFields):
    """POST /website/prescription-collection: a patient's notice, with the website's anti-spam fields."""


class CheckInIn(SpamCheckFields):
    """POST /website/check-in: someone telling us they're in the shop. The postcode is optional; blank counts as missing."""

    key: str = Field(max_length=200)  # from the QR code in the shop. Never stored.
    name: str = Field(min_length=1, max_length=100)
    postcode: Optional[str] = Field(default=None, pattern=UK_POSTCODE_PATTERN)
    sent_by_doctor: bool = False  # their doctor sent them today

    @field_validator("name", mode="before")
    @classmethod
    def tidy_name(cls, value):
        return " ".join(value.split()) if isinstance(value, str) else value

    @field_validator("postcode", mode="before")
    @classmethod
    def strip_postcode(cls, value):
        return value.strip() or None if isinstance(value, str) else value

    @field_validator("postcode")
    @classmethod
    def format_postcode(cls, value):
        if value is None:
            return None
        compact = value.replace(" ", "").upper()
        return f"{compact[:-3]} {compact[-3:]}"


class WebsiteUserIn(BaseModel):
    """PUT /website/user: the customer's name, as they'd like us to use it."""

    name: str = Field(max_length=100)

    @field_validator("name")
    @classmethod
    def tidy_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Enter your name.")
        return value


class WebsiteUserOut(BaseModel):
    """GET/PUT /website/user. name is null until the customer has saved one."""

    name: Optional[str]
    created: datetime.datetime
