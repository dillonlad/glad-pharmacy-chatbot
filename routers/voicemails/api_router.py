from fastapi import APIRouter, Depends
from datetime import datetime
from pytz import utc

from sqlalchemy import update
from sqlalchemy.orm import Session

from database import get_db
from database.models import Voicemails
from auth import verify_token
from routers.voicemails.data_structures import VoicemailOut
from voicemail_manager import VoicemailManager

router = APIRouter(prefix="/voicemails")

@router.get("/", response_model=dict[str, dict[str, list[VoicemailOut]]])
async def get_voicemails(user=Depends(verify_token)):

    db_session = user.db_session
    voicemail_manager = VoicemailManager(db_session)
    return {
        "voicemails": voicemail_manager.get_all_unread_voicemails()
        }

@router.post("/regenerate", response_model=dict[str, dict[str, list[VoicemailOut]]])
async def regenerate_voicemails(
    db_session: Session = Depends(get_db),
):
    
    voicemail_manager = VoicemailManager(db_session)
    return {
        "voicemails": voicemail_manager.regenerate_voicemails()
        }

@router.post("/mark-read", response_model=dict[str, dict[str, list[VoicemailOut]]])
async def mark_voicemail_read(
    voicemail_id: int,
    user=Depends(verify_token),
):
    """
    Mark a voicemail as 'read' so it's no longer an update.
    """
    
    db_session = user.db_session
    voicemail_manager = VoicemailManager(db_session)
    unread_voicemails = voicemail_manager.get_all_unread_voicemails(exclude_id=voicemail_id)

    db_session.execute(update(Voicemails).where(Voicemails.id == voicemail_id).values(read=1))
    db_session.commit()

    return {
        "voicemails": unread_voicemails
    }
