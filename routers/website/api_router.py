import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import APIKeyHeader
from pydantic_settings import BaseSettings
from sqlalchemy.orm import Session

from database import get_db
from database.models import ContactForms, PrescriptionSignups
from routers.website.data_structures import ContactFormIn, PrescriptionSignupIn, StatusOut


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


@router.post("/contact", response_model=StatusOut)
async def submit_contact_form(params: ContactFormIn, db_session: Session = Depends(get_db)):
    """
    Receives a contact form submission from the website and stores it in contact_forms
    (unseen, timestamped by the database).
    """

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
    it in prescription_signups (unseen, timestamped by the database).
    """

    db_session.add(PrescriptionSignups(**params.model_dump()))
    db_session.commit()

    return StatusOut(status="ok")
