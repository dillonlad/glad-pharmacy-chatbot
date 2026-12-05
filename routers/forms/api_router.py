from fastapi import APIRouter, Depends
from datetime import datetime
from pytz import utc
from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from database import fetch_all
from database.models import FormEntryPresignedUrls, WpFormEntries
from auth import verify_token
from s3_client import S3Client
from routers.forms.data_structures import FormEntryOut, FormType

router = APIRouter(prefix="/forms")

def get_forms(db_session: Session, form_type: FormType):

    # Get latest form entried from website
    current_timestamp = int(datetime.now(tz=utc).timestamp())
    stmt = (
        select(
            WpFormEntries.id,
            WpFormEntries.form_name,
            WpFormEntries.file_path,
            WpFormEntries.metadata_.label("metadata"),
            FormEntryPresignedUrls.presigned_url,
            FormEntryPresignedUrls.expiry,
        )
        .outerjoin(FormEntryPresignedUrls, WpFormEntries.id == FormEntryPresignedUrls.form_entry_id)
        .where(WpFormEntries.viewed == 0, WpFormEntries.form_name == form_type.value)
    )
    form_entries = fetch_all(db_session, stmt)
    s3_client = S3Client()
    form_entry_updates = []
    commit = False
    for _form_entry in form_entries:
        form_entry_update = _form_entry
        if _form_entry["presigned_url"]  is not None:
            if current_timestamp < _form_entry["expiry"]:
                form_entry_update["presigned_url"] = _form_entry["presigned_url"]
            else:
                presigned_url = s3_client.get_form_presigned_url(_form_entry["file_path"])
                form_entry_update["presigned_url"] = presigned_url
                db_session.execute(
                    update(FormEntryPresignedUrls)
                    .where(FormEntryPresignedUrls.form_entry_id == _form_entry["id"])
                    .values(presigned_url=presigned_url)
                )
                commit = True
        else:
            presigned_url = s3_client.get_form_presigned_url(_form_entry["file_path"])
            form_entry_update["presigned_url"] = presigned_url
            url_expiry = current_timestamp + s3_client.presigned_url_expiry
            db_session.execute(insert(FormEntryPresignedUrls).values(
                form_entry_id=_form_entry["id"],
                presigned_url=presigned_url,
                expiry=url_expiry,
            ))
            commit = True

        # The JSON column comes back already decoded.
        form_entry_updates.append(form_entry_update)

    if commit is True:
        db_session.commit()

    return form_entry_updates


@router.get("/{form_type}/updates", response_model=dict[str, list[FormEntryOut]])
async def get_form_updates(
    form_type: FormType, 
    user=Depends(verify_token),
):
    """
    Get the latest unread forms.
    """

    db_session = user.db_session
    form_entry_updates = get_forms(db_session, form_type)

    return {
        "forms": form_entry_updates
    }

@router.post("/{form_type}/mark-read")
async def mark_form_read(
    form_type: FormType,
    form_id: int,
    user=Depends(verify_token),
):
    """
    Mark a form as 'read' so it's no longer an update.
    """
    
    db_session = user.db_session
    form_entry_updates = get_forms(db_session, form_type)

    db_session.execute(update(WpFormEntries).where(WpFormEntries.id == form_id).values(viewed=1))
    db_session.commit()

    form_entry_updates = [_entry for _entry in form_entry_updates if _entry["id"] != form_id]

    return {
        "forms": form_entry_updates
    }