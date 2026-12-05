from fastapi import APIRouter, Depends
from auth import verify_token
from sqlalchemy import func, select

from database import fetch_all
from database.models import WpFormEntries
from woocommerce_manager import WoocommerceManager
from whatsapp_client import WhatsAppClient
from voicemail_manager import VoicemailManager
from routers.updates.data_structures import UpdatesOut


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
    
    stmt = (
        select(WpFormEntries.form_name, func.count(WpFormEntries.id).label("unread_entries"))
        .where(WpFormEntries.viewed == 0)
        .group_by(WpFormEntries.form_name)
    )
    unread_forms = fetch_all(db_session, stmt)
    repeats = next((_form_count["unread_entries"] for _form_count in unread_forms if _form_count["form_name"] == "repeat-prescription-sign-up"), 0)
    contact_forms = next((_form_count["unread_entries"] for _form_count in unread_forms if _form_count["form_name"] == "contact-form"), 0)
    
    return UpdatesOut(
        orders=orders_out, 
        unread_whatsapps=number_of_unread_whatsapps, 
        repeats=repeats,
        contact_forms=contact_forms,
        unread_voicemails=number_of_unread_voicemails,
        is_admin=user.is_admin,
        sites=user.groups,
    )


# Example root endpoint
@router.get("/")
async def root():
    return {"message": "Hugging Face Model API is running!"}