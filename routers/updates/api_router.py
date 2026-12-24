from typing import Optional

from fastapi import APIRouter, Depends, Query
from auth import verify_token
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.models import CheckIns, ContactForms, Conversations, PrescriptionCollections, PrescriptionSignups, Voicemails
from live import Topic
from woocommerce_manager import WoocommerceManager
from whatsapp_client import WhatsAppClient
from voicemail_manager import VoicemailManager
from routers.check_ins.api_router import still_waiting
from routers.updates.data_structures import CountsOut, UpdatesOut
from routers.website.data_structures import uk_now
from shop_orders import count_new


router = APIRouter()


@router.get("/updates", response_model=UpdatesOut)
async def get_updates(user=Depends(verify_token)):
    """
    Get all updates for WhatsApp, repeats, contact forms and enquiries.
    """
    
    db_session = user.db_session
    # Get latest shop orders
    wc_manager = WoocommerceManager(db_session)
    orders_out = wc_manager.get_orders()
    # Get latest whatsapp messages
    whatsapp_client = WhatsAppClient(db_session)
    number_of_unread_whatsapps = whatsapp_client.get_unread_conversations()

    voicemail_manager = VoicemailManager(db_session)
    number_of_unread_voicemails = voicemail_manager.get_total_unread_voicemails()
    
    repeats = db_session.scalar(
        select(func.count(PrescriptionSignups.id)).where(PrescriptionSignups.seen.is_(False))
    ) or 0
    contact_forms = db_session.scalar(
        select(func.count(ContactForms.id)).where(ContactForms.seen.is_(False))
    ) or 0
    
    return UpdatesOut(
        orders=orders_out, 
        unread_whatsapps=number_of_unread_whatsapps, 
        repeats=repeats,
        contact_forms=contact_forms,
        unread_voicemails=number_of_unread_voicemails,
        is_admin=user.is_admin,
        sites=user.groups,
    )


def _count(db_session: Session, model, condition) -> int:
    return db_session.scalar(select(func.count(model.id)).where(condition)) or 0


# How many of each are waiting for staff. Collections: everyone coming in from today (UK) onwards.
COUNTS = {
    "orders": count_new,
    "voicemails": lambda db_session: _count(db_session, Voicemails, Voicemails.read == 0),
    "collections": lambda db_session: _count(
        db_session, PrescriptionCollections, PrescriptionCollections.collection_date >= uk_now().date()
    ),
    "whatsapp": lambda db_session: _count(db_session, Conversations, Conversations.read == 0),
    "repeat_signups": lambda db_session: _count(db_session, PrescriptionSignups, PrescriptionSignups.seen.is_(False)),
    "contact_forms": lambda db_session: _count(db_session, ContactForms, ContactForms.seen.is_(False)),
    "check_ins": lambda db_session: _count(db_session, CheckIns, still_waiting()),
}


@router.get("/updates/counts", response_model=CountsOut, response_model_exclude_unset=True)
def get_counts(
    of: Optional[Topic] = Query(default=None, description="Just this one, as named in a glad-live message. Left out: all of them."),
    user=Depends(verify_token),
):
    """How many of each are waiting for staff, straight from the database, for the dashboard's badges."""

    return {topic: COUNTS[topic](user.db_session) for topic in ([of] if of else COUNTS)}


# Example root endpoint
@router.get("/")
async def root():
    return {"message": "Hugging Face Model API is running!"}