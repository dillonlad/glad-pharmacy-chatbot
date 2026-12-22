import secrets
from logging import getLogger
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import APIKeyHeader
from pydantic_settings import BaseSettings
from sqlalchemy.orm import Session

from database import get_db
from database.models import ContactForms, PrescriptionCollections, PrescriptionSignups
from routers.website.data_structures import (
    ContactFormIn, PrescriptionCollectionIn, PrescriptionSignupIn, SpamCheckFields, StatusOut,
)
from routers.website.shop.api_router import router as shop_router
from routers.website.checkout.api_router import router as checkout_router
from routers.website.user import router as user_router


class WebsiteSettings(BaseSettings):

    class Config:
        env_prefix = "website_"
        case_sensitive = False

    # WEBSITE_API_KEY. Not set yet: until it is, every request to this router is refused.
    api_key: Optional[str] = None


website_key_header = APIKeyHeader(name="x-access-key", auto_error=False)


def verify_website_key(api_key: Optional[str] = Depends(website_key_header)):
    """Checks the x-access-key header against WEBSITE_API_KEY."""

    expected_key = WebsiteSettings().api_key
    if not expected_key:
        # Fail closed rather than leave the router open when the key is missing.
        raise HTTPException(status_code=503, detail="Website API is not configured.")

    if api_key is None or not secrets.compare_digest(api_key, expected_key):
        raise HTTPException(status_code=403, detail="Incorrect access code.")


router = APIRouter(prefix="/website", dependencies=[Depends(verify_website_key)])
router.include_router(shop_router)
router.include_router(user_router)
router.include_router(checkout_router)

logger = getLogger("fastapi")

# Fastest plausible time from opening each form to sending it. Anything quicker is a bot.
CONTACT_MIN_SECONDS = 3
SIGNUP_MIN_SECONDS = 10
COLLECTION_MIN_SECONDS = 5


def is_spam(params: SpamCheckFields, min_seconds: float, form: str) -> bool:
    """Logs and reports likely bot submissions. Callers still answer "ok" so bots learn nothing."""
    reason = params.spam_reason(min_seconds)
    if reason:
        logger.info("Dropped likely spam on /website/%s (%s)", form, reason)
    return reason is not None


@router.post("/contact", response_model=StatusOut)
async def submit_contact_form(params: ContactFormIn, db_session: Session = Depends(get_db)):
    """
    Receives a contact form submission from the website and stores it in contact_forms
    (unseen, timestamped by the database). Likely spam is dropped without saving.
    """

    if is_spam(params, CONTACT_MIN_SECONDS, "contact"):
        return StatusOut(status="ok")

    db_session.add(ContactForms(
        name=params.name,
        email=params.email,
        phone=params.phone,
        message=params.message,
    ))
    db_session.commit()

    return StatusOut(status="ok")


@router.post("/prescription-signup", response_model=StatusOut)
async def submit_prescription_signup(params: PrescriptionSignupIn, db_session: Session = Depends(get_db)):
    """
    Receives a sign-up for the free repeat prescription collection and delivery service and stores
    it in prescription_signups (unseen, timestamped by the database). Likely spam is dropped without saving.
    """

    if is_spam(params, SIGNUP_MIN_SECONDS, "prescription-signup"):
        return StatusOut(status="ok")

    db_session.add(PrescriptionSignups(**params.model_dump(exclude=set(SpamCheckFields.model_fields))))
    db_session.commit()

    return StatusOut(status="ok")


@router.post("/prescription-collection", response_model=StatusOut)
async def submit_prescription_collection(params: PrescriptionCollectionIn, db_session: Session = Depends(get_db)):
    """
    Receives a patient's notice that they (or someone on their behalf) are coming to collect a
    prescription, and when, and stores it in prescription_collections (timestamped by the
    database). Likely spam is dropped without saving.
    """

    if is_spam(params, COLLECTION_MIN_SECONDS, "prescription-collection"):
        return StatusOut(status="ok")

    db_session.add(PrescriptionCollections(**params.model_dump(exclude=set(SpamCheckFields.model_fields))))
    db_session.commit()

    return StatusOut(status="ok")
