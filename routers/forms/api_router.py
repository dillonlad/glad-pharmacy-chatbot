import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from database.models import Branch, ContactForms, PrescriptionCollections, PrescriptionSignups
from auth import verify_token
from live import Topic, announce
from routers.forms.data_structures import (
    ContactFormsOut, FormType, PrescriptionCollectionOut, PrescriptionCollectionStaffIn, PrescriptionCollectionsOut,
    PrescriptionSignupsOut,
)
from routers.website.data_structures import uk_now

router = APIRouter(prefix="/forms")

PAGE_SIZE = 25  # seen entries per page

# Website forms. Each type has its own table, filled by the website router (POST /website/...):
# repeat prescription sign-ups in prescription_signups, contact forms in contact_forms.
# They used to be WordPress form entries in wp_form_entries.


def get_unseen(db_session: Session, model) -> list:
    """Unseen entries of one form table, oldest first so staff work through them in order."""
    stmt = select(model).where(model.seen.is_(False)).order_by(model.created.asc(), model.id.asc())
    return list(db_session.scalars(stmt).all())


def get_seen_page(db_session: Session, model, page: int) -> dict:
    """
    One page of the entries already seen, newest first, so staff can look back. A page past the end
    gives the last one.
    """
    total = db_session.scalar(select(func.count(model.id)).where(model.seen.is_(True))) or 0
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(page, pages)
    stmt = (
        select(model)
        .where(model.seen.is_(True))
        .order_by(model.created.desc(), model.id.desc())
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
    )
    return {"forms": list(db_session.scalars(stmt).all()), "page": page, "pages": pages, "total": total}


def unseen_page(entries: list) -> dict:
    return {"forms": entries, "page": 1, "pages": 1, "total": len(entries)}


def mark_seen(db_session: Session, model, form_id: int, not_found: str, topic: Topic) -> None:
    result = db_session.execute(update(model).where(model.id == form_id, model.seen.is_(False)).values(seen=True))
    if result.rowcount == 0:
        if db_session.scalar(select(model.id).where(model.id == form_id)) is None:
            raise HTTPException(status_code=404, detail=not_found)
        return  # someone's already marked it
    db_session.commit()
    announce(topic)


# Repeat prescription sign-ups --------------------------------------------------------------

@router.get(f"/{FormType.REPEATS.value}/updates", response_model=PrescriptionSignupsOut)
async def get_prescription_signups(
    seen: bool = Query(default=False, description="false: the ones to deal with. true: ones already marked as read."),
    page: int = Query(default=1, ge=1, le=100_000, description="For seen sign-ups, 25 to a page."),
    user=Depends(verify_token),
):
    """
    Get repeat prescription sign-ups, with every detail the patient gave. By default the unseen ones,
    all at once, oldest first. With seen=true, the ones already dealt with, newest first, a page at a time.
    """

    db_session = user.db_session
    body = (
        get_seen_page(db_session, PrescriptionSignups, page) if seen
        else unseen_page(get_unseen(db_session, PrescriptionSignups))
    )
    return PrescriptionSignupsOut.model_validate(body, from_attributes=True)


@router.post(f"/{FormType.REPEATS.value}/mark-read", response_model=PrescriptionSignupsOut)
async def mark_prescription_signup_read(form_id: int, user=Depends(verify_token)):
    """
    Mark a repeat prescription sign-up as seen, then return the sign-ups still unseen.
    """

    db_session = user.db_session
    mark_seen(db_session, PrescriptionSignups, form_id, "Sign-up not found.", "repeat_signups")

    return PrescriptionSignupsOut.model_validate(
        unseen_page(get_unseen(db_session, PrescriptionSignups)), from_attributes=True
    )


# Prescription collections -----------------------------------------------------------------
# Patients telling us they're coming in to collect a prescription (POST /website/prescription-collection).

@router.get("/prescription-collections", response_model=PrescriptionCollectionsOut)
async def get_prescription_collections(
    date: Optional[datetime.date] = Query(default=None, description="Only this day (YYYY-MM-DD, UK). Left out: today onwards."),
    # test is the dashboard's test group. The table only allows the real branches for now, so it lists nobody.
    branch: Optional[Literal["lowdham", "calverton", "test"]] = Query(default=None, description="Only this branch."),
    user=Depends(verify_token),
):
    """
    Who's coming in to collect a prescription, in the order they're coming: on `date`, or from today
    (UK time) onwards when it's left out. Includes earlier today, so staff can see who has been due.
    """

    stmt = select(PrescriptionCollections)
    if date:
        stmt = stmt.where(PrescriptionCollections.collection_date == date)
    else:
        stmt = stmt.where(PrescriptionCollections.collection_date >= uk_now().date())
    if branch == "test":
        return {"date": date, "collections": []}
    if branch:
        stmt = stmt.where(PrescriptionCollections.branch_name == Branch(branch))
    stmt = stmt.order_by(
        PrescriptionCollections.collection_date,
        PrescriptionCollections.collection_time,
        PrescriptionCollections.id,
    )
    return {"date": date, "collections": [_collection_out(row) for row in user.db_session.scalars(stmt)]}


@router.post("/prescription-collections", response_model=PrescriptionCollectionOut, status_code=201)
async def add_prescription_collection(params: PrescriptionCollectionStaffIn, user=Depends(verify_token)):
    """
    Add someone who's coming in to collect a prescription, for a patient who told staff rather than
    using the website. Returns it as GET lists it. 422 with the reason if the details aren't right.
    """

    db_session = user.db_session
    collection = PrescriptionCollections(**params.model_dump())
    db_session.add(collection)
    db_session.commit()
    announce("collections")
    db_session.refresh(collection)  # for the time the database stamped on it
    return _collection_out(collection)


def _collection_out(row: PrescriptionCollections) -> dict:
    return {
        "id": row.id,
        "patient_name": row.patient_name,
        "customer_name": row.customer_name,
        "branch": row.branch_name.value,
        "patient_postcode": row.patient_postcode,
        "collection_date": row.collection_date,
        "collection_time": row.collection_time,
        "created": row.dt_created,
    }


# Contact forms -----------------------------------------------------------------------------

@router.get(f"/{FormType.CONTACT.value}/updates", response_model=ContactFormsOut)
async def get_contact_forms(user=Depends(verify_token)):
    """
    Get the unseen contact form submissions, with the full message.
    """

    return ContactFormsOut.model_validate(
        {"forms": get_unseen(user.db_session, ContactForms)}, from_attributes=True
    )


@router.post(f"/{FormType.CONTACT.value}/mark-read", response_model=ContactFormsOut)
async def mark_contact_form_read(form_id: int, user=Depends(verify_token)):
    """
    Mark a contact form submission as seen, then return the submissions still unseen.
    """

    db_session = user.db_session
    mark_seen(db_session, ContactForms, form_id, "Contact form not found.", "contact_forms")

    return ContactFormsOut.model_validate(
        {"forms": get_unseen(db_session, ContactForms)}, from_attributes=True
    )
