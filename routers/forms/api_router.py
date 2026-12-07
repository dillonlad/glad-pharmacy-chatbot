from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from database.models import ContactForms, PrescriptionSignups
from auth import verify_token
from routers.forms.data_structures import ContactFormsOut, FormType, PrescriptionSignupsOut

router = APIRouter(prefix="/forms")

# Website forms. Each type has its own table, filled by the website router (POST /website/...):
# repeat prescription sign-ups in prescription_signups, contact forms in contact_forms.
# They used to be WordPress form entries in wp_form_entries.


def get_unseen(db_session: Session, model) -> list:
    """Unseen entries of one form table, oldest first so staff work through them in order."""
    stmt = select(model).where(model.seen.is_(False)).order_by(model.created.asc(), model.id.asc())
    return list(db_session.scalars(stmt).all())


def mark_seen(db_session: Session, model, form_id: int, not_found: str) -> None:
    result = db_session.execute(update(model).where(model.id == form_id).values(seen=True))
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail=not_found)
    db_session.commit()


# Repeat prescription sign-ups --------------------------------------------------------------

@router.get(f"/{FormType.REPEATS.value}/updates", response_model=PrescriptionSignupsOut)
async def get_prescription_signups(user=Depends(verify_token)):
    """
    Get the unseen repeat prescription sign-ups, with every detail the patient gave.
    """

    return PrescriptionSignupsOut.model_validate(
        {"forms": get_unseen(user.db_session, PrescriptionSignups)}, from_attributes=True
    )


@router.post(f"/{FormType.REPEATS.value}/mark-read", response_model=PrescriptionSignupsOut)
async def mark_prescription_signup_read(form_id: int, user=Depends(verify_token)):
    """
    Mark a repeat prescription sign-up as seen, then return the sign-ups still unseen.
    """

    db_session = user.db_session
    mark_seen(db_session, PrescriptionSignups, form_id, "Sign-up not found.")

    return PrescriptionSignupsOut.model_validate(
        {"forms": get_unseen(db_session, PrescriptionSignups)}, from_attributes=True
    )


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
    mark_seen(db_session, ContactForms, form_id, "Contact form not found.")

    return ContactFormsOut.model_validate(
        {"forms": get_unseen(db_session, ContactForms)}, from_attributes=True
    )
