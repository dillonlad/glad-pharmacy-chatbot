from pydantic import BaseModel

from routers.website.data_structures import PrescriptionCollectionFields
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
    """A repeat prescription sign-up, as staff see it in the dashboard."""

    id: int
    seen: bool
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


class PrescriptionCollectionOut(BaseModel):
    """Someone coming in to collect a prescription. Date and time are UK local time."""

    id: int
    patient_name: str
    customer_name: Optional[str] = None  # who's collecting on the patient's behalf; None if it's the patient
    branch: str  # lowdham | calverton
    patient_postcode: str
    collection_date: datetime.date
    collection_time: datetime.time
    created: datetime.datetime  # when they told us (UTC)


class PrescriptionCollectionStaffIn(PrescriptionCollectionFields):
    """
    POST /forms/prescription-collections: staff adding someone who told them in person or by phone.
    The same checks as the website form: a UK postcode, and a time that hasn't passed (allowing 15
    minutes) within the next 30 days, UK local time.
    """


class PrescriptionCollectionsOut(BaseModel):

    date: Optional[datetime.date] = None  # the day asked for; None means from today onwards
    collections: list[PrescriptionCollectionOut]


class PrescriptionSignupsOut(BaseModel):

    forms: list[PrescriptionSignupOut]
    # Seen sign-ups come a page at a time. Unseen ones all come at once, as a single page.
    page: int = 1
    pages: int = 1
    total: int = 0  # matching sign-ups, on every page
