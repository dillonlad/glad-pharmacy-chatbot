from decimal import Decimal
from typing import Literal, Optional
from pydantic import BaseModel, Field, SecretStr, field_validator

from routers.website.data_structures import EMAIL_PATTERN
from staff_records import BRANCHES, DEFAULT_AL_ENTITLEMENT

class Member(BaseModel):

    sub: str
    name: str
    email: str
    sites: Optional[list[str]] = []
    admin: Optional[bool] = False
    al_entitlement: float = 25.0
    al_used: float = 0.0
    al_remaining: float = 25.0
    sickness_used: Optional[float] = None  # None when the signed-in user may not see it
    username: str

class NewMember(BaseModel):
    """Someone to give a dashboard login. The password is temporary: they choose their own at first sign-in."""

    full_name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    password: SecretStr = Field(min_length=8, max_length=99)
    sites: set[Literal[BRANCHES]] = Field(min_length=1)
    al_entitlement: Decimal = Field(default=DEFAULT_AL_ENTITLEMENT, ge=0, le=100, decimal_places=2)
    admin: bool = False

    @field_validator("full_name", "email", mode="before")
    @classmethod
    def strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def lowercase(cls, value):
        return value.lower()


class MembersOut(BaseModel):

    is_admin: bool
    members: list[Member]