import datetime
import secrets
from logging import getLogger
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.security import APIKeyHeader
from pydantic_settings import BaseSettings
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import SessionLocal, get_db
from database.models import CheckIns, ContactForms, PrescriptionCollections, PrescriptionSignups
from live import announce
from routers.check_ins.api_router import still_waiting
from routers.website.data_structures import (
    CheckInIn, ContactFormIn, PrescriptionCollectionIn, PrescriptionSignupIn, SpamCheckFields, StatusOut, uk_now,
)
from routers.website.shop.api_router import router as shop_router
from routers.website.checkout.api_router import router as checkout_router
from routers.website.user import router as user_router
from webpush_client import WebpushClient


class WebsiteSettings(BaseSettings):

    class Config:
        env_prefix = "website_"
        case_sensitive = False

    # WEBSITE_API_KEY. Not set yet: until it is, every request to this router is refused.
    api_key: Optional[str] = None
    # WEBSITE_CHECK_IN_KEY: the key in the shops' QR codes. Until it's set, nobody can check in.
    check_in_key: Optional[str] = None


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
CHECK_IN_MIN_SECONDS = 1  # low, as someone real is standing in the shop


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
    announce("contact_forms")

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
    announce("repeat_signups")

    return StatusOut(status="ok")


def alert_branch(collection: PrescriptionCollectionIn):
    """
    Tells the branch's staff that someone's coming. Leaves out who, as the card can show over anything on screen.
    """

    day = collection.collection_date
    when = f"{day:%A} {day.day} {day:%B} at {collection.collection_time:%H:%M}"
    try:
        with SessionLocal() as db_session:
            WebpushClient(db_session).send_push(
                "New prescription collection",
                f"{collection.branch_name.title()}, {when}",
                "/collections",
                sites=[collection.branch_name],
                alert="collection",
            )
    except Exception as error:
        logger.error("Push notification failed: %s", type(error).__name__)


@router.post("/prescription-collection", response_model=StatusOut)
async def submit_prescription_collection(
    params: PrescriptionCollectionIn,
    background_tasks: BackgroundTasks,
    db_session: Session = Depends(get_db),
):
    """
    Receives a patient's notice that they (or someone on their behalf) are coming to collect a
    prescription, and when, and stores it in prescription_collections (timestamped by the
    database). Likely spam is dropped without saving.
    """

    if is_spam(params, COLLECTION_MIN_SECONDS, "prescription-collection"):
        return StatusOut(status="ok")

    db_session.add(PrescriptionCollections(**params.model_dump(exclude=set(SpamCheckFields.model_fields))))
    db_session.commit()
    announce("collections")
    background_tasks.add_task(alert_branch, params)

    return StatusOut(status="ok")


def find_collection(db_session: Session, params: CheckInIn, site_name: str) -> Optional[PrescriptionCollections]:
    """
    The collection due at this branch today that someone checking in has come for, or None if there isn't one or
    we can't be sure. They can be the patient or whoever's collecting for them.
    """

    now = uk_now()
    name = params.name.lower()
    matches = select(PrescriptionCollections).where(
        PrescriptionCollections.collection_date == now.date(),
        PrescriptionCollections.branch_name == site_name,
        or_(
            func.lower(PrescriptionCollections.patient_name) == name,
            func.lower(PrescriptionCollections.customer_name) == name,
        ),
    )
    if params.postcode:
        matches = matches.where(PrescriptionCollections.patient_postcode == params.postcode)
    collections = db_session.scalars(matches).all()
    # Without a postcode, the same name at two addresses could be two different people.
    if len({collection.patient_postcode for collection in collections}) != 1:
        return None
    # Booked more than once: the one due closest to now.
    return min(collections, key=lambda collection: abs(
        datetime.datetime.combine(collection.collection_date, collection.collection_time) - now
    ))


def alert_shop(site_name: str):
    """
    Tells the branch's staff that someone's just checked in, and how many are waiting. Leaves out who, as the card
    can show over anything on screen. Each branch has its own card.
    """

    try:
        with SessionLocal() as db_session:
            waiting = db_session.scalar(
                select(func.count()).select_from(CheckIns).where(still_waiting(), CheckIns.branch_name == site_name)
            )
            if not waiting:
                return  # served already
            WebpushClient(db_session).send_push(
                f"Someone's here at {site_name.title()}",
                "1 person is waiting in the shop" if waiting == 1 else f"{waiting} people are waiting in the shop",
                "/",
                sites=[site_name],
                alert="check-in",
                tag=f"check-in-{site_name}",
            )
    except Exception as error:
        logger.error("Push notification failed: %s", type(error).__name__)


def verify_check_in_key(key: str):
    """
    Checks the key came from the QR code in the shop. Anyone who's scanned it has the key, so this keeps out
    passing bots rather than someone determined. Changing the key means printing new codes.
    """

    expected_key = WebsiteSettings().check_in_key
    if not expected_key:
        raise HTTPException(status_code=503, detail="Check-in is not configured.")
    if not secrets.compare_digest(key.encode(), expected_key.encode()):
        raise HTTPException(status_code=403, detail="Scan the QR code in the shop to check in.")


@router.post("/check-in", response_model=StatusOut)
async def check_in(
    params: CheckInIn,
    site_name: Literal["lowdham", "calverton"],
    background_tasks: BackgroundTasks,
    db_session: Session = Depends(get_db),
):
    """
    Receives someone telling us they're in the shop (site_name) and stores it in check_ins, linked to their
    prescription collection if we find it. Checking in again for the same collection changes nothing, except to
    note that their doctor sent them, unless they'd been served, which puts them back on the waiting list. Staff at the branch are alerted.
    The answer never says whether a collection was found, as anyone could ask. Likely spam is dropped without saving.
    403 if the key isn't the one in the shop's QR code.
    """

    verify_check_in_key(params.key)
    if is_spam(params, CHECK_IN_MIN_SECONDS, "check-in"):
        return StatusOut(status="ok")

    collection = find_collection(db_session, params, site_name)
    collection_id = collection.id if collection else None
    db_session.add(CheckIns(
        name=params.name,
        postcode=params.postcode,
        branch_name=site_name,
        collection_id=collection_id,
        sent_by_doctor=params.sent_by_doctor,
    ))
    try:
        db_session.commit()
    except IntegrityError:
        db_session.rollback()
        if collection_id is None:
            raise
        # They've already checked in for this collection. If they were served and have come back, they're waiting again.
        returned = db_session.execute(
            update(CheckIns)
            .where(CheckIns.collection_id == collection_id, CheckIns.checkout_timestamp.is_not(None))
            .values(checkout_timestamp=None, timestamp=func.now(), sent_by_doctor=params.sent_by_doctor)
        )
        if params.sent_by_doctor:
            # Still waiting, and they hadn't told us this the first time.
            db_session.execute(update(CheckIns).where(CheckIns.collection_id == collection_id).values(sent_by_doctor=True))
        db_session.commit()
        if returned.rowcount == 0:
            return StatusOut(status="ok")
    announce("check_ins")
    background_tasks.add_task(alert_shop, site_name)

    return StatusOut(status="ok")
