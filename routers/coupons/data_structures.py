import datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from routers.website.data_structures import uk_now


class CouponIn(BaseModel):
    """A coupon to create. Leave a limit out for no limit."""

    code: str = Field(min_length=3, max_length=50, pattern=r"^[A-Z0-9]+(-[A-Z0-9]+)*$")  # what the customer types
    # Percent off the items, not the delivery. Never 100: PayPal can't take a payment of nothing.
    discount: Decimal = Field(gt=0, lt=100, decimal_places=2)
    last_day: Optional[datetime.date] = None  # it works until midnight at the end of this day, UK time
    min_spend: Optional[Decimal] = Field(default=None, gt=0, max_digits=10, decimal_places=2)  # on the items, in GBP
    max_uses: Optional[int] = Field(default=None, ge=1, le=1_000_000)  # by all customers together
    one_per_customer: bool = False  # by email address
    exclusive: bool = False  # can't be combined with another coupon
    active: bool = True

    @field_validator("code", mode="before")
    @classmethod
    def tidy_code(cls, value):
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("last_day")
    @classmethod
    def not_past(cls, value):
        if value is not None and not uk_now().date() <= value <= datetime.date(2100, 1, 1):
            raise ValueError("Choose today or a later date.")
        return value


class CouponActiveIn(BaseModel):

    active: bool


class CouponOut(BaseModel):

    id: int
    code: str
    discount: Decimal  # percent off
    last_day: Optional[datetime.date]  # UK date
    min_spend: Optional[Decimal]
    max_uses: Optional[int]
    one_per_customer: bool
    exclusive: bool
    active: bool
    uses: int  # orders paid for with it, less any we cancelled before taking the money
    status: Literal["active", "off", "expired", "used_up"]  # whether customers can use it now, and if not why


class CouponsOut(BaseModel):

    coupons: list[CouponOut]  # newest first
