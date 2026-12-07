from pydantic import BaseModel
from typing import Optional
from enum import Enum
import datetime

class FormType(Enum):

    REPEATS="repeat-prescription-sign-up"
    CONTACT="contact-form"

class ContactFormOut(BaseModel):
    """An unseen contact form submission, as staff see it in the dashboard."""

    id: int
    created: datetime.datetime
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    message: Optional[str] = None


class ContactFormsOut(BaseModel):

    forms: list[ContactFormOut]


class PrescriptionSignupOut(BaseModel):
    """An unseen repeat prescription sign-up, as staff see it in the dashboard."""

    id: int
    created: datetime.datetime
    # GP and branch
    gp_practice: str
    gp_other: Optional[str] = None
    branch: str
    # Patient
    name: str
    email: str
    phone: Optional[str] = None
    date_of_birth: datetime.date
    gender: str
    sex_at_birth: Optional[str] = None
    nhs_number: Optional[str] = None
    regular_medication: bool
    # Address
    address_line1: Optional[str] = None
    address_line2: Optional[str] = None
    town: Optional[str] = None
    county: Optional[str] = None
    postcode: Optional[str] = None
    # Preferences
    order_method: str
    fulfilment: str
    notify_by: Optional[str] = None


class PrescriptionSignupsOut(BaseModel):

    forms: list[PrescriptionSignupOut]
